> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v3.4.2 on December 13, 2026. See the application notes below for versions actually tested. The current server version alone does not establish compatibility for every application.
>
> It works in its own environment, but has not been extensively tested across other configurations or Immich versions. Use at your own discretion.

# immich-tagger

A small, standalone rule engine that periodically maintains dynamic tag collections in Immich. No web interface, database, media downloads, or companion services. Browse the results in Immich’s native Tags view.

Use it to maintain review queues, photography collections, or other rule-based asset groups. Rules manage destination-tag associations only. They never change visibility, favorites, albums, sharing, or original media directly.

## Features

- Multiple independent rules, add-only or synchronized destinations, strict startup validation.
- All/any/excluded tags; exact paths and arbitrary-depth descendants; untagged/tagged assets; visibility, type, favorite, and external-library filters.
- Server-side delta queries, paginated reads, ID set operations, and bulk association writes.
- Bounded chronological review, periodic complete reconciliation, manual runs, and dry runs.
- Atomic JSON checkpoints, process locking, retries, rate limiting, and graceful shutdown.
- One Python container, one runtime dependency (PyYAML), ARM64 and AMD64, no exposed ports.

## Requirements and supported versions

Docker Engine with Compose v2 and an Immich API key. Native development requires Python 3.12 or newer. Immich **3.4.2** was verified previously; 4.0.0 read-only API probes passed. The client accepts 3.2.x–4.x and probes the structured-search/cursor contract at startup; other accepted releases are compatibility candidates, not tested guarantees. Immich 2.x, 3.0–3.1 and 5.x are rejected. See [API findings](docs/api-compatibility.md).

Only owned, online assets with `archive` or `timeline` visibility and explicit non-trashed status are eligible. Partner, hidden, locked, trashed, offline and other-owner assets are excluded from both additions and removals. A previously managed asset that becomes unsafe keeps its destination tag until it becomes eligible for safe modification again.

## Install with Docker Compose

For production, use `ghcr.io/nothing2obvi/immich-tagger:latest` in the root [Compose example](../docker-compose.example.yml), with private `.env`, `config.yaml`, and persistent `data/` in the deployment directory. Pull and recreate only `immich-tagger` after a new image is published. The local source Compose file supports development builds. Clone the monorepo and, from `immich-tagger/`, run:

```sh
cp config.example.yaml config.yaml
cp .env.example .env
mkdir -p data
# Edit config.yaml and enter your API key in .env.
docker compose build
docker compose run --rm immich-tagger validate
docker compose run --rm immich-tagger check
docker compose run --rm immich-tagger run --full --dry-run
```

Review the dry-run totals before starting:

```sh
docker compose up -d
docker compose logs -f --tail 100
```

The container immediately processes a cycle on startup. Configuration is mounted read-only. **Restart the container after editing config.yaml or .env** (`docker compose up -d --force-recreate`). No image rebuild is needed for configuration changes. The interval is a delay after each completed cycle, so slow runs cannot overlap or accumulate a backlog. Disabled rules are skipped; a failed rule is logged and other rules continue.

The image runs as UID 10001. On Linux, make the `data/` bind mount writable by that UID (for example, `sudo chown 10001:10001 data`). Do not make credentials world-writable. On a filesystem supporting Unix permissions, use `chmod 600 .env`.

### Existing networks / OrbStack

The example Compose file creates the usual project network. To avoid address-pool allocation, add `network_mode: bridge` to the service, or attach a suitable existing **user-defined** network with `external: true`. Do not combine `network_mode` with `networks`. Compose aliases do not work when declaring the built-in `bridge` as an external network. Using `network_mode: bridge` supports a server IP or public DNS hostname; it does not resolve other containers by service name. No network pruning or global Docker changes are needed.

### API key

In Immich, open **Account Settings → API Keys**, create a dedicated key, and grant:

| Permission | Purpose |
| --- | --- |
| `asset.read` | Search and read asset ownership, visibility, and associations |
| `user.read` | Identify the authenticated owner |
| `tag.read` | Read tag paths and IDs |
| `tag.create` | Create a missing destination (and missing parent path components) |
| `tag.asset` | Add/remove destination associations |
| `asset.update` | Asset-update access checked by the tagging service |

A dry run or `check --dry-run` only needs the three read permissions. There is no need to grant asset deletion, tag deletion, album, sharing, media download, admin or sync permissions. The application checks the key’s declared permissions without making probe writes; a live write can still fail if server policy denies access. Keep the key in `.env`:

```dotenv
IMMICH_API_KEY=your-dedicated-api-key
```

Compose supplies it through `env_file`. The application does not load arbitrary `.env` files itself, log keys, or follow redirects with authentication headers. `.env`, personal `config.yaml`, and `data/` are excluded from Git and the Docker build context. Public examples contain no personal URL or credentials.

