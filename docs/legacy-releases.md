# Releases from standalone repositories

These release notes are retained for historical context. New monorepo images use `sha-<commit>` tags. The two former GitHub repositories were retired after migration; their release notes and namespaced Git tags are preserved here.

## immich-album-relay

### v0.1.1

[Historical release URL; may no longer resolve after retirement](https://github.com/nothing2obvi/immich-album-relay/releases/tag/v0.1.1)

Polling continues for healthy source albums when another album is missing or inaccessible. The relay retries failed albums independently and logs the source user, album, and failed Immich endpoint for HTTP errors. Scheduled and manual syncs still process every configured source.

Docker: `ghcr.io/nothing2obvi/immich-album-relay:v0.1.1` for Linux AMD64 and ARM64. Existing deployments pinned to `v0.1` need to update their image tag.


### v0.1

[Historical release URL; may no longer resolve after retirement](https://github.com/nothing2obvi/immich-album-relay/releases/tag/v0.1)

**Disclaimer:** This project is vibecoded with ChatGPT Codex. Tested on Immich v3.3.0; dry-run mode is included and enabled in the example configuration.

This project addresses the longstanding [Immich sync destination album feature request](https://github.com/immich-app/immich/discussions/12748). Once Immich implements this feature, this project should no longer be necessary.

**Active development: there may be breaking changes.**

- Add existing assets from multiple users' source albums to shared or personal destination albums, preserving files and ownership.
- Cron, membership polling, default-enabled startup/restart runs, and optional ntfy notifications.
- Docker images for Linux AMD64 and ARM64: `ghcr.io/nothing2obvi/immich-album-relay:v0.1`.

See the [README](https://github.com/nothing2obvi/immich-album-relay#readme) for API key permissions and Docker Compose, Docker run, and no-Docker setup instructions. Start with a dry-run before enabling additions.


## immich-people-share

### v0.1

[Historical release URL; may no longer resolve after retirement](https://github.com/nothing2obvi/immich-people-share/releases/tag/v0.1)

Initial release of immich-people-share.

- Share people from multiple Immich users with multiple recipients.
- Poll for new person IDs, with persistent state and retries after failures.
- Optional startup runs and cron reconciliation; defaults are startup enabled, five-minute polling, and hourly cron.
- Dry-run enabled by default. Set `DRY_RUN=false` when ready to apply sharing.
- Non-root Docker image for `linux/amd64` and `linux/arm64`.

Images:

```text
ghcr.io/nothing2obvi/immich-people-share:0.1
ghcr.io/nothing2obvi/immich-people-share:latest
```

See the README for Docker Compose setup. Polling requires `person.read` in addition to `user.read`, `clusterGroup.read`, and `person.update`.

Validation: 75 automated tests pass locally and in both architecture images, with Compose, persistent-volume permissions, and graceful shutdown verified. No live Immich sharing was modified during verification.

