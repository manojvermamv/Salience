"""PostgreSQL contracts for program-owned personal avatar evidence."""

from uuid import uuid4

import psycopg
import pytest

from salience.creative import avatar_inventory as avatars


@pytest.fixture
def avatar_seed():
    import os

    url = os.environ["TEST_DATABASE_URL"]
    slug = str(uuid4())
    with psycopg.connect(url) as db:
        workspace, = db.execute(
            "INSERT INTO workspaces (slug, display_name) VALUES (%s, 'Avatar test') RETURNING id",
            (slug,),
        ).fetchone()
        program, other = [
            db.execute(
                """INSERT INTO content_programs (workspace_id, slug, name, niche)
                   VALUES (%s, %s, 'Avatar test', 'Avatar test') RETURNING id""",
                (workspace, name),
            ).fetchone()[0]
            for name in ("main", "other")
        ]
        actor, = db.execute(
            """INSERT INTO identity_subjects (workspace_id, issuer, subject, expires_at)
               VALUES (%s, 'https://fixture.local', %s, now() + interval '1 day') RETURNING id""",
            (workspace, slug),
        ).fetchone()
        for scope in ("avatars:read", "avatars:write"):
            db.execute(
                """INSERT INTO permission_grants (workspace_id, principal_type, principal_id, scope, expires_at)
                   VALUES (%s, 'identity', %s, %s, now() + interval '1 day')""",
                (workspace, str(actor), scope),
            )

        def role_asset(role, media, owner_program):
            consent, = db.execute(
                """INSERT INTO consent_records (workspace_id, subject_type, subject_id, status,
                   permitted_channels, commercial_use, territories, expires_at)
                   VALUES (%s, %s, %s, 'active', '["short"]', true, '["US"]', now() + interval '1 day')
                   RETURNING id""",
                (workspace, role, str(uuid4())),
            ).fetchone()
            identity, = db.execute(
                f"""INSERT INTO {role}_identities (workspace_id, identity_key, consent_record_id, status)
                    VALUES (%s, %s, %s, 'active') RETURNING id""",
                (workspace, str(uuid4()), consent),
            ).fetchone()
            asset, = db.execute(
                """INSERT INTO assets (workspace_id, content_program_id, storage_key, content_hash,
                   media_type, byte_size, origin_type, rights_status)
                   VALUES (%s, %s, 'private/fixture', %s, %s, 42, 'recorded', 'cleared') RETURNING id""",
                (workspace, owner_program, uuid4().hex + uuid4().hex, media),
            ).fetchone()
            return avatars.AvatarRoleAsset(str(asset), str(identity)), consent

        likeness, likeness_consent = role_asset("likeness", "image/png", program)
        voice, _ = role_asset("voice", "audio/wav", program)
        foreign, _ = role_asset("likeness", "image/png", other)
    return url, (workspace, program, actor), other, likeness, voice, foreign, likeness_consent


def _bind_owner(url, scope):
    with psycopg.connect(url) as db:
        db.execute(
            "INSERT INTO avatar_program_owners (workspace_id, program_id, actor_id) VALUES (%s, %s, %s)",
            scope,
        )


def _use(inventory, scope, revision, role, **changes):
    return inventory.authorize_use(
        *scope, avatars.AvatarRef(revision.artifact_id, revision.revision), role=role,
        **({"purpose": "select", "channel": "short", "territory": "US", "commercial_use": True,
            "job_id": "fixture-video-v3"} | changes),
    )


def test_workspace_grant_cannot_bootstrap_or_transfer_program_ownership(avatar_seed):
    url, scope, other, likeness, *_ = avatar_seed
    inventory = avatars.AvatarInventory(url)
    with pytest.raises(avatars.AvatarDenied):
        inventory.create(*scope, label="Avatar", likeness=likeness)
    _bind_owner(url, scope)
    with pytest.raises(avatars.AvatarDenied):
        inventory.list(scope[0], other, scope[2])
    with psycopg.connect(url) as db:
        db.execute("UPDATE avatar_program_owners SET active=false WHERE program_id=%s", (scope[1],))
    with pytest.raises(avatars.AvatarDenied):
        inventory.list(*scope)


def test_revisions_are_scoped_immutable_and_compare_and_swap(avatar_seed):
    url, scope, other, likeness, voice, foreign, _ = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    _bind_owner(url, (scope[0], other, scope[2]))
    with pytest.raises(avatars.AvatarDenied):
        inventory.create(*scope, label="Foreign asset", likeness=foreign)
    first = inventory.create(*scope, label="Original", likeness=likeness, voice=voice)
    second = inventory.revise(*scope, first.artifact_id, expected_revision=1, label="Voice only", voice=voice)
    assert second.revision == 2
    assert inventory.list(*scope) == [second]
    assert inventory.inspect(*scope, first.artifact_id, 1) == first
    with pytest.raises(avatars.AvatarConflict):
        inventory.revise(*scope, first.artifact_id, expected_revision=1, label="Stale", voice=voice)
    with pytest.raises(avatars.AvatarDenied):
        inventory.inspect(scope[0], other, scope[2], first.artifact_id, 1)
    with psycopg.connect(url) as db, pytest.raises(psycopg.errors.RaiseException):
        db.execute("UPDATE avatar_inventory_revisions SET label='Mutable' WHERE artifact_id=%s", (first.artifact_id,))


