import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from stat import S_IMODE
from types import SimpleNamespace
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

from salience import cli
from salience.api import p0
from salience.creative.avatar_cli import add_avatar_parser, run_avatar_command
from salience.storage.memory import MemoryObjectStore


@pytest.fixture
def identity(monkeypatch):
    workspace, owner, other = uuid4(), uuid4(), uuid4()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer, audience = "https://avatars.fixture.invalid", "avatar-fixture"
    scopes = {owner: {"avatars:read", "avatars:write"}, other: {"avatars:read"}}

    class IdentityConnection:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            pass

        async def execute(self, sql, params=()):
            if "p0_lock_identity" in sql:
                assert params[0] == issuer and params[2] == workspace
                subject = next((item for item in scopes if str(item) == params[1]), None)
                row = (subject, 1) if subject else None
                return SimpleNamespace(fetchone=lambda: result(row))
            if "permission_grants" in sql:
                subject = next(item for item in scopes if str(item) == params[1])
                assert params[0] == workspace
                return SimpleNamespace(fetchall=lambda: result([(scope, "allow") for scope in scopes[subject]]))
            assert sql.startswith(("SET LOCAL", "INSERT INTO identity_access_events"))
            return None

    async def result(value):
        return value

    async def connect(*_args, **_kwargs):
        return IdentityConnection()

    monkeypatch.setattr(p0.psycopg.AsyncConnection, "connect", connect)

    def headers(subject=owner, **claims):
        now = datetime.now(timezone.utc)
        token = jwt.encode(
            {"iss": issuer, "aud": audience, "sub": str(subject), "iat": now,
             "nbf": now, "exp": now + timedelta(minutes=5)} | claims,
            key, algorithm="RS256",
        )
        return {"Authorization": f"Bearer {token}"}

    options = dict(
        database_url="postgresql://unused.invalid/salience",
        workspace_id=workspace, issuer=issuer, audience=audience, public_key=key.public_key(),
    )
    return SimpleNamespace(options=options, headers=headers, workspace=workspace, owner=owner, other=other)


def test_inventory_route_requires_valid_jwt(identity):
    path = f"/v1/programs/{uuid4()}/avatars"
    with TestClient(p0.create_p0_app(**identity.options)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=identity.headers(aud="wrong")).status_code == 401
        assert client.post(path, headers=identity.headers(identity.other), json={}).status_code == 403
        assert client.get("/creative/avatars").status_code == 200


def test_cli_creates_avatar_from_existing_asset_and_identity(monkeypatch, capsys):
    program, asset, likeness = uuid4(), uuid4(), uuid4()
    called = {}

    def request(method, url, **kwargs):
        called.update(method=method, url=url, **kwargs)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"revision": 1})

    monkeypatch.setenv("SALIENCE_CONTROL_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("SALIENCE_CONTROL_JWT", "fixture-jwt")
    monkeypatch.setattr(cli.httpx, "request", request)
    cli.main(["creative", "avatar", "create", "--program-id", str(program), "--label", "Fixture",
              "--likeness-asset-id", str(asset), "--likeness-identity-id", str(likeness)])

    assert called["method"] == "POST"
    assert called["url"] == f"http://127.0.0.1:8000/v1/programs/{program}/avatars"
    assert called["json"] == {"label": "Fixture", "likeness": {"asset_id": str(asset), "identity_id": str(likeness)}}
    assert called["headers"] == {"Authorization": "Bearer fixture-jwt"}
    assert "fixture-jwt" not in capsys.readouterr().out


def test_cli_keeps_protected_media_private_until_download_is_complete(monkeypatch, tmp_path):
    output = tmp_path / "protected.audio"

    def chunks():
        yield b"private "
        assert not output.exists()
        yield b"fixture"

    @contextmanager
    def stream(method, url, **kwargs):
        assert method == "GET" and url.endswith("/voice/media")
        assert kwargs["headers"] == {"Authorization": "Bearer fixture-jwt"}
        assert kwargs["params"]["purpose"] == "retrieve"
        yield SimpleNamespace(raise_for_status=lambda: None, iter_bytes=chunks)

    monkeypatch.setenv("SALIENCE_CONTROL_JWT", "fixture-jwt")
    monkeypatch.setattr(cli.httpx, "stream", stream)
    parser = argparse.ArgumentParser()
    add_avatar_parser(parser)
    run_avatar_command(parser.parse_args([
        "media", str(uuid4()), "--program-id", str(uuid4()),
        "--revision", "3", "--role", "voice", "--channel", "audio", "--territory", "US",
        "--no-commercial-use", "--output", str(output),
    ]))
    assert output.read_bytes() == b"private fixture"
    assert S_IMODE(output.stat().st_mode) == 0o600


@pytest.fixture
def avatar_client(monkeypatch, identity):
    from salience.creative import avatar_inventory

    program, artifact, asset, role_identity, consent = (uuid4() for _ in range(5))
    data, storage_key = b"fixture media", "private/canary"
    expected_data = data
    evidence = {"byte_size": len(data)}
    revoked = set()
    authorized = []

    def authorize(workspace_id, program_id, actor_id, ref, *, role, purpose, channel, territory, commercial_use, job_id=None):
        if (str(workspace_id), str(program_id), str(actor_id)) != tuple(map(str, (identity.workspace, program, identity.owner))):
            raise avatar_inventory.AvatarDenied("internal canary")
        if role in revoked or str(ref.artifact_id) != str(artifact) or ref.revision != 1 or channel != "fixture":
            raise avatar_inventory.AvatarDenied("internal canary")
        authorized.append((role, purpose, territory, commercial_use, job_id))
        return avatar_inventory.AuthorizedAvatar(
            ref=ref, role=role, asset_id=asset, identity_id=role_identity, consent_record_id=consent,
            storage_key=storage_key, content_hash=sha256(expected_data).hexdigest(),
            media_type="image/png", byte_size=evidence["byte_size"],
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=30),
        )

    monkeypatch.setattr(avatar_inventory.AvatarInventory, "authorize_use", lambda _self, *args, **kwargs: authorize(*args, **kwargs))

    class TrackedStore(MemoryObjectStore):
        reads = 0

        def get(self, key):
            self.reads += 1
            return super().get(key)

    store = TrackedStore()
    store.put(key=storage_key, data=data, content_type="image/png", metadata={})
    path = f"/v1/programs/{program}/avatars/{artifact}/revisions/1/likeness"
    app = p0.create_p0_app(**identity.options, avatar_object_store=store)
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, path=path, store=store, identity=identity,
            data=data, storage_key=storage_key, revoke=revoked.add, authorized=authorized, evidence=evidence,
        )


