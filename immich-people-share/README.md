> **Vibecoded project**
>
> This project was developed primarily through AI-assisted coding (vibecoding) for a personal self-hosted environment.
>
> **Running Immich:** v3.4.2 on December 13, 2026. See the application notes below for versions actually tested. The current server version alone does not establish compatibility for every application.
>
> It works in its own environment, but has not been extensively tested across other configurations or Immich versions. Use at your own discretion.

# immich-people-share

A lightweight Docker utility for automatically sharing Immich people clusters between users.

Share each source user's people with selected recipients. Polling detects new people, while an optional cron schedule periodically reapplies sharing to everyone. Each source uses their own API key, and sharing works in one direction.

**Disclaimer:** This project was vibecoded with Codex. However, I use it, and it works for me.

## Features

- Multiple source users and multiple recipients per source.
- Configurable `read`, `write`, or `admin` sharing permissions.
- Polling for new people, with state saved across restarts.
- Configurable startup runs and cron scheduling.
- Dry-run enabled by default.
- Simple YAML configuration and Docker Compose deployment.
- AMD64 and ARM64 images; no database or exposed ports.

## Requirements

- Immich **3.3.0 or newer** supporting the people-sharing API (currently beta).
- Docker and Docker Compose.
- An API key for each source user with `user.read`, `clusterGroup.read`, and `person.update`. Polling also requires `person.read`. A key with `all` works too.
- Each source and its recipients must be members of the same Immich cluster group. Complete invitations in Immich's user sharing settings first.

## Quick Start

1. Clone the repository:

   ```bash
   git clone https://github.com/nothing2obvi/immich-jobs.git
cd immich-jobs/immich-people-share
   cd immich-people-share
   ```

2. Copy the environment example:

   ```bash
   cp .env.example .env
   ```

3. Edit `.env` with your Immich URL and each source user's API key. Create keys in that user's account settings. Leave `DRY_RUN=true` while checking the setup.

4. Copy the configuration:

   ```bash
   cp config.example.yml config.yml
   ```

5. Edit `config.yml` and replace **every example UUID** with actual source and recipient user UUIDs. These are user IDs, not person IDs or cluster-group IDs. `GET /api/users` lists user UUIDs; `GET /api/users/me` identifies a key's owner. Both use the `x-api-key` header and require `user.read`. Validate the setup:

   ```bash
   docker compose pull
   docker compose run --rm immich-people-share --check-config
   docker compose run --rm immich-people-share --once --dry-run
   ```

6. Start the container in dry-run mode:

   ```bash
   docker compose up -d
   ```

7. Check the logs:

   ```bash
   docker compose logs -f
   ```

When ready to share, set `DRY_RUN=false` in `.env` and recreate the container:

```bash
docker compose up -d --force-recreate
```

## Configuration examples

### config.yml

```yaml
schedule:
  run_on_startup: true
  cron_enabled: true
  cron: "0 * * * *"
  timezone: UTC

polling:
  enabled: true
  interval_minutes: 5

defaults:
  type: everyone
  role: admin

jobs:
  - name: "User A"
    source_user_id: "11111111-1111-4111-8111-111111111111"
    api_key_env: IMMICH_USER_A_API_KEY
    recipients:
      - "33333333-3333-4333-8333-333333333333"
      - "44444444-4444-4444-8444-444444444444"

  - name: "User B"
    source_user_id: "22222222-2222-4222-8222-222222222222"
    api_key_env: IMMICH_USER_B_API_KEY
    recipients:
      - "33333333-3333-4333-8333-333333333333"
      - "55555555-5555-4555-8555-555555555555"
```

| Field | Meaning |
| --- | --- |
| `schedule.run_on_startup` | Run a full sharing pass on startup. Default: `true`. |
| `schedule.cron_enabled` | Enable full sharing passes on the cron schedule. Default: `true`. |
| `schedule.cron` | Five-field cron expression. Default: `0 * * * *` (hourly, at minute zero). |
| `schedule.timezone` | IANA timezone for cron, such as `UTC` or `America/Phoenix`. Default: `UTC`. |
| `polling.enabled` | Check for new person IDs and share only when needed. Default: `true`. |
| `polling.interval_minutes` | Wait between polls; greater than 0, up to 525600. Default: `5`. |
| `defaults.type` | Currently only `everyone` is supported. |
| `defaults.role` | Permission to apply: `read`, `write`, or `admin`. Default: `admin`. |
| `name` | Required job label for logs. |
| `source_user_id` | Source user's UUID; must match the API key owner. |
| `api_key_env` | Environment variable holding that source's API key. |
| `recipients` | One or more recipient user UUIDs. Duplicates are removed; self-sharing is rejected. |
| `type`, `role` | Optional job fields overriding the defaults. |
| `enabled` | Optional job field; `false` skips the job and requires no key. Default: `true`. |

Startup, cron, and polling are independent. Disable cron with `cron_enabled: false`; disable polling with `polling.enabled: false`. If both are disabled, only the optional startup pass runs and the container waits until stopped. With startup disabled, credentials are checked immediately and sharing waits for the first enabled trigger.

Cron examples: `*/30 * * * *` runs every half hour; `0 2 * * *` runs daily at 02:00 in the configured timezone. Keep quotes around cron expressions. Enabled jobs cannot assign conflicting roles to the same source/recipient pair.

### .env

```dotenv
IMMICH_URL=http://immich.example:2283

IMMICH_USER_A_API_KEY=replace_me
IMMICH_USER_B_API_KEY=replace_me

LOG_LEVEL=INFO
DRY_RUN=true
```

