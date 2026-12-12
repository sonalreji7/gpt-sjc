# GPT-SJC API — production container (M10).
#
# Multi-stage, non-root, no secrets baked in: all configuration comes
# from environment variables at runtime (see .env.example).
#
# Build (from repo root):
#   docker build -f apps/api/Dockerfile -t gpt-sjc-api .
# Run:
#   docker run --env-file apps/api/.env -p 8000:8000 gpt-sjc-api

# ---- builder ---------------------------------------------------------------
FROM python:3.12-slim AS builder
WORKDIR /build
COPY apps/api/pyproject.toml ./pyproject.toml
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --prefix=/install .

# ---- runtime ---------------------------------------------------------------
FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

# Non-root user
RUN groupadd -r gptsjc && useradd -r -g gptsjc -d /app gptsjc

COPY --from=builder /install /usr/local

# App code: FastAPI package + the shared ingestion package (repo root).
# The API imports `ingestion.*`, so both must be on PYTHONPATH.
COPY apps/api/app ./app
COPY ingestion ./ingestion
RUN chown -R gptsjc:gptsjc /app
USER gptsjc

ENV PYTHONPATH=/app
EXPOSE 8000

# Liveness probe against the public health route (no auth, no secrets).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
