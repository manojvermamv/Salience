import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from salience.workflows.qualification_drain_exchange import read_drain_request, request_drain_observation, write_drain_reply
from salience.workflows.qualification_temporal import QualificationDrainObservation
from salience.workflows.temporal_readback import WorkerReadback


@pytest.mark.asyncio
async def test_drain_exchange_accepts_exact_host_reply_once(tmp_path):
    request_dir, reply_dir = tmp_path / "request", tmp_path / "reply"
    request_dir.mkdir()
    reply_dir.mkdir()
    route, slot, owner = uuid4(), uuid4(), uuid4()
    client = asyncio.create_task(request_drain_observation(request_dir, reply_dir, route, slot))
    await asyncio.sleep(0)
    with pytest.raises(PermissionError):
        read_drain_request(request_dir, uuid4(), slot)
    request = read_drain_request(request_dir, route, slot)
    with pytest.raises(PermissionError):
        read_drain_request(request_dir, route, slot)
    observation = QualificationDrainObservation(
        WorkerReadback(route, slot, owner, 1, "a" * 64, "b" * 64, "temporal:7233",
                       "dummy", "dummy-queue", frozenset({"workflow"}), frozenset({"activity"}),
                       0, 0, datetime.now(UTC), True),
        request.boundary,
    )
    write_drain_reply(reply_dir, request, observation)
    with pytest.raises(PermissionError):
        write_drain_reply(reply_dir, request, observation)
    assert await client == observation


def test_drain_exchange_rejects_stale_request(tmp_path):
    import json

    route, slot = uuid4(), uuid4()
    (tmp_path / "boundary.json").write_text(json.dumps({
        "route": str(route), "slot": str(slot), "boundary": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }))
    with pytest.raises(PermissionError, match="stale"):
        read_drain_request(tmp_path, route, slot)
