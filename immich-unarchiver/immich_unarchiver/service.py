"""Serial polling, disk-backed discovery, and conservative batch updates."""

import fcntl
import logging
import tempfile
import threading
from dataclasses import dataclass
from uuid import UUID

from .api import ApiError, Cancelled, Client

LOG = logging.getLogger("immich-unarchiver")


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except ValueError:
        return False


@dataclass
class Stats:
    found: int = 0
    unarchived: int = 0
    skipped: int = 0
    would_unarchive: int = 0
    failures: int = 0


def safe_archive(asset, owner):
    return (isinstance(asset, dict) and valid_id(asset.get("id"))
            and asset.get("ownerId") == owner and asset.get("isTrashed") is False
            and asset.get("visibility") == "archive")


class Runner:
    def __init__(self, config, stop, *, dry_run=False, client_factory=Client,
                 lock_path="/config/config.yaml"):
        self.config, self.stop = config, stop
        self.dry_run = dry_run or config.dry_run
        self.client_factory = client_factory
        self.lock_path = lock_path
        self.lock = threading.Lock()

    def run(self):
        if not self.lock.acquire(blocking=False):
            LOG.warning("Run skipped: another run is active")
            return False
        try:
            # flock works on a read-only descriptor. Lock the shared mounted YAML
            # inode so separate containers using this config cannot overlap either.
            with open(self.lock_path, "rb") as lock_file:
                try:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    LOG.warning("Run skipped: another process is active")
                    return False
                success = True
                for user in self.config.users:
                    if self.stop.is_set():
                        break
                    stats = Stats()
                    LOG.info("user=%s run_started dry_run=%s", user.name, self.dry_run)
                    try:
                        self.run_user(self.client_factory(self.config, user, self.stop), stats)
                    except Cancelled:
                        LOG.info("user=%s run_cancelled", user.name)
                    except ApiError as error:
                        stats.failures += 1
                        LOG.error("user=%s run_failed error=%s", user.name, error)
                    except Exception:
                        # No arbitrary exception text, responses, URLs, or tracebacks in logs.
                        stats.failures += 1
                        LOG.error("user=%s run_failed error=unexpected_internal_error", user.name)
                    LOG.info("user=%s assets_found=%d assets_unarchived=%d assets_skipped=%d "
                             "would_unarchive=%d failures=%d dry_run=%s", user.name, stats.found,
                             stats.unarchived, stats.skipped, stats.would_unarchive,
                             stats.failures, self.dry_run)
                    success &= stats.failures == 0
                return success and not self.stop.is_set()
        finally:
            self.lock.release()

    def run_user(self, client, stats):
        version = client.request("GET", "/server/version")
        if (not isinstance(version, dict) or type(version.get("major")) is not int
                or type(version.get("minor")) is not int
                or not ((version["major"] == 3 and version["minor"] >= 2)
                        or version["major"] == 4)):
            raise ApiError("Unsupported Immich version: requires 3.2.x through 4.x")
        LOG.info("user=%s API_compatible server_version=%d.%d.%s", client.user.name,
                 version["major"], version["minor"], version.get("patch", "?"))
        me = client.request("GET", "/users/me")
        if not isinstance(me, dict) or not valid_id(me.get("id")):
            raise ApiError("Invalid authenticated user response")
        owner = me["id"]
        tags = client.request("GET", "/tags")
        if not isinstance(tags, list) or any(not isinstance(t, dict) for t in tags):
            raise ApiError("Invalid tags response")
        # value is the full tag path: never match a nested tag by its leaf name.
        matches = [t for t in tags if t.get("value") == self.config.tag]
        if not matches:
            LOG.info("user=%s exact_tag_missing", client.user.name)
            return
        if len(matches) != 1 or not valid_id(matches[0].get("id")):
            raise ApiError("Ambiguous or invalid exact tag match")
        tag_id = matches[0]["id"]
        # Finish discovery before updating anything: the current API cursor is an
        # offset internally. Updating an archive-only result set would skip assets.
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as candidates:
            cursor = None
            cursors = set()
            while True:
                body = {
                    "filter": {"tagIds": {"all": [tag_id]},
                               "visibility": {"in": ["archive", "timeline"]},
                               "trashedAt": {"eq": None}},
                    "size": self.config.page_size,
                    "orderBy": {"field": "fileCreatedAt", "direction": "asc"},
                    "withExif": False, "withPeople": False, "withStacked": True,
                }
                if cursor is not None:
                    body["cursor"] = cursor
                response = client.request("POST", "/search/metadata", body)
                assets = response.get("assets") if isinstance(response, dict) else None
                if (not isinstance(assets, dict) or not isinstance(assets.get("items"), list)
                        or "nextCursor" not in assets):
                    raise ApiError("Invalid search response; discovery aborted without updates")
                for asset in assets["items"]:
                    stats.found += 1
                    if safe_archive(asset, owner):
                        candidates.write(asset["id"] + "\n")
                    else:
                        stats.skipped += 1
                next_cursor = assets["nextCursor"]
                if next_cursor is None:
                    break
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor in cursors or not assets["items"]:
                    raise ApiError("Invalid or repeated pagination cursor; discovery aborted without updates")
                cursors.add(next_cursor)
                cursor = next_cursor
            LOG.info("user=%s discovery_complete assets_found=%d assets_skipped=%d",
                     client.user.name, stats.found, stats.skipped)
            candidates.seek(0)
            while True:
                batch = []
                for _ in range(self.config.batch_size):
                    line = candidates.readline()
                    if not line:
                        break
                    batch.append(line.strip())
                if not batch:
                    return
                self.process_batch(client, batch, owner, tag_id, stats)

    def process_batch(self, client, batch, owner, tag_id, stats):
        for attempt in range(self.config.retries + 1):
            ready = []
            for asset_id in batch:
                if self.stop.is_set():
                    raise Cancelled()
                try:
                    asset = client.request("GET", "/assets/" + asset_id)
                except ApiError as error:
                    if error.status not in (404, 410):
                        raise
                    stats.failures += 1
                    LOG.error("user=%s asset_recheck_failed error=%s", client.user.name, error)
                    continue
                if (safe_archive(asset, owner) and asset.get("id") == asset_id
                        and isinstance(asset.get("tags"), list)
                        and any(isinstance(t, dict) and t.get("id") == tag_id
                                and t.get("value") == self.config.tag for t in asset["tags"])):
                    ready.append(asset_id)
                else:
                    stats.skipped += 1
            if not ready:
                return
            if self.dry_run:
                stats.would_unarchive += len(ready)
                LOG.info("user=%s dry_run_batch would_unarchive=%d", client.user.name, len(ready))
                return
            try:
                if self.stop.is_set():
                    raise Cancelled()
                client.request("PATCH", "/assets", {"ids": ready, "visibility": "timeline"})
                stats.unarchived += len(ready)
                LOG.info("user=%s batch_unarchived=%d", client.user.name, len(ready))
                return
            except ApiError as error:
                if error.transient and attempt < self.config.retries:
                    client.backoff(error, attempt)
                    batch = ready  # Recheck before retrying a possibly committed write.
                    continue
                stats.failures += len(ready)
                LOG.error("user=%s batch_failed assets=%d error=%s outcome=unconfirmed",
                          client.user.name, len(ready), error)
                if error.status in (401, 403):
                    raise
                return