## Configuration

```yaml
immich:
  url: http://immich.example:2283

interval: 60
dry_run: false

optimization:
  enabled: true
  review_batch_size: 1000
  full_scan_interval: 86400

rules:
  - name: archive-review
    enabled: true
    visibility: archived
    excludes_tags:
      - reviewed-archived
      - reviewed-timeline
    apply_tag: needs-review
    sync: true
```

All filter types combine with logical AND. Omitted filters add no restrictions beyond the safety exclusions.

| Global field | Default | Meaning |
| --- | --- | --- |
| `immich.url` | required | Server base URL; a trailing `/api` is accepted |
| `interval` | `60` | Seconds between completed processing cycles |
| `dry_run` | `false` | Never create tags or change associations |
| `optimization.enabled` | `true` | Use optimized cycles after a successful full run |
| `optimization.review_batch_size` | `1000` | Maximum raw queue results / complex discovery candidates per routine cycle |
| `optimization.full_scan_interval` | `86400` | Seconds between successful complete reconciliations |

Intervals and batch sizes must be positive integers. For example, `interval: 30`, `300`, and `3600` mean 30 seconds, five minutes, and one hour. With optimization disabled, every cycle is a full reconciliation; use a longer interval for a large library.

| Rule field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Unique log/CLI identifier |
| `enabled` | `true` | Whether to execute this rule |
| `apply_tag` | required | Exact destination tag path; automatically created in live mode when needed |
| `sync` | `true` | Remove the destination when the rule stops matching |
| `visibility` | `all` | `archived`, `timeline`, or `all` (archive + timeline only) |
| `type` | unrestricted | `image` or `video` |
| `favorite` | unrestricted | Boolean favorite status |
| `external` | unrestricted | Boolean external-library membership, derived from non-null `libraryId` |
| `tagged` | unrestricted | `false`: no other tags; `true`: at least one other tag |
| `has_tags` | `[]` | List: every pattern must match at least one assigned tag |
| `has_any_tags` | `[]` | List: at least one pattern must match |
| `excludes_tags` | `[]` | List: no pattern may match |

`tagged` ignores the rule’s own destination tag, preventing an untagged rule from undoing its own work. It includes other rules’ destinations, and these dependencies are validated. `tagged: false` cannot be combined with required-tag lists. Empty lists impose no condition.

Unknown fields, duplicate YAML keys, invalid types, duplicate rule names, conflicting enabled destinations, self-referential filters, and dependency cycles are rejected. Rules depending on other destinations run in dependency order. An acyclic set of rules may converge over more than one cycle when users edit tags concurrently. Disabled rules do not claim a destination.

### Inclusion, exclusion and photography

```yaml
rules:
  - name: photography-review
    visibility: archived
    type: image
    has_tags: [photography]
    has_any_tags: [landscape, street, portrait]
    excludes_tags: [reviewed]
    apply_tag: photography-for-review
    sync: true
```

The asset must be an archived image, have `photography`, have at least one category, and lack `reviewed`. A genuinely missing inclusion tag cannot match; a missing exclusion tag excludes nothing. Failed tag retrieval fails the rule and never masquerades as a missing tag. Filter-only tags are never created.

### Hierarchical tags

- `something` matches only an association to the exact path `something`.
- `something/*` matches descendants at **any depth**, such as `something/first` and `something/first/second`, but excludes the parent itself.
- Neither matches unrelated paths such as `online-something`.
- Include both patterns to match parent and descendants: `excludes_tags: [something, "something/*"]`.

Paths and parent relationships come from Immich’s tag catalog; matching uses path boundaries, never substring similarity. Destinations may be hierarchical paths, such as `collections/needs-review`. Live creation creates missing path components only for a destination.

**API limitation:** Immich’s native parent-tag search includes descendants automatically, and its bulk search does not return direct tag associations. For a rule using an exact non-leaf tag, a destination with descendants, or tag-presence filtering in a hierarchical catalog, the application retrieves authoritative asset details for candidates. Routine discovery and queue review remain bounded; full reconciliation may require many detail requests. These rules are slower. A paired parent + descendant exclusion (such as `[something, "something/*"]`) is a complete subtree predicate and uses the efficient native query without detail lookups. Prefer leaf filter/destination tags or explicit subtree patterns when practical. Exact semantics are preserved even when an asset carries both a parent and a child tag. Missing authoritative tag information fails the rule safely.

### Multiple dynamic collections

```yaml
rules:
  - name: for-review
    visibility: archived
    excludes_tags: [left-archived, unarchived]
    apply_tag: for-review
    sync: true

  - name: filtered-review
    visibility: archived
    excludes_tags: [left-archived, unarchived, something, "something/*"]
    apply_tag: for-review-filtered
    sync: true
```

