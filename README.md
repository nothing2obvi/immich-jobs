> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v4.0.0. Compatibility evidence is recorded per application. The tagger and unarchiver passed read-only API checks against this server.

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

**Compatibility:** Immich 4.0.0 is currently deployed. Tagger and unarchiver
were checked against its API; their production activity was verified after
release 0.2.1. Album relay and people share also completed production activity.
The folder creator dependency lists 4.0.0 support in its upstream compatibility
matrix. The offline remover retains a legacy database dependency and requires
storage verification before migration. See each service's documentation for
limits and permissions.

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
