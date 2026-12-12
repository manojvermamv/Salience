# Troubleshooting the fixture stack

Use the same state directory you gave the [self-host wrapper](self-hosting.md). Run these commands from the checkout, replacing the path if you chose a different one.

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 postgres temporal migrate worker api
```

| Symptom | Check |
| --- | --- |
| First build is rejected | Confirm the checkout is clean, the state path is new and outside the checkout, and its parent exists. Check Python 3.13, Docker, Compose, OpenSSL, and tar. |
| The wrapper reports incomplete deployment state | Preserve the original directory. Use a new state path for a fresh initialization. |
| The saved image is unavailable | Check that the exact image ID recorded in `deployment.env` is still present or restore it from your [fixture backup](self-hosting.md#back-up-a-fixture-deployment). The existing state uses that image and matching control bundle. |
| The API is still waiting | Check PostgreSQL health, the migration exit status, Temporal default namespace health, and worker logs. The API waits for the current worker to poll both task types. |
| The port is already in use | Check the running local services. Use an unused loopback port when initializing a separate fixture state directory. |
| API responds with 401 or 403 | Verify the token for this state directory and the [route's scope header](api.md#health-and-authentication). |
| Proxy serves docs but fails to load the schema | Verify that the proxy strips the configured prefix on forwarding and that the deployment saved the same prefix in `SELF_HOST_ROOT_PATH`. |
| Pytest reports a PostgreSQL or Temporal connection error | Check that the host can reach the test-managed service addresses or supply both [disposable test endpoints](testing.md#test-services). |

[Wrapper checks](../../scripts/self-host.sh) · [Startup dependencies in Compose](../../deployment/v4/compose.single-host.yaml) · [Prefix example](example-deployment.md#private-vpn-or-tls-reverse-proxy)
