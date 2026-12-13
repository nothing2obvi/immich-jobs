#!/usr/bin/env python3
"""Interactive, hidden API key entry; writes only local ignored deployment files."""

import getpass
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


def main():
    root = Path(__file__).resolve().parent.parent
    url = input("Immich server URL: ").strip().rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise SystemExit("Enter a valid HTTP(S) URL without credentials, query, or fragment")
    key = getpass.getpass("bob's Immich API key (hidden): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise SystemExit("Invalid API key format")
    env_path = root / ".env"
    if env_path.exists() and input("Replace the existing .env and bob configuration? [y/N]: ").lower() != "y":
        raise SystemExit("Cancelled")
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(f"IMMICH_BOB_API_KEY={key}\n")
    env_path.chmod(0o600)
    directory = root / "config"
    directory.mkdir(exist_ok=True)
    # JSON strings are valid YAML scalars and safely quote arbitrary URL characters.
    import json
    template = (root / "config.example.yaml").read_text()
    (directory / "config.yaml").write_text(template.replace("https://immich.example.com", json.dumps(url)))
    print("Saved .env (mode 0600) and config/config.yaml; polling interval is 1 minute.")


if __name__ == "__main__":
    main()
