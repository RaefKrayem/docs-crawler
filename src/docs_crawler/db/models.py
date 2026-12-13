"""Database tables.

The unique constraints are what make writes idempotent: a job that runs twice (retry,
crashed worker) inserts the same keys again, and `ON CONFLICT DO NOTHING` drops the copy.
Pages are never deleted; a page that disappears gets `removed_at`, and every version of
its documents is kept.
"""

import uuid
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal, get_args

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from docs_crawler.graph.ontology import EDGE_TYPES, NODE_TYPES
from docs_crawler.processing.clean import Site

CrawlMode = Literal["full", "incremental"]
# Phase 2 model jobs; each kind has its own queue, read only by the model-worker service.
ModelJobKind = Literal["index", "extract", "ask"]
DeadLetterKind = Literal["crawl", "index", "extract", "ask"]
EventType = Literal["created", "changed"]
Role = Literal["admin", "viewer"]
# The two chunking settings Phase 2 compares (task E4).
Chunker = Literal["section", "window"]
# What a model call was for; the cost report adds up model_calls per purpose.
ModelPurpose = Literal["embed_documents", "embed_query", "answer", "extract", "judge"]
# How a question is answered: from chunks (RAG) or from the knowledge graph (GraphRAG).
AskMode = Literal["rag", "graph"]
AskStatus = Literal["pending", "done", "refused", "failed"]

SITES: Final = get_args(Site)
CRAWL_MODES: Final = get_args(CrawlMode)
CRAWL_STATUSES: Final = ("pending", "running", "finished", "failed")
EVENT_TYPES: Final = get_args(EventType)
ROLES: Final = get_args(Role)
CHUNKERS: Final = get_args(Chunker)
MODEL_JOB_KINDS: Final = get_args(ModelJobKind)
DEAD_LETTER_KINDS: Final = get_args(DeadLetterKind)
MODEL_PURPOSES: Final = get_args(ModelPurpose)
ASK_MODES: Final = get_args(AskMode)
ASK_STATUSES: Final = get_args(AskStatus)
# Fixed by the column type: another size needs a migration and a full re-embedding.
EMBED_DIM: Final = 768
SHA256_HEX = "~ '^[0-9a-f]{64}$'"

# Fixed names for every constraint and index, so Alembic migrations can refer to them
# (and drop them) by a name that does not change between databases.
NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Titles weigh more than body text when search results are ranked. 'english' is cast to
# regconfig because Postgres only allows immutable expressions in a generated column.
SEARCH_VECTOR_SQL: Final = (
    "setweight(to_tsvector('english'::regconfig, title), 'A') || "
    "setweight(to_tsvector('english'::regconfig, body_text), 'B')"
)


def one_of(column: str, values: Iterable[str]) -> str:
    """Return a CHECK expression limiting `column` to fixed values from this module."""
    allowed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({allowed})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every timestamp keeps its timezone, so times written by different workers compare.
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


def bigint_id() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(), primary_key=True)


def created_now() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


class Crawl(Base):
    """One crawl run of one site, full or incremental, with progress counters."""

    __tablename__ = "crawls"
    __table_args__ = (
        CheckConstraint(one_of("site", SITES), name="site"),
        CheckConstraint(one_of("mode", CRAWL_MODES), name="mode"),
        CheckConstraint("max_pages >= 1", name="max_pages_positive"),
        CheckConstraint(one_of("status", CRAWL_STATUSES), name="status"),
        CheckConstraint(
            "pages_queued >= 0 AND pages_fetched >= 0 AND pages_failed >= 0",
            name="counters_not_negative",
        ),
        # One crawl per key and admin, even for two requests at once (see create_crawl).
        # NULLs never collide, so crawls started without a key are not limited.
        UniqueConstraint("requested_by", "idempotency_key"),
    )

    id: Mapped[int] = bigint_id()
    site: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    # A full crawl that started from the site's own seeds and was not cut short by its
    # page cap has seen the whole site, so pages it did not see are marked removed.
    max_pages: Mapped[int]
    seeds: Mapped[list[str]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    created_at: Mapped[datetime] = created_now()
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    # Workers update these with "SET n = n + 1", which is atomic across workers.
    pages_queued: Mapped[int] = mapped_column(server_default="0")
    pages_fetched: Mapped[int] = mapped_column(server_default="0")
    pages_failed: Mapped[int] = mapped_column(server_default="0")
    # Who asked for the crawl through the API, and the Idempotency-Key they sent with it.
    # Both are NULL for crawls started from the command line.
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str | None] = mapped_column(Text)


