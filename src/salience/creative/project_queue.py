"""Private, durable execution records for explicitly selected project jobs."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
import fcntl
from functools import cache
import json
import os
from pathlib import Path
import stat
from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter

from salience.creative.project_profiles import PROFILE_LIMITS
from salience.creative.project_store import (
    Project,
    _is_digest,
    _load_json,
    _sync_directory,
    _write_bytes,
    revision_digest,
)


@dataclass(frozen=True)
class GenerateJob:
    kind: Literal["shot", "speech"]
    slot: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("shot", "speech"):
            raise ValueError("queued generation kind must be shot or speech")
        if self.slot is None and self.kind == "speech":
            return
        if type(self.slot) is not int or not 1 <= self.slot <= 99:
            raise ValueError("queued generation requires a valid slot")


@dataclass(frozen=True)
class AssembleJob:
    pass


@dataclass(frozen=True)
class ExportJob:
    profile: str

    def __post_init__(self) -> None:
        if not isinstance(self.profile, str) or self.profile not in PROFILE_LIMITS:
            raise ValueError("unknown local export profile")


@dataclass(frozen=True)
class ExportAudioJob:
    pass


JobPayload = GenerateJob | AssembleJob | ExportJob | ExportAudioJob
_ACTIONS = {
    "generate": GenerateJob,
    "assemble": AssembleJob,
    "export": ExportJob,
    "export-audio": ExportAudioJob,
}
_PAYLOAD_TYPES = {payload_type: action for action, payload_type in _ACTIONS.items()}
_JOB_STATUSES = ("queued", "running", "unavailable", "failed", "succeeded", "interrupted", "cancelled")
_RECEIPT_DIGESTS = ("asset_sha256", "captions_sha256", "revision_sha256", "master_sha256")
_RECEIPT_STATUSES = ("candidate_pending", "review_pending", "local_profile_pass")
_INTERRUPTED_REASON = "execution stopped before recording an outcome; reconcile its effects before retrying"


CANCELLED_INTERRUPTION = "cancellation pending at interruption; reconcile outputs locally before creating another job"


class CapabilityUnavailable(ValueError):
    """An approved capability is missing. The operator-facing reason must be safe to persist."""


class _JobRunning(ValueError):
    pass


@dataclass(frozen=True)
class _Job:
    job_id: str
    revision: int
    revision_sha256: str
    payload: dict
    status: str = "queued"
    attempts: int = 0
    reason: str | None = None
    result: dict | None = None
    route_pin: dict[str, str] | None = None
    cancel_requested: bool = False
    pending_request_sha256: str | None = None


class ProjectQueue:
    """Persist intent separately from operator-supplied execution configuration."""

    def __init__(self, project: Project) -> None:
        self.project = project

    def enqueue(
        self, job_id: UUID | str, revision: int, payload: JobPayload, *, route_pin: dict[str, str] | None = None,
        pending_request_sha256: str | None = None, unavailable: str | None = None,
    ) -> dict:
        key = _job_key(job_id)
        command = _job_payload(payload)
        if pending_request_sha256 is not None and (
            command["action"] != "generate" or route_pin or not _is_digest(pending_request_sha256)
            or not unavailable
        ):
            raise ValueError("invalid pending provider request")
        route_pin = _validate_route_pin(command, route_pin)
        manifest = self.project.load(revision)
        pin = revision_digest(manifest)
        directory = self.project.root / "queue"
        directory.mkdir(mode=0o700, exist_ok=True)
        path = self.project._directory("queue") / f"{key}.json"
        _sync_directory(self.project.root)

        # Existing jobs can be submitted again while a worker holds the lock.
        try:
            record = _read_job(path, key)
        except FileNotFoundError:
            with _job_lock(path, blocking=True):
                try:
                    record = _read_job(path, key)
                except FileNotFoundError:
                    job = _Job(key, revision, pin, command, route_pin=route_pin,
                               pending_request_sha256=pending_request_sha256,
                               status="unavailable" if pending_request_sha256 else "queued",
                               reason=unavailable if pending_request_sha256 else None)
                    return _write_job(path, asdict(job))
        if (
            (record["revision"], record["revision_sha256"], record["payload"]) != (revision, pin, command)
            or (route_pin is not None and route_pin != record["route_pin"])
            or (pending_request_sha256 and pending_request_sha256 != record["pending_request_sha256"])
        ):
            raise ValueError("project queue job ID already belongs to a different pinned action")
        return record

    def status(self, job_id: UUID | str) -> dict:
        key, path, record = self._get(job_id)
        if record["status"] != "running":
            return record
        with _job_lock(path, state=True, blocking=True):
            return self._status_locked(path, key)

    @staticmethod
    def _status_locked(path: Path, key: str) -> dict:
        record = _read_job(path, key)
        if record["status"] == "running":
            try:
                with _job_lock(path):
                    return _recover_if_interrupted(path, _read_job(path, key))
            except _JobRunning:
                pass
        return record

    def cancel(self, job_id: UUID | str) -> dict:
        key, path, _ = self._get(job_id)
        # Serialize with start and completion without waiting for the worker to exit.
        with _job_lock(path, state=True, blocking=True):
            record = self._status_locked(path, key)
            if record["status"] == "interrupted":
                return _write_job(path, record | {"reason": CANCELLED_INTERRUPTION})
            if record["status"] in ("queued", "failed", "unavailable"):
                return _write_job(path, record | {"status": "cancelled"})
            if record["status"] == "running" and not record["cancel_requested"]:
                if record["payload"]["action"] != "generate":
                    raise ValueError("only running generation jobs support cancellation")
                return _write_job(path, record | {"cancel_requested": True})
            return record

    def cancelled(self, job_id: UUID | str) -> bool:
        _, _, record = self._get(job_id)
        return record["cancel_requested"] or record["status"] == "cancelled"

    def run(
        self,
        job_id: UUID | str,
        dispatch: Callable[[dict], dict],
        *,
        retry: bool = False,
        reconcile: bool = False,
        expected_attempts: int | None = None,
        route_pin: dict[str, str] | None = None,
    ) -> dict:
        key, path, _ = self._get(job_id)
        with _job_lock(path):
            with _job_lock(path, state=True, blocking=True):
                record = _recover_if_interrupted(path, _read_job(path, key))
                if expected_attempts is not None and (
                    record["attempts"] != expected_attempts or record["reason"] == CANCELLED_INTERRUPTION
                ):
                    return record
                status = record["status"]
                if status != "queued":
                    allowed_retry = status in ("failed", "unavailable") or (status == "interrupted" and reconcile)
                    if not (retry and allowed_retry):
                        return record

                route_pin = _validate_route_pin(record["payload"], route_pin)
                attempt = record | {"attempts": record["attempts"] + 1, "reason": None, "result": None}
                pending = record["pending_request_sha256"]
                if pending and (not route_pin or route_pin["request_sha256"] != pending):
                    return _write_job(path, attempt | {
                        "status": "unavailable", "reason": "supply --config and the original reviewed request",
                    })
                if record["route_pin"] is not None and record["route_pin"] != route_pin:
                    return _write_job(path, attempt | {
                        "status": "unavailable", "reason": "the pinned generation route or request is missing or changed",
                    })
                running = _write_job(path, attempt | {"status": "running", "route_pin": route_pin})
            outcome = self._dispatch(running, dispatch)
            with _job_lock(path, state=True, blocking=True):
                # A worker that delivered a receipt won the race with cancellation.
                return _write_job(path, running | outcome)

    def _dispatch(self, record: dict, dispatch: Callable[[dict], dict]) -> dict:
        try:
            manifest = self.project.load(record["revision"])
        except (AttributeError, OSError, ValueError):
            return {"status": "failed", "reason": "the pinned project revision could not be verified"}
        if revision_digest(manifest) != record["revision_sha256"]:
            return {"status": "failed", "reason": "the pinned project revision digest changed"}

        try:
            # The dispatcher receives fresh data so it cannot change the persisted pin or payload.
            receipt = dispatch(deepcopy(record))
            if not isinstance(receipt, dict):
                raise TypeError("queued action did not return a receipt")
            return {"status": "succeeded", "result": _safe_receipt(receipt)}
        except CapabilityUnavailable as error:
            reason = str(error)[:500] or "an approved capability is unavailable"
            return {"status": "unavailable", "reason": reason}
        except Exception as error:
            if isinstance(error, InterruptedError) and self.cancelled(record["job_id"]):
                return {"status": "cancelled"}
            return {"status": "failed", "reason": "the queued action failed; inspect its inputs and outputs before retrying"}

    def _get(self, job_id: UUID | str) -> tuple[str, Path, dict]:
        key = _job_key(job_id)
        try:
            path = self.project._directory("queue") / f"{key}.json"
            return key, path, _read_job(path, key)
        except FileNotFoundError as error:
            raise ValueError("project queue job does not exist") from error


def _job_key(job_id: UUID | str) -> str:
    if isinstance(job_id, UUID):
        return str(job_id)
    if isinstance(job_id, str):
        try:
            return str(UUID(job_id))
        except ValueError:
            pass
    raise ValueError("project queue job ID must be a UUID")


def _job_payload(payload: JobPayload) -> dict:
    action = _PAYLOAD_TYPES.get(type(payload))
    if action is None:
        raise ValueError("invalid project queue action payload")
    return {"action": action, **asdict(payload)}


@cache
def _route_identifiers() -> TypeAdapter:
    # The provider registry imports CapabilityUnavailable from this module.
    from salience.creative.project_providers import Model, Name

    return TypeAdapter(tuple[Name, Model])


def _validate_route_pin(payload: dict, pin: dict[str, str] | None) -> dict[str, str] | None:
    if pin is None:
        return None
    digests = ("route_sha256", "worker_sha256", "request_sha256")
    capabilities = ("speech",) if payload.get("kind") == "speech" else ("footage", "lip_sync")
    if (
        payload["action"] != "generate" or not isinstance(pin, dict)
        or set(pin) != {"provider", "capability", "model", *digests}
        or pin["capability"] not in capabilities
        or not all(_is_digest(pin[k]) for k in digests)
    ):
        raise ValueError("invalid generation route pin")
    try:
        _route_identifiers().validate_python((pin["provider"], pin["model"]), strict=True)
    except ValueError:
        raise ValueError("invalid generation route pin") from None
    return dict(pin)


def _read_job(path: Path, key: str) -> dict:
    details = path.lstat()
    if (
        not stat.S_ISREG(details.st_mode) or details.st_uid != os.geteuid()
        or details.st_nlink != 1 or details.st_mode & 0o077
    ):
        raise ValueError("invalid private project queue record")
    data = _load_json(path)
    try:
        job = _Job(**data)
        payload = dict(job.payload)
        action = payload.pop("action")
        expected_payload = _job_payload(_ACTIONS[action](**payload))
        _validate_route_pin(expected_payload, job.route_pin)
        valid = (
            job.job_id == key
            and type(job.revision) is int and job.revision > 0
            and _is_digest(job.revision_sha256)
            and job.payload == expected_payload
            and job.status in _JOB_STATUSES
            and (job.pending_request_sha256 is None or (
                action == "generate" and _is_digest(job.pending_request_sha256)
            ))
            and type(job.cancel_requested) is bool
            and (not job.cancel_requested or (job.status == "running" and action == "generate"))
            and type(job.attempts) is int and job.attempts >= 0
            and (job.reason is None or (isinstance(job.reason, str) and 0 < len(job.reason) <= 500))
            and (job.result is None or (isinstance(job.result, dict) and job.result == _safe_receipt(job.result)))
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("invalid private project queue record") from error
    if not valid:
        raise ValueError("invalid private project queue record")
    return asdict(job)


def _safe_receipt(receipt: dict) -> dict:
    safe = {key: receipt[key] for key in _RECEIPT_DIGESTS if _is_digest(receipt.get(key))}
    if receipt.get("status") in _RECEIPT_STATUSES:
        safe["status"] = receipt["status"]
    if receipt.get("platform_acceptance") == "not_run":
        safe["platform_acceptance"] = "not_run"
    return safe


def _write_job(path: Path, record: dict) -> dict:
    _write_bytes(path, json.dumps(record, sort_keys=True, indent=2).encode() + b"\n")
    return record


def _recover_if_interrupted(path: Path, record: dict) -> dict:
    # The caller owns the job lock. A running record here means its worker lost the lock.
    if record["status"] == "running":
        reason = CANCELLED_INTERRUPTION if record["cancel_requested"] else _INTERRUPTED_REASON
        return _write_job(path, record | {"status": "interrupted", "reason": reason, "cancel_requested": False})
    return record


@contextmanager
def _job_lock(path: Path, *, blocking: bool = False, state: bool = False) -> Iterator[None]:
    lock = path.with_suffix(".state.lock" if state else ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode) or details.st_uid != os.geteuid()
            or details.st_nlink != 1 or details.st_mode & 0o077
        ):
            raise ValueError("invalid private project queue lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise _JobRunning("project queue job is already running") from error
        yield
    finally:
        os.close(fd)
