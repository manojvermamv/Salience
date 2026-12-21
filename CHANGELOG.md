# Changelog

## Unreleased

- Base contract: goals with operating modes, approval gates, an orchestrator that chains the stages, owner and reviewer roles, notifications, and `/v1/base` routes. See [base contract](docs/dev/base-contract.md).
- Docker-free local stack: `scripts/dev-local-stack.sh` and `scripts/drive-base-local.py`.
- Fixture control API with dry-run jobs, intelligence, creative and publication runs, and agents.
- Temporal workflows for the research, brief, creative and publication stages, with a worker and PostgreSQL state.
- Revisioned creative projects, pinned provider and worker routes, approved Temporal jobs, hash-bound review and local video export checks.
- Program ownership and versioned avatar records (migration `0066_avatar_inventory`). Personal-media execution stays blocked.
- Single-host self-hosting launcher and a disposable startup smoke test.
- The `content` CLI and the `salience.sdk.SalienceClient` Python client.