class Page(Base):
    """One canonical URL. Never deleted: a page that disappears gets `removed_at`."""

    __tablename__ = "pages"
    __table_args__ = (CheckConstraint(one_of("site", SITES), name="site"),)

    id: Mapped[int] = bigint_id()
    site: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text, unique=True)  # normalized by normalize_url
    first_seen_at: Mapped[datetime] = created_now()
    last_crawled_at: Mapped[datetime | None]
    removed_at: Mapped[datetime | None]
    # Validators from the last 200 answer, sent back as If-None-Match / If-Modified-Since.
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)


class Fetch(Base):
    """One HTTP answer for a page within a crawl, with the raw HTML as received."""

    __tablename__ = "fetches"
    __table_args__ = (
        UniqueConstraint("crawl_id", "page_id"),
        CheckConstraint("status_code BETWEEN 100 AND 599", name="status_code"),
        # Finds a page's latest raw HTML without scanning every crawl.
        Index(None, "page_id", "fetched_at"),
    )

    id: Mapped[int] = bigint_id()
    crawl_id: Mapped[int] = mapped_column(ForeignKey("crawls.id"))
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id"))
    status_code: Mapped[int]
    fetched_at: Mapped[datetime]
    final_url: Mapped[str] = mapped_column(Text)  # after redirects; links resolve against it
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    raw_html: Mapped[str | None] = mapped_column(Text)  # None for a 304, which has no body


