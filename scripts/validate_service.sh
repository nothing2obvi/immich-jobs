#!/usr/bin/env bash
set -euo pipefail
service="${1:?service required}"
cd "$(dirname "$0")/.."
case "$service" in
  immich-album-relay)
    cd "$service"
    uv sync --frozen --extra dev
    uv run --frozen --extra dev pytest -q
    uv run --frozen --extra dev ruff check .
    ;;
  immich-people-share|immich-unarchiver)
    cd "$service"
    python3 -m pip install -r requirements.txt
    python3 -m unittest discover -s tests -v
    ;;
  immich-tagger)
    cd "$service"
    python3 -m pip install .
    python3 -m unittest discover -s tests -v
    ;;
  immich-folder-album-creator)
    python3 -m py_compile "$service/immich_auto_album.py"
    for script in "$service"/docker/*.sh; do bash -n "$script"; done
    ;;
  immich-offline-remover)
    cd "$service/src"
    uv sync --frozen --no-install-project --python 3.12
    uv run --no-sync python -m unittest discover -s ../tests -v
    ;;
  *) echo "Unknown service" >&2; exit 1 ;;
esac
