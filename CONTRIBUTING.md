# Contributing

1. Edit source in this monorepo. Run the affected service tests and review
   compatibility against the deployed Immich version. Keep secrets private.
2. For a production release, increment VERSION and add
   `releases/<version>.json`, following the previous manifest. Set
   `changed` to the affected services and update their image versions. Keep
   other image versions unchanged. Include migration and compatibility notes.
3. Commit and push to main. Tag the committed revision with `v<version>` and
   push the tag. The release workflow validates and publishes the selected
   images, then creates the GitHub release. Check Actions and GHCR manifests
   for ARM64 and AMD64 before deploying. Failed releases must not be deployed.
4. Back up the private production Compose file and record previous image
   pins. Update only affected service images. Check active jobs and startup
   effects, then run `docker compose pull <service>` and
   `docker compose up -d --no-deps <service>` in the production directory.
5. Verify configuration, connectivity and expected behavior without destructive
   probes. For rollback, restore the previous image pin, pull and recreate
   only the affected service. Preserve all state.

Documentation changes do not require a release. Never republish a version
tag. If publication partially fails, investigate and issue a new version.
See AGENTS.md for safety and approval requirements.
