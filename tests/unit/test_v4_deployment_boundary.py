import pytest

from salience.api.app import create_configured_app
from salience.cycles import publication_recovery_compatibility as compatibility
from salience.workflows import worker
from salience.workflows.worker import run_worker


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
    assert calls == [(production_rollback_environment, compatibility.ROLLBACK_MIGRATION_HEAD_V12)]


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
