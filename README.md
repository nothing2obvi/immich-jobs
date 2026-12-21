> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v3.4.2 on December 13, 2026. See the application notes below for versions actually tested. The current server version alone does not establish compatibility for every application.
>
> It works in its own environment, but has not been extensively tested across other configurations or Immich versions. Use at your own discretion.

# immich-jobs

Six independently built Immich automations in one source repository. Each image has its own Dockerfile, dependencies, workflow and deployment configuration.

| Application | Purpose | Image |
| --- | --- | --- |
| [Album relay](immich-album-relay/README.md) | Relays source album memberships | `ghcr.io/nothing2obvi/immich-album-relay` |
| [People share](immich-people-share/README.md) | Shares people clusters | `ghcr.io/nothing2obvi/immich-people-share` |
| [Tagger](immich-tagger/README.md) | Maintains rule based tags | `ghcr.io/nothing2obvi/immich-tagger` |
| [Unarchiver](immich-unarchiver/README.md) | Restores tagged archived assets | `ghcr.io/nothing2obvi/immich-unarchiver` |
| [Folder album creator](immich-folder-album-creator/README.md) | Creates albums from folders | `ghcr.io/nothing2obvi/immich-folder-album-creator` |
| [Offline remover](immich-offline-remover/README.md) | Trashes missing assets within owner scope | `ghcr.io/nothing2obvi/immich-offline-remover` |

See [docker-compose.example.yml](docker-compose.example.yml) for a example deployment. The production Compose project is named `immich-jobs-stack`. Copy it to a separate production directory. Supply each service's `.env` and config files there using the sanitized examples under its source folder. Keep credentials and persistent state outside this repository.

**Compatibility:** The running server was v3.4.2 on December 13, 2026. All four applications completed startup or scheduled activity against that server during migration; this verifies the observed deployment only. Album relay also documents earlier testing on v3.3.0. Other accepted versions are not a verified test matrix. Read each application's README for permissions, scheduling, state, and modifying operations. Test with dry run before enabling writes.

## Development and deployment

Source lives in this repository. The production Compose file is
`/Volumes/Blitz/Stack/Docker/immich/immich-jobs/docker-compose.yml`;
instance settings and data stay there. See [CONTRIBUTING.md](CONTRIBUTING.md)
for coordinated releases and targeted deployment. Release manifests in
`releases/` record the image version for every service. Only changed services
are rebuilt. Never use a local build for production.

The folder creator and offline remover were previously managed in the primary
stack. Their migration requires preserving network access and instance settings.
The offline remover currently reads the Immich database and can trash assets
at startup. Review its storage availability and startup behavior before moving
instances. See [the offline remover notes](immich-offline-remover/README.md).
