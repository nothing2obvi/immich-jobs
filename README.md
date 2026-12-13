> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v3.4.2 on December 13, 2026. See the application notes below for versions actually tested. The current server version alone does not establish compatibility for every application.
>
> It works in its own environment, but has not been extensively tested across other configurations or Immich versions. Use at your own discretion.

# immich-jobs

Four independently built Immich automations in one source repository. Each image has its own Dockerfile, dependencies, workflow and deployment configuration.

| Application | Purpose | Image |
| --- | --- | --- |
| [Album relay](immich-album-relay/README.md) | Relays source album memberships | `ghcr.io/nothing2obvi/immich-album-relay` |
| [People share](immich-people-share/README.md) | Shares people clusters | `ghcr.io/nothing2obvi/immich-people-share` |
| [Tagger](immich-tagger/README.md) | Maintains rule based tags | `ghcr.io/nothing2obvi/immich-tagger` |
| [Unarchiver](immich-unarchiver/README.md) | Restores tagged archived assets | `ghcr.io/nothing2obvi/immich-unarchiver` |

See [docker-compose.example.yml](docker-compose.example.yml) for a four service deployment. The production Compose project is named `immich-jobs-stack`. Copy it to a separate production directory. Supply each service's `.env` and config files there using the sanitized examples under its source folder. Keep credentials and persistent state outside this repository.

**Compatibility:** The running server was v3.4.2 on December 13, 2026. All four applications completed startup or scheduled activity against that server during migration; this verifies the observed deployment only. Album relay also documents earlier testing on v3.3.0. Other accepted versions are not a verified test matrix. Read each application's README for permissions, scheduling, state, and modifying operations. Test with dry run before enabling writes.

## Development and deployment

1. Change only the relevant application and run its tests.
2. Update its README and compatibility evidence when behavior or configuration changes.
3. Commit and push to `main`. The path scoped workflow tests, then publishes only that application's `latest` and `sha-<commit>` image tags.
4. Pull the affected image in production and recreate only that service: `docker compose pull <service>` then `docker compose up -d --no-deps <service>`.
5. Review the affected container's logs and state. Keep the previous image ID for rollback.

The workflows also support manual dispatch. A manual run publishes the selected application's image. Release tags from the former standalone repositories remain historical; the immutable `sha-<commit>` tag identifies each new monorepo build.
