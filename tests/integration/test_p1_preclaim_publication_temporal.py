"""Drive a same-run renewal through Temporal, PostgreSQL, and a recording publisher."""

import asyncio
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowFailureError
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.worker import Replayer, Worker

from salience.cycles import p1_recovery_rollback as rollback
from salience.cycles import production_recovery as recovery
from salience.governance.cost_repository import CostReservationRepository
from salience.publication.repository import PublicationRepository, _fingerprint
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.publication import (
    GovernedPublicationWorkflow,
    PublicationActivities,
    PublicationWorkflowRequest,
    PublicationWorkflowResult,
    PublicationWorkflowState,
    _fixture_lease,
)
from salience.workflows.publication_deployment import build_rollback_executor
from test_p1_preclaim_resume_dispatch import _operator_resume
from test_p1_production_policy_revocation import accounting, cycles, policy
from test_p1_production_recovery import _rollback_v2_readbacks, _task9_set_stop_scope
from test_p1_production_recovery_case_opening import opening_database, seed_opening_source
from test_v4_migrations import _migration


def _rehearse_populated_rollback_handoff(database, inventory, route_authority, temporal_readback, tmp_path):
    source = Path(__file__).resolve().parents[2] / "scripts/launch-v4-publication-worker.py"
    spec = spec_from_file_location("salience_launcher_populated_rollback", source)
    launcher = module_from_spec(spec)
    spec.loader.exec_module(launcher)

    # Exercise the isolated worker bootstrap with a bounded stand-in for the prior artifact.
    worker_dir = tmp_path / "salience" / "workflows"
    worker_dir.mkdir(parents=True)
    marker = worker_dir / "rollback-executed"
    (worker_dir / "worker.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "assert os.environ['SALIENCE_EFFECTS_ENABLED'] == 'false'\n"
        "assert os.environ['SALIENCE_DEPLOYMENT_MODE'] == 'production'\n"
        "assert os.environ['SALIENCE_PUBLICATION_WORKER_START_MODE'] == 'rollback-restart-v2'\n"
        "assert 'TEST_DATABASE_URL' not in os.environ\n"
        "marker = Path(__file__).with_name('rollback-executed')\n"
        "if marker.exists():\n"
        "    raise SystemExit(17)\n"
        "marker.write_text(\n"
        "    os.environ['SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID'] + '\\n'\n"
        "    + os.environ['SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256'], encoding='utf-8',\n"
        ")\n",
        encoding="utf-8",
    )
    workspace = inventory.workspace_id
    lock_digest = inventory.route_claims[0].artifact_lock_sha256
    execution = launcher.AuthenticatedDeployableExecution(
        interpreter_path=sys.executable,
        command=(sys.executable, "-I", "-B", "-S", "-c", launcher._WORKER_BOOTSTRAP,
                 str(tmp_path), "salience.workflows.worker"),
        environment={
            "DATABASE_URL": database,
            "SALIENCE_DEPLOYMENT_MODE": "production",
            "SALIENCE_EFFECTS_ENABLED": "false",
            "SALIENCE_PUBLICATION_WORKER_START_MODE": "rollback-restart-v2",
            "SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID": str(workspace),
            "SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256": lock_digest,
        },
        runtime_root=str(tmp_path),
        workspace_id=workspace,
        launch_lock_sha256=lock_digest,
    )
    run_process = build_rollback_executor(workspace_id=workspace, launch_lock_sha256=lock_digest, timeout_seconds=10)
    observations = []

    def verify(scope):
        observed = rollback.verify_p1_recovery_rollback_v12(
            database, workspace_id=scope, route_authority=route_authority, temporal_readback=temporal_readback,
        )
        assert observed.digest == inventory.digest
        assert len(observed.temporal_readbacks) == 1
        observations.append(("verified", observed.readback_digest))
        return observed

    def execute(handoff):
        status = run_process(handoff)
        assert marker.read_text(encoding="utf-8") == f"{workspace}\n{lock_digest}"
        observations.append(("process", status))
        return status

    route_authority.unavailable = True
    with pytest.raises(launcher.LauncherError, match="pre-process rollback v2 readback failed closed"):
        launcher._run_rollback_restart_v2(
            workspace, verifier=verify, deployable_executor=execute, execution=execution,
            migration_head=inventory.migration_head,
        )
    assert observations == []
    assert not marker.exists()
    route_authority.unavailable = False
    assert launcher._run_rollback_restart_v2(
        workspace, verifier=verify, deployable_executor=execute, execution=execution,
        migration_head=inventory.migration_head,
    ) == 0
    initial, process, final = observations
    assert initial[0] == "verified"
    assert process == ("process", 0)
    assert final == initial
    observations.clear()
    with pytest.raises(launcher.LauncherError, match="prior-code process exited with status 17"):
        launcher._run_rollback_restart_v2(
            workspace, verifier=verify, deployable_executor=execute, execution=execution,
            migration_head=inventory.migration_head,
        )
    assert observations == [initial, ("process", 17), final]


