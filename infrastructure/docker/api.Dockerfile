FROM mcr.microsoft.com/playwright/python:v1.56.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY apps/api/src ./apps/api/src
COPY alembic.ini ./
COPY infrastructure/alembic ./infrastructure/alembic
RUN pip install --upgrade pip && pip install .

RUN useradd --create-home --uid 10001 crawlmind && chown -R crawlmind:crawlmind /app
USER crawlmind

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn crawlmind.main:app --host 0.0.0.0 --port 8000"]

