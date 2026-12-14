"""Phase 2 model jobs: the tasks on the model queues, and sending jobs to them.

Only the model-worker service reads these queues (index, extract, ask; search questions
are embedded on the ask queue). It may run its
jobs in threads (MODEL_WORKER_POOL=threads): the jobs mostly wait for the model, and the
cached clients below (connection pools, HTTP and Redis clients) are thread-safe.
"""

import logging
import uuid
from functools import cache

from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.config import get_settings
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.graph.extraction import EXTRACT_TASK, ExtractDeps, extract_chunk, extract_job
from docs_crawler.llm.jobs import JobOutcome, ModelJobDeps, give_up, run_model_job
from docs_crawler.llm.qwen import QwenChatModel, QwenEmbedder, make_client
from docs_crawler.llm.ratelimit import ModelRateLimit
from docs_crawler.llm.recording import DatabaseRecorder
from docs_crawler.rag.asking import ANSWER_TASK, AskDeps, answer_question, ask_job, mark_failed
from docs_crawler.rag.indexing import INDEX_TASK, IndexDeps, index_document, index_job
from docs_crawler.rag.query_embedding import (
    EMBED_QUERY_TASK,
    QUERY_EMBED_TIMEOUT_SECONDS,
    QUERY_RATE_WAIT_SECONDS,
    QueryReply,
    embed_and_reply,
    push_reply,
)
from docs_crawler.worker.app import app, send_model_job
from docs_crawler.worker.tasks import INFRA_ERRORS

logger = logging.getLogger(__name__)


@app.task(
    name=INDEX_TASK,
    autoretry_for=INFRA_ERRORS,  # Postgres or Redis down: try again later, like crawl jobs
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=None,
)
def index_document_task(document_id: str, url: str, attempt: int = 0) -> str:
    """Chunk and embed one document version; the arguments come from `index_job`."""
    job = index_job(document_id, url, attempt)
    deps = job_deps()
    try:
        # The embedder is built inside the job: without an API key, the job becomes a
        # dead letter that names the setting, and an admin can retry it once it is set.
        return str(
            run_model_job(job, deps, lambda: index_document(uuid.UUID(document_id), index_deps()))
        )
    except INFRA_ERRORS:
        raise
    except Exception as error:  # the task boundary: nothing above it can do better
        logger.exception("index %s failed unexpectedly", job.key)
        return str(give_up(job, deps, error))


@app.task(
    name=EXTRACT_TASK,
    autoretry_for=INFRA_ERRORS,  # also a deadlock: the retry finds the answer in the cache
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=None,
)
def extract_chunk_task(chunk_id: int, url: str, attempt: int = 0) -> str:
    """Extract the facts of one chunk; the arguments come from `extract_job`."""
    job = extract_job(chunk_id, url, attempt)
    deps = job_deps()
    try:
        return str(run_model_job(job, deps, lambda: extract_chunk(chunk_id, extract_deps())))
    except INFRA_ERRORS:
        raise
    except Exception as error:  # the task boundary: nothing above it can do better
        logger.exception("extract %s failed unexpectedly", job.key)
        return str(give_up(job, deps, error))


@app.task(
    name=ANSWER_TASK,
    autoretry_for=INFRA_ERRORS,
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=None,
)
def answer_question_task(ask_id: str, attempt: int = 0) -> str:
    """Answer one ask with cited sentences; the arguments come from `ask_job`."""
    job = ask_job(ask_id, attempt)
    deps = job_deps()
    try:
        outcome = run_model_job(job, deps, lambda: answer_question(uuid.UUID(ask_id), ask_deps()))
    except INFRA_ERRORS:
        raise
    except Exception as error:  # the task boundary: nothing above it can do better
        logger.exception("ask %s failed unexpectedly", job.key)
        outcome = give_up(job, deps, error)
    if outcome is JobOutcome.DEAD_LETTER:  # tell the person who asked; an admin can retry
        mark_failed(session_factory(), uuid.UUID(ask_id), "the answer job failed")
    return str(outcome)


@app.task(name=EMBED_QUERY_TASK)
def embed_query_task(question: str, reply_to: str) -> None:
    """Embed a search question and reply to the waiting API request.

    No retries and no dead letter: the search stops waiting after a few seconds.
    """
    try:
        embed_and_reply(redis_client(), query_embedder(), question, reply_to)
    except Exception as error:  # the task boundary: reply now, or the search waits it out
        logger.exception("embedding a search question failed unexpectedly")
        push_reply(redis_client(), reply_to, QueryReply(error=f"{type(error).__name__}: {error}"))


@cache
def session_factory() -> sessionmaker[Session]:
    """One connection pool per worker process, opened by its first job (after the fork)."""
    return create_session_factory(create_db_engine(get_settings().database_url))


@cache
def job_deps() -> ModelJobDeps:
    return ModelJobDeps(session_factory(), send_model_job)


@cache
def index_deps() -> IndexDeps:
    settings = get_settings()
    embedder = QwenEmbedder(
        make_client(settings.qwen_api_key, settings.qwen_base_url),
        settings.embed_model,
        DatabaseRecorder(session_factory()),
        throttle=model_throttle(),
    )
    return IndexDeps(session_factory(), embedder, send_extract=send_extract_job)


def send_extract_job(chunk_id: int, url: str) -> None:
    """Queue a chunk of a new version to have its facts extracted."""
    send_model_job(extract_job(chunk_id, url))


@cache
def extract_deps() -> ExtractDeps:
    settings = get_settings()
    chat = QwenChatModel(
        make_client(settings.qwen_api_key, settings.qwen_base_url),
        settings.llm_extract_model,
        DatabaseRecorder(session_factory()),
        throttle=model_throttle(),
    )
    return ExtractDeps(session_factory(), chat)


@cache
def ask_deps() -> AskDeps:
    settings = get_settings()
    client = make_client(settings.qwen_api_key, settings.qwen_base_url)
    record = DatabaseRecorder(session_factory())
    return AskDeps(
        session_factory(),
        QwenChatModel(client, settings.llm_answer_model, record, throttle=model_throttle()),
        QwenEmbedder(client, settings.embed_model, record, throttle=model_throttle()),
        redis_client(),
        settings.answer_max_distance,
    )


@cache
def query_embedder() -> QwenEmbedder:
    """Embeds search questions: short timeouts, since a search waits for the answer."""
    settings = get_settings()
    client = make_client(settings.qwen_api_key, settings.qwen_base_url)
    return QwenEmbedder(
        client.with_options(timeout=QUERY_EMBED_TIMEOUT_SECONDS),
        settings.embed_model,
        DatabaseRecorder(session_factory()),
        throttle=ModelRateLimit(
            RateLimiter(redis_client()),
            settings.model_requests_per_minute,
            max_total_wait=QUERY_RATE_WAIT_SECONDS,
        ),
    )


@cache
def model_throttle() -> ModelRateLimit:
    """The shared requests-per-minute limit, for every model call of this worker."""
    return ModelRateLimit(RateLimiter(redis_client()), get_settings().model_requests_per_minute)


@cache
def redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)
