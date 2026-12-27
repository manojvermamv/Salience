import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_configured_app
from salience.base.contracts import Actor, GoalSpec, PublishTarget
from salience.base.postgres import PostgresBaseStore
from salience.base.runtime import postgres_runtime
from salience.base.store_memory import InMemoryEvidence
from salience.config import ConfigurationError
from salience.shared.clock import utcnow
from salience.workflows.persistence import CanonicalJobStore
from support.allowed import allow_paying
from support.base_fakes import FakePipeline

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
OWNER = {"Authorization": "Bearer owner-token"}


@pytest.mark.asyncio
async def test_postgres_runtime_runs_an_autonomous_cycle_to_a_terminal_state() -> None:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"base-rt-{uuid4().hex}", display_name="Runtime")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    wid, pid = workspace.workspace_id, program.content_program_id
    evidence = InMemoryEvidence()
    evidence.add(wid, pid, "claim", supporting=1)
    pipeline = FakePipeline(evidence)
    pipeline.register(wid, pid, "n")
    runtime = postgres_runtime(pipeline, DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"))
    assert isinstance(runtime.store, PostgresBaseStore)
    with psycopg.connect(DATABASE_URL) as connection:
        (creative_budget_id,) = connection.execute(
            "INSERT INTO budgets (workspace_id, content_program_id, name, scope, limit_amount) "
            "VALUES (%s, %s, %s, 'creative', 1) RETURNING id::text",
            (wid, pid, f"goal-{uuid4()}"),
        ).fetchone()
    goal = await runtime.store.create_goal(
        GoalSpec(
            workspace_id=wid,
            content_program_id=pid,
            niche="n",
            mode="autonomous",
            publish=PublishTarget(publisher_account_id=str(uuid4()), budget_id=str(uuid4())),
            max_cycle_spend_micros=1,
            creative_budget_id=creative_budget_id,
        )
    )
    await allow_paying(runtime.permissions, goal, utcnow)
    # The orchestrator reads claims through its own evidence port; the fake pipeline shares ours.
    runtime.orchestrator._evidence = evidence
    cycle = await runtime.orchestrator.start_cycle(goal.goal_id, Actor("owner"))
    cycle = await runtime.orchestrator.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute("SELECT state FROM base_cycles WHERE id = %s", (cycle.cycle_id,)).fetchone()
    assert row == ("completed",)


def configure(monkeypatch, runner: str) -> None:
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "owner-token")
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"))
    monkeypatch.setenv("TEMPORAL_TARGET", "127.0.0.1:7233")
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "fixture")
    monkeypatch.setenv("BASE_RUNNER_ENABLED", runner)
    for name in ("SALIENCE_PROJECT_REGISTRY", "SALIENCE_PROJECT_ROOT", "BASE_NOTIFY_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SALIENCE_PARALLEL_AGENT_TEAMS_ENABLED", "false")
    monkeypatch.setenv("V4_LEGACY_DISPATCH_ENABLED", "false")


def test_configured_app_uses_postgres_store(monkeypatch) -> None:
    configure(monkeypatch, "false")
    app = create_configured_app()
    assert isinstance(app.state.base.store, PostgresBaseStore)
    with TestClient(app) as client:
        assert getattr(app.state, "base_runner_task", None) is None
        assert client.get("/v1/base/approvals", headers=OWNER).status_code == 200


def test_runner_task_starts_once_and_is_cancelled_on_shutdown(monkeypatch) -> None:
    configure(monkeypatch, "true")
    app = create_configured_app()
    assert getattr(app.state, "base_runner_task", None) is None
    with TestClient(app):
        task = app.state.base_runner_task
        assert isinstance(task, asyncio.Task) and not task.done()
    assert task.cancelled()


def test_the_configured_app_has_a_studio_only_with_tools(monkeypatch, tmp_path) -> None:
    configure(monkeypatch, "false")
    monkeypatch.delenv("STUDIO_TOOLS", raising=False)
    assert create_configured_app().state.base.studio is None
    # A tool that is not there keeps nobody from the rest of the API, and is told when the tools are asked for.
    monkeypatch.setenv("STUDIO_TOOLS", str(tmp_path / "no-such-tool"))
    monkeypatch.setenv("STUDIO_FILES_DIR", str(tmp_path / "studio"))
    with TestClient(create_configured_app()) as client:
        assert client.get("/v1/base/approvals", headers=OWNER).status_code == 200
        answer = client.get("/v1/base/tools", headers=OWNER)
        assert answer.status_code == 503 and answer.json()["detail"].endswith(".")
        unknown = client.get(f"/v1/base/videos/{uuid4()}", headers=OWNER)
        assert (unknown.status_code, unknown.json()["detail"]) == (404, "Not found.")


def test_the_configured_app_posts_where_its_settings_say(monkeypatch, tmp_path) -> None:
    configure(monkeypatch, "true")
    for name in ("POSTING_PLACES", "OWN_PAGE_DIR", "OWN_PAGE_ADDRESS"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(create_configured_app()) as client:
        assert client.get("/v1/base/places", headers=OWNER).json() == []
        assert client.get("/watch").status_code == 404
    monkeypatch.setenv("POSTING_PLACES", "own-page")
    monkeypatch.setenv("OWN_PAGE_DIR", str(tmp_path / "page"))
    app = create_configured_app()
    with TestClient(app) as client:
        (own,) = client.get("/v1/base/places", headers=OWNER).json()
        assert (own["place_id"], own["works"], own["account"]) == (
            "own-page", True, "Your own page on this computer"
        )
        assert client.get("/watch").status_code == 200
        posting = app.state.posting_task
        assert isinstance(posting, asyncio.Task) and not posting.done()
    assert posting.cancelled()


def test_a_place_that_is_not_known_stops_the_start(monkeypatch, tmp_path) -> None:
    configure(monkeypatch, "false")
    monkeypatch.setenv("POSTING_PLACES", "own-page,carrier-pigeon")
    monkeypatch.setenv("OWN_PAGE_DIR", str(tmp_path / "page"))
    with pytest.raises(ConfigurationError, match="names carrier-pigeon, which is no place that can be used here"):
        create_configured_app()


def test_what_the_base_tells_the_log_can_be_seen(monkeypatch) -> None:
    import logging

    from salience.api.app import _show_the_base_in_the_log

    base_log = logging.getLogger("salience.base")
    monkeypatch.setattr(base_log, "handlers", [])
    monkeypatch.setattr(base_log, "propagate", False)
    monkeypatch.setattr(base_log, "level", logging.NOTSET)
    _show_the_base_in_the_log()
    _show_the_base_in_the_log()
    assert len(base_log.handlers) == 1 and base_log.isEnabledFor(logging.INFO)
    base_log.manager._clear_cache()
