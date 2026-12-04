"""add idempotency keys to crawls

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04 12:00:00.000000

Both columns are nullable, so crawls that already exist (and crawls started from the
command line) keep NULL, and NULLs never collide in the unique constraint.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("crawls", sa.Column("requested_by", sa.BigInteger(), nullable=True))
    op.add_column("crawls", sa.Column("idempotency_key", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("fk_crawls_requested_by_users"),
        "crawls",
        "users",
        ["requested_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        op.f("uq_crawls_requested_by_idempotency_key"),
        "crawls",
        ["requested_by", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint(op.f("uq_crawls_requested_by_idempotency_key"), "crawls", type_="unique")
    op.drop_constraint(op.f("fk_crawls_requested_by_users"), "crawls", type_="foreignkey")
    op.drop_column("crawls", "idempotency_key")
    op.drop_column("crawls", "requested_by")
