FROM ghcr.io/astral-sh/uv:0.13.5 AS uv
FROM python:3.12-slim-bookworm AS base

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin opspilot

COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

FROM base AS test
RUN uv sync --locked --no-cache
COPY tests ./tests
USER opspilot

FROM base AS runtime
USER opspilot
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