`IMMICH_USER_A_API_KEY` belongs to User A, and `IMMICH_USER_B_API_KEY` belongs to User B. No recipient keys are needed. Use your server's base URL, optionally ending in `/api`; reverse-proxy paths are supported. `LOG_LEVEL` accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. Keep `.env` private; it is excluded from Git and Docker builds. `DRY_RUN` defaults to `true` even if omitted.

### docker-compose.yml

```yaml
services:
  immich-people-share:
    image: ghcr.io/nothing2obvi/immich-people-share:latest
    container_name: immich-people-share
    restart: unless-stopped
    env_file:
      - .env
    volumes:
      - ./config.yml:/app/config.yml:ro
      - people-share-data:/app/data
    stop_grace_period: 40s

volumes:
  people-share-data:
```

Both image tags `0.1` and `latest` support AMD64 and ARM64; Docker selects your architecture automatically. Use `:0.1` instead of `:latest` to pin this release. The container is named `immich-people-share` and runs as user `10001:10001`. Make `config.yml` readable by that user. The named data volume stores polling state, without API keys.

Restart after changing `config.yml`; recreate after changing `.env`. Do not delete the data volume when updating.

## Usage

| Action | Command |
| --- | --- |
| Start | `docker compose up -d` |
| Stop | `docker compose down` |
| View logs | `docker compose logs -f` |
| Run once (full pass) | `docker compose run --rm immich-people-share --once` |
| Dry run once | `docker compose run --rm immich-people-share --once --dry-run` |
| Check configuration and credentials | `docker compose run --rm immich-people-share --check-config` |
| Update image and container | `docker compose pull` then `docker compose up -d` |
| Apply edited configuration/environment | `docker compose up -d --force-recreate` |

All runs honor `DRY_RUN`; `--dry-run` always prevents writes. Dry runs and configuration checks contact Immich but never modify it. They also never update the saved successful-sharing state. A dry run remembers its observations in memory until restarted. Exit codes are `0` for success, `1` if a job fails, and `2` for invalid local configuration or state.

Stop the scheduled instance with `docker compose stop` before a manual run, then resume it with `docker compose start`. Runs within one process never overlap, and simultaneous cron and poll triggers share a single full pass.

To build locally instead of using GHCR:

```bash
docker build -t immich-people-share:local .
```

Then set `image: immich-people-share:local` in Compose. For local Python 3.14 use, export the environment variables in your shell first:

```bash
python -m pip install -r requirements.txt
python -m app --once
python -m app --once --dry-run
python -m app --check-config
```

`--config` defaults to `config.yml`; `--state-file` defaults to `data/state.json`.

## How it works

Each job validates the source key, its owner, required permissions, and recipients' cluster-group membership. Polling fetches all pages of the source's people list, including hidden people, and compares IDs with the last successful state. A new ID, missing state, or changed source/recipient/role configuration triggers one bulk `PUT /api/people/users` request. A failed request is retried on a later poll without marking it successful. Comparing IDs detects replacements even when the total count stays unchanged.

Startup, cron, and manual runs perform a full pass regardless of whether polling sees changes. This covers people absent from the list because of Immich's visibility or minimum-face rules and repairs sharing changed outside the utility. Polling state is written atomically after successful sharing. Removing people from the observed list updates the baseline without revoking access. Changing the server URL, recipients, type, or role creates a fresh baseline for that job.

Sharing is directional. This shares people information and management access; it does not grant photo, video, or album access, and never merges, renames, or deletes clusters. **Every bulk pass reapplies the configured role to all current people for listed recipients**, potentially raising or lowering existing access. Unlisted recipients are left alone; removing a recipient or disabling a job does not revoke access.

Jobs run independently. HTTP requests use a 30-second timeout, with up to three attempts and 1- and 2-second waits for temporary failures. Shutdown interrupts waits and stops further requests.

API behavior was checked against official Immich source commit `f47b02f91`: [API and permissions](https://github.com/immich-app/immich/blob/f47b02f91/server/src/controllers/person.controller.ts), [people-list filters](https://github.com/immich-app/immich/blob/f47b02f91/server/src/repositories/person.repository.ts), and [bulk sharing behavior](https://github.com/immich-app/immich/blob/f47b02f91/server/src/repositories/person-user.repository.ts).

## Troubleshooting

- **Invalid key / HTTP 401:** Replace the source key in `.env` and recreate the container.
- **Owner mismatch or wrong UUIDs:** Use the key owner's user UUID as the source, and real user UUIDs for recipients.
- **Unreachable server / HTTP 404:** Check the URL, network, and Immich version. Docker's `localhost` refers to this container.
- **Cluster group / HTTP 400:** Complete invitations so each source and its recipients belong to the same group.
- **Missing permissions / HTTP 403:** Grant `user.read`, `clusterGroup.read`, `person.update`, and, for polling, `person.read`.
- **No sharing occurs:** Dry-run is enabled by default. Review the logs, then set `DRY_RUN=false` and recreate the container.
- **Configuration/state permissions:** Ensure the config is readable and the data volume writable by UID 10001. Invalid state must be restored or deleted to trigger a full resync.

## Limitations

Only `everyone` is supported. Immich's people-sharing API is beta and may change. Polling detects additions visible through the people-list API; keep cron enabled to cover all clusters and reconcile external permission changes. Bulk sharing cannot preserve a different existing role on individual people for a listed recipient. Removing recipients never revokes access. Configuration is loaded at startup. Run one scheduled instance; there is no cross-container lock.

## Tests and releases

Tests use mocked HTTP requests and need no Immich server:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

GitHub Actions tests the code and Docker image on AMD64 and ARM64. Pushing a version tag such as `v0.1` publishes a multi-architecture image to `ghcr.io/nothing2obvi/immich-people-share` with `0.1` and `latest` tags after tests pass.
