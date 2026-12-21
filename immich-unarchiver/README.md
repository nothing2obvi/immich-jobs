> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v3.4.2 on December 13, 2026. See the application notes below for versions actually tested. The current server version alone does not establish compatibility for every application.
>
> It works in its own environment, but has not been extensively tested across other configurations or Immich versions. Use at your own discretion.

# immich-unarchiver

A small standalone service that restores your own archived Immich assets tagged exactly `unarchived` to the main timeline. Python's standard library handles HTTP and scheduling; PyYAML is the only runtime dependency. There is no database, dashboard, inbound port, or dependency on other Immich automation services.

## Behavior and safety

- Matches the case-sensitive **full tag path** (`value`) exactly. `parent/unarchived` and `Unarchived` do not match `unarchived`.
- Resolves the authenticated owner through `GET /api/users/me` for each configured API key. Partner-owned results are skipped even if search returns them.
- Searches tagged archive and timeline assets, explicitly excluding trash and including stacked assets.
- Skips assets already on the timeline. Hidden, locked, trashed, missing, and unverifiable assets are never selected for an update.
- Completes every search page before sending any updates. Candidate IDs are spooled to a temporary file rather than keeping an entire library in memory. An incomplete or malformed search aborts the user's run without updates.
- Re-reads each candidate before its batch to check its owner, exact tag, trash status, and `visibility: archive` again.
- Sends only `{"ids": [...], "visibility": "timeline"}` to `PATCH /api/assets`. Tags, favorites, EXIF, descriptions, and other editable properties are omitted. Immich itself may advance its system `updatedAt` timestamp and emit update events.
- Never creates/removes tags, archives assets, empties trash, or deletes assets. The API transport explicitly rejects other write operations.
- Retains `unarchived` permanently. Repeated runs skip restored assets, making the process idempotent. If you manually archive an asset while retaining this tag, a future run restores it again.

Immich's current bulk update API has no conditional update or compare-and-swap option. Rechecks minimize the interval between checking and writing, but an external change to visibility, trash, ownership, or tags during that interval cannot be guarded atomically through the official API. Avoid concurrently hiding, locking, trashing, or reclassifying the same candidates during a batch; lower `batch_size` to shorten this interval. Concurrent library/tag changes during offset-based search pagination can be picked up on the next poll.

## Deployment

Requires Docker Engine/Desktop and Docker Compose v2, plus network access from the container to your Immich server. The Dockerfile builds natively for **linux/arm64** and **linux/amd64**. No platform override is needed on either architecture.

Use `ghcr.io/nothing2obvi/immich-unarchiver:latest` in the root [Compose example](../docker-compose.example.yml). Keep `.env` and `config/config.yaml` in the production directory. To configure them interactively without echoing the API key, run `python3 scripts/configure.py` from this source directory and copy the resulting private files to production. Then run from the production directory:

```sh
docker compose pull immich-unarchiver
docker compose run --rm --no-deps immich-unarchiver --once --dry-run
docker compose up -d --no-deps immich-unarchiver
docker compose logs -f --tail=100 immich-unarchiver
```

Configure the deployment with your own Immich URL and polling interval. Keep API keys in a private `.env` file; do not include them in YAML or container images.

Alternatively, copy the examples and edit them locally:

```sh
mkdir -p config
cp config.example.yaml config/config.yaml
cp .env.example .env
chmod 600 .env
```

Set your actual URL in `config/config.yaml` and key in `.env` before starting. Do not replace an existing `.env` with the example. Compose passes environment variables from `.env` into the container and mounts `./config` read-only at `/config`. Configuration persists across container replacement. The application does not parse dotenv files itself.

The image runs as UID/GID `65532:65532`; the mounted YAML and its parent directories must be readable/traversable by that user. The YAML contains no secrets and can use mode `0644`. `.env` stays readable only by the account running Docker Compose. Prefer HTTPS outside a trusted local network; HTTP sends API requests without TLS. HTTPS certificates are validated, and HTTP redirects are rejected to avoid forwarding API keys elsewhere.

The default Compose service has a read-only root filesystem, no Linux capabilities, a 128 MiB memory limit, a 0.25 CPU limit, a 32-process limit, and rotated Docker logs. A 64 MiB temporary filesystem holds discovery IDs and runtime temporary files. At 37 bytes per candidate UUID line, one million archived candidates require about 37 MB of spool space. Increase the temporary filesystem and memory limits together for larger tagged sets; if discovery runs out of space, no updates begin.