An asset may belong to both collections. Each rule changes only its own destination associations. Two enabled rules cannot manage the same destination. A `sync: false` rule adds matches and never removes its destination.

Synchronized destination tags are managed by the application. Manual destination additions/removals can be reversed when they contradict the rule. Never use a managed destination to record permanent review progress; use separate completion tags.

## Large-library synchronization

### Initial and periodic complete reconciliation

The first live cycle performs a full reconciliation. Losing/corrupting the state file, changing rules or server/owner identity, or reaching `full_scan_interval` triggers another full run. Full runs ignore the review limit and query the entire safe search space using server-side predicates. They retrieve the actual addition/removal candidates, rather than downloading every already-correct asset record when the server can compute the differences.

The application completes both retrieval plans before writing. It stores asset IDs in memory, discards search metadata page by page, and writes at most 100 associations per request. A second batched query revalidates safety and eligibility immediately before each write. For exact-parent fallback rules, fresh detail reads perform the revalidation. There is a small unavoidable race between the final read and write because Immich has no conditional tag-association transaction API.

A full checkpoint advances only after successful live processing. Failed full runs invalidate that rule’s checkpoint and are retried on the next cycle. Partial successful writes remain in Immich; subsequent cycles compute the remaining differences. A dry run never establishes a live checkpoint. Every full dry run may therefore remain a full run on restart until the first live success.

### Routine optimized cycles

1. Fetch up to `review_batch_size` currently destination-tagged assets, ordered by `fileCreatedAt DESC, id DESC`. No scanning through already-reviewed library items to find this queue.
2. Discover missing destination associations using server-side inclusion/exclusion queries where the complete rule is expressible. The usual leaf-tag archive-review rule detects arbitrary tag and visibility changes directly, including old captures newly imported into the library.
3. Find invalid destination associations using exact server-side violations/intersections where supported. This also catches assets reviewed out of chronological order. For exact-parent fallback rules, only the bounded queue is checked during routine cycles.
4. Revalidate and write only the differences.

The queue never gets topped up from the rest of the library: 200,000 queue assets means at most 1,000 queue results; 500 means 500, 50 means 50, and an empty result means zero evaluation. An empty queue still needs one inexpensive search to learn that it is empty; independent discovery continues. Exact difference queries can return additional changed assets and are not constrained by the queue limit. Query cost on the Immich server depends on its database indexes and library; a small result does not guarantee constant server execution time.

The chronological queue benefits users who review newest to oldest: removing completion-tagged items naturally brings progressively older items into the first page.

### Incremental support and consistency

Immich 3.4.2 exposes a mobile sync stream, but its documented entities contain **no tag-association changes**. Tag changes do not reliably update the asset record’s `updatedAt`. This application does not maintain unreliable timestamp cursors or subscribe to that stream. Supported exact difference queries discover changes independently of timestamps and upload events.

The structured search API provides one OR group and no bulk ID list field. Conjunctions involving multiple descendant-any groups use batched ID intersections. Routine discovery for those complex rules is limited to `review_batch_size` primary candidates, so a candidate behind nonmatching results may wait until the next full reconciliation. Exact-parent fallback rules have the same discovery limitation and bounded removals. These limitations are logged; there is no hidden full-library scan every minute.

Optimized operation provides **eventual consistency**. Periodic full reconciliation (24 hours by default) and manual `run --full` catch arbitrary old changes, missing destination tags, changes missed during paging, and complex-rule candidates outside the queue. Concurrent edits may also require a later cycle. The application does not interpret unscanned assets as nonmatches or remove tags from unsafe assets.

### Initial mutation load and external libraries

An initial full run may add hundreds of thousands of associations. At 100 writes per bulk request plus revalidation and a 10-request/second client ceiling, this takes time; actual Immich metadata work usually dominates. The app makes one HTTP request at a time, honors `Retry-After`, and retries transient failures up to four attempts. HTTP 401/403 fail promptly. HTTP/JSON errors are logged without credentials or individual filenames.

Tag endpoints update Immich tag/EXIF metadata and can cause downstream metadata/sidecar processing, depending on server version and workflows. `immich-tagger` never accesses original files or controls Immich’s job queues. Watch the Immich job dashboard during the first live full run. The client’s measured duration includes waiting for HTTP responses, not completion of downstream jobs.

Owned external-library assets are included by default. `external: false` excludes them. Tag associations belong to Immich, so read-only external mounts do not require this container to access media. Immich may be unable to persist metadata/sidecars on a read-only mount; application success confirms API association results only. Later external metadata rescans may affect tags according to Immich’s settings.

## Manual commands

Run these from the directory containing the active Compose file. One-off containers mount the same config and data directory. A filesystem lock prevents a manual cycle from overlapping a scheduled one. If another cycle owns the lock, manual processing exits with a useful error; retry after it completes. The daemon skips a cycle while a manual run owns the lock. There is no extra scheduler container.

