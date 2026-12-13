"""The HTTP API: `uvicorn docs_crawler.api.app:create_app --factory`.

Every route is under /api (Swagger at /api/docs), so the UI's web server can pass /api
on unchanged and the session cookies have the same path either way. Every route except
/api/health needs a login.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.api.health_probe import LiveProbe
from docs_crawler.api.routes import admin, ask, auth, crawls, documents, graph, health, search
from docs_crawler.api.settings import ApiSettings, get_api_settings
from docs_crawler.config import Settings, get_settings
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.llm.interface import Embedder
from docs_crawler.llm.jobs import ModelJobDeps
from docs_crawler.llm.qwen import QwenEmbedder, make_client
from docs_crawler.llm.ratelimit import ModelRateLimit
from docs_crawler.llm.recording import DatabaseRecorder
from docs_crawler.worker.app import send_model_job, use_broker_from_settings
from docs_crawler.worker.tasks import worker_deps

API_PREFIX = "/api"
# A search waits for the question's embedding at most this long, then uses keywords only.
QUERY_EMBED_TIMEOUT_SECONDS = 10.0
# ... and at most this long for a turn under the shared model rate limit.
QUERY_RATE_WAIT_SECONDS = 2.0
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
    app.state.query_embedder = query_embedder(settings, session_factory, redis)
    with session_factory.begin() as session:
        auth.seed_users(session, app.state.api_settings)
    yield
    redis.close()
    engine.dispose()


def query_embedder(
    settings: Settings, session_factory: sessionmaker[Session], redis: Redis
) -> Embedder | None:
    """What embeds search questions; None without QWEN_API_KEY (keyword search only).

    Its calls are recorded in `model_calls` and share the model workers' rate limit.
    """
    if settings.qwen_api_key is None:
        return None
    client = make_client(settings.qwen_api_key, settings.qwen_base_url)
    return QwenEmbedder(
        client.with_options(timeout=QUERY_EMBED_TIMEOUT_SECONDS),
        settings.embed_model,
        DatabaseRecorder(session_factory),
        throttle=ModelRateLimit(
            RateLimiter(redis),
            settings.model_requests_per_minute,
            max_total_wait=QUERY_RATE_WAIT_SECONDS,
        ),
    )


def create_app(api_settings: ApiSettings | None = None) -> FastAPI:
    """Build the app; reads the API settings now, so a bad setting stops it at startup."""
    app = FastAPI(
        title="docs-crawler API",
        version="1.0.0",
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