## Configuration

```yaml
immich:
  url: https://immich.example.com  # /api suffix is optional

schedule:
  run_on_startup: true
  interval_minutes: 1
  timezone: America/Phoenix

defaults:
  tag: unarchived
  dry_run: false

users:
  - name: bob
    api_key_env: IMMICH_USER_A_API_KEY
  - name: Another user
    api_key_env: IMMICH_OTHER_API_KEY

api:
  page_size: 250
  batch_size: 50
  timeout_seconds: 30
  retries: 3
```

Add each additional user's key to `.env` under its corresponding `api_key_env` name. Users run sequentially using separate authenticated requests; one user's failure does not prevent the next user's run. Every user uses the same server, tag, and dry-run defaults. API keys must belong to the intended accounts; `name` is only a log label.

The schedule waits `interval_minutes` **after each completed run**. With the configured value of `1`, a short run happens approximately once a minute, and a long run never accumulates overlapping jobs. `run_on_startup: false` waits one interval before the first run. The IANA timezone controls log timestamps; elapsed-time intervals are unaffected by daylight-saving clock changes. Settings are loaded at startup, so recreate the container after changing configuration or keys:

```sh
docker compose up -d --force-recreate
```

Unknown fields, missing environment variables, invalid booleans, duplicate users/keys, invalid timezones, and out-of-range numeric settings are rejected at startup. `page_size` and `batch_size` accept integers 1–1000, timeout accepts 1–300 seconds, retries accepts 0–10, and the interval accepts 0.01–525600 minutes.

## API compatibility and permissions

Verified on **December 12, 2026** against the latest official stable release, **Immich v3.4.2**, and read-only requests to the configured server, which also reports v3.4.2. Official references:

