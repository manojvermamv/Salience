from pathlib import Path

import pytest

from salience.api.app import create_configured_app
from salience.cycles import p1_recovery_rollback as rollback
from salience.cycles import publication_recovery_compatibility as compatibility
from salience.workflows import worker
from salience.workflows.worker import run_worker


ROOT = Path(__file__).parents[2]
ROLLBACK_WORKSPACE = "00000000-0000-0000-0000-000000000068"


def test_unqualified_production_and_multitenancy_fail_startup(monkeypatch):
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "production")
    with pytest.raises(ValueError, match="not qualified"):
        create_configured_app()
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "p0")
    monkeypatch.setenv("SALIENCE_TENANCY", "shared")
    with pytest.raises(ValueError, match="single-workspace"):
        create_configured_app()
    monkeypatch.setenv("SALIENCE_TENANCY", "single-workspace")
    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "true")
    with pytest.raises(ValueError, match="disabled effects"):
        create_configured_app()


@pytest.mark.asyncio
async def test_p0_cannot_start_an_effect_worker(monkeypatch):
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "p0")
    with pytest.raises(ValueError, match="does not authorize"):
        await run_worker()


@pytest.fixture
def production_rollback_environment(monkeypatch):
    database_url = "postgresql://rollback.invalid/salience"
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "production")
    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "false")
    monkeypatch.setenv("SALIENCE_PUBLICATION_WORKER_START_MODE", "rollback-restart-v2")
    monkeypatch.setenv("DATABASE_URL", database_url)

    def unexpected_startup(*args, **kwargs):
        pytest.fail("rollback must exit before starting Temporal or a provider")

    monkeypatch.setattr(worker.Client, "connect", unexpected_startup)
    monkeypatch.setattr(worker, "HttpMockEffectProvider", unexpected_startup)
    return database_url


@pytest.mark.asyncio
async def test_production_rollback_verifies_exact_inventory_before_clean_exit(
    monkeypatch, production_rollback_environment,
):
    calls = []

    def verify(database_url, *, required_rollback_head):
        calls.append((database_url, required_rollback_head))

    monkeypatch.setattr(compatibility, "require_publication_worker_compatibility_from_environment", verify)
    assert await run_worker() is None
    assert calls == [(production_rollback_environment, "0067_base_contract")]


def _v14_rollback_gate(monkeypatch, tmp_path, *, database_head, extra_migrations=()):
    """Run the real in-process v14 head checks; only lock authentication is stubbed."""
    lock = compatibility.PublicationWorkerLaunchLockV2(
        schema_version="salience.publication-worker-launch-lock.v2",
        launcher_sha256="0" * 64,
        interpreter_path="/usr/local/bin/python",
        interpreter_sha256="0" * 64,
        runtime_root="/usr/local/lib/python3.13/site-packages",
        workers={
            "deployable": compatibility.PublicationWorkerEntrypoint("salience.workflows.worker", ()),
            "legacy-fixture": compatibility.PublicationWorkerEntrypoint("salience.cycles.legacy_runtime", ()),
        },
        pin=compatibility.PublicationWorkerPin(
            schema_version="salience.publication-worker-pin.v1",
            application_commit="1" * 40,
            eligible_anchor=compatibility.ELIGIBLE_PUBLICATION_WORKER_ANCHOR,
            artifact_path=compatibility.RETAINED_PUBLICATION_WHEEL,
            artifact_sha256="0" * 64,
            distribution_record_path="/usr/local/lib/python3.13/site-packages/salience.dist-info/RECORD",
            distribution_record_sha256="0" * 64,
            source_manifest_sha256="0" * 64,
            source_files=(),
            runtime_imports=(),
        ),
        production=compatibility.ProductionWorkerLockPayloadV2(
            schema_version="salience.p1-production-worker-launch.v2",
            migration_head="0067_base_contract",
            rollback_verifier_abi=compatibility.ROLLBACK_VERIFIER_ABI_V14,
            qualification="development-only",
            workflow_allowlist=(),
            activity_allowlist=(),
            route_bundle={},
        ),
    )
    raw = compatibility._canonical_lock_bytes(lock)
    lock_path = tmp_path / "publication-worker-launch-lock.json"
    lock_path.write_bytes(raw)
    authenticated_files = {
        path.relative_to(ROOT).as_posix(): path.read_bytes()
        for path in sorted((ROOT / "migrations/versions").glob("[0-9][0-9][0-9][0-9]_*.py"))
    }
    for revision, down_revision in extra_migrations:
        authenticated_files[f"migrations/versions/{revision}.py"] = (
            f"revision = {revision!r}\ndown_revision = {down_revision!r}\n".encode()
        )
    monkeypatch.setattr(compatibility, "PUBLICATION_WORKER_LOCK_PATH", str(lock_path))
    monkeypatch.setattr(compatibility, "_validate_lock_and_pin", lambda _lock, _digest: authenticated_files)
    monkeypatch.setattr(compatibility, "_database_revision", lambda _url: database_head)
    monkeypatch.setenv(compatibility.PUBLICATION_WORKER_LAUNCH_LOCK_ENV, str(lock_path))
    monkeypatch.setenv(compatibility.PUBLICATION_WORKER_LAUNCH_LOCK_SHA256_ENV, "0" * 64)
    monkeypatch.setenv(compatibility.PUBLICATION_ROLLBACK_WORKSPACE_ENV, ROLLBACK_WORKSPACE)
    reads = []
    monkeypatch.setattr(
        rollback,
        "read_p1_recovery_rollback_inventory_v14",
        lambda database_url, *, workspace_id: reads.append((database_url, str(workspace_id))),
    )
    return reads


