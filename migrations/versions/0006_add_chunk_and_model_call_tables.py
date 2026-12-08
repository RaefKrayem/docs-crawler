"""add chunk and model call tables

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 21:27:44.020314

Generated with --autogenerate, then edited by hand (the pgvector import). Phase 2's RAG
tables: chunks with their embeddings (HNSW index, cosine distance) and keyword search
vector (GIN), the embedding cache, and one row per paid model call for the cost report.
The `vector` extension already exists (0001).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("text_hash", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "text_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_embedding_cache_text_hash_sha256")
        ),
        sa.PrimaryKeyConstraint(
            "text_hash", "model", "dimensions", name=op.f("pk_embedding_cache")
        ),
    )
    op.create_table(
        "model_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cached_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=8), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "purpose IN ('embed_documents', 'embed_query', 'answer', 'extract', 'judge')",
            name=op.f("ck_model_calls_purpose"),
        ),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_model_calls_cost_not_negative")),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_tokens >= 0",
            name=op.f("ck_model_calls_tokens_not_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_calls")),
    )
    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("page_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("site", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("chunker", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading_path", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.Text(), nullable=False),
        sa.Column("token_estimate", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english'::regconfig, text)", persisted=True),
            nullable=False,
        ),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("chunker IN ('section', 'window')", name=op.f("ck_chunks_chunker")),
        sa.CheckConstraint(
            "site IN ('mdn', 'python_docs', 'devdocs', 'testsite')", name=op.f("ck_chunks_site")
        ),
        sa.CheckConstraint("text_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_chunks_text_hash_sha256")),
        sa.CheckConstraint("position >= 0", name=op.f("ck_chunks_position_not_negative")),
        sa.CheckConstraint("token_estimate >= 1", name=op.f("ck_chunks_token_estimate_positive")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_chunks_version_positive")),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name=op.f("fk_chunks_document_id_documents")
        ),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], name=op.f("fk_chunks_page_id_pages")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
        sa.UniqueConstraint(
            "document_id",
            "chunker",
            "position",
            name=op.f("uq_chunks_document_id_chunker_position"),
        ),
    )
    op.create_index(
        op.f("ix_chunks_embedding"),
        "chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        op.f("ix_chunks_page_id_chunker"), "chunks", ["page_id", "chunker"], unique=False
    )
    op.create_index(
        op.f("ix_chunks_search"), "chunks", ["search"], unique=False, postgresql_using="gin"
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_chunks_search"), table_name="chunks", postgresql_using="gin")
    op.drop_index(op.f("ix_chunks_page_id_chunker"), table_name="chunks")
    op.drop_index(
        op.f("ix_chunks_embedding"),
        table_name="chunks",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_table("chunks")
    op.drop_table("model_calls")
    op.drop_table("embedding_cache")
