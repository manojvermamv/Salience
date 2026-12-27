"""What the record says after trouble with an outside service, compared with what the service really has."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from salience.base.contracts import GoalSpec
from salience.base.store_memory import InMemoryBaseStore
from salience.posting.ledger import InMemoryLedger, Row
from salience.posting.places.youtube import YouTube
from salience.posting.sender import Sender
from tests.support.place_services import CAPTIONS, Asked, Reply, YouTubeStandIn, a_post, youtube_error


@pytest.fixture
def service() -> Iterator[YouTubeStandIn]:
    with YouTubeStandIn() as stand_in:
        yield stand_in


class OneVideo:
    """One video on its way to YouTube through the real sender, with a clock of its own."""

    def __init__(self, service: YouTubeStandIn, folder: Path, **changes: Any) -> None:
        self.now = datetime.now(UTC)
        self.place = YouTube(service.settings, test_url=service.url, clock=lambda: self.now)
        self.post = a_post(folder, size=500, **{"who_can_see": "everyone", "picture": None, **changes})
        self.store = InMemoryBaseStore(lambda: self.now)
        self.ledger = InMemoryLedger(self.store, lambda: self.now)
        self.sender = Sender({"youtube": self.place}, self.ledger, lambda: self.now)
        self.row_id = ""

    async def plan(self) -> None:
        spec = GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees")
        goal = await self.store.create_goal(spec)
        cycle = await self.store.create_cycle(goal.goal_id, [])
        cycle = await self.store.save_cycle(replace(cycle, stage="publication"), [])
        row = await self.ledger.plan(
            goal_id=goal.goal_id, cycle_id=cycle.cycle_id, place_id="youtube", account="@skyfacts", post=self.post
        )
        self.row_id = row.row_id

    async def after(self, **wait: float) -> Row:
        """One round of the sender after a while."""
        self.now += timedelta(**wait)
        if not self.row_id:
            await self.plan()
        await self.sender.send_due()
        await self.sender.look_due()
        return await self.ledger.get(self.row_id)


ODD_ANSWERS = [
    Reply(410),
    Reply(404),
    Reply(503),
    youtube_error(403, "userRateLimitExceeded"),
    youtube_error(403, "forbidden"),
    youtube_error(400, "badRequest"),
    youtube_error(400, "invalidTitle"),  # even this, while there is a video that could be the one
    Reply(308, headers={"Range": "bytes=0-499"}),
]


def _is_question(asked: Asked) -> bool:
    return asked.method == "PUT" and not asked.body


@pytest.mark.asyncio
@pytest.mark.parametrize("odd", ODD_ANSWERS, ids=lambda reply: f"{reply.status}-{len(reply.body)}")
async def test_odd_answers_to_a_question_never_hide_a_video_that_is_there(
    service: YouTubeStandIn, tmp_path: Path, odd: Reply
) -> None:
    video = OneVideo(service, tmp_path)
    service.upset("PUT", "/videos", handled=True)  # the last part arrives, its answer does not
    assert (await video.after()).state == "sending"
    original = service.reply
    service.reply = lambda asked: odd if _is_question(asked) else original(asked)  # type: ignore[method-assign]
    for _ in range(30):
        row = await video.after(hours=1)
        assert row.state in ("sending", "unknown"), row
    assert row.state == "unknown"
    assert len(service.videos) == len(service.sessions) == 1
    service.reply = original  # type: ignore[method-assign]
    row = await video.after(hours=1)
    assert row.state in ("delivered", "live"), row  # asked well, the upload says which video it became
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_refusal_with_the_last_part_ends_that_upload_and_a_new_one_works(
    service: YouTubeStandIn, tmp_path: Path
) -> None:
    video = OneVideo(service, tmp_path)
    service.refuses_videos = youtube_error(400, "uploadLimitExceeded")
    row = await video.after()
    assert (row.state, row.reason) == ("planned", "This channel has reached YouTube's number of uploads for one day.")
    assert row.next_look_at == video.now + timedelta(days=1)
    service.refuses_videos = None
    row = await video.after(days=1, seconds=1)
    assert row.state == "delivered"
    assert (len(service.sessions), len(service.videos)) == (2, 1)


@pytest.mark.asyncio
async def test_captions_that_met_a_short_fault_are_added_later(service: YouTubeStandIn, tmp_path: Path) -> None:
    video = OneVideo(service, tmp_path)
    service.upset("POST", "/captions", youtube_error(503, "backendError"))
    row = await video.after()
    assert (row.state, service.captions) == ("delivered", {})
    await video.after(seconds=30)
    assert list(service.captions.values()) == [[("en", CAPTIONS.encode())]]
    tried = sum(asked.path.endswith("/captions") for asked in service.asked)
    for _ in range(3):
        await video.after(minutes=10)
    assert sum(asked.path.endswith("/captions") for asked in service.asked) == tried
