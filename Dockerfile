# Code Explainer API. One Uvicorn worker (SQLite single-writer design); data lives on /data.

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.14 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim AS runtime
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_URL=sqlite+aiosqlite:////data/app.db \
    BACKUP_DIR=/data/backups

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chown app:app /data

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Application files stay root-owned and read-only for the runtime user.
COPY alembic.ini docker-entrypoint.sh ./
COPY config ./config
COPY app ./app

USER app
EXPOSE 8000
VOLUME ["/data"]
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
