# Deployment and rollback

Release manifests record the image versions for each service. The production
Compose file records the actual instance settings and pinned images. Keep a
private copy of the previous Compose file and retain its image versions before
updating. Pull and recreate only the affected instances using
`docker compose pull <service>` and
`docker compose up -d --no-deps <service>`.

Check health, logs, authenticated API connectivity and normal scheduled activity.
Use dry runs for destructive jobs. Restore the previous pin and recreate only
the affected instance if validation fails.

## Offline remover migration

The owner scoped instances and folder creators now share the jobs Compose
project. The legacy unscoped service is retained as an opt-in Compose profile
and is disabled by default. Its authenticated owner overlapped an existing
scoped instance. Immich 4 checks asset ownership before trashing, and the
legacy global ratio and mixed-owner batches can behave differently. Keep
scoped instances as the active deployment.

Verify the storage marker against the actual mounted upload filesystem before
starting a remover. Use its --check option for read-only preflight. This checks
the API and mount without querying the database or trashing assets. The
one-time /state/skip-startup-once file suppresses a duplicate startup scan
during migration; scheduled runs remain enabled.

The previous published scoped image can be used for rollback with startup
scans suppressed. It predates the newer preflight and cannot run legacy
unscoped mode. Verify the previous image and storage before rollback.
Do not start retained old containers alongside the new instances. Avoid
Compose's remove-orphans option while rollback containers are retained.
