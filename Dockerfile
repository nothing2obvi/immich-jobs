FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir /app/data \
    && chown app:app /app/data

LABEL org.opencontainers.image.title="immich-people-share" \
      org.opencontainers.image.version="0.1" \
      org.opencontainers.image.source="https://github.com/nothing2obvi/immich-people-share"

COPY app ./app
USER 10001:10001
ENTRYPOINT ["python", "-m", "app"]
