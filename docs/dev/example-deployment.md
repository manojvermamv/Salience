# Example fixture deployment on a Linux host

This walkthrough uses a Linux machine you administer, such as a local server or VM, to run the effects-disabled Salience fixture.

## 1. Prepare the host and check out Salience

Install the tools listed in the [self-hosting prerequisites](self-hosting.md#before-you-start). Clone the repository and select the commit you intend to run. Replace the example repository URL and commit before running the commands.

```bash
git clone https://git.example.net/your-org/salience.git salience
cd salience
git switch --detach YOUR_COMMIT
```

## 2. Start and manage the stack

Start Salience with its default loopback port, `18081`, from the repository root. Use a new state directory outside the checkout.

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
```

The wrapper starts the containers in the background and waits for the API startup checks. The API, worker, mock effect provider, PostgreSQL, and Temporal use Compose's `unless-stopped` restart policy. The migration service exits after applying migrations. Check `http://127.0.0.1:18081/health/live` on the host and follow the [fixture API checks](self-hosting.md#verify-the-running-stack). [Self-host wrapper](../../scripts/self-host.sh) · [Single-host Compose overlay](../../deployment/v4/compose.single-host.yaml)

```bash
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 api worker
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 migrate temporal postgres
./scripts/self-host.sh compose "$salience_state_dir" stop
./scripts/self-host.sh up "$salience_state_dir"
```

Use `up` with the same state directory after an intentional stop. For container recreation, snapshots, or recovery, follow the [restart](self-hosting.md#restart-and-preserve-data) and [backup](self-hosting.md#back-up-a-fixture-deployment) procedures.

## 3. Reach the API from a workstation

These SSH, VPN, proxy, and router options are illustrative and untested. The repository smoke covers loopback API access and root-path metadata, along with fixture startup and persistence. [Single-host smoke script](../../scripts/smoke-single-host.sh)

### SSH tunnel

If your workstation can SSH to the host, forward a workstation loopback port to the host's API port. Replace the example SSH user and hostname with your own.

```bash
ssh -N -L 127.0.0.1:28081:127.0.0.1:18081 operator@fixture-host.example.net
```

While the tunnel is open, use `http://127.0.0.1:28081/docs` from your workstation. The example assumes the API runs with an empty root path. The bearer token and scopes still apply to authenticated routes.

### Private VPN or TLS reverse proxy

Use an existing private VPN to reach the host over SSH, or connect through a TLS reverse proxy accessible to authorized operators on that network. This example uses Nginx on the Docker host and an existing TLS virtual host for `salience.example.net`. Use your own hostname and certificate.

Set the prefix and upstream port before initializing a new state directory. Both example deployments can coexist when they use different state directories and API ports.

```bash
salience_proxy_state_dir="$HOME/.local/share/salience/proxy-fixture"
mkdir -p "$(dirname "$salience_proxy_state_dir")"
SELF_HOST_API_PORT=28081 SELF_HOST_ROOT_PATH=/salience \
  ./scripts/self-host.sh up "$salience_proxy_state_dir"
```

Put this location inside the TLS virtual host. The trailing slash on `proxy_pass` lets Nginx strip `/salience/` when forwarding to the API. The configured root path lets the application include `/salience` in generated OpenAPI URLs. [Single-host reverse-proxy configuration](../../deployment/v4/single-host.md#configure-and-start)

```nginx
location /salience/ {
    proxy_pass http://127.0.0.1:28081/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

After applying the proxy configuration, open `https://salience.example.net/salience/docs` and verify that `/salience/openapi.json` loads. Check `/salience/health/live` and repeat the [authenticated fixture checks](self-hosting.md#verify-the-running-stack) through the same prefix.

### Router forwarding

Prefer an SSH tunnel or private VPN. Router forwarding expands what outside clients can reach and depends on your network's access controls. If forwarding is necessary, forward only the TLS reverse proxy port, commonly TCP 443, to the proxy host's LAN address. Restrict allowed sources at the router or proxy and enforce operator access there. Leave the Salience API on loopback and keep PostgreSQL, Temporal, and the mock effect provider on the Compose network.

## 4. Check the host and access path

- Keep the fixture's publication effects disabled and use fixture data and credentials.
- Confirm that only the API publishes a host port, bound to `127.0.0.1`. Use the tunnel or restricted TLS proxy for workstation traffic.
- Keep `deployment.env`, its bearer token, and the state directory and backups private. The bearer token grants fixture read and write access. Restrict the proxy or tunnel to authorized operators. [Fixture API authentication](api.md#health-and-authentication)
- After changing the access path, check health and OpenAPI, verify that the agent route rejects a request without credentials, then verify that the appropriate bearer token and scope succeed.
- Preserve the state directory, exact image, and PostgreSQL volume together. [Fixture backup procedure](self-hosting.md#back-up-a-fixture-deployment)
