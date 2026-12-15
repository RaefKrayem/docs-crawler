"""The HTTP API: `uvicorn docs_crawler.api.app:create_app --factory`.

Every route is under /api (Swagger at /api/docs), so the UI's web server can pass /api
on unchanged and the session cookies have the same path either way. Every route except
/api/health needs a login.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI
from redis import Redis

from docs_crawler.api.health_probe import LiveProbe
from docs_crawler.api.routes import admin, ask, auth, crawls, documents, graph, health, search
from docs_crawler.api.settings import ApiSettings, get_api_settings
from docs_crawler.config import Settings, get_settings
from docs_crawler.db.models import EMBED_DIM
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.llm.jobs import ModelJobDeps
from docs_crawler.rag.query_embedding import QueuedQueryEmbedder
from docs_crawler.worker.app import send_model_job, send_query_job, use_broker_from_settings
from docs_crawler.worker.tasks import worker_deps

API_PREFIX = "/api"
TAGS = [
    {"name": "health", "description": "Is the crawler able to work? No login needed."},
    {"name": "auth", "description": "Log in and out. Sessions live in HttpOnly cookies."},
    {
        "name": "search",
        "description": "Full-text search with highlighted snippets; hybrid search over chunks.",
    },
    {"name": "ask", "description": "Questions answered with citations by a model worker."},
    {"name": "graph", "description": "The knowledge graph: find nodes, see their neighbors."},
    {"name": "documents", "description": "Cleaned pages, their versions and raw HTML."},
    {"name": "crawls", "description": "Crawls and their progress; admins start them."},
    {"name": "dead letters", "description": "URLs that kept failing; admins retry them."},
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the connections, and write the admin and viewer from the settings."""
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    use_broker_from_settings()  # /health asks the workers through the broker
    app.state.session_factory = session_factory
    app.state.redis = redis
    app.state.health_probe = LiveProbe(session_factory, redis, settings.broker_url)
    app.state.pipeline_deps = worker_deps()  # what a worker uses to queue jobs
    app.state.model_job_deps = ModelJobDeps(session_factory, send_model_job)
    app.state.query_embedder = query_embedder(settings, redis)
    with session_factory.begin() as session:
        auth.seed_users(session, app.state.api_settings)
    yield
    redis.close()
    engine.dispose()


def query_embedder(settings: Settings, redis: Redis) -> QueuedQueryEmbedder | None:
    """What gets search questions embedded, by a model worker, never in this process;
    None without QWEN_API_KEY (keyword search only, without waiting for a worker)."""
    if settings.qwen_api_key is None:
        return None
    return QueuedQueryEmbedder(redis, send_query_job, settings.embed_model, EMBED_DIM)


def create_app(api_settings: ApiSettings | None = None) -> FastAPI:
    """Build the app; reads the API settings now, so a bad setting stops it at startup."""
    app = FastAPI(
        title="docs-crawler API",
        version=version("docs-crawler"),  # pyproject.toml's, so the docs match the release
        description="Crawled documentation: search, documents and versions, crawls and "
        "dead letters. Roles: `viewer` reads; `admin` also starts crawls and retries "
        "dead letters.",
        openapi_tags=TAGS,
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.api_settings = api_settings or get_api_settings()
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    for router in (
        search.router,
        ask.router,
        graph.router,
        documents.router,
        crawls.router,
        admin.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app
