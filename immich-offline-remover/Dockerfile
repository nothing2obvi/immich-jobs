FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /uvbin/uv


WORKDIR /app

COPY src/pyproject.toml src/uv.lock ./
RUN /uvbin/uv sync --frozen --no-dev

COPY src/*.py ./

ENTRYPOINT ["/app/.venv/bin/python", "/app/main.py"]