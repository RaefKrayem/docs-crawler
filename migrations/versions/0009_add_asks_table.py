"""add asks table

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13 16:39:37.816764

Generated with --autogenerate. The questions asked through POST /api/ask and their cited
answers (moved here from B5, where no code used the table yet).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "asks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), server_default="rag", nullable=False),
        sa.Column("site", sa.Text(), nullable=True),
        sa.Column("chunker", sa.Text(), server_default="section", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("answer", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("refusal_reason", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("retrieved", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("subgraph", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("chunker IN ('section', 'window')", name=op.f("ck_asks_chunker")),
        sa.CheckConstraint("mode IN ('rag', 'graph')", name=op.f("ck_asks_mode")),
        sa.CheckConstraint(
            "site IS NULL OR site IN ('mdn', 'python_docs', 'devdocs', 'testsite')",
            name=op.f("ck_asks_site"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'refused', 'failed')", name=op.f("ck_asks_status")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_asks_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asks")),
    )
    op.create_index(op.f("ix_asks_user_id"), "asks", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_asks_user_id"), table_name="asks")
    op.drop_table("asks")
