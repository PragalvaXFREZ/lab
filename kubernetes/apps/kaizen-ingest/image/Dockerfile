# Stage 1: build. uv installs the locked dependencies into /app/.venv.
FROM python:3.13-slim-trixie AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Stage 2: runtime. The Python runtime, the virtualenv and the SQL migrations.
FROM python:3.13-slim-trixie AS runtime

LABEL org.opencontainers.image.source="https://github.com/PragalvaXFREZ/lab"
LABEL org.opencontainers.image.description="kaizen-ingest: authenticated append-only gateway into the kaizen database on devata"

RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home app

COPY --from=build --chown=app:app /app/.venv /app/.venv
COPY migrations /app/migrations

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MIGRATIONS_DIR=/app/migrations

USER 10001
EXPOSE 8000

# The Cilium Gateway terminates TLS and forwards plain HTTP inside the cluster.
CMD ["uvicorn", "kaizen_ingest.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