def test_authorize_receipt_uses_same_subject_and_excludes_private_storage(avatar_client):
    fixture = avatar_client
    job_id = str(uuid4())
    response = fixture.client.post(
        fixture.path + "/authorize", headers=fixture.identity.headers(),
        json={"purpose": "generate", "channel": "fixture", "territory": "US", "commercial_use": False, "job_id": job_id},
    )
    assert response.status_code == 200
    assert response.json()["content_hash"] == sha256(fixture.data).hexdigest()
    assert "storage_key" not in response.json()
    assert fixture.storage_key not in response.text
    assert fixture.authorized == [("likeness", "generate", "US", False, job_id)]
    assert fixture.store.reads == 0


def test_media_authorizes_before_store_access_and_checks_revocation(avatar_client):
    fixture = avatar_client
    params = {"purpose": "retrieve", "channel": "fixture", "territory": "US", "commercial_use": False}
    path = fixture.path + "/media"
    assert fixture.client.get(path, params=params).status_code == 401
    foreign_path = path.split("/")
    foreign_path[3] = str(uuid4())
    assert fixture.client.get("/".join(foreign_path), params=params, headers=fixture.identity.headers()).status_code == 403
    assert fixture.client.get(path, params=params, headers=fixture.identity.headers(fixture.identity.other)).status_code == 403
    assert fixture.store.reads == 0

    response = fixture.client.get(path, params=params, headers=fixture.identity.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.content == fixture.data
    assert response.headers["content-type"] == "image/png"

    fixture.revoke("likeness")
    response = fixture.client.get(path, params=params, headers=fixture.identity.headers())
    assert response.status_code == 403
    assert fixture.storage_key not in response.text
    assert fixture.store.reads == 1


def test_media_refuses_bytes_that_do_not_match_inventory_hash(avatar_client):
    fixture = avatar_client
    fixture.store.delete(fixture.storage_key)
    fixture.store.put(key=fixture.storage_key, data=b"different med", content_type="image/png", metadata={})
    response = fixture.client.get(
        fixture.path + "/media", headers=fixture.identity.headers(),
        params={"purpose": "retrieve", "channel": "fixture", "territory": "US", "commercial_use": False},
    )
    assert response.status_code == 502
    assert fixture.storage_key not in response.text
    assert b"different med" not in response.content


def test_media_denies_oversized_asset_before_loading_object(avatar_client):
    fixture = avatar_client
    fixture.evidence["byte_size"] = 100_000_001
    response = fixture.client.get(
        fixture.path + "/media", headers=fixture.identity.headers(),
        params={"purpose": "retrieve", "channel": "fixture", "territory": "US", "commercial_use": False},
    )
    assert response.status_code == 413
    assert fixture.store.reads == 0


def test_invalid_request_does_not_echo_unrecognized_provider_data(identity):
    with TestClient(p0.create_p0_app(**identity.options)) as client:
        response = client.post(
            f"/v1/programs/{uuid4()}/avatars", headers=identity.headers(),
            json={"label": "Fixture", "storage_key": "private/fixture-canary"},
        )
    assert response.status_code == 422
    assert "private/fixture-canary" not in response.text