@pytest.mark.asyncio
@pytest.mark.parametrize("database_head", ["0068_base_safety", "0069_base_studio", "0070_base_posts", "0071_base_steady", "0072_base_delivery", "0073_base_talk", "0074_base_channel"])
async def test_production_rollback_accepts_base_only_database_head_as_v14(
    monkeypatch, tmp_path, production_rollback_environment, database_head,
):
    reads = _v14_rollback_gate(monkeypatch, tmp_path, database_head=database_head)

    assert await run_worker() is None

    assert reads == [(production_rollback_environment, ROLLBACK_WORKSPACE)]


@pytest.mark.asyncio
@pytest.mark.parametrize("pinned", [True, False], ids=["pinned-non-base", "unknown-head"])
async def test_production_rollback_refuses_non_base_migration_after_the_last_base_only_one(
    monkeypatch, tmp_path, production_rollback_environment, pinned,
):
    extra = (("0075_publication_change", "0074_base_channel"),) if pinned else ()
    reads = _v14_rollback_gate(
        monkeypatch, tmp_path, database_head="0075_publication_change", extra_migrations=extra,
    )

    with pytest.raises(compatibility.PublicationWorkerCompatibilityError, match="exact pinned migration head"):
        await run_worker()

    assert reads == []


@pytest.mark.asyncio
async def test_production_rollback_propagates_compatibility_failure(monkeypatch, production_rollback_environment):
    def verify(*args, **kwargs):
        raise compatibility.PublicationWorkerCompatibilityError("rollback inventory unavailable")

    monkeypatch.setattr(compatibility, "require_publication_worker_compatibility_from_environment", verify)
    with pytest.raises(compatibility.PublicationWorkerCompatibilityError, match="rollback inventory unavailable"):
        await run_worker()


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "value"), [
    ("SALIENCE_EFFECTS_ENABLED", None),
    ("SALIENCE_EFFECTS_ENABLED", "true"),
    ("SALIENCE_PUBLICATION_WORKER_START_MODE", None),
    ("SALIENCE_PUBLICATION_WORKER_START_MODE", "rollback-restart"),
])
async def test_production_worker_requires_explicit_bounded_rollback_mode(
    monkeypatch, production_rollback_environment, key, value,
):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)

    def unexpected_verification(*args, **kwargs):
        pytest.fail("unqualified production startup reached the rollback verifier")

    monkeypatch.setattr(
        compatibility, "require_publication_worker_compatibility_from_environment", unexpected_verification,
    )
    with pytest.raises((ValueError, PermissionError)):
        await run_worker()
