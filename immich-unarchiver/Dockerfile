FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir /config
COPY immich_unarchiver ./immich_unarchiver
USER 65532:65532
ENTRYPOINT ["python", "-m", "immich_unarchiver"]
