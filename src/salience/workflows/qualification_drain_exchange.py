"""Single-use drain readback exchange for a producerless local qualification boot."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import stat
from uuid import UUID

from salience.workflows.qualification_temporal import QualificationDrainObservation
from salience.workflows.temporal_readback import WorkerReadback


_MAX_AGE = timedelta(seconds=20)
_MAX_BYTES = 16384


@dataclass(frozen=True, slots=True)
class DrainRequest:
    route: UUID
    slot: UUID
    boundary: datetime


def _read(path: Path) -> dict:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
            raise ValueError("invalid drain exchange file")
        return json.loads(file.read(_MAX_BYTES + 1))


def _publish(directory: Path, name: str, data: dict) -> None:
    # Link a complete message into place and refuse to replace an earlier message.
    pending = directory / (name + ".pending")
    try:
        with pending.open("x", encoding="utf-8") as file:
            json.dump(data, file, default=str)
    except FileExistsError as error:
        raise PermissionError("drain exchange message already exists") from error
    try:
        os.link(pending, directory / name)
    except FileExistsError as error:
        raise PermissionError("drain exchange message already exists") from error
    finally:
        pending.unlink()


def _require_fresh(boundary: datetime) -> None:
    now = datetime.now(UTC)
    if boundary.utcoffset() is None or not now - _MAX_AGE <= boundary <= now:
        raise PermissionError("drain exchange boundary is stale or future-dated")


def read_drain_request(directory: Path, route: UUID, slot: UUID) -> DrainRequest:
    """Claim one request after comparing it to the host-owned route and slot."""
    try:
        data = _read(directory / "boundary.json")
        if set(data) != {"route", "slot", "boundary"}:
            raise ValueError("unexpected drain request fields")
        request = DrainRequest(UUID(data["route"]), UUID(data["slot"]), datetime.fromisoformat(data["boundary"]))
    except (OSError, TypeError, ValueError) as error:
        raise PermissionError("invalid drain exchange request") from error
    if (request.route, request.slot) != (route, slot):
        raise PermissionError("drain exchange scope differs from the host binding")
    _require_fresh(request.boundary)
    _publish(directory, "claimed.json", asdict(request))
    return request


def _require_reply(request: DrainRequest, observation: QualificationDrainObservation) -> None:
    _require_fresh(request.boundary)
    observed = observation.readback
    if (
        observation.polling_stopped_at != request.boundary
        or (observed.route_id, observed.slot_id) != (request.route, request.slot)
        or not observed.complete or observed.poller_count or observed.active_task_count
        or not request.boundary <= observed.observed_at <= datetime.now(UTC)
    ):
        raise PermissionError("drain reply differs from the exact request or is incomplete")


def write_drain_reply(directory: Path, request: DrainRequest, observation: QualificationDrainObservation) -> None:
    _require_reply(request, observation)
    readback = asdict(observation.readback)
    for field in ("registered_workflow_types", "registered_activity_types"):
        readback[field] = sorted(readback[field])
    _publish(directory, "readback.json", {"boundary": request.boundary.isoformat(), "readback": readback})


async def request_drain_observation(
    request_dir: Path, reply_dir: Path, route: UUID, slot: UUID,
) -> QualificationDrainObservation:
    request = DrainRequest(route, slot, datetime.now(UTC))
    _publish(request_dir, "boundary.json", asdict(request))
    async with asyncio.timeout(3):
        while True:
            try:
                data = _read(reply_dir / "readback.json")
                break
            except FileNotFoundError:
                await asyncio.sleep(0.05)
            except (OSError, ValueError) as error:
                raise PermissionError("invalid drain exchange reply") from error
    try:
        readback = data["readback"]
        for field in ("route_id", "slot_id", "owner_id"):
            readback[field] = UUID(readback[field])
        for field in ("registered_workflow_types", "registered_activity_types"):
            readback[field] = frozenset(readback[field])
        readback["observed_at"] = datetime.fromisoformat(readback["observed_at"])
        observation = QualificationDrainObservation(
            WorkerReadback(**readback), datetime.fromisoformat(data["boundary"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise PermissionError("invalid drain exchange reply") from error
    _require_reply(request, observation)
    return observation