| Task | Command |
| --- | --- |
| Validate config, no API key needed | `docker compose run --rm immich-tagger validate` |
| Check connectivity and declared read/write permissions | `docker compose run --rm immich-tagger check` |
| Check with read-only key | `docker compose run --rm immich-tagger check --dry-run` |
| List rules, including disabled rules | `docker compose run --rm immich-tagger rules` |
| Run all enabled rules immediately | `docker compose run --rm immich-tagger run` |
| Run one enabled rule | `docker compose run --rm immich-tagger run --rule archive-review` |
| Dry run using normal mode selection | `docker compose run --rm immich-tagger run --dry-run` |
| Force full reconciliation | `docker compose run --rm immich-tagger run --full` |
| Full reconciliation preview | `docker compose run --rm immich-tagger run --full --dry-run` |
| View successful live full checkpoints | `docker compose run --rm immich-tagger status` |
| Start/stop scheduled processing | `docker compose up -d` / `docker compose stop` |

Global `dry_run: true` cannot be overridden by a CLI live run. CLI `--dry-run` always prevents writes. Dry-run output reports `added`/`removed` as **would add/remove** counts and labels logs `[DRY RUN]`. In a multi-rule dry run, rules each evaluate current server associations; earlier rules’ hypothetical writes are not simulated for dependent rules. Run another preview after upstream changes if exact chained totals are needed.

For a native checkout, use `immich-tagger --config /path/config.yaml --data /path/data run --full --dry-run`. Export `IMMICH_API_KEY` in the environment first. Global path flags go before the command.

## State, updates and troubleshooting

`data/state.json` stores only versioned rule fingerprints and successful full timestamps. Updates use fsync and atomic replacement; `data/cycle.lock` coordinates processes. No redundant library database or progress ledger is stored. Immich’s completion tags preserve review progress through rebuilds and reinstalls. Losing `data/` costs another full reconciliation, not progress.

Update the source in this monorepo and push to `main`. Its own workflow publishes `ghcr.io/nothing2obvi/immich-tagger:latest` and `sha-<commit>`. In production, run `docker compose pull immich-tagger` then `docker compose up -d --no-deps immich-tagger`.

- **401/403:** verify the API key, permissions, server URL, and access policy. `check` does not exercise write endpoints.
- **Unsupported version/search shape:** use a supported Immich version and inspect [API findings](docs/api-compatibility.md). Unsupported responses fail safely.
- **No matches:** check visibility, inclusion tag spelling, full hierarchical paths, and missing tags. Hidden/locked/trash/partner assets are intentionally excluded.
- **Old asset not updated:** run `run --full --dry-run`, inspect the logged complex-predicate fallback, and then use a full run if appropriate.
- **Another cycle running:** wait for it, or stop the daemon gracefully before a manual operation. All processes must share the same `data/` mount and a filesystem supporting `flock`.
- **Incomplete pagination/repeated assets:** an API failure or concurrent edit invalidated retrieval. No planned writes occur until both retrieval plans complete. Retry; full checkpoints do not advance on failure. Immich’s current cursor is offset-based, not a snapshot; concurrent membership changes can still be missed and are handled on later reconciliation.
- **Partial mutation:** logs count confirmed successes and failed associations; the command exits nonzero. If a response is lost after a write, the reported outcome can be unknown; idempotent replanning repairs remaining differences next cycle.
- **Slow first run:** inspect Immich load/jobs. No concurrent request fan-out is used. Exact-parent rules need extra detail lookups. Avoid setting optimization off with a short interval.
- **Cannot write state:** fix the bind mount permissions. Invalid state is discarded safely; failed state persistence is an error and never counts as a completed checkpoint.
- **Shutdown:** SIGTERM/SIGINT finishes the current cycle, then stops. Compose allows ten minutes; a forced kill during a longer cycle leaves no new full checkpoint and replay is safe.

## Development and verification

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests -v
```

See the recorded [verification results](docs/verification.md). Tests use stdlib `unittest`, a mocked HTTP transport, and an in-memory server double that models native descendant-expanding tag searches. They cover filtering, safe ownership, tag creation, dynamic reentry, hierarchy, missing tags, disabled/add-only/multiple rules, pagination, retries, partial failures, dry runs, state loss, configuration changes, process locks and a simulated 200,481-asset library with shrinking review queues. The benchmark prints measured request counts and wall time for the simulated server; it does not model network latency, Immich SQL cost, metadata jobs, or production mutation throughput. No tests mutate a live library.

Build another architecture with `docker buildx build --platform linux/amd64 --load -t immich-tagger:local .` (or `linux/arm64`). Use a multi-platform registry build only when publishing is intended.

MIT licensed. This is an independent companion project and is not affiliated with Immich.
