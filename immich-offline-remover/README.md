> **Vibecoded project** — Developed primarily with AI assistance for a personal self-hosted environment.

# Offline remover

The authoritative source is this directory. The former
[nothing2obvi fork](https://github.com/nothing2obvi/immich-offline-remover)
tracks REDVM/immich-offline-remover. Its main and v1.1.1 contain the unscoped
implementation; branch fix/filter-offline-assets-by-owner at 9c58798 adds
the owner filter. Existing standalone images and repositories remain untouched.

## Scope and safety

The default OFFLINE_SCOPE=owner requires IMMICH_USER_ID and verifies that
it matches the API key owner. The SQL query retains the original path pattern,
non-trashed filter and owner predicate. OFFLINE_SCOPE=legacy-unscoped
explicitly selects the original unscoped query and forbids an owner ID. It is
provided for legacy installations; do not enable it alongside owner jobs.
Immich checks ownership for asset deletion, so an unscoped mixed-owner batch
can be rejected. Neither mode requests permanent deletion.

The existing database dependency is read only. Immich 4's published asset
schema retains the fields used here; database compatibility still needs review
after upgrades. The API preflight checks version, identity and asset.delete
permission. The --check option performs only API reads and verifies the storage
marker; it does not query the database or modify assets.

Mount the verified upload root at /usr/src/app/upload read only. The
filesystem must contain .immich-offline-remover-storage-ok. Verify the
underlying disk and library mount before creating that marker. Missing
storage, invalid responses, overlapping path patterns, failed queries and
excessive missing ratios abort the scan. Dry run defaults to true.

Schedules and RUN_AT_FIRST_STARTUP retain their existing meanings. Mount a
separate writable /state for each instance. A file named
skip-startup-once in that directory suppresses one startup scan during a
migration; the next scheduled run remains unchanged. Never share state
between instances. A failed trash request is not automatically retried.