class Document(Base):
    """One version of a page's cleaned content. Old versions are kept."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("page_id", "version"),
        # The same content is stored once per page, however often it is crawled.
        UniqueConstraint("page_id", "content_hash"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(f"content_hash {SHA256_HEX}", name="content_hash_sha256"),
        Index(None, "search", postgresql_using="gin"),
    )

    # document_id(url, version): a job that runs twice computes the same id.
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id"))
    version: Mapped[int]
    title: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    body_text: Mapped[str] = mapped_column(Text)  # all block text, for the search vector
    content_hash: Mapped[str] = mapped_column(Text)
    crawled_at: Mapped[datetime]
    site_fields: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    # Filled by Postgres on every insert; deferred so normal loads skip it.
    search: Mapped[str] = mapped_column(
        TSVECTOR, Computed(SEARCH_VECTOR_SQL, persisted=True), deferred=True
    )


class Link(Base):
    """A link found in a document: the edges of the page graph (GraphRAG in Phase 2)."""

    __tablename__ = "links"
    __table_args__ = (
        UniqueConstraint("document_id", "target_url", "text"),
        Index(None, "target_url"),  # "which pages link here"
    )

    id: Mapped[int] = bigint_id()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    target_url: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)  # may be empty, e.g. an image link


class RejectedDocument(Base):
    """A page whose cleaned content failed schema validation, with the reason."""

    __tablename__ = "rejected_documents"

    id: Mapped[int] = bigint_id()
    crawl_id: Mapped[int] = mapped_column(ForeignKey("crawls.id"))
    url: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    rejected_at: Mapped[datetime] = created_now()


class DeadLetter(Base):
    """A job that failed every attempt; an admin can send it back to the queue.

    A crawl job is known by its crawl and URL. A model job (index, extract, ask) belongs
    to no crawl: it is known by `job_key` (for example "document:<id>"), and `url` is the
    page it is about, when there is one.
    """

    __tablename__ = "dead_letters"
    __table_args__ = (
        UniqueConstraint("crawl_id", "url"),
        # One dead letter per model job. Crawl rows have no job_key, and NULLs never clash.
        UniqueConstraint("kind", "job_key"),
        CheckConstraint("attempts >= 1", name="attempts_positive"),
        CheckConstraint(one_of("kind", DEAD_LETTER_KINDS), name="kind"),
        CheckConstraint(
            "CASE WHEN kind = 'crawl' THEN crawl_id IS NOT NULL AND url IS NOT NULL "
            "AND job_key IS NULL ELSE crawl_id IS NULL AND job_key IS NOT NULL END",
            name="job_identity",
        ),
    )

    id: Mapped[int] = bigint_id()
    kind: Mapped[str] = mapped_column(Text, server_default="crawl")
    crawl_id: Mapped[int | None] = mapped_column(ForeignKey("crawls.id"))
    url: Mapped[str | None] = mapped_column(Text)
    job_key: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int]
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)  # the task arguments to re-send
    created_at: Mapped[datetime] = created_now()
    retried_at: Mapped[datetime | None]


class DocumentEvent(Base):
    """Outbox: one row per new document version, for Phase 2 workers to pick up."""

    __tablename__ = "document_events"
    __table_args__ = (CheckConstraint(one_of("event_type", EVENT_TYPES), name="event_type"),)

    id: Mapped[int] = bigint_id()
    # Unique: a document version announces itself once, even if its job runs twice.
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    event_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_now()
    processed_at: Mapped[datetime | None]


class Chunk(Base):
    """A piece of one document version, the unit that RAG searches and cites.

    Every version of a page is chunked with both settings (`chunker`). When a page gets a
    new version, the chunks of its older versions are set `is_current = false`, so search
    never returns outdated text, but they are kept, like the versions themselves.
    """

    __tablename__ = "chunks"
    __table_args__ = (
        # Chunking a version again (a job that runs twice) gives the same positions.
        UniqueConstraint("document_id", "chunker", "position"),
        CheckConstraint(one_of("site", SITES), name="site"),
        CheckConstraint(one_of("chunker", CHUNKERS), name="chunker"),
        CheckConstraint("position >= 0", name="position_not_negative"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(f"text_hash {SHA256_HEX}", name="text_hash_sha256"),
        CheckConstraint("token_estimate >= 1", name="token_estimate_positive"),
        Index(None, "page_id", "chunker"),  # "this page's chunks", to switch old ones off
        Index(None, "search", postgresql_using="gin"),
        # Approximate nearest neighbours by cosine distance (the <=> operator). HNSW, not
        # IVFFlat: IVFFlat builds its clusters from the rows already in the table, so an
        # index made before the chunks are embedded would cluster badly.
        Index(
            None,
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = bigint_id()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    # Copied from the document and its page, so search filters and citations need no join.
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id"))
    version: Mapped[int]
    site: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    chunker: Mapped[str] = mapped_column(Text)
    position: Mapped[int]  # order within the document version, from 0
    heading_path: Mapped[list[str]] = mapped_column(JSONB)
    text: Mapped[str] = mapped_column(Text)  # what is embedded, searched and cited
    text_hash: Mapped[str] = mapped_column(Text)  # sha256 of text: the embedding cache key
    token_estimate: Mapped[int]
    # NULL until the indexing job has embedded it.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))
    search: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english'::regconfig, text)", persisted=True), deferred=True
    )
    is_current: Mapped[bool] = mapped_column(server_default="true")
    created_at: Mapped[datetime] = created_now()
    # Set when its facts were extracted into the graph (section chunks only).
    extracted_at: Mapped[datetime | None]


class EmbeddingCache(Base):
    """Embeddings by text, so the same text is never paid for twice (re-runs, re-crawls)."""

    __tablename__ = "embedding_cache"
    __table_args__ = (CheckConstraint(f"text_hash {SHA256_HEX}", name="text_hash_sha256"),)

    text_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    # A different model or size gives different numbers for the same text.
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    dimensions: Mapped[int] = mapped_column(primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector())  # any size: no index needed
    created_at: Mapped[datetime] = created_now()


class ModelCall(Base):
    """One paid call to a model, with its tokens and cost: the source of the cost report."""

    __tablename__ = "model_calls"
    __table_args__ = (
        CheckConstraint(one_of("purpose", MODEL_PURPOSES), name="purpose"),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_tokens >= 0",
            name="tokens_not_negative",
        ),
        CheckConstraint("cost_usd >= 0", name="cost_not_negative"),
    )

    id: Mapped[int] = bigint_id()
    purpose: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cached_tokens: Mapped[int] = mapped_column(server_default="0")  # part of input_tokens
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = created_now()


# --- the knowledge graph (Track 1): nodes, aliases, edges and their evidence ---


class KgNode(Base):
    """One entity: a module, class, function, web feature, version, concept or language.

    `key` is its identity (graph/keys.py): mentions with the same type and key are one node.
    """

    __tablename__ = "kg_node"
    __table_args__ = (
        UniqueConstraint("type", "key"),
        CheckConstraint(one_of("type", NODE_TYPES), name="type"),
    )

    id: Mapped[int] = bigint_id()
    type: Mapped[str] = mapped_column(Text)
    key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    props: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = created_now()


class KgAlias(Base):
    """A name a node is written with in the docs (`json.loads()`, `loads`)."""

    __tablename__ = "kg_alias"
    __table_args__ = (
        Index(None, "alias"),  # exact lookup of a name in a question
        # Close matches (typos, `JSONDecodeError` for `json.JSONDecodeError`).
        Index(
            "ix_kg_alias_alias_trgm",
            "alias",
            postgresql_using="gin",
            postgresql_ops={"alias": "gin_trgm_ops"},
        ),
    )

    node_id: Mapped[int] = mapped_column(
        ForeignKey("kg_node.id", ondelete="CASCADE"), primary_key=True
    )
    alias: Mapped[str] = mapped_column(Text, primary_key=True)


class KgEdge(Base):
    """A fact linking two nodes; the same fact found on many pages is one edge."""

    __tablename__ = "kg_edge"
    __table_args__ = (
        UniqueConstraint("type", "src_id", "dst_id", "props"),
        CheckConstraint(one_of("type", EDGE_TYPES), name="type"),
        CheckConstraint("src_id <> dst_id", name="not_to_itself"),
        Index(None, "src_id", "type"),
        Index(None, "dst_id", "type"),
    )

    id: Mapped[int] = bigint_id()
    type: Mapped[str] = mapped_column(Text)
    src_id: Mapped[int] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"))
    dst_id: Mapped[int] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"))
    props: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = created_now()


class KgEvidence(Base):
    """Where a node or an edge was found: chunk, document version, URL and the text.

    Exactly one of `node_id` and `edge_id` is set. A chunk gives one piece of evidence per
    node or edge, so extracting a chunk again cannot add copies. `description` and
    `strength` (1-10, edges only) come from the LLM; facts made by code have neither.
    """

    __tablename__ = "kg_evidence"
    __table_args__ = (
        CheckConstraint("(node_id IS NULL) <> (edge_id IS NULL)", name="node_or_edge"),
        CheckConstraint(
            "strength IS NULL OR (edge_id IS NOT NULL AND strength BETWEEN 1 AND 10)",
            name="strength",
        ),
        Index(
            None,
            "chunk_id",
            "node_id",
            unique=True,
            postgresql_where=text("node_id IS NOT NULL"),
        ),
        Index(
            None,
            "chunk_id",
            "edge_id",
            unique=True,
            postgresql_where=text("edge_id IS NOT NULL"),
        ),
        Index(None, "node_id"),
        Index(None, "edge_id"),
        Index(None, "document_id", "document_version"),  # a new version drops the old evidence
    )

    id: Mapped[int] = bigint_id()
    node_id: Mapped[int | None] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"))
    edge_id: Mapped[int | None] = mapped_column(ForeignKey("kg_edge.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    document_version: Mapped[int]
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"))
    source_url: Mapped[str] = mapped_column(Text)
    span: Mapped[str] = mapped_column(Text)  # the supporting text
    description: Mapped[str | None] = mapped_column(Text)
    strength: Mapped[int | None]
    created_at: Mapped[datetime] = created_now()


MERGE_RULES: Final = (1, 2)


class KgMerge(Base):
    """The merge log: a name from the docs that entity resolution joined to a node.

    Rule 1 (same type and key) joins names when facts are written; its rows are the
    aliases that differ from the node's name, with no chunk. Rule 2 (a short name on its
    module's page) moves one chunk's mention of a short-name node to the full-name node;
    its rows name that chunk and the short node's key. See graph/ontology.md.
    """

    __tablename__ = "kg_merge"
    __table_args__ = (
        UniqueConstraint(
            "rule", "alias", "into_node_id", "chunk_id", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(f"rule IN {MERGE_RULES}", name="rule"),
    )

    id: Mapped[int] = bigint_id()
    rule: Mapped[int]
    alias: Mapped[str] = mapped_column(Text)  # the name as written in the docs
    from_key: Mapped[str | None] = mapped_column(Text)  # rule 2: the short node's key
    into_node_id: Mapped[int] = mapped_column(
        ForeignKey("kg_node.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[int | None] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = created_now()


class ExtractionCache(Base):
    """A checked extraction answer by chunk text, so the same text is never paid for twice."""

    __tablename__ = "extraction_cache"
    __table_args__ = (CheckConstraint(f"text_hash {SHA256_HEX}", name="text_hash_sha256"),)

    text_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    # A new prompt gives different answers for the same text.
    prompt_version: Mapped[int] = mapped_column(primary_key=True)
    answer: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_now()


class RejectedExtraction(Base):
    """A node or edge the LLM gave that broke an ontology rule, with the reason."""

    __tablename__ = "rejected_extractions"

    id: Mapped[int] = bigint_id()
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    item: Mapped[dict[str, object]] = mapped_column(JSONB)
    rejected_at: Mapped[datetime] = created_now()


class Ask(Base):
    """A question and its cited answer, written by the `answer_question` job.

    The API creates the row (pending) and queues the job; the job fills in the answer,
    or the reason it refused, or why it failed. The chunks it used are stored with their
    scores, so an answer can be checked later without searching again.
    """

    __tablename__ = "asks"
    __table_args__ = (
        CheckConstraint(one_of("mode", ASK_MODES), name="mode"),
        CheckConstraint(one_of("status", ASK_STATUSES), name="status"),
        CheckConstraint(f"site IS NULL OR {one_of('site', SITES)}", name="site"),
        CheckConstraint(one_of("chunker", CHUNKERS), name="chunker"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    # Who asked; NULL for questions asked by scripts (the evaluation).
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    question: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, server_default="rag")
    site: Mapped[str | None] = mapped_column(Text)  # only this site's chunks, if set
    chunker: Mapped[str] = mapped_column(Text, server_default="section")
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    # The kept sentences with their checked citations, and what the checks removed.
    answer: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    refusal_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)  # why the job failed
    retrieved: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    subgraph: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # graph mode only
    created_at: Mapped[datetime] = created_now()
    answered_at: Mapped[datetime | None]


class User(Base):
    """Someone who can log in to the API: an admin (crawls, dead letters) or a viewer."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint(one_of("role", ROLES), name="role"),)

    id: Mapped[int] = bigint_id()
    username: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)  # Argon2id, never the password
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_now()


class RefreshToken(Base):
    """A long-lived login, stored only as a hash; rotated on each use, revocable."""

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = bigint_id()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = created_now()
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    # The token this one was swapped for: a revoked token used again means it was stolen.
    replaced_by_id: Mapped[int | None] = mapped_column(ForeignKey("refresh_tokens.id"))
