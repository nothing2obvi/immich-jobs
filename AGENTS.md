# Immich Jobs project instructions

## Source and production

The authoritative checkout is /Users/joncasas/GitHub/immich-jobs
(https://github.com/nothing2obvi/immich-jobs). All service source changes belong
here. Production configuration and state live in
/Volumes/Blitz/Stack/Docker/immich/immich-jobs. Never put secrets, actual
instance configuration, logs or state in Git. The primary Immich stack remains
independent. Preserve existing instance settings, names, networks and data.

## Release and deployment

For production fixes, the user authorizes routine commits, pushes, releases,
GHCR publication and targeted deployment. Investigate production and the
source first; preserve working behavior. Update tests and docs, validate
affected services and check compatibility with the running Immich version.
Commit and push source before releasing. Use the next SemVer patch for
compatible fixes, minor for compatible features, major for breaking changes
(which require separate approval).

Update VERSION and releases/<version>.json. List affected services in
`changed`; retain previous image versions for other services in `images`.
Include shared dependency changes in every affected service. Commit and push,
then push the v<version> tag. The release workflow tests and publishes affected
multi-architecture images and creates the GitHub release only after success.
Verify the release, image manifests and revision labels before deployment.
Do not overwrite released image tags. Documentation alone needs a commit and
push without a release.

Back up the production Compose file and record prior image versions. Pin the
new published image version for affected instances only. Pull and recreate
only those instances with `docker compose up -d --no-deps <service>`.
Check active jobs and startup behavior first; preserve checkpoints and avoid
duplicate runs. Verify logs, connectivity and expected behavior. Roll back
the affected image pin and recreate only that service if validation fails.
Never restart or upgrade the primary Immich stack for a jobs deployment.

## Safety

Use supported Immich APIs, document actual tested versions and permissions,
and never assume compatibility from startup alone. Avoid direct database
access; the legacy offline remover has an existing database dependency.
Preserve its owner filters, thresholds and schedule until explicitly changed.
An unavailable mount or incomplete API response must never justify deletion.
Use fixtures or dry runs for destructive operations. Never delete real assets
or albums to verify deployment. Destructive migrations, breaking changes,
changes to deletion policy, public disclosure of private information and
changes outside this project require separate approval. Preserve rollback
assets. Never change repository or package visibility without approval.

Multiple instances share one image and use independent configuration and
state. Keep the README vibecoding disclaimer at the beginning of application
and root READMEs. Update configuration examples when capabilities change.
