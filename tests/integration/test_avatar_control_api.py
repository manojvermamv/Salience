"""Exercise the authenticated avatar lifecycle against the canonical database."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import psycopg

from salience.api.p0 import create_p0_app
from salience.storage.memory import MemoryObjectStore

from test_avatar_inventory import _bind_owner, avatar_seed  # noqa: F401


def test_owner_lifecycle_and_live_role_revocation_through_jwt_api(avatar_seed):
    database, (workspace, program, actor), other, likeness, voice, _, _ = avatar_seed
    _bind_owner(database, (workspace, program, actor))
    data = b"fixture voice media"
    storage_key = "private/http-voice-fixture"
    with psycopg.connect(database) as db:
        issuer, subject = db.execute(
            "SELECT issuer, subject FROM identity_subjects WHERE id=%s", (actor,)
        ).fetchone()
        db.execute(
            "UPDATE assets SET storage_key=%s, content_hash=%s, byte_size=%s WHERE id=%s",
            (storage_key, sha256(data).hexdigest(), len(data), voice.asset_id),
        )
    store = MemoryObjectStore()
    store.put(key=storage_key, data=data, content_type="audio/wav", metadata={})
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": subject, "iss": issuer, "aud": "avatar-fixture", "iat": now, "nbf": now,
         "exp": now + timedelta(minutes=5)},
        key, algorithm="RS256",
    )
    options = {
        "database_url": database, "workspace_id": workspace, "issuer": issuer,
        "audience": "avatar-fixture", "public_key": key.public_key(), "avatar_object_store": store,
    }
    path = f"/v1/programs/{program}/avatars"
    with TestClient(create_p0_app(**options), headers={"Authorization": f"Bearer {token}"}) as client:
        assert client.get(f"/v1/programs/{other}/avatars").status_code == 403
        assert client.get(path).json() == {"avatars": []}
        created = client.post(path, json={"label": "Original", "likeness": asdict(likeness), "voice": asdict(voice)})
        assert created.status_code == 201
        assert created.json()["revision"] == 1
        entry = path + "/" + created.json()["artifact_id"]
        changed = {"label": "Updated", "expected_revision": 1, "likeness": asdict(likeness), "voice": asdict(voice)}
        assert client.post(entry + "/revisions", json=changed).json()["revision"] == 2
        assert client.post(entry + "/revisions", json=changed).status_code == 409
        assert client.get(path).json()["avatars"][0]["revision"] == 2
        assert client.get(entry, params={"revision": 1}).json()["label"] == "Original"
        assert client.post(entry + "/revoke", json={"revision": 2, "role": "likeness"}).status_code == 200

        use = {"channel": "short", "territory": "US", "commercial_use": True}
        voice_route = entry + "/revisions/1/voice"
        likeness_route = entry + "/revisions/1/likeness"
        assert client.post(likeness_route + "/authorize", json=use | {"purpose": "select"}).status_code == 403
        receipt = client.post(voice_route + "/authorize", json=use | {"purpose": "select"})
        assert receipt.status_code == 200
        assert receipt.json()["content_hash"] == sha256(data).hexdigest()
        assert "storage_key" not in receipt.json()
        assert storage_key not in receipt.text
        media = client.get(voice_route + "/media", params=use | {"purpose": "retrieve"})
        assert media.status_code == 200
        assert media.headers["cache-control"] == "no-store"
        assert media.content == data
        assert client.post(entry + "/revoke", json={"revision": 2, "role": "voice"}).status_code == 200
        assert client.get(voice_route + "/media", params=use | {"purpose": "retrieve"}).status_code == 403
