from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from uuid import UUID, uuid4

import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.creative.project_store import Project
from salience.intelligence.video_intent import VideoIntent


@pytest.fixture
def project(tmp_path):
    plan = build_video_production_plan(
        brief_id="queue", brief_version=1, target_profile_key="short", target_profile_version=1,
        intent=VideoIntent(
            objective="Demonstrate queue pins", visual_style="documentary", audience="Engineers",
            language="en", region="US", duration_seconds=15, required_actions=("Test a pin",),
            requires_subject_motion=True, allow_still_fallback=False,
        ),
    )
    path = tmp_path / "plan.json"
    path.write_text(plan.model_dump_json())
    store = Project(tmp_path / "project")
    store.init(path)
    return store


def _append_captions(project, tmp_path):
    path = tmp_path / "captions.vtt"
    path.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nCheck the pin.\n")
    project.put("captions", path, expected_revision=1, rights="original", attested_by="operator")


def test_queue_duplicate_submission_preserves_job_and_rejects_changed_intent(project, tmp_path):
    from salience.creative.project_queue import AssembleJob, GenerateJob, ProjectQueue

    job_id = uuid4()
    queued = ProjectQueue(project).enqueue(job_id, 1, AssembleJob())
    assert queued["job_id"] == str(job_id)
    assert queued["status"] == "queued"
    assert queued["attempts"] == 0
    assert queued["payload"] == {"action": "assemble"}
    reloaded = ProjectQueue(Project(project.root))
    _append_captions(project, tmp_path)
    assert reloaded.enqueue(str(job_id), 1, AssembleJob()) == reloaded.status(job_id) == queued

    with pytest.raises(ValueError, match="already"):
        reloaded.enqueue(job_id, 2, AssembleJob())
    with pytest.raises(ValueError, match="already"):
        reloaded.enqueue(job_id, 1, GenerateJob("shot", 1))


@pytest.mark.parametrize(
    ("job_id", "revision"),
    [("../project", 1), ("", 1), (42, 1), (UUID(int=1), 0), (UUID(int=1), True), (UUID(int=1), 2)],
)
def test_queue_rejects_invalid_ids_and_nonexistent_revisions(project, job_id, revision):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    with pytest.raises(ValueError):
        ProjectQueue(project).enqueue(job_id, revision, AssembleJob())
    assert not (project.root / "queue").exists()


def test_queue_validates_action_payloads(project):
    from salience.creative.project_queue import ExportJob, GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    with pytest.raises(ValueError, match="slot"):
        GenerateJob("shot")
    with pytest.raises(ValueError, match="slot"):
        GenerateJob("speech", True)
    with pytest.raises(ValueError, match="kind"):
        GenerateJob("captions")
    with pytest.raises(ValueError, match="profile"):
        ExportJob("../outside")
    with pytest.raises(ValueError, match="payload"):
        queue.enqueue(uuid4(), 1, {"action": "assemble", "secret": "token"})
    assert not (project.root / "queue").exists()


def test_queue_executes_the_original_pin_once_and_persists_safe_receipt(project, tmp_path):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queued = queue.enqueue(job_id, 1, AssembleJob())
    _append_captions(project, tmp_path)
    marker = tmp_path / "dispatch-marker"

    def dispatch(job):
        assert job["revision"] == 1
        assert job["revision_sha256"] == queued["revision_sha256"]
        assert job["payload"] == {"action": "assemble"}
        with marker.open("x") as target:
            target.write("dispatched pinned revision")
        return {
            "output": str(tmp_path / "outside-secret.mp4"),
            "status": "review_pending",
            "asset_sha256": "a" * 64,
            "master_sha256": "credential",
        }

    done = queue.run(job_id, dispatch)
    assert marker.read_text() == "dispatched pinned revision"
    assert done["status"] == "succeeded"
    assert done["attempts"] == 1
    assert done["result"] == {"asset_sha256": "a" * 64, "status": "review_pending"}
    reloaded = ProjectQueue(Project(project.root))
    assert reloaded.status(job_id) == done
    assert reloaded.run(job_id, dispatch, retry=True) == done
    assert done == queue.enqueue(job_id, 1, AssembleJob())
    directory = project.root / "queue"
    assert directory.stat().st_mode & 0o077 == 0
    assert all(path.stat().st_mode & 0o077 == 0 for path in directory.iterdir())
    assert b"secret" not in (directory / f"{job_id}.json").read_bytes()


@pytest.mark.parametrize("change", [{"operator": "edited on disk"}, {"shot_speech": []}])
def test_queue_fails_closed_when_the_pinned_revision_changes(project, change):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, AssembleJob())
    manifest = project.root / "revisions" / "1.json"
    document = json.loads(manifest.read_bytes()) | change
    manifest.chmod(0o600)
    manifest.write_text(json.dumps(document))
    result = queue.run(job_id, lambda _: pytest.fail("dispatch ran for a changed revision"))
    assert result["status"] == "failed"
    assert "revision" in result["reason"]


