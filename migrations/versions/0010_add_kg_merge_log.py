"""add kg merge log

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13 18:56:09.166305

Generated with --autogenerate. The entity-resolution merge log (G2): which rule joined
each name from the docs to a node, and for rule 2 the chunk it was found in.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kg_merge",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("rule", sa.Integer(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("from_key", sa.Text(), nullable=True),
        sa.Column("into_node_id", sa.BigInteger(), nullable=False),
        sa.Column("chunk_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("rule IN (1, 2)", name=op.f("ck_kg_merge_rule")),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name=op.f("fk_kg_merge_chunk_id_chunks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["into_node_id"],
            ["kg_node.id"],
            name=op.f("fk_kg_merge_into_node_id_kg_node"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kg_merge")),
        sa.UniqueConstraint(
            "rule",
            "alias",
            "into_node_id",
            "chunk_id",
            name=op.f("uq_kg_merge_rule_alias_into_node_id_chunk_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(op.f("ix_kg_merge_into_node_id"), "kg_merge", ["into_node_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_kg_merge_into_node_id"), table_name="kg_merge")
    op.drop_table("kg_merge")
