FROM mcr.microsoft.com/playwright/python:v1.56.0-noble AS package

WORKDIR /build
COPY pyproject.toml README.md ./
COPY apps/api/src ./apps/api/src
RUN pip wheel --no-deps --no-cache-dir --wheel-dir /wheels .

FROM mcr.microsoft.com/playwright/python:v1.56.0-noble AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY alembic.ini ./
COPY infrastructure/alembic ./infrastructure/alembic
ARG INSTALL_EMBEDDINGS=false
RUN --mount=from=package,source=/wheels,target=/wheels \
    if [ "$INSTALL_EMBEDDINGS" = "true" ]; then \
    pip install --index-url https://download.pytorch.org/whl/cpu torch && \
    pip install /wheels/*whl'[embeddings]'; \
    else pip install /wheels/*whl; \
    fi

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 crawlmind \
    && chown -R crawlmind:crawlmind /app
USER crawlmind

EXPOSE 8000
CMD ["uvicorn", "crawlmind.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]

