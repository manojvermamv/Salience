# Examples

Small scripts that call a running Salience over its API. Start Salience first: [install and start](../docs/guide/install.md), or [the demo stack in Docker](../docs/dev/docker.md).

## Call the API from a shell

[fixture-api.sh](fixture-api.sh) needs Bash, `curl`, `jq` and `openssl`. Give it the state folder of your stack. It finds the port and the token there by itself.

1. A test job that does nothing outside:

```bash
./examples/fixture-api.sh ~/.local/share/salience/dev dummy
```

2. A one-off run for a video, from [video-intent.json](video-intent.json). It waits until the run stops moving, then prints its state and what it made:

```bash
./examples/fixture-api.sh ~/.local/share/salience/dev video-brief
```

How far the second one gets depends on your settings: without live research it finds no facts and waits. See [when something waits or fails](../docs/guide/troubleshooting.md).

## An older example

[render-ltx-mlx.py](render-ltx-mlx.py) belongs to the older creative part, which is not developed further. See [architecture](../docs/dev/architecture.md).