def test_queue_holds_unavailable_and_failed_jobs_until_explicit_retry(project):
    from salience.creative.project_queue import AssembleJob, CapabilityUnavailable, ExportAudioJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    unrelated = uuid4()
    queue.enqueue(job_id, 1, ExportAudioJob())
    queue.enqueue(unrelated, 1, AssembleJob())

    def unavailable(_):
        raise CapabilityUnavailable("configure the approved speech worker")

    def fail(_):
        raise ValueError("external output contained private-token")

    held = queue.run(job_id, unavailable)
    assert (held["status"], held["attempts"]) == ("unavailable", 1)
    assert held["reason"] == "configure the approved speech worker"
    assert queue.run(job_id, fail) == held
    assert queue.run(unrelated, lambda _: {})["status"] == "succeeded"

    failed = queue.run(job_id, fail, retry=True)
    assert (failed["status"], failed["attempts"]) == ("failed", 2)
    assert "private-token" not in str(failed)
    assert "private-token" not in (project.root / "queue" / f"{job_id}.json").read_text()
    assert queue.run(job_id, lambda _: {}) == failed

    done = queue.run(job_id, lambda _: {}, retry=True)
    assert (done["status"], done["attempts"], done["reason"]) == ("succeeded", 3, None)


def test_queue_requires_operator_reconciliation_after_interruption(project, tmp_path):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, AssembleJob())

    def interrupt(_):
        (tmp_path / "possibly-completed-effect").touch()
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        queue.run(job_id, interrupt)

    recovered = ProjectQueue(Project(project.root))
    def again(_):
        pytest.fail("the interrupted job repeated without reconciliation")

    assert recovered.run(job_id, again, retry=True)["status"] == "interrupted"
    assert recovered.status(job_id)["attempts"] == 1
    assert recovered.run(job_id, again)["status"] == "interrupted"
    done = recovered.run(job_id, lambda _: {}, retry=True, reconcile=True)
    assert (done["status"], done["attempts"]) == ("succeeded", 2)


def test_queue_status_distinguishes_a_running_job_from_an_interruption(project):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, AssembleJob())
    entered = Event()
    finish = Event()

    def dispatch(_):
        entered.set()
        assert finish.wait(5)
        return {}

    with ThreadPoolExecutor(max_workers=1) as worker:
        started = worker.submit(queue.run, job_id, dispatch)
        try:
            assert entered.wait(5)
            assert queue.status(job_id)["status"] == "running"
            assert queue.enqueue(job_id, 1, AssembleJob())["status"] == "running"
            with pytest.raises(ValueError, match="generation"):
                queue.cancel(job_id)
            with pytest.raises(ValueError, match="already running"):
                queue.run(job_id, lambda _: pytest.fail("overlapping dispatch"))
        finally:
            finish.set()
        assert started.result(timeout=5)["status"] == "succeeded"


def test_queue_rejects_a_symlinked_storage_directory(project, tmp_path):
    from salience.creative.project_queue import AssembleJob, ProjectQueue

    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    (project.root / "queue").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="private"):
        ProjectQueue(project).enqueue(uuid4(), 1, AssembleJob())
    assert list(outside.iterdir()) == []


_ROUTE = {
    "provider": "local", "model": "demo-v1", "capability": "footage",
    "route_sha256": "a" * 64, "worker_sha256": "b" * 64, "request_sha256": "c" * 64,
}


def test_queue_binds_first_resolved_route_before_dispatch_and_defends_against_mutation(project):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, GenerateJob("shot", 1))
    # Existing records may predate route binding and cancellation.
    path = project.root / "queue" / f"{job_id}.json"
    data = json.loads(path.read_text())
    data.pop("route_pin", None)
    data.pop("cancel_requested", None)
    path.chmod(0o600)
    path.write_text(json.dumps(data))

    seen = []

    def fail(job):
        seen.append(ProjectQueue(project).status(job_id)["route_pin"])
        job["route_pin"]["model"] = "replaced"
        raise TimeoutError

    failed = queue.run(job_id, fail, route_pin=_ROUTE.copy())
    assert failed["status"] == "failed"
    assert seen == [_ROUTE]
    assert failed["route_pin"] == _ROUTE
    assert queue.enqueue(job_id, 1, GenerateJob("shot", 1)) == failed
    assert queue.status(job_id) == failed
    done = queue.run(job_id, lambda _: {}, route_pin=_ROUTE, retry=True)
    assert done["status"] == "succeeded"
    assert queue.run(job_id, lambda _: pytest.fail("replayed success"), retry=True) == done


@pytest.mark.parametrize("changed", [None, {"request_sha256": "d" * 64}, {"worker_sha256": "d" * 64},
                                     {"provider": "other"}, {"model": "other"}, {"route_sha256": "d" * 64},
                                     {"capability": "lip_sync"}])
