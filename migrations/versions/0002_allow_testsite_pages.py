"""allow testsite pages

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29 19:45:50.906793

Written by hand: autogenerate does not compare CHECK constraints, so it cannot see that
the list of sites grew. Postgres cannot change a CHECK in place; it is dropped and
created again with the new list.

The downgrade fails if testsite pages exist, instead of deleting crawled data; delete
them first if you really want to go back.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_pages_site"), "pages", type_="check")
    op.create_check_constraint(
        op.f("ck_pages_site"), "pages", "site IN ('mdn', 'python_docs', 'devdocs', 'testsite')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_pages_site"), "pages", type_="check")
    op.create_check_constraint(
        op.f("ck_pages_site"), "pages", "site IN ('mdn', 'python_docs', 'devdocs')"
    )