- [v3.4.2 release](https://github.com/immich-app/immich/releases/tag/v3.4.2)
- [Official v3.4.2 OpenAPI schema](https://github.com/immich-app/immich/blob/v3.4.2/open-api/immich-openapi-specs.json)
- [Asset controller, including PATCH support](https://github.com/immich-app/immich/blob/v3.4.2/server/src/controllers/asset.controller.ts)
- [Search service and cursor implementation](https://github.com/immich-app/immich/blob/v3.4.2/server/src/services/search.service.ts)
- [Batch update implementation](https://github.com/immich-app/immich/blob/v3.4.2/server/src/services/asset.service.ts)

Supported contract: **Immich 3.2.x through 4.x**. v3.4.2 was tested previously; v4.0.0 passed a forced read-only production run and subsequent scheduled activity. The service checks the server version before processing each user and refuses older servers and future major versions. It uses the v3.2 structured `filter` and `cursor` search request with `assets.nextCursor`, and the PATCH method introduced in v3.0. It does not use deprecated flat `tagIds`/`page` search properties, `isArchived` writes, or legacy PUT updates. Future incompatible response shapes fail closed.

| Operation | Endpoint | Required API key permission |
| --- | --- | --- |
| Check version | `GET /api/server/version` | Public endpoint |
| Resolve authenticated owner | `GET /api/users/me` | `user.read` |
| Find exact tag | `GET /api/tags` | `tag.read` |
| Discover candidates | `POST /api/search/metadata` | `asset.read` |
| Recheck candidate | `GET /api/assets/{id}` | `asset.read` |
| Restore timeline visibility | `PATCH /api/assets` | `asset.update` |

The tag lookup compares `TagResponseDto.value` (full path). Search explicitly supplies `filter.tagIds.all`, `filter.visibility.in`, `filter.trashedAt.eq: null`, `withStacked: true`, and ascending `fileCreatedAt` ordering. Immich adds an asset-ID tie-break for deterministic paging. Search can include partner assets, so the application checks `ownerId` independently during discovery and revalidation.

## Operations and failures

Force a read-only run at any time:

```sh
docker compose run --rm --no-deps immich-unarchiver --once --dry-run
```

Use `defaults.dry_run: true` for persistent dry-run mode. `--dry-run` always forces read-only behavior; it cannot disable a configured dry run. Logs report `would_unarchive` separately from actual updates.

The application takes a nonblocking advisory lock on the shared mounted YAML file using a read-only descriptor. This prevents simultaneous runs in the scheduler, additional processes, and containers sharing the same configuration inode on the same Docker host. A skipped overlapping one-shot run exits with status `1`. Use a single deployment per configuration/server-account set; independent copied configurations, separate Docker hosts, or filesystems without working `flock` cannot coordinate. Stop the service before replacing its configuration file so the lock inode cannot change during a run.

Transient network errors, request timeouts, HTTP 408/429, and HTTP 500/502/503/504 use bounded exponential backoff with jitter. `Retry-After` seconds or HTTP dates are honored up to 120 seconds. There are three retries after the initial attempt by default. A failed write is **never blindly replayed**: each remaining candidate is revalidated first, because a timed-out write may already have committed. An uncertain update is logged as `outcome=unconfirmed`; `assets_unarchived` counts acknowledged successes only. Already-applied uncertain writes are safely skipped on the retry or next poll.

Authentication/permission errors fail that user's run without retrying. A failed full discovery performs no updates. Exhausted asset recheck failures stop that user's run, except vanished assets (404/410), which are counted as failures while processing continues. Failed update batches are logged, and later batches can continue; the next poll discovers anything still archived. A missing target tag is a normal zero-work result. The tag is never created automatically.

Logs include ISO timestamps with timezone offsets, configured user names, assets found, unarchived, skipped, proposed dry-run updates, and failures. Found counts cover the exact-tag archive/timeline search result set; hidden/locked/trashed assets excluded by the server are not counted. API bodies, API keys, and headers are never logged, and a final formatter redacts configured keys. No asset filenames, paths, or descriptions are logged.

`SIGTERM`/`SIGINT` stop further work, interrupt retry waits, and let an in-flight request finish or time out. One-shot mode returns `0` for success, `1` for runtime failures, cancellation, or overlap, and `2` for invalid configuration. Scheduled mode stays alive through API failures and retries at the next interval. No HTTP health endpoint is provided; inspect the per-run summary for API health.

```sh
docker compose ps
docker compose logs --tail=100 immich-unarchiver
docker compose down
```

## Workflow integration

1. Open `for-review` in Immich.
2. Apply `left-archived` to assets you want to keep archived.
3. Apply `unarchived` to assets you want restored to the timeline.
4. This service restores qualifying assets and retains their tags.
5. Your existing `immich-tagger` rules remove `for-review` from processed assets.

This service does not interpret `for-review` or `left-archived` and does not coordinate with other services. If an asset has both `left-archived` and `unarchived`, the explicit `unarchived` tag still qualifies it for restoration. Do not apply `unarchived` to assets you want to keep archived.

## Development and multi-architecture builds

Validation on December 12, 2026: all **25 tests passed on both ARM64 and AMD64 Docker images**, including a real HTTP mock-server integration test. Separate containers sharing the read-only YAML correctly rejected an overlapping run. The live dry run identified three eligible assets; the first scheduled run restored all three with zero failures. Direct before/after API comparisons confirmed their tag lists and all properties except visibility, the derived archive flag, and the system update timestamp were preserved. A second live run skipped all three with zero writes or failures. Observed idle memory use was approximately 19 MiB.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

Tests cover real HTTP request/response handling against a local mock server, transient failures, large paginated libraries, batch limits, preservation of tags and metadata, protected assets, partner ownership, revalidation races, uncertain write retries, dry runs, exact tag matching, idempotency, multiple users, overlap locks, configuration validation, and secret redaction. No test needs a real API key or changes a real Immich library.

Build both targets for publishing to your own registry:

```sh
docker buildx build --platform linux/amd64,linux/arm64 \
  -t your-registry/immich-unarchiver:latest --push .
```

To test the image locally, mount the tests without adding them to the image:

```sh
docker run --rm --entrypoint python \
  -v "$PWD/tests:/tests:ro" immich-unarchiver:local \
  -m unittest discover -s /tests -v
```

For a non-Docker one-shot execution, provide the configured key variables in the process environment and run `python -m immich_unarchiver --config config/config.yaml --once --dry-run`. The configuration path can also be selected with `CONFIG_PATH` (default `/config/config.yaml`). Never include a real API key in a command line or commit it to version control.
