# Repository instructions

- Maintain the four application monorepo architecture. Each app must remain independently buildable and deployable with its own Dockerfile and dependencies.
- Keep the vibecoding disclaimer at the very beginning of the root and every application README.
- State the Immich version actually tested. Never invent compatibility claims; distinguish a running server version from verified behavior.
- Preserve configuration compatibility and scheduling behavior where practical. Update the relevant README when functionality or configuration changes.
- Never commit credentials, real environment files, private deployment configuration, runtime state, databases, or logs. Keep production files separate from development source.
- Ask before changing repository or GHCR package visibility.
- Publish only affected images. Use path scoped workflows and do not restart unrelated production containers.
- Avoid unrelated features or refactoring working applications without a concrete need.