@pytest.fixture
def temporal_publication_source(opening_database, monkeypatch, request):
    monkeypatch.setenv("TEST_DATABASE_URL", opening_database)
    accounting_state = request.getfixturevalue("accounting")

    def seed(workflow_id, run_id, *, issue_initial_permit=True):
        case, authority, opening_fields = seed_opening_source(
            accounting_state, opening_database, "preclaim_live",
            workflow_id=workflow_id, workflow_run_id=run_id, issue_initial_permit=issue_initial_permit,
        )
        permit_request = case["request"]
        binding = permit_request.publication_binding
        attempt_key = f"{permit_request.idempotency_key}:attempt:1"
        with psycopg.connect(opening_database) as connection:
            # Match the fixture's prebound attempt to the ordinary
            # idempotent authorization activity.
            connection.execute("SET LOCAL session_replication_role=replica")
            connection.execute(
                "UPDATE publication_attempts SET request_fingerprint=%s WHERE id=%s",
                (_fingerprint({"publication_plan_id": str(binding.publication_plan_id),
                               "attempt_number": 1, "idempotency_key": attempt_key}),
                 binding.publication_attempt_id),
            )
            connection.execute(
                """UPDATE publisher_connections
                   SET granted_scopes=granted_scopes || '["publish:create"]'::jsonb
                   WHERE publisher_account_id=%s""",
                (permit_request.account_id,),
            )
            connection.execute(
                """UPDATE publisher_capability_profiles
                   SET capability_facts=capability_facts || '{
                     "contract_compatibility":{"publication":"1.0"},
                     "granted_scopes":["effects:write","publish:create"]
                   }'::jsonb
                   WHERE publisher_account_id=%s AND publisher_id=%s""",
                (permit_request.account_id, permit_request.provider_id),
            )
            connection.execute("SET LOCAL session_replication_role=origin")
            asset_id = connection.execute(
                """INSERT INTO assets(workspace_id,content_program_id,storage_key,content_hash,
                                      media_type,byte_size,origin_type)
                   VALUES(%s,%s,%s,%s,'video/mp4',1,'fixture') RETURNING id""",
                (permit_request.workspace_id, permit_request.program_id,
                 f"fixture/{binding.publication_request_id}.mp4", permit_request.artifact_sha256),
            ).fetchone()[0]
            license_id = connection.execute(
                """INSERT INTO asset_licenses(asset_id,license_type,commercial_use,terms,status)
                   VALUES(%s,'fixture',true,'{"permitted_channels":["p1-local"],"territories":["US"]}',
                          'active') RETURNING id""",
                (asset_id,),
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO asset_rights_links(asset_id,link_key,asset_license_id)
                   VALUES(%s,'fixture-license',%s)""",
                (asset_id, license_id),
            )
            connection.execute(
                """INSERT INTO distribution_package_assets(distribution_package_id,asset_id,asset_role)
                   SELECT distribution_package_id,%s,'video' FROM ready_to_publish_packages WHERE id=%s""",
                (asset_id, case["publication_rows"]["ready_package_id"]),
            )
        return case, authority, opening_fields

    return seed


class _RecordingPublisher:
    def __init__(self, publisher_id):
        self.capabilities = SimpleNamespace(publisher_id=publisher_id, version="1")
        self.prepared = []
        self.submitted = []
        self.remote_id = f"local-recorded-{uuid4()}"

    async def prepare_delivery(self, request, delivery_url):
        self.prepared.append(request.idempotency_key)

    def _receipt(self, state):
        return SimpleNamespace(
            publisher_id=self.capabilities.publisher_id, remote_id=self.remote_id,
            state=state, safe_metadata_hash="c" * 64, remote_url=None,
        )

    async def submit(self, request, credential_lease):
        self.submitted.append(request.idempotency_key)
        return self._receipt("accepted")

    async def status(self, remote_id):
        assert remote_id == self.remote_id
        return self._receipt("published")

    async def reconcile(self, idempotency_key):
        raise AssertionError("a successfully acknowledged submit should not reconcile")


class _LostRenewalReply:
    def __init__(self, dispatch, *, reply_behavior):
        self.dispatch = dispatch
        self.reply_behavior = reply_behavior
        self.loop = asyncio.get_running_loop()
        self.waiting = asyncio.Event()
        self.issued_results = []

    def __getattr__(self, name):
        return getattr(self.dispatch, name)

    def issue_preclaim_resume_permit(self, request, *, predecessor_permit_id):
        result = self.dispatch.issue_preclaim_resume_permit(
            request, predecessor_permit_id=predecessor_permit_id,
        )
        if result is None:
            self.loop.call_soon_threadsafe(self.waiting.set)
        else:
            self.issued_results.append(result)
            if self.reply_behavior == "revoke" and len(self.issued_results) == 1:
                with psycopg.connect(self.dispatch.database_url) as connection:
                    connection.execute(
                        "UPDATE policy_versions SET status='revoked' WHERE id=%s",
                        (request.policy_version_id,),
                    )
            if self.reply_behavior == "drop_all" or len(self.issued_results) == 1:
                raise RuntimeError("local simulation of a reply lost after the permit transaction")
        return result


class _PreboundPublicationActivities(PublicationActivities):
    """Use a prebound production request and expire only its fixture predecessor."""

    def __init__(self, state, case, *, expiry_stage=None, budget_override=None):
        super().__init__(state)
        self.case = case
        self.expiry_stage = expiry_stage
        self.budget_override = budget_override

    @activity.defn(name="salience.publication.request")
    async def request(self, workflow_request):
        original = self.case["request"]
        binding = original.publication_binding
        request = await self._state.repository.load_request(str(binding.publication_request_id))
        workflow_request = PublicationWorkflowRequest(
            workspace_id=request.workspace_id, content_program_id=request.content_program_id,
            ready_package_id=request.ready_package_id, publisher_account_id=request.publisher_account_id,
            publication_approval_request_id=request.publication_approval_request_id,
            budget_id=self.budget_override or str(original.budget_id), idempotency_key=request.idempotency_key,
            platform=request.platform, destination=request.destination, locale=request.locale,
            territory=request.territory, visibility=request.visibility,
            capability_profile_version=request.capability_profile_version,
        )
        return await super().request(workflow_request)

    @activity.defn(name="salience.publication.delivery")
    async def delivery(self, payload: dict) -> dict:
        await self._expire_initial_permit_at(payload, "delivery")
        return await super().delivery(payload)

    @activity.defn(name="salience.publication.submit_or_reconcile")
    async def submit_or_reconcile(self, payload: dict) -> dict:
        await self._expire_initial_permit_at(payload, "claim")
        return await super().submit_or_reconcile(payload)

    async def _expire_initial_permit_at(self, payload, stage):
        if stage == self.expiry_stage and payload["production_permit_id"] == str(self.case["opening_permit_id"]):
            await asyncio.to_thread(self._expire_predecessor)

    def _expire_predecessor(self):
        with psycopg.connect(self.case["database"]) as connection:
            connection.execute("SET LOCAL session_replication_role=replica")
            connection.execute(
                """UPDATE v4_production_effect_permits
                   SET expires_at=least(expires_at,clock_timestamp())
                   WHERE permit_id=%s""",
                (self.case["opening_permit_id"],),
            )

    @property
    def activities(self):
        return [self.request, self.authorize, self.delivery, self.submit_or_reconcile,
                self.await_publication, self.complete, self.denied, self.cancel, self.dead_letter]


class _LostReceiptReplyRepository(PublicationRepository):
    def __init__(self, database, *, lose_reply, revoke_policy_id=None):
        super().__init__(database)
        self.lose_reply = lose_reply
        self.revoke_policy_id = revoke_policy_id

    async def record_remote_receipt(self, **kwargs):
        receipt = await super().record_remote_receipt(**kwargs)
        if self.lose_reply:
            self.lose_reply = False
            raise RuntimeError("fixture lost the reply after PostgreSQL committed the receipt")
        return receipt

    async def load_remote_receipt(self, **kwargs):
        receipt = await super().load_remote_receipt(**kwargs)
        if self.revoke_policy_id is not None:
            await asyncio.to_thread(self._revoke_policy)
        return receipt

    def _revoke_policy(self):
        with self._connect() as connection:
            connection.execute("UPDATE policy_versions SET status='revoked' WHERE id=%s", (self.revoke_policy_id,))


class _LostReceiptReplyActivities(_PreboundPublicationActivities):
    def __init__(self, state, case, *, boundary):
        super().__init__(state, case)
        self.boundary = boundary
        self.submit_attempts = []

    @activity.defn(name="salience.publication.submit_or_reconcile")
    async def submit_or_reconcile(self, payload: dict) -> dict:
        self.submit_attempts.append(activity.info().workflow_run_id)
        first_attempt = len(self.submit_attempts) == 1
        if not first_attempt and self.boundary == "mismatched_receipt":
            payload = {**payload, "remote_receipt_id": str(uuid4()), "remote_id": "wrong-remote"}
        if not first_attempt and self.boundary == "mismatched_permit":
            payload = {**payload, "production_permit_id": str(uuid4())}
        result = await super().submit_or_reconcile(payload)
        if first_attempt and self.boundary not in {"receipt_commit", "revoked_during_read"}:
            if self.boundary == "expired_permit":
                await asyncio.to_thread(self._expire_predecessor)
            raise RuntimeError("fixture lost the reply after publication acceptance")
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", [
    "receipt_commit", "activity_reply", "expired_permit", "mismatched_receipt",
    "mismatched_permit", "revoked_during_read",
])
async def test_committed_publication_receipt_replays_in_original_temporal_run(
    temporal_publication_source, boundary,
):
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"publication-receipt-replay-{uuid4()}"
    handle = await client.start_workflow(
        GovernedPublicationWorkflow.run,
        PublicationWorkflowRequest(scheduled_publication_schedule_id="prebound-fixture"),
        id=queue, task_queue=queue,
    )
    case, _, _ = await asyncio.to_thread(
        temporal_publication_source, handle.id, handle.first_execution_run_id,
    )
    original = case["request"]
    binding = original.publication_binding
    provider = _RecordingPublisher(original.provider_id)
    lease_requests = []

    def resolve_lease(request):
        lease_requests.append(request.idempotency_key)
        return _fixture_lease()

    state = PublicationWorkflowState(
        store=CanonicalJobStore(case["database"]),
        repository=_LostReceiptReplyRepository(
            case["database"], lose_reply=boundary in {"receipt_commit", "revoked_during_read"},
            revoke_policy_id=original.policy_version_id if boundary == "revoked_during_read" else None,
        ),
        cost_repository=CostReservationRepository(case["database"]),
        publisher_adapters={original.provider_id: provider},
        credential_lease_factory=resolve_lease,
        production_dispatch=case["dispatch"],
        production_permit_request_factory=lambda _approval, _publication: original,
    )
    stages = _LostReceiptReplyActivities(state, case, boundary=boundary)
    held = boundary not in {"receipt_commit", "activity_reply"}
    async with Worker(
        client, task_queue=queue, workflows=[GovernedPublicationWorkflow], activities=stages.activities,
    ):
        if held:
            with pytest.raises(WorkflowFailureError) as failure:
                await asyncio.wait_for(handle.result(), 15)
            assert isinstance(failure.value.cause, ActivityError)
            assert isinstance(failure.value.cause.cause, ApplicationError)
            assert failure.value.cause.cause.type == "ProductionPublicationLiabilityHeld"
        else:
            result = await asyncio.wait_for(handle.result(), 15)
            assert result.publication_state == "published"
            assert result.job_id == str(binding.job_id)
            assert result.publication_attempt_id == str(binding.publication_attempt_id)

    assert stages.submit_attempts == [handle.first_execution_run_id] * 2
    assert provider.prepared == provider.submitted == lease_requests == [original.idempotency_key]
    with psycopg.connect(case["database"]) as connection:
        assert connection.execute(
            "SELECT permit_id FROM v4_production_effect_permit_claims WHERE operation_id=%s",
            (original.operation_id,),
        ).fetchall() == [(case["opening_permit_id"],)]
        assert connection.execute(
            "SELECT publisher_id,remote_id,state FROM remote_publication_receipts WHERE publication_attempt_id=%s",
            (binding.publication_attempt_id,),
        ).fetchall() == [(original.provider_id, provider.remote_id, "accepted")]
        projected = boundary != "revoked_during_read"
        assert connection.execute(
            "SELECT count(*) FROM publication_status_events WHERE publication_attempt_id=%s AND source='submission'",
            (binding.publication_attempt_id,),
        ).fetchone() == (int(projected),)
        assert connection.execute(
            "SELECT status,provider_reference FROM external_effects WHERE id=%s",
            (binding.external_effect_id,),
        ).fetchone() == (("completed", provider.remote_id) if projected else ("submitting", None))
        assert connection.execute(
            "SELECT count(*) FROM job_checkpoints WHERE job_id=%s AND state='publication.accepted'",
            (binding.job_id,),
        ).fetchone() == (int(projected),)
        assert connection.execute(
            "SELECT count(*) FROM provenance_records WHERE job_id=%s AND origin_type='mock_provider'",
            (binding.job_id,),
        ).fetchone() == (int(projected),)
        assert connection.execute(
            "SELECT status FROM budget_reservations WHERE id=%s",
            (original.budget_reservation_id,),
        ).fetchone() == ("reserved" if held else "settled",)
        if held:
            assert connection.execute(
                """SELECT payload->>'remote_id' FROM v4_cycle_events
                   WHERE cycle_id=%s AND kind='production_publication_liability_held'""",
                (original.cycle_id,),
            ).fetchall() == [(provider.remote_id,)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expiry_stage", "reply_behavior", "expected_replies"),
    [
        pytest.param("delivery", "drop_first", 2, id="expired-before-delivery"),
        pytest.param("claim", "drop_first", 2, id="expired-before-claim"),
        pytest.param("delivery", "drop_all", 3, id="all-renewal-replies-lost"),
        pytest.param("delivery", "revoke", 1, id="policy-revoked-after-lost-reply"),
    ],
)
async def test_committed_operator_resume_survives_lost_reply_in_same_publication_run(
    temporal_publication_source, expiry_stage, reply_behavior, expected_replies,
):
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"preclaim-postgres-{uuid4()}"
    handle = await client.start_workflow(
        GovernedPublicationWorkflow.run,
        PublicationWorkflowRequest(scheduled_publication_schedule_id="prebound-fixture"),
        id=queue, task_queue=queue,
    )
    case, authority, opening_fields = await asyncio.to_thread(
        temporal_publication_source, handle.id, handle.first_execution_run_id,
    )
    original = case["request"]
    binding = original.publication_binding
    provider = _RecordingPublisher(original.provider_id)
    dispatch = _LostRenewalReply(case["dispatch"], reply_behavior=reply_behavior)
    state = PublicationWorkflowState(
        store=CanonicalJobStore(case["database"]), repository=PublicationRepository(case["database"]),
        cost_repository=CostReservationRepository(case["database"]),
        publisher_adapters={original.provider_id: provider},
        credential_lease_factory=lambda _request: _fixture_lease(),
        production_dispatch=dispatch,
        production_permit_request_factory=lambda _approval, _publication: original,
        preclaim_resume_delivery_profiles=frozenset({(original.provider_id, "1", 1)}),
    )
    stages = _PreboundPublicationActivities(state, case, expiry_stage=expiry_stage)

    async def wait_for_review_timer():
        while True:
            history = await handle.fetch_history()
            if any(event.HasField("timer_started_event_attributes") for event in history.events):
                return
            await asyncio.sleep(0.05)

    worker_options = dict(
        task_queue=queue, workflows=[GovernedPublicationWorkflow], activities=stages.activities,
        sticky_queue_schedule_to_start_timeout=timedelta(seconds=1),
    )
    async with Worker(client, **worker_options):
        terminal = asyncio.create_task(handle.result())
        waiting = asyncio.create_task(dispatch.waiting.wait())
        try:
            await asyncio.wait({terminal, waiting}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            assert not terminal.done(), f"workflow terminated before waiting for review: {terminal.result()}"
            assert waiting.done(), "workflow did not wait for an exact operator resume"
            await asyncio.wait_for(wait_for_review_timer(), 5)
            assert provider.submitted == []
        finally:
            waiting.cancel()
            terminal.cancel()

    await asyncio.to_thread(_operator_resume, case, authority, opening_fields)
    async with Worker(client, **worker_options):
        try:
            result = await asyncio.wait_for(handle.result(), 20)
        except TimeoutError:
            history = await handle.fetch_history()
            pytest.fail(
                f"publication did not finish after restart. History event types: "
                f"{[event.event_type for event in history.events]}, "
                f"renewal replies: {len(dispatch.issued_results)}, submissions: {len(provider.submitted)}"
            )

    assert result.job_id == str(binding.job_id)
    assert result.publication_attempt_id == str(binding.publication_attempt_id)
    outcome_unknown = reply_behavior != "drop_first"
    if outcome_unknown:
        assert (result.publication_state, result.denial_reason) == (
            "ambiguous_requires_reconciliation", "preclaim_resume_outcome_unknown",
        )
        assert provider.prepared == provider.submitted == []
    else:
        assert result.publication_state == "published", result
        expected_preparations = 1 if expiry_stage == "delivery" else 2
        assert provider.prepared == [original.idempotency_key] * expected_preparations
        assert provider.submitted == [original.idempotency_key]
    assert len(dispatch.issued_results) == expected_replies
    first_reply = dispatch.issued_results[0]
    assert all(reply == first_reply for reply in dispatch.issued_results)
    assert first_reply.generation == 2
    with psycopg.connect(case["database"]) as connection:
        assert connection.execute(
            """SELECT permit_id, generation, request_snapshot->>'workflow_run_id',
                      request_snapshot->>'idempotency_key'
               FROM v4_production_effect_permits WHERE operation_id=%s ORDER BY generation""",
            (original.operation_id,),
        ).fetchall() == [
            (case["opening_permit_id"], 1, handle.first_execution_run_id, original.idempotency_key),
            (first_reply.permit_id, 2, handle.first_execution_run_id, original.idempotency_key),
        ]
        assert connection.execute(
            "SELECT permit_id FROM v4_production_effect_permit_claims WHERE operation_id=%s",
            (original.operation_id,),
        ).fetchall() == ([] if outcome_unknown else [(first_reply.permit_id,)])
        assert connection.execute(
            "SELECT id FROM publication_attempts WHERE publication_plan_id=%s",
            (binding.publication_plan_id,),
        ).fetchall() == [(binding.publication_attempt_id,)]
        assert connection.execute(
            "SELECT id,status FROM budget_reservations WHERE external_effect_id=%s",
            (binding.external_effect_id,),
        ).fetchall() == [(original.budget_reservation_id, "reserved" if outcome_unknown else "settled")]
        if outcome_unknown:
            assert connection.execute(
                """SELECT job.state, effect.status, held.error_type
                   FROM jobs job JOIN external_effects effect ON effect.job_id=job.id
                   JOIN job_dead_letters held ON held.job_id=job.id
                   WHERE job.id=%s AND effect.id=%s""",
                (binding.job_id, binding.external_effect_id),
            ).fetchall() == [("dead_lettered", "planned", "preclaim_resume_outcome_unknown")]
    await Replayer(workflows=[GovernedPublicationWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("funding_problem", "denial_reason"),
    [
        ("unapproved_budget", "production_publication_binding_mismatch"),
        ("expired_reservation", "production_budget_reservation_not_current"),
    ],
)
async def test_original_publication_run_preserves_the_reservation_on_funding_denial(
    temporal_publication_source, funding_problem, denial_reason,
):
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"publication-funding-{uuid4()}"
    handle = await client.start_workflow(
        GovernedPublicationWorkflow.run,
        PublicationWorkflowRequest(scheduled_publication_schedule_id="prebound-fixture"),
        id=queue, task_queue=queue,
    )
    case, _, _ = await asyncio.to_thread(
        temporal_publication_source, handle.id, handle.first_execution_run_id, issue_initial_permit=False,
    )
    original = case["request"]
    provider = _RecordingPublisher(original.provider_id)
    if funding_problem == "expired_reservation":
        with psycopg.connect(case["database"]) as connection:
            connection.execute(
                "UPDATE budget_reservations SET expires_at=clock_timestamp() WHERE id=%s",
                (original.budget_reservation_id,),
            )
    state = PublicationWorkflowState(
        store=CanonicalJobStore(case["database"]), repository=PublicationRepository(case["database"]),
        cost_repository=CostReservationRepository(case["database"]),
        publisher_adapters={original.provider_id: provider},
        production_dispatch=case["dispatch"],
        production_permit_request_factory=lambda _approval, _publication: original,
    )
    stages = _PreboundPublicationActivities(
        state, case, budget_override=str(uuid4()) if funding_problem == "unapproved_budget" else None,
    )
    async with Worker(
        client, task_queue=queue, workflows=[GovernedPublicationWorkflow], activities=stages.activities,
    ):
        result = await asyncio.wait_for(handle.result(), 15)

    assert (result.publication_state, result.denial_reason) == ("denied", denial_reason)
    assert provider.prepared == provider.submitted == []
    with psycopg.connect(case["database"]) as connection:
        assert connection.execute(
            "SELECT id,status FROM budget_reservations WHERE external_effect_id=%s",
            (original.publication_binding.external_effect_id,),
        ).fetchall() == [(original.budget_reservation_id, "reserved")]
        assert connection.execute(
            "SELECT count(*) FROM v4_production_effect_permit_claims WHERE operation_id=%s",
            (original.operation_id,),
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT count(*) FROM v4_production_effect_permits WHERE operation_id=%s",
            (original.operation_id,),
        ).fetchone() == (0,)


@pytest.mark.asyncio
async def test_funded_publication_issues_the_first_permit_through_native_temporal_input(temporal_publication_source):
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"publication-funded-native-{uuid4()}"
    case, _, _ = await asyncio.to_thread(
        temporal_publication_source, queue, "fixture-run-pending", issue_initial_permit=False,
    )
    draft = case["request"]
    binding = draft.publication_binding
    database = case["database"]
    repository = PublicationRepository(database)
    request = await repository.load_request(str(binding.publication_request_id))
    provider = _RecordingPublisher(draft.provider_id)
    handle = await client.start_workflow(
        GovernedPublicationWorkflow.run,
        PublicationWorkflowRequest(
            workspace_id=request.workspace_id, content_program_id=request.content_program_id,
            ready_package_id=request.ready_package_id, publisher_account_id=request.publisher_account_id,
            publication_approval_request_id=request.publication_approval_request_id,
            budget_id=str(draft.budget_id), idempotency_key=request.idempotency_key,
            platform=request.platform, destination=request.destination, locale=request.locale,
            territory=request.territory, visibility=request.visibility,
            capability_profile_version=request.capability_profile_version,
        ),
        id=queue, task_queue=queue,
    )
    original = replace(draft, publication_binding=replace(binding, workflow_run_id=handle.first_execution_run_id))
    with psycopg.connect(database) as connection:
        # Populate the producer's original run binding before the worker polls.
        connection.execute("SET LOCAL session_replication_role=replica")
        connection.execute("UPDATE jobs SET workflow_run_id=%s WHERE id=%s", (handle.first_execution_run_id, binding.job_id))
        connection.execute(
            """UPDATE approval_requests SET request_context=jsonb_set(
                      request_context,'{workflow_run_id}',to_jsonb(%s::text)) WHERE id=%s""",
            (handle.first_execution_run_id, draft.approval_request_id),
        )
        assert connection.execute(
            "SELECT count(*) FROM v4_production_effect_permits WHERE operation_id=%s", (draft.operation_id,),
        ).fetchone() == (0,)
    activities = PublicationActivities(PublicationWorkflowState(
        store=CanonicalJobStore(database), repository=repository,
        cost_repository=CostReservationRepository(database),
        publisher_adapters={draft.provider_id: provider},
        credential_lease_factory=lambda _request: _fixture_lease(),
        production_dispatch=case["dispatch"],
        production_permit_request_factory=lambda _approval, _publication: original,
    ))
    async with Worker(
        client, task_queue=queue, workflows=[GovernedPublicationWorkflow],
        activities=[activities.request, activities.authorize, activities.delivery, activities.submit_or_reconcile,
                    activities.await_publication, activities.complete, activities.denied, activities.cancel,
                    activities.dead_letter],
    ):
        result = await asyncio.wait_for(handle.result(), 20)

    assert result.publication_state == "published"
    assert provider.prepared == provider.submitted == [draft.idempotency_key]
    with psycopg.connect(database) as connection:
        assert connection.execute(
            """SELECT permit.generation,permit.approval_request_id,claim.permit_id=permit.permit_id
               FROM v4_production_effect_permits permit
               JOIN v4_production_effect_permit_claims claim ON claim.permit_id=permit.permit_id
               WHERE permit.operation_id=%s""",
            (draft.operation_id,),
        ).fetchall() == [(1, draft.approval_request_id, True)]
        assert connection.execute(
            "SELECT id,estimated_amount,status FROM budget_reservations WHERE external_effect_id=%s",
            (binding.external_effect_id,),
        ).fetchall() == [(draft.budget_reservation_id, Decimal("0.1"), "settled")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wait_outcome", [None, "timeout", "unknown-closure", "cancel", "lost-reply", "successor-send",
                     "successor-cancel-readback", "successor-expiry-readback", "successor-cancel-unresolved",
                     "successor-cancel-before-dispatch", "successor-real-reply-loss"],
    ids=["default-hold", "original-run-wait", "unknown-closure", "cancel-signal", "lost-hold-reply",
         "successor-send", "successor-cancel-readback", "successor-expiry-readback", "successor-cancel-unresolved",
         "successor-cancel-before-dispatch", "successor-real-reply-loss"],
)
async def test_mock_gateway_can_close_exact_predecessor_after_temporal_claim(
    temporal_publication_source, tmp_path, wait_outcome, monkeypatch,
):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from salience.fixtures.publication_send_barrier import (
        FixturePublicationBarrierScope,
        FixturePublicationSend,
        FixturePublicationSendBarrier,
        verify_fixture_publication_no_effect,
    )

    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"claimed-fixture-gateway-{uuid4()}"
    handle = await client.start_workflow(
        GovernedPublicationWorkflow.run,
        PublicationWorkflowRequest(scheduled_publication_schedule_id="prebound-fixture"),
        id=queue, task_queue=queue,
    )
    case, opening_authority, opening_fields = await asyncio.to_thread(
        temporal_publication_source, handle.id, handle.first_execution_run_id,
    )
    original = case["request"]
    binding = original.publication_binding
    signer = Ed25519PrivateKey.generate()
    scope = FixturePublicationBarrierScope(original.route.environment_id, "default", uuid4())
    path = tmp_path / "mock-acceptance.sqlite"
    gateway = FixturePublicationSendBarrier.create(path, scope=scope, signer=signer)

    class AmbiguousGatewayPublisher(_RecordingPublisher):
        send = None
        reconciled = []

        async def submit(self, request, credential_lease):
            self.submitted.append(request.idempotency_key)
            info = activity.info()
            assert (info.workflow_id, info.workflow_run_id) == (handle.id, handle.first_execution_run_id)
            self.send = await asyncio.to_thread(self._register_send, request.idempotency_key)
            raise RuntimeError("fixture lost the transport before the gateway accepted the send")

        def _register_send(self, key):
            with psycopg.connect(case["database"]) as connection:
                claim, permit, fingerprint, generation = connection.execute(
                    """SELECT claim.claim_id, permit.permit_id,
                              encode(public.digest(permit.request_snapshot::text, 'sha256'), 'hex'),
                              permit.generation
                       FROM v4_production_current_dispatch pointer
                       JOIN v4_production_effect_permits permit
                         ON permit.permit_id = pointer.current_permit_id
                       JOIN v4_production_effect_permit_claims claim
                         ON claim.claim_id = pointer.current_claim_id
                       WHERE pointer.operation_id = %s""", (original.operation_id,),
                ).fetchone()
            send = FixturePublicationSend(
                original.operation_id, fingerprint, original.provider_id, str(original.account_id),
                key, permit, claim, generation,
            )
            gateway.register_predecessor(send)
            return send

        async def reconcile(self, idempotency_key):
            assert self.send.original_key == idempotency_key
            self.reconciled.append(idempotency_key)
            return None

    provider = AmbiguousGatewayPublisher(original.provider_id)
    state = PublicationWorkflowState(
        store=CanonicalJobStore(case["database"]),
        repository=PublicationRepository(case["database"]),
        cost_repository=CostReservationRepository(case["database"]),
        publisher_adapters={original.provider_id: provider},
        credential_lease_factory=lambda _request: _fixture_lease(),
        production_dispatch=case["dispatch"],
        production_permit_request_factory=lambda _approval, _publication: original,
    )
    closure_check = wait_outcome in {"timeout", "unknown-closure"}
    real_successor = wait_outcome == "successor-real-reply-loss"
    if wait_outcome is not None:
        state.fixture_claimed_publication_waits = {
            (original.operation_id, case["opening_permit_id"], 1,
             handle.id, handle.first_execution_run_id): timedelta(seconds=60 if real_successor else 12 if closure_check else 5),
        }
    if closure_check:
        state.fixture_claimed_closure_check_enabled = True
    successor_command = uuid4()
    successor_receipt = str(uuid4())
    successor_calls = []
    successor = wait_outcome is not None and wait_outcome.startswith("successor-")
    cancelled_before_dispatch = wait_outcome == "successor-cancel-before-dispatch"
    successor_unresolved = wait_outcome == "successor-cancel-unresolved" or cancelled_before_dispatch
    if successor:
        loop = asyncio.get_running_loop()
        send_started = asyncio.Event()
        send_interrupted = asyncio.Event()
        release_send = Event()
        state.fixture_claimed_successor_send_scopes = frozenset(state.fixture_claimed_publication_waits)
        sender = None

        def settle_successor(
            command, namespace, workflow_id, run_id, send_allowed, *, expected_operation_id,
            expected_predecessor_permit_id, cancel_requested=False, send_cancelled=None,
        ):
            assert (expected_operation_id, expected_predecessor_permit_id) == (original.operation_id, provider.send.permit_id)
            successor_calls.append((command, namespace, workflow_id, run_id, send_allowed, cancel_requested))
            if real_successor:
                assert sender is not None
                return sender(command, namespace, workflow_id, run_id, send_allowed,
                              expected_operation_id=expected_operation_id,
                              expected_predecessor_permit_id=expected_predecessor_permit_id,
                              cancel_requested=cancel_requested, send_cancelled=send_cancelled)
            if send_allowed and wait_outcome != "successor-send":
                loop.call_soon_threadsafe(send_started.set)
                for _ in range(300):
                    if release_send.wait(0.05):
                        break
                    if send_cancelled is not None and send_cancelled():
                        loop.call_soon_threadsafe(send_interrupted.set)
                        break
                raise RuntimeError("fixture lost the successor activity reply")
            if successor_unresolved:
                return None
            return asdict(PublicationWorkflowResult(
                publication_state="published",
                job_id=str(binding.job_id),
                trace_id="f" * 32,
                publication_request_id=str(binding.publication_request_id),
                publication_plan_id=str(binding.publication_plan_id),
                publication_attempt_id=str(binding.publication_attempt_id),
                remote_receipt_id=successor_receipt,
                publication_id=str(uuid4()),
            ))

        state.fixture_claimed_successor_send = settle_successor
    class ClaimedHoldActivities(_PreboundPublicationActivities):
        attempts = []

        @activity.defn(name="salience.publication.submit_or_reconcile")
        async def submit_or_reconcile(self, payload: dict) -> dict:
            self.attempts.append(activity.info().attempt)
            result = await super().submit_or_reconcile(payload)
            if wait_outcome == "lost-reply" and activity.info().attempt == 2:
                assert result["fixture_claimed_publication_hold"]
                await asyncio.to_thread(self._expire_predecessor)
                raise RuntimeError("fixture lost the activity reply after committing the exact hold")
            return result

    stages = ClaimedHoldActivities(state, case)

    async def retain_closure(proof):
        def authorize(command):
            assert command.proof == proof
            return recovery.ProductionClaimedPublicationClosureAuthorization(
                command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=15),
            )

        opening_authority.authorize_claimed_publication_closure = authorize
        controller = recovery.ProductionRecoveryCaseController(
            recovery.ProductionRecoveryWorkRepository(case["database"]),
            authority=opening_authority, commands=None,
            closure_trust=recovery.ProductionClaimedPublicationClosureTrust(scope, signer.public_key()),
        )
        opened = await asyncio.to_thread(
            controller.open_case, recovery.ProductionRecoveryCaseOpenCommand(**opening_fields),
        )
        stored = await asyncio.to_thread(controller.record_claimed_publication_closure, opened.work_id, proof)
        assert stored.closure_id == proof.closure_id
        return controller, opened

    async def claim_successor(proof):
        from salience.cycles._claimed_publication_successor_send import (
            FixtureClaimedPublicationSuccessorSender, FixtureSuccessorSendAuthorization,
        )

        controller, opened = await retain_closure(proof)
        deadline = await asyncio.to_thread(
            case["dispatch"].fixture_publication_wait_deadline,
            binding.publication_request_id, next(iter(state.fixture_claimed_publication_waits)),
        )
        assert deadline is not None
        expiry = min(deadline, datetime.now(timezone.utc) + timedelta(seconds=30))
        for step, decision in (
            ("stage", recovery.ProductionClaimedPublicationSuccessorStageAuthorization),
            ("issue", recovery.ProductionClaimedPublicationSuccessorIssueAuthorization),
            ("claim", recovery.ProductionClaimedPublicationSuccessorClaimAuthorization),
        ):
            setattr(opening_authority, f"authorize_claimed_publication_successor_{step}",
                    lambda command, decision=decision: decision(command, uuid4(), uuid4(), expiry))
        trust = recovery.ProductionClaimedPublicationClosureTrust(scope, signer.public_key())
        controller = recovery.ProductionRecoveryCaseController(
            recovery.ProductionRecoveryWorkRepository(case["database"]), authority=opening_authority,
            commands=None, closure_trust=trust,
            successor_issue_fixture=recovery.ProductionClaimedPublicationSuccessorIssueFixture(lambda _: True),
            successor_claim_fixture=recovery.ProductionClaimedPublicationSuccessorClaimFixture(
                lambda command: recovery.ProductionClaimedPublicationSuccessorClaimRunAttestation(
                    command, uuid4(), scope.namespace, handle.id, handle.first_execution_run_id,
                    datetime.now(timezone.utc),
                ),
            ),
        )
        command = recovery.ProductionClaimedPublicationSuccessorStageCommand(
            opened.work_id, uuid4(), proof.closure_id, scope.namespace, handle.id, handle.first_execution_run_id,
            opened.resulting_revision, 1, 1, deadline,
        )
        stage = await asyncio.to_thread(controller.stage_claimed_publication_successor, command)
        issue = await asyncio.to_thread(controller.issue_claimed_publication_successor,
                                        recovery.ProductionClaimedPublicationSuccessorIssueCommand(uuid4(), stage))
        claim_command = recovery.ProductionClaimedPublicationSuccessorClaimCommand(successor_command, issue)
        claim = await asyncio.to_thread(controller.claim_claimed_publication_successor, claim_command)
        original_accept = FixturePublicationSendBarrier.accept_successor
        remote = []

        def lose_reply(self, *args, **kwargs):
            remote.append(original_accept(self, *args, **kwargs))
            raise OSError("lost mock acceptance reply")

        monkeypatch.setattr(FixturePublicationSendBarrier, "accept_successor", lose_reply)
        sender = FixtureClaimedPublicationSuccessorSender(
            case["database"], trust, gateway,
            lambda command, prior: prior or FixtureSuccessorSendAuthorization(command, uuid4(), uuid4(), claim.expires_at),
        )
        return sender, remote, claim

    async def close_exact_predecessor():
        proof = await asyncio.to_thread(gateway.close_predecessor, provider.send)
        assert verify_fixture_publication_no_effect(
            proof, scope=scope, expected_send=provider.send, public_key=signer.public_key(),
        ) == proof
        with pytest.raises(PermissionError, match="permanently closed"):
            await asyncio.to_thread(
                FixturePublicationSendBarrier(path, scope=scope, signer=signer).accept_predecessor, provider.send,
            )
        return proof

    worker_options = dict(
        task_queue=queue, workflows=[GovernedPublicationWorkflow], activities=stages.activities,
        sticky_queue_schedule_to_start_timeout=timedelta(seconds=1),
    )
    if wait_outcome is not None:
        async def wait_for_recovery_timer():
            while (description := await handle.describe()).status == WorkflowExecutionStatus.RUNNING:
                events = (await handle.fetch_history()).events
                if any(event.HasField("timer_started_event_attributes") for event in events):
                    return description.run_id
                await asyncio.sleep(0.05)
            pytest.fail(f"The original run reached {description.status.name} before starting the recovery timer")

        async with Worker(client, **worker_options):
            assert await asyncio.wait_for(wait_for_recovery_timer(), 10) == handle.first_execution_run_id
            assert provider.prepared == provider.submitted == provider.reconciled == [original.idempotency_key]
        if cancelled_before_dispatch:
            await handle.signal(GovernedPublicationWorkflow.request_cancellation)
            await handle.signal(GovernedPublicationWorkflow.send_fixture_claimed_successor, str(successor_command))
        async with Worker(client, **worker_options):
            restarted = await handle.describe()
            assert (restarted.run_id, restarted.status) == (handle.first_execution_run_id, WorkflowExecutionStatus.RUNNING)
            proof = await close_exact_predecessor()
            if closure_check:
                await retain_closure(proof)
            if real_successor:
                sender, remote, claim = await claim_successor(proof)
            after_closure = await handle.describe()
            assert (after_closure.run_id, after_closure.status) == (restarted.run_id, WorkflowExecutionStatus.RUNNING)
            if closure_check:
                closure_id = proof.closure_id if wait_outcome == "timeout" else uuid4()
                await handle.signal(GovernedPublicationWorkflow.check_fixture_claimed_closure, str(closure_id))
            if wait_outcome in {"cancel", "lost-reply"}:
                await handle.signal(GovernedPublicationWorkflow.request_cancellation)
            if successor and not cancelled_before_dispatch:
                await handle.signal(GovernedPublicationWorkflow.send_fixture_claimed_successor, str(successor_command))
                if wait_outcome.startswith("successor-cancel-"):
                    await asyncio.wait_for(send_started.wait(), 5)
                    await handle.signal(GovernedPublicationWorkflow.request_cancellation)
            try:
                result = await asyncio.wait_for(handle.result(), 20)
                if wait_outcome in {"successor-cancel-readback", "successor-cancel-unresolved"}:
                    await asyncio.wait_for(send_interrupted.wait(), 5)
            finally:
                if successor:
                    release_send.set()
            if real_successor:
                assert result.publication_state == "accepted"
                assert result.publication_id is None and result.fixture_submit_count == 1
                assert len(remote) == 1
                assert successor_calls == [(successor_command, "default", handle.id, handle.first_execution_run_id, True, False)] * 2
            elif successor and not successor_unresolved:
                assert result.publication_state == "published"
                assert result.remote_receipt_id == successor_receipt
            else:
                assert result.publication_state == "ambiguous_requires_reconciliation"
            if successor and not real_successor:
                call_scope = (successor_command, "default", handle.id, handle.first_execution_run_id)
                assert successor_calls == ([] if cancelled_before_dispatch else [(*call_scope, True, False)]) + (
                    [] if wait_outcome == "successor-send"
                    else [(*call_scope, False, wait_outcome.startswith("successor-cancel-"))]
                )
            assert result.publication_attempt_id == str(binding.publication_attempt_id)
        history = await handle.fetch_history()
        assert [
            event.activity_task_scheduled_event_attributes.activity_type.name
            for event in history.events if event.HasField("activity_task_scheduled_event_attributes")
        ] == [
            "salience.publication.request", "salience.publication.authorize",
            "salience.publication.delivery", "salience.publication.submit_or_reconcile",
        ] + ["salience.publication.authorize"] * (
            len(successor_calls) if successor else int(closure_check)
        )
        if closure_check:
            import json

            completed = [event.activity_task_completed_event_attributes.result.payloads
                         for event in history.events if event.HasField("activity_task_completed_event_attributes")]
            observed = json.loads(completed[-1][0].data)
            assert observed == {"fixture_claimed_closure_verified": wait_outcome == "timeout"}
        await Replayer(workflows=[GovernedPublicationWorkflow]).replay_workflow(history)
        assert provider.reconciled == [original.idempotency_key]
        if wait_outcome == "lost-reply":
            assert stages.attempts == [1, 2, 3]
    else:
        async with Worker(client, **worker_options):
            with pytest.raises(WorkflowFailureError) as failure:
                await asyncio.wait_for(handle.result(), 15)
            assert isinstance(failure.value.cause, ActivityError)
            assert isinstance(failure.value.cause.cause, ApplicationError)
            assert failure.value.cause.cause.type == "ProductionPublicationLiabilityHeld"
        await close_exact_predecessor()

    assert provider.submitted == [original.idempotency_key]
    with psycopg.connect(case["database"]) as connection:
        assert connection.execute(
            """SELECT pointer.generation, pointer.current_permit_id, pointer.current_claim_id,
                      effect.status, reservation.status
               FROM v4_production_current_dispatch pointer
               JOIN external_effects effect ON effect.id=%s
               JOIN budget_reservations reservation ON reservation.id=%s
               WHERE pointer.operation_id=%s""",
            (binding.external_effect_id, original.budget_reservation_id, original.operation_id),
        ).fetchone() == (
            (2, claim.command.issue.successor_permit_id, claim.successor_claim_id, "completed", "settled")
            if real_successor else (1, provider.send.permit_id, provider.send.claim_id, "submitting", "reserved")
        )
        assert connection.execute(
            "SELECT count(*) FROM remote_publication_receipts WHERE publication_attempt_id=%s",
            (binding.publication_attempt_id,),
        ).fetchone() == (int(real_successor),)
        assert connection.execute(
            """SELECT payload->>'permit_id',payload->>'claim_id',payload->>'reason_code'
               FROM v4_cycle_events WHERE cycle_id=%s AND kind='production_publication_liability_held'""",
            (original.cycle_id,),
        ).fetchall() == [(str(provider.send.permit_id), str(provider.send.claim_id), "reconciliation_unresolved")]
        if real_successor:
            workspace, goal, owner = connection.execute(
                "SELECT workspace_id,goal_id,owner_id FROM v4_production_recovery_work WHERE operation_id=%s",
                (original.operation_id,),
            ).fetchone()
            for stop_scope in ("workspace", f"goal:{goal}"):
                _task9_set_stop_scope(connection, workspace, stop_scope, 2, True, owner, f"rollback-stop-{stop_scope}")

    if real_successor:
        database = case["database"]

        def read_effects():
            with psycopg.connect(database) as connection:
                receipts = connection.execute(
                    "SELECT id,remote_id FROM remote_publication_receipts WHERE publication_attempt_id=%s",
                    (binding.publication_attempt_id,),
                ).fetchall()
                settlements = connection.execute(
                    """SELECT id FROM cost_ledger_entries
                       WHERE budget_reservation_id=%s AND usage->>'kind'='settlement'""",
                    (original.budget_reservation_id,),
                ).fetchall()
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as sink:
                acceptances = sink.execute(
                    "SELECT operation_id, acceptance_id FROM successor_acceptance ORDER BY operation_id"
                ).fetchall()
            return receipts, settlements, acceptances

        effects = read_effects()
        receipts, settlements, acceptances = effects
        assert [(str(receipt_id), remote_id) for receipt_id, remote_id in receipts] == [
            (result.remote_receipt_id, str(remote[0])),
        ]
        assert len(settlements) == 1
        assert acceptances == [(str(original.operation_id), str(remote[0]))]

        before = rollback.read_p1_recovery_rollback_inventory_v12(database, workspace_id=workspace)
        assert before.migration_head == "0065_p1_claimed_successor_send"
        assert len(before.route_claims) == 1
        assert [send["claim_command_id"] for send in before.inventory["claimed_successor_sends"]] == [
            str(successor_command),
        ]
        assert before.inventory["claimed_successor_send_cancellations"] == []
        claim_receipt, = before.inventory["claimed_successor_claims"]
        assert (claim_receipt["successor_permit_id"], claim_receipt["successor_claim_id"]) == (
            str(claim.command.issue.successor_permit_id), str(claim.successor_claim_id),
        )
        assert (claim_receipt["workflow_namespace"], claim_receipt["workflow_id"], claim_receipt["run_id"]) == (
            "default", handle.id, handle.first_execution_run_id,
        )
        completed = await handle.describe()
        rollback_history = await handle.fetch_history()
        assert (completed.id, completed.run_id, completed.status) == (
            handle.id, handle.first_execution_run_id, WorkflowExecutionStatus.COMPLETED,
        )
        assert rollback_history.run_id == completed.run_id

        route_authority, temporal_readback = _rollback_v2_readbacks(before.route_claims)
        with pytest.raises(
            rollback.RecoveryRollbackVerificationError,
            match="^database does not have the exact 0064_p1_claimed_successor_claim migration head$",
        ):
            rollback.verify_p1_recovery_rollback_v11(
                database, workspace_id=workspace, route_authority=route_authority, temporal_readback=temporal_readback,
            )
        downgrade = await asyncio.to_thread(_migration, database, "downgrade", rollback.ROLLBACK_MIGRATION_HEAD_V11)
        assert downgrade.returncode != 0
        assert (
            "asyncpg.exceptions.RaiseError: claimed successor send evidence prevents destructive downgrade"
            in downgrade.stderr.splitlines()
        )

        _rehearse_populated_rollback_handoff(database, before, route_authority, temporal_readback, tmp_path)
        after = rollback.read_p1_recovery_rollback_inventory_v12(database, workspace_id=workspace)
        assert after == before
        assert read_effects() == effects
        retained = await handle.describe()
        assert (retained.id, retained.run_id, retained.status) == (completed.id, completed.run_id, completed.status)
        assert await handle.fetch_history() == rollback_history
