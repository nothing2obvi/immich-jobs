FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --uid 10001 --create-home tagger \
    && mkdir -p /app/data && chown tagger:tagger /app/data
USER tagger
ENTRYPOINT ["immich-tagger"]
CMD ["daemon"]
