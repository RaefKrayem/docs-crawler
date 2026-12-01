# One image for every Python service: worker, testsite, migrations (and the API later).
# Each compose service picks what to run with its own `command`.
FROM python:3.13.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv

# Compile .pyc at build time (faster start); copy packages instead of linking them from
# the build cache; never download a Python, use the image's.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Services run as this unprivileged user (see USER below), so a bug in a parser or the
# crawler cannot change the image. Created early, so code changes do not repeat it.
RUN useradd --system --no-create-home --uid 10001 app

# The playwright client runs its bundled Node.js driver even with a remote browser, and
# that Node.js needs libatomic.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first, in their own layer: it is rebuilt only when uv.lock changes, not on
# every code change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

USER app

CMD ["celery", "-A", "docs_crawler.worker.app", "worker", "--loglevel=INFO"]
