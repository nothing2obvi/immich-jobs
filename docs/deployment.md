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

## Initial migration notes

The original jobs stack has four services. The folder creator and owner scoped
offline remover instances were found in the primary stack. Their application
source was imported, but moving their definitions requires a change to that
stack's Compose file. Preserve each instance's private configuration and the
external network. A separate legacy unscoped offline remover cannot be mapped
to the owner scoped implementation without a policy decision.

The new offline remover requires a marker on the verified upload filesystem.
See its README. Do not create the marker on an unverified or unmounted volume.
The legacy database query remains a compatibility risk with Immich 4. No
production deletion was used to test this migration.