def test_queue_never_dispatches_a_missing_or_changed_route(project, changed):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    payload = GenerateJob("shot", 1)
    queued = queue.enqueue(job_id, 1, payload, route_pin=_ROUTE)
    assert queue.enqueue(job_id, 1, payload, route_pin=_ROUTE) == queued
    pin = _ROUTE | changed if changed else None
    if pin:
        with pytest.raises(ValueError, match="already"):
            queue.enqueue(job_id, 1, payload, route_pin=pin)
    for retry in (False, True):
        held = queue.run(job_id, lambda _: pytest.fail("pin bypass"), retry=retry, route_pin=pin)
        assert held["status"] == "unavailable"
        assert held["route_pin"] == _ROUTE
    assert queue.run(job_id, lambda _: {}, route_pin=_ROUTE, retry=True)["status"] == "succeeded"


@pytest.mark.parametrize("invalid", [{"secret": "credential"}, {"model": ""}, {"provider": 1},
                                     {"capability": "speech"}, {"request_sha256": "invalid"},
                                     {"provider": "../foo"}, {"model": "leak\nhere"}])
def test_queue_rejects_unsafe_or_incompatible_pins(project, invalid):
    from salience.creative.project_queue import AssembleJob, GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    with pytest.raises(ValueError, match="route"):
        queue.enqueue(uuid4(), 1, GenerateJob("shot", 1), route_pin=_ROUTE | invalid)
    with pytest.raises(ValueError, match="route"):
        queue.enqueue(uuid4(), 1, AssembleJob(), route_pin=_ROUTE)
    assert not (project.root / "queue").exists()


def test_queue_cancel_before_run_is_terminal_and_idempotent(project):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, GenerateJob("speech"))
    stopped = queue.cancel(job_id)
    assert (stopped["status"], stopped["attempts"]) == ("cancelled", 0)
    assert ProjectQueue(project).cancel(job_id) == stopped
    assert queue.cancelled(job_id)
    assert queue.run(job_id, lambda _: pytest.fail("cancelled job ran"), retry=True) == stopped


@pytest.mark.parametrize("delivered", [False, True])
def test_running_cancel_requires_acknowledgment_and_preserves_delivery(project, delivered):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    other = ProjectQueue(Project(project.root))
    job_id = uuid4()
    queue.enqueue(job_id, 1, GenerateJob("shot", 1))
    entered, finish = Event(), Event()

    def dispatch(_):
        entered.set()
        assert finish.wait(5)
        if delivered:
            return {"asset_sha256": "d" * 64}
        if queue.cancelled(job_id):
            raise InterruptedError
        pytest.fail("worker missed cancellation")

    with ThreadPoolExecutor(max_workers=1) as worker:
        started = worker.submit(queue.run, job_id, dispatch)
        try:
            assert entered.wait(5)
            assert not other.cancelled(job_id)
            pending = other.cancel(job_id)
            assert pending["status"] == "running" and pending["cancel_requested"]
            assert other.cancel(job_id) == pending
        finally:
            finish.set()
        outcome = started.result(timeout=5)
    assert outcome["status"] == ("succeeded" if delivered else "cancelled")
    assert other.cancelled(job_id) is not delivered
    assert other.cancel(job_id) == outcome
    assert not outcome["cancel_requested"]
    if delivered:
        assert outcome["result"]["asset_sha256"] == "d" * 64


@pytest.mark.parametrize("unavailable", [True, False])
def test_cancel_prevents_retry_of_held_jobs(project, unavailable):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, GenerateJob("speech"))

    def fail(_):
        from salience.creative.project_queue import CapabilityUnavailable

        if unavailable:
            raise CapabilityUnavailable
        raise TimeoutError

    held = queue.run(job_id, fail)
    assert held["status"] == ("unavailable" if unavailable else "failed")
    cancelled = queue.cancel(job_id)
    assert cancelled["status"] == "cancelled"
    assert queue.run(job_id, lambda _: pytest.fail("retried cancelled job"), retry=True) == cancelled


def test_unacknowledged_cancellation_after_crash_still_requires_reconciliation(project):
    from salience.creative.project_queue import GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    job_id = uuid4()
    queue.enqueue(job_id, 1, GenerateJob("shot", 1), route_pin=_ROUTE)

    def crash(_):
        queue.cancel(job_id)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        queue.run(job_id, crash, route_pin=_ROUTE)
    recovered = queue.cancel(job_id)
    assert recovered["status"] == "interrupted" and not recovered["cancel_requested"]
    assert queue.run(job_id, crash, retry=True, route_pin=_ROUTE) == recovered
    done = queue.run(job_id, lambda _: {}, retry=True, reconcile=True, route_pin=_ROUTE)
    assert done["status"] == "succeeded"
