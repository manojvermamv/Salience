# Salience developer guide

Salience's checked-in single-host stack runs an effects-disabled fixture with a FastAPI control API, a Temporal worker, and PostgreSQL. [Architecture and runtime boundaries](architecture.md)

| Task | Guide |
| --- | --- |
| Run the fixture stack on one host | [Self-hosting](self-hosting.md) |
| Set up Python and work on the source | [Local development](local-development.md) |
| Find settings and understand where they apply | [Configuration](configuration.md) |
| Explore the API and submit a dry-run job | [Fixture API and CLI](api.md) |
| Run application and documentation checks | [Testing](testing.md) |
| Diagnose build, startup, and access problems | [Troubleshooting](troubleshooting.md) |

## Run an example

The [example deployment](example-deployment.md) walks through a Linux fixture host and optional access from a workstation. After starting the stack, try the [fixture API examples](../../examples/README.md) to submit a dry-run job or generate a content brief.

The [documentation index](../README.md) links to the V4 blueprint, historical evidence, and formal qualification requirements.

[Creative projects](creative-projects.md) covers provider selection, editing, signed delivery and private playback. See [remaining work](../remaining-work.md) for qualification limits.
