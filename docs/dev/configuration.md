# Fixture configuration

For a single-host deployment, supply the supported settings before the first run. The wrapper generates credentials and writes its project configuration to the private `deployment.env` under the deployment state directory. It uses the saved environment when starting existing state. [Self-hosting settings](self-hosting.md#configure-a-new-state-directory) · [Self-host wrapper](../../scripts/self-host.sh)

## Application settings

| Setting | Role in the fixture stack |
| --- | --- |
| `CONTROL_PLANE_TOKEN` | Generated bearer token for authorized fixture API callers. |
| `DATABASE_URL` | PostgreSQL connection for the API, worker, and migrations. The Compose overlay builds this URL with the generated PostgreSQL password. |
| `TEMPORAL_TARGET` | Internal Temporal address, `temporal:7233`. |
| `WORKER_TASK_QUEUE` | Temporal task queue, `salience-phase-one`. |
| `MOCK_EFFECT_PROVIDER_URL` | Internal mock effect provider address, `http://mock-effect-provider:8081`. |
| `SALIENCE_DEPLOYMENT_MODE` and `SALIENCE_EFFECTS_ENABLED` | Set to `fixture` and `false` in the single-host overlay. |

The [base Compose file](../../compose.yaml) supplies internal defaults. Its [single-host overlay](../../deployment/v4/compose.single-host.yaml) uses the prebuilt image and private project configuration.

The [.env.example template](../../.env.example) describes process settings for local fixtures and names optional adapter settings. The wrapper and Compose overlay determine which settings reach each service. The wrapper passes its [supported RSS settings](self-hosting.md#configure-a-new-state-directory) to the worker. The optional Garage storage profile also requires an existing Garage configuration file at the configured path. [Settings parser](../../src/salience/config.py) · [Base Compose file](../../compose.yaml)

## CLI settings

Set `SALIENCE_CONTROL_URL` to the address of your running fixture, including its URL prefix if you use a reverse proxy. Set `CONTROL_PLANE_TOKEN` from the deployment's private environment. The fixture CLI defaults `SALIENCE_CONTROL_SCOPES` to `control:read,control:write`. [Fixture API and CLI](api.md) · [CLI request code](../../src/salience/cli.py)

Test-managed services use different settings. See the [test service setup](testing.md#test-services).
