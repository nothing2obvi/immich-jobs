"""Offline asset reconciliation. Legacy unscoped mode requires explicit opt in."""
import math
import os
import signal
import sys
from uuid import UUID

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from loguru import logger
import psycopg
import requests

logger.remove()
logger.add(sys.stdout, format="{time:YYYYMMDD-HHmmss} | {level} | {message}")
UPLOAD_ROOT = "/usr/src/app/upload"
STARTUP_SKIP = "/state/skip-startup-once"


class SafetyError(RuntimeError):
    pass


def scope():
    mode = os.getenv("OFFLINE_SCOPE", "owner")
    owner = os.getenv("IMMICH_USER_ID", "")
    if mode == "owner":
        try:
            if str(UUID(owner)) != owner.lower():
                raise ValueError
        except ValueError:
            raise SafetyError("A valid IMMICH_USER_ID is required for owner scope") from None
    elif mode == "legacy-unscoped":
        if owner:
            raise SafetyError("Legacy unscoped mode cannot specify an owner")
    else:
        raise SafetyError("Unknown OFFLINE_SCOPE")
    return mode, owner


def storage_ready(assets=()):
    root = os.path.realpath(UPLOAD_ROOT)
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
            mounted = any(line.split()[4] == root for line in mounts)
        if not mounted or not os.path.isfile(os.path.join(root, ".immich-offline-remover-storage-ok")):
            return False
        return all(os.path.commonpath([root, os.path.realpath(path)]) == root
                   for _, path in assets)
    except (OSError, ValueError, IndexError):
        return False


def api_request(method, path, body=None):
    url = os.getenv("IMMICH_URL", "").rstrip("/")
    key = os.getenv("IMMICH_API_KEY", "")
    if not url.startswith(("http://", "https://")) or not key:
        raise SafetyError("Immich URL and API key are required")
    try:
        response = requests.request(method, url + "/api" + path, json=body,
                                    headers={"x-api-key": key}, timeout=30,
                                    allow_redirects=False)
        if response.status_code not in (200, 201, 204):
            raise SafetyError(f"Immich returned HTTP {response.status_code}")
        return response.json() if response.content else None
    except (requests.RequestException, ValueError):
        raise SafetyError("Immich request failed or returned invalid data") from None


def check_target():
    mode, owner = scope()
    version = api_request("GET", "/server/version")
    if not isinstance(version, dict) or version.get("major") not in (3, 4):
        raise SafetyError("Unsupported Immich version")
    me = api_request("GET", "/users/me")
    if not isinstance(me, dict) or not me.get("id"):
        raise SafetyError("Cannot identify API owner")
    if mode == "owner" and me["id"] != owner:
        raise SafetyError("API owner does not match configured owner")
    key = api_request("GET", "/api-keys/me")
    permissions = key.get("permissions") if isinstance(key, dict) else None
    if not isinstance(permissions, list) or not ({"all", "asset.delete"} & set(permissions)):
        raise SafetyError("API key lacks asset.delete permission")
    if not storage_ready():
        raise SafetyError("Verified upload mount or marker unavailable")
    return mode, owner


def get_assets(mode, owner):
    patterns = [p.strip() for p in os.getenv(
        "IMMICH_UPLOAD_PATH", "/usr/src/app/upload/library/%").split(",")]
    if not patterns or any(not p for p in patterns):
        raise SafetyError("Invalid upload path pattern")
    query = '''SELECT id, "originalPath" FROM asset
               WHERE "originalPath" LIKE %s AND "deletedAt" IS NULL'''
    if mode == "owner":
        query += ' AND "ownerId" = %s'
    assets = []
    try:
        with psycopg.connect(host=os.getenv("DB_HOSTNAME", "immich_postgres"),
                             port=os.getenv("DB_PORT", "5432"),
                             dbname=os.getenv("DB_DATABASE_NAME", "immich"),
                             user=os.getenv("DB_USERNAME", "postgres"),
                             password=os.getenv("DB_PASSWORD", "postgres"),
                             connect_timeout=5, options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                for pattern in patterns:
                    cur.execute(query, (pattern, owner) if mode == "owner" else (pattern,))
                    assets.extend(cur.fetchall())
    except psycopg.Error:
        raise SafetyError("Database query failed; scan aborted") from None
    if any(not aid or not isinstance(path, str) for aid, path in assets):
        raise SafetyError("Incomplete asset data")
    if len({aid for aid, _ in assets}) != len(assets):
        raise SafetyError("Overlapping asset patterns; scan aborted")
    return assets


def delete_assets(asset_ids):
    # Omit force: Immich handles these as trash, according to its configuration.
    api_request("DELETE", "/assets", {"ids": [str(aid) for aid in asset_ids]})


def delete_offline_assets():
    try:
        dry = os.getenv("DRY_RUN", "true").lower()
        if dry not in ("true", "false"):
            raise SafetyError("DRY_RUN must be true or false")
        ratio_limit = float(os.getenv("MAX_MISSING_RATIO", "0.1"))
        if not math.isfinite(ratio_limit) or not 0 <= ratio_limit <= 1:
            raise SafetyError("Invalid missing ratio")
        mode, owner = check_target()
        assets = get_assets(mode, owner)
        if not assets:
            logger.info("No matching assets")
            return
        if not storage_ready(assets):
            raise SafetyError("Asset paths outside verified storage")
        missing = [aid for aid, path in assets if not os.path.exists(path)]
        ratio = len(missing) / len(assets)
        logger.info("Missing {} / {} ({:.2%})", len(missing), len(assets), ratio)
        if not missing or ratio > ratio_limit:
            return
        if dry == "true":
            logger.info("Dry run: would trash {} assets", len(missing))
            return
        delete_assets(missing)
        logger.info("Trashed {} assets", len(missing))
    except (SafetyError, ValueError) as error:
        logger.error("Scan aborted: {}", error)


def skip_startup_once():
    # A private state file allows migration without repeating a startup scan.
    try:
        os.unlink(STARTUP_SKIP)
        return True
    except FileNotFoundError:
        return False


def main():
    if sys.argv[1:] == ["--check"]:
        try:
            mode, _ = check_target()
            logger.info("Read-only preflight passed; scope={}", mode)
            return 0
        except SafetyError as error:
            logger.error("Preflight failed: {}", error)
            return 1
    if sys.argv[1:]:
        return 2
    scheduler = BlockingScheduler()
    scheduler.add_job(delete_offline_assets, CronTrigger.from_crontab(
        os.getenv("CRON_EXPRESSION", "0 3 * * *")), max_instances=1, coalesce=True)

    def stop(*_):
        if scheduler.running:
            scheduler.shutdown(wait=True)
        else:
            raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if os.getenv("RUN_AT_FIRST_STARTUP", "false").lower() == "true":
        if skip_startup_once():
            logger.info("Startup scan skipped once for migration")
        else:
            delete_offline_assets()
    scheduler.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
