> **Vibecoded project** — Developed primarily with AI assistance for a personal self-hosted environment.

# Offline remover

Imported from the production owner-filter checkout based on
REDVM/immich-offline-remover commit 9c58798. The running owner-filter
image's main.py, pyproject.toml and uv.lock matched the checkout.
Preserve owner scoping, path filters, missing ratio and schedules.
The existing implementation reads the Immich database directly and
trashes assets through the API. This is a legacy compatibility dependency;
validate against the deployed Immich schema before changing it. A failed
or unavailable external mount can look like missing files. Do not enable
live execution or recreate startup jobs for verification. Use isolated
fixtures and dry runs. Production instances require separate credentials.

## Storage verification

Before enabling a scan, verify the actual upload filesystem and provision
`.immich-offline-remover-storage-ok` at its root. The container must see
that root as a mount at `/usr/src/app/upload`. Scans abort without the
marker or if any selected path resolves outside that root. Create the marker
only after verifying the intended filesystem is mounted. A missing marker
also blocks previews. The existing owner filter and missing ratio still apply.
