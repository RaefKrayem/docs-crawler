"""add kind and job key to dead letters

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08 22:38:54.872327

Generated with --autogenerate, then edited by hand: Alembic does not see CHECK
constraints, so `kind` and `job_identity` are added here. Phase 2 model jobs (index,
extract, ask) share the dead-letter queue with crawl jobs; they have no crawl, and are
known by their job key. Existing rows become kind 'crawl'.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "dead_letters", sa.Column("kind", sa.Text(), server_default="crawl", nullable=False)
    )
    op.add_column("dead_letters", sa.Column("job_key", sa.Text(), nullable=True))
    op.alter_column("dead_letters", "crawl_id", existing_type=sa.BIGINT(), nullable=True)
    op.alter_column("dead_letters", "url", existing_type=sa.TEXT(), nullable=True)
    op.create_unique_constraint(
        op.f("uq_dead_letters_kind_job_key"), "dead_letters", ["kind", "job_key"]
    )
    op.create_check_constraint(
        op.f("ck_dead_letters_kind"),
        "dead_letters",
        "kind IN ('crawl', 'index', 'extract', 'ask')",
    )
    op.create_check_constraint(
        op.f("ck_dead_letters_job_identity"),
        "dead_letters",
        "CASE WHEN kind = 'crawl' THEN crawl_id IS NOT NULL AND url IS NOT NULL "
        "AND job_key IS NULL ELSE crawl_id IS NULL AND job_key IS NOT NULL END",
    )


def downgrade() -> None:
    # Model-job dead letters cannot exist without a crawl and URL, so they are dropped.
    op.execute("DELETE FROM dead_letters WHERE kind <> 'crawl'")
    op.drop_constraint(op.f("ck_dead_letters_job_identity"), "dead_letters", type_="check")
    op.drop_constraint(op.f("ck_dead_letters_kind"), "dead_letters", type_="check")
    op.drop_constraint(op.f("uq_dead_letters_kind_job_key"), "dead_letters", type_="unique")
    op.alter_column("dead_letters", "url", existing_type=sa.TEXT(), nullable=False)
    op.alter_column("dead_letters", "crawl_id", existing_type=sa.BIGINT(), nullable=False)
    op.drop_column("dead_letters", "job_key")
    op.drop_column("dead_letters", "kind")
