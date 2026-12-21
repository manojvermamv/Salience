# Example fixture deployment on a Linux host

An example of running the fixture stack on a Linux machine you administer, and reaching it from a workstation. The SSH, proxy and router options below are illustrative and not tested by the repository. The start, check, stop and backup steps are in [self-hosting.md](self-hosting.md).

## Install and start

Install the requirements listed in [self-hosting.md](self-hosting.md#requirements), then check out the commit to run.

```bash
git clone https://git.example.net/your-org/salience.git salience
cd salience
git switch --detach YOUR_COMMIT
```

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
```

The API listens on `127.0.0.1:18081`. The services restart automatically unless stopped. After an intentional stop, run `up` again with the same state directory.

## Reach the API

### SSH tunnel (preferred)

```bash
ssh -N -L 127.0.0.1:28081:127.0.0.1:18081 operator@fixture-host.example.net
```

While it runs, open `http://127.0.0.1:28081/docs`.

### TLS reverse proxy

Set the prefix and port before the first `up` of a new state directory:

```bash
SELF_HOST_API_PORT=28081 SELF_HOST_ROOT_PATH=/salience \
  ./scripts/self-host.sh up "$HOME/.local/share/salience/proxy-fixture"
```

Inside an existing TLS virtual host, the trailing slash on `proxy_pass` strips `/salience/`:

```nginx
location /salience/ {
    proxy_pass http://127.0.0.1:28081/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Then check `/salience/docs`, `/salience/openapi.json` and `/salience/health/live`.

Prefer a tunnel or private VPN to router forwarding. If you must forward, expose only the proxy's TLS port and restrict sources.

## Check the setup

- Only the API publishes a host port, on `127.0.0.1`; PostgreSQL, Temporal and the mock provider stay on the Compose network.
- The bearer token in `deployment.env` grants fixture read and write access. Keep the state directory, token and backups private and limit the tunnel or proxy to operators.
- After changing the access path, repeat the [checks](self-hosting.md#verify) through it.
