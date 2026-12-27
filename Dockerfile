FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8766 \
    DB_PATH=/data/treadmill.db

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 --create-home app \
    && mkdir -p /data \
    && chown -R app:app /data

USER app
VOLUME ["/data"]
EXPOSE 8766

ENTRYPOINT ["treadmill-dashboard"]
