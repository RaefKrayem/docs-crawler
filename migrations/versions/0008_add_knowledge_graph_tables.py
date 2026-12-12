"""add knowledge graph tables

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-12 13:23:26.567027

Generated with --autogenerate, then edited by hand (the pg_trgm extension, long lines).
Track 1's knowledge graph in plain Postgres tables, laid out as in the spec: nodes,
aliases (with a trigram index for close-match lookups), edges and their evidence (a node
or an edge, never both), plus the extraction cache, the rejected extraction items, and
`chunks.extracted_at` to know which chunks are left to extract.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "extraction_cache",
        sa.Column("text_hash", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("answer", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "text_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_extraction_cache_text_hash_sha256")
        ),
        sa.PrimaryKeyConstraint(
            "text_hash", "model", "prompt_version", name=op.f("pk_extraction_cache")
        ),
    )
    op.create_table(
        "kg_node",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "props", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "type IN ('Language', 'Module', 'Class', 'Function', 'WebFeature', 'Version', "
            "'Concept')",
            name=op.f("ck_kg_node_type"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kg_node")),
        sa.UniqueConstraint("type", "key", name=op.f("uq_kg_node_type_key")),
    )
    op.create_table(
        "kg_alias",
        sa.Column("node_id", sa.BigInteger(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["kg_node.id"],
            name=op.f("fk_kg_alias_node_id_kg_node"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("node_id", "alias", name=op.f("pk_kg_alias")),
    )
    op.create_index(op.f("ix_kg_alias_alias"), "kg_alias", ["alias"], unique=False)
    op.create_index(
        "ix_kg_alias_alias_trgm",
        "kg_alias",
        ["alias"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"alias": "gin_trgm_ops"},
    )
    op.create_table(
        "kg_edge",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("src_id", sa.BigInteger(), nullable=False),
        sa.Column("dst_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "props", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "type IN ('DEFINED_IN', 'METHOD_OF', 'INHERITS_FROM', 'RAISES', 'RETURNS', "
            "'ADDED_IN', 'DEPRECATED_IN', 'REPLACED_BY', 'USES_CONCEPT', 'PART_OF')",
            name=op.f("ck_kg_edge_type"),
        ),
        sa.CheckConstraint("src_id <> dst_id", name=op.f("ck_kg_edge_not_to_itself")),
        sa.ForeignKeyConstraint(
            ["dst_id"], ["kg_node.id"], name=op.f("fk_kg_edge_dst_id_kg_node"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["src_id"], ["kg_node.id"], name=op.f("fk_kg_edge_src_id_kg_node"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kg_edge")),
        sa.UniqueConstraint(
            "type", "src_id", "dst_id", "props", name=op.f("uq_kg_edge_type_src_id_dst_id_props")
        ),
    )
    op.create_index(op.f("ix_kg_edge_dst_id_type"), "kg_edge", ["dst_id", "type"], unique=False)
    op.create_index(op.f("ix_kg_edge_src_id_type"), "kg_edge", ["src_id", "type"], unique=False)
    op.create_table(
        "kg_evidence",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("node_id", sa.BigInteger(), nullable=True),
        sa.Column("edge_id", sa.BigInteger(), nullable=True),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("chunk_id", sa.BigInteger(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("span", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("strength", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(node_id IS NULL) <> (edge_id IS NULL)", name=op.f("ck_kg_evidence_node_or_edge")
        ),
        sa.CheckConstraint(
            "strength IS NULL OR (edge_id IS NOT NULL AND strength BETWEEN 1 AND 10)",
            name=op.f("ck_kg_evidence_strength"),
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name=op.f("fk_kg_evidence_chunk_id_chunks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name=op.f("fk_kg_evidence_document_id_documents")
        ),
        sa.ForeignKeyConstraint(
            ["edge_id"],
            ["kg_edge.id"],
            name=op.f("fk_kg_evidence_edge_id_kg_edge"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["kg_node.id"],
            name=op.f("fk_kg_evidence_node_id_kg_node"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kg_evidence")),
    )
    op.create_index(
        op.f("ix_kg_evidence_chunk_id_edge_id"),
        "kg_evidence",
        ["chunk_id", "edge_id"],
        unique=True,
        postgresql_where=sa.text("edge_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_kg_evidence_chunk_id_node_id"),
        "kg_evidence",
        ["chunk_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_kg_evidence_document_id_document_version"),
        "kg_evidence",
        ["document_id", "document_version"],
        unique=False,
    )
    op.create_index(op.f("ix_kg_evidence_edge_id"), "kg_evidence", ["edge_id"], unique=False)
    op.create_index(op.f("ix_kg_evidence_node_id"), "kg_evidence", ["node_id"], unique=False)
    op.create_table(
        "rejected_extractions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("chunk_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("item", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "rejected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name=op.f("fk_rejected_extractions_chunk_id_chunks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rejected_extractions")),
    )
    op.create_index(
        op.f("ix_rejected_extractions_chunk_id"), "rejected_extractions", ["chunk_id"], unique=False
    )
    op.add_column("chunks", sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("chunks", "extracted_at")
    op.drop_index(op.f("ix_rejected_extractions_chunk_id"), table_name="rejected_extractions")
    op.drop_table("rejected_extractions")
    op.drop_index(op.f("ix_kg_evidence_node_id"), table_name="kg_evidence")
    op.drop_index(op.f("ix_kg_evidence_edge_id"), table_name="kg_evidence")
    op.drop_index(op.f("ix_kg_evidence_document_id_document_version"), table_name="kg_evidence")
    op.drop_index(
        op.f("ix_kg_evidence_chunk_id_node_id"),
        table_name="kg_evidence",
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    op.drop_index(
        op.f("ix_kg_evidence_chunk_id_edge_id"),
        table_name="kg_evidence",
        postgresql_where=sa.text("edge_id IS NOT NULL"),
    )
    op.drop_table("kg_evidence")
    op.drop_index(op.f("ix_kg_edge_src_id_type"), table_name="kg_edge")
    op.drop_index(op.f("ix_kg_edge_dst_id_type"), table_name="kg_edge")
    op.drop_table("kg_edge")
    op.drop_index(
        "ix_kg_alias_alias_trgm",
        table_name="kg_alias",
        postgresql_using="gin",
        postgresql_ops={"alias": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_kg_alias_alias"), table_name="kg_alias")
    op.drop_table("kg_alias")
    op.drop_table("kg_node")
    op.drop_table("extraction_cache")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
