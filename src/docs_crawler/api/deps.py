"""What routes get from FastAPI: settings, a database session, Redis, the logged-in user.

Each comes through a dependency, so tests can swap in their own (a rolled-back session,
a fake health check) without starting the real connections.
"""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from redis import Redis
from sqlalchemy.orm import Session

from docs_crawler.api.health_probe import HealthProbe
from docs_crawler.api.security import TokenError, read_access_token
from docs_crawler.api.settings import ApiSettings
from docs_crawler.crawler.pipeline import PipelineDeps
from docs_crawler.db.models import Role, User
from docs_crawler.llm.jobs import ModelJobDeps
from docs_crawler.rag.query_embedding import QueuedQueryEmbedder

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"


def get_api_settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.api_settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_health_probe(request: Request) -> HealthProbe:
    probe: HealthProbe = request.app.state.health_probe
    return probe


def get_pipeline_deps(request: Request) -> PipelineDeps:
    """The crawler's own connections, to start crawls and send dead letters back."""
    deps: PipelineDeps = request.app.state.pipeline_deps
    return deps


SettingsDep = Annotated[ApiSettings, Depends(get_api_settings)]
SessionDep = Annotated[Session, Depends(get_session)]
RedisDep = Annotated[Redis, Depends(get_redis)]


def get_model_job_deps(request: Request) -> ModelJobDeps:
    """What the API needs to send model jobs (dead letters) back to their queues."""
    deps: ModelJobDeps = request.app.state.model_job_deps
    return deps


PipelineDep = Annotated[PipelineDeps, Depends(get_pipeline_deps)]
ModelJobDep = Annotated[ModelJobDeps, Depends(get_model_job_deps)]


def get_query_embedder(request: Request) -> QueuedQueryEmbedder | None:
    """What gets search questions embedded; None without QWEN_API_KEY (keyword search only)."""
    embedder: QueuedQueryEmbedder | None = request.app.state.query_embedder
    return embedder


QueryEmbedderDep = Annotated[QueuedQueryEmbedder | None, Depends(get_query_embedder)]


def current_user(request: Request, session: SessionDep, settings: SettingsDep) -> User:
    """The user whose access token came with the request; 401 if there is none or it expired."""
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise HTTPException(401, "Not logged in.")
    try:
        claims = read_access_token(token, settings.jwt_secret.get_secret_value())
    except TokenError as error:
        raise HTTPException(401, "Your session expired: refresh it or log in again.") from error
    user = session.get(User, claims.user_id)
    if user is None:
        raise HTTPException(401, "Not logged in.")
    return user


UserDep = Annotated[User, Depends(current_user)]


def require_role(role: Role) -> Callable[[User], User]:
    """A dependency that lets only `role` through: 403 for a logged-in user with another."""

    def check(user: UserDep) -> User:
        if user.role != role:
            raise HTTPException(403, f"Only an {role} can do this.")
        return user

    return check


AdminDep = Annotated[User, Depends(require_role("admin"))]
