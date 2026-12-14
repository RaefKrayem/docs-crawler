from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from docs_crawler.api.routes.auth import seed_users
from docs_crawler.api.security import verify_password
from docs_crawler.api.settings import ApiSettings
from docs_crawler.db.models import RefreshToken, User
from docs_crawler.dump_database import SCRUB_STATEMENTS

pytestmark = pytest.mark.integration

SETTINGS = ApiSettings(
    jwt_secret="s" * 32,
    admin_username=f"admin-{uuid4().hex[:8]}",
    admin_password="admin-password-1",
    viewer_username=f"viewer-{uuid4().hex[:8]}",
    viewer_password="viewer-password-1",
)


def test_the_dump_keeps_no_password_or_session_until_start_up_sets_them_again(
    session: Session,
) -> None:
    seed_users(session, SETTINGS)
    session.flush()
    admin = session.execute(
        select(User).where(User.username == SETTINGS.admin_username)
    ).scalar_one()
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    session.add(RefreshToken(user_id=admin.id, token_hash=uuid4().hex, expires_at=tomorrow))
    session.flush()

    for statement in SCRUB_STATEMENTS:
        session.execute(text(statement))
    session.expire_all()

    assert not verify_password(admin.password_hash, "admin-password-1")
    assert session.execute(select(func.count()).select_from(RefreshToken)).scalar_one() == 0

    seed_users(session, SETTINGS)
    session.flush()

    assert verify_password(admin.password_hash, "admin-password-1")
