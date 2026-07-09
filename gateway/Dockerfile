# Build context is the REPO ROOT (see docker-compose.yml) so the image can
# include the repo-level config/ directory alongside the gateway code.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_LINK_MODE=copy \
    TOKENPILOT_CONFIG_DIR=/app/config

WORKDIR /app

# Install uv (fast Python package manager)
RUN pip install --no-cache-dir uv

# Copy dependency manifest first for layer caching
COPY gateway/pyproject.toml ./

# Install runtime + dev dependencies via uv
RUN uv pip install --system -e ".[dev]"

# Now copy the rest of the gateway + the shared config directory
COPY gateway/app ./app
COPY gateway/alembic ./alembic
COPY gateway/alembic.ini ./
COPY config ./config

EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
