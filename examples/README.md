# Examples

Small scripts that call a running Salience over its API. Start Salience first: [install and start](../docs/guide/install.md).

## Ask for a video over the API

[video-run.sh](video-run.sh) needs Bash, `curl`, `jq` and `openssl`. Give it the state folder of your stack; it finds the token there. If your API is not on the usual port, put `API_PORT` before the command.

```bash
./examples/video-run.sh ~/.local/share/salience/dev
```

It asks for a one-off run for a video, from [video-intent.json](video-intent.json), waits until the run stops moving, then prints its state and what research wrote.

How far it gets depends on your settings: without live research it finds no facts and waits. See [when something waits or fails](../docs/guide/troubleshooting.md).
