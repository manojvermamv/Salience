# The demo stack in Docker

This guide starts a small Salience in Docker, with demo data only.

Nothing is paid or posted: this stack gets no video tools and no place to post. To make real things, use [install and start](../guide/install.md) instead.

## What you need

- Docker, with a Compose that knows `!reset` and `!override`
- Bash, Git, OpenSSL, tar, and Python in the version named in [pyproject.toml](../../pyproject.toml)
- A copy of the code without local changes
- A folder for the stack's own files. It must be outside the code, and must not exist yet

## Start it

1. Choose the folder:

   ```bash
   state="$HOME/.local/share/salience/fixture"
   ```

2. Make the folder above it:

   ```bash
   mkdir -p "$(dirname "$state")"
   ```

3. Build and start:

   ```bash
   scripts/self-host.sh up "$state"
   ```

At the end it prints the address of the API. Only this computer can reach it.

## Check that it answers

This starts one demo job and waits until it is done. It needs `curl` and `jq`:

```bash
examples/fixture-api.sh "$state" dummy
```

## Look at it, and stop it

See what runs:

```bash
scripts/self-host.sh compose "$state" ps --all
```

Read the logs:

```bash
scripts/self-host.sh compose "$state" logs --tail 100 api worker
```

Stop it and keep the data:

```bash
scripts/self-host.sh compose "$state" down
```

To start it again, run `up` with the same folder. With `down --volumes` the data is deleted for good.

## Settings

The first `up` saves the settings and the token in `deployment.env` in that folder. Keep the folder private.

- `SELF_HOST_API_PORT` chooses another port, and `SELF_HOST_ROOT_PATH` a path such as `/salience` behind a proxy that removes it. Set them before the first `up`.
- Later, change `deployment.env` and run `up` again. What you export in the shell no longer counts.
- A new version of the code needs a new folder, since `up` keeps the image that it built first.
- With news feeds set, the worker reads them from the internet. The image has no program that checks sources, so no feed source is used until you add one.

[Settings](../guide/settings.md) explains the research settings.

To reach the stack from another computer, use an SSH tunnel. Do not open its port to the internet.

## Back up

Stop the stack first. Then copy these three together: the folder, the image that `SELF_HOST_IMAGE` in `deployment.env` names, and the Docker volume with the database. Its name is the text in the file `compose-project`, followed by `_postgres-data`. Restoring on another computer has not been tried.

## If it does not work

| What you see | What to do |
| --- | --- |
| The build is refused | Commit or put away local changes, and choose a new folder outside the code |
| "No complete deployment" | The first `up` did not finish. Keep the folder to look into it, and start with a new one |
| The API does not start | Look at `ps --all`, then at the logs of `postgres`, `migrate`, `temporal` and `worker` |
| The port is in use | Start with a new folder and another `SELF_HOST_API_PORT` |
| 401 or 403 | Use the token from this folder's `deployment.env`. Routes outside `/v1/base` also want the header `X-Salience-Scopes` |
| `/docs` is not found | It is off on purpose. Read `/openapi.json` instead |