def test_revoking_one_role_preserves_history_and_blocks_all_its_revisions(avatar_seed):
    url, scope, _, likeness, voice, _, _ = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    first = inventory.create(*scope, label="Original", likeness=likeness, voice=voice)
    second = inventory.revise(
        *scope, first.artifact_id, expected_revision=1, label="Second", likeness=likeness, voice=voice,
    )
    assert _use(inventory, scope, first, "likeness").identity_id == likeness.identity_id
    inventory.revoke(*scope, first.artifact_id, role="likeness", revision=2)
    for revision in (first, second):
        with pytest.raises(avatars.AvatarDenied):
            _use(inventory, scope, revision, "likeness")
        assert _use(inventory, scope, revision, "voice").identity_id == voice.identity_id
    retained = inventory.inspect(*scope, first.artifact_id, 1)
    assert retained.likeness == likeness
    assert retained.revoked_roles == ("likeness",)


def test_each_use_rechecks_consent_and_asset_restrictions_and_audits_decisions(avatar_seed):
    url, scope, _, likeness, voice, _, consent = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    entry = inventory.create(*scope, label="Two roles", likeness=likeness, voice=voice)
    with pytest.raises(avatars.AvatarDenied):
        _use(inventory, scope, entry, "likeness", channel="audio")
    assert _use(inventory, scope, entry, "voice").storage_key == "private/fixture"
    with psycopg.connect(url) as db:
        db.execute("UPDATE consent_records SET revoked_at=now() WHERE id=%s", (consent,))
        db.execute(
            """INSERT INTO usage_restrictions (asset_id, restriction_type, document, status)
               VALUES (%s, 'territory', '{"prohibited_territories": ["US"]}', 'active')""",
            (voice.asset_id,),
        )
    for role in ("likeness", "voice"):
        with pytest.raises(avatars.AvatarDenied):
            _use(inventory, scope, entry, role, purpose="retrieve")
    with psycopg.connect(url) as db:
        decisions = db.execute(
            """SELECT action, outcome FROM audit_events
               WHERE resource_type='avatar_inventory' AND resource_id=%s ORDER BY created_at""",
            (entry.artifact_id,),
        ).fetchall()
    assert decisions == [
        ("create", "allow"), ("select", "deny"), ("select", "allow"),
        ("retrieve", "deny"), ("retrieve", "deny"),
    ]


def test_selection_waits_for_concurrent_consent_change_and_denies_after_commit(avatar_seed):
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic, sleep

    url, scope, _, likeness, _, _, consent = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    entry = inventory.create(*scope, label="Race fixture", likeness=likeness)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(url) as db, psycopg.connect(url, autocommit=True) as observer:
            db.execute("UPDATE consent_records SET revoked_at=now() WHERE id=%s", (consent,))
            blocking_pid = db.info.backend_pid
            pending = pool.submit(_use, inventory, scope, entry, "likeness", purpose="generate")
            deadline = monotonic() + 3
            while monotonic() < deadline and not pending.done():
                blocked, = observer.execute(
                    """SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                       WHERE datname=current_database() AND %s = ANY(pg_blocking_pids(pid)))""",
                    (blocking_pid,),
                ).fetchone()
                if blocked:
                    break
                sleep(0.02)
            else:
                pytest.fail("authorization did not wait for the consent transaction")
        with pytest.raises(avatars.AvatarDenied):
            pending.result(timeout=5)


def test_exact_role_asset_digest_is_bound_to_the_revision(avatar_seed):
    url, scope, _, likeness, _, _, _ = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    entry = inventory.create(*scope, label="Pinned fixture", likeness=likeness)
    original = _use(inventory, scope, entry, "likeness")
    with psycopg.connect(url) as db:
        db.execute(
            "UPDATE assets SET content_hash=%s WHERE id=%s",
            ("e" * 64, likeness.asset_id),
        )
    with pytest.raises(avatars.AvatarDenied):
        _use(inventory, scope, entry, "likeness")
    new = inventory.revise(*scope, entry.artifact_id, expected_revision=1, label="Second", likeness=likeness)
    assert _use(inventory, scope, new, "likeness").content_hash == "e" * 64
    assert original.content_hash != "e" * 64


def test_audio_output_cannot_authorize_likeness_even_if_consent_lists_audio(avatar_seed):
    url, scope, _, likeness, _, _, consent = avatar_seed
    inventory = avatars.AvatarInventory(url)
    _bind_owner(url, scope)
    entry = inventory.create(*scope, label="Audio fixture", likeness=likeness)
    with psycopg.connect(url) as db:
        db.execute(
            """UPDATE consent_records SET permitted_channels='["short", "audio"]' WHERE id=%s""",
            (consent,),
        )
    with pytest.raises(avatars.AvatarDenied):
        _use(inventory, scope, entry, "likeness", channel="audio")


def test_owner_lock_is_explicitly_scoped_and_not_publicly_executable(avatar_seed):
    url, scope, other, *_ = avatar_seed
    _bind_owner(url, scope)
    with psycopg.connect(url) as db:
        lock = "SELECT expires_at FROM public.avatar_lock_program_owner(%s,%s,%s)"
        assert db.execute(lock, scope).fetchone() is not None
        assert db.execute(lock, (scope[0], other, scope[2])).fetchone() is None
        publicly_executable, = db.execute(
            """SELECT EXISTS(
                   SELECT 1 FROM pg_proc AS proc CROSS JOIN LATERAL aclexplode(proc.proacl) AS acl
                   WHERE proc.oid='public.avatar_lock_program_owner(uuid,uuid,uuid)'::regprocedure
                       AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
               )""",
        ).fetchone()
        assert not publicly_executable
