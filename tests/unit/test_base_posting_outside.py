"""Whole cycles that post to YouTube and Mastodon as they are built, against stand-in services on this machine."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from salience.base.contracts import Cycle
from salience.base.payloads import PostView, is_about_posts
from salience.posting.places.mastodon import Mastodon
from salience.posting.places.own_page import OwnPage
from salience.posting.places.youtube import YouTube
from salience.shared.clock import utcnow
from salience.studio.production import Line
from support.place_services import KeptNotes, MastodonStandIn, YouTubeStandIn, a_post
from support.posting_pipeline import OWNER, SOURCE, PostingEnv, proof
from support.studio_productions import intent
from support.video_pipeline import PROG, WS

pytestmark = pytest.mark.asyncio


class Outside:
    def __init__(self, folder: Path, youtube: YouTubeStandIn, mastodon: MastodonStandIn) -> None:
        self.youtube, self.mastodon = youtube, mastodon
        self.env = PostingEnv(folder, {
            "youtube": YouTube(youtube.settings, test_url=youtube.url),
            "mastodon": Mastodon(mastodon.settings, test_url=mastodon.url, pause_seconds=0.01, patience_seconds=1),
        })

    async def asked(self, *places: Any) -> tuple[Cycle, dict[str, PostView]]:
        cycle = await self.env.start("autonomous", places)
        assert (cycle.state, cycle.stage) == ("waiting", "publish_gate"), await self.env.last(cycle)
        subject = (await self.env.request(cycle)).subject
        assert is_about_posts(subject)
        return cycle, {post["place_id"]: post for post in subject["posts"]}

    async def close(self) -> None:
        for place in self.env.places.values():
            await place.aclose()


@pytest.fixture
def services() -> Iterator[tuple[YouTubeStandIn, MastodonStandIn]]:
    with YouTubeStandIn() as youtube, MastodonStandIn() as mastodon:
        yield youtube, mastodon


async def test_what_was_shown_is_what_the_services_get(tmp_path: Path, services: Any) -> None:
    out = Outside(tmp_path, *services)
    env, (youtube, mastodon) = out.env, services
    cycle, shown = await out.asked("youtube", {"place_id": "mastodon", "who_can_see": "everyone"})
    for _ in range(3):
        cycle = await env.go_on(cycle)
    assert youtube.videos == mastodon.posts == {}  # an automated goal waits all the same
    cycle = await env.answer(cycle)
    for _ in range(6):
        cycle = await env.go_on(cycle, seconds=30)
        for video in youtube.videos.values():
            video["status"]["uploadStatus"] = "processed"
    assert cycle.state == "completed", await env.last(cycle)
    assert await env.last(cycle) == "On YouTube. On Mastodon."
    (video,), (post,) = youtube.videos.values(), mastodon.posts.values()
    assert (video["snippet"]["title"], video["snippet"]["description"]) == (
        shown["youtube"]["title"], shown["youtube"]["text"]
    )
    # Nothing is public by default, and a machine made its voice.
    assert (video["status"]["privacyStatus"], video["status"]["containsSyntheticMedia"]) == ("private", True)
    assert shown["youtube"]["who_can_see"] == "only_me" and "@skyfacts" in shown["youtube"]["account"]
    assert SOURCE in shown["mastodon"]["text"] and "Made with AI." in shown["mastodon"]["text"]
    assert post["visibility"] == "public"
    summary = (await env.requests(cycle))[0].summary
    assert "YouTube for only you as" in summary and "Mastodon for everyone as" in summary
    status = await env.panic.status(WS)
    assert len(status.posts) == 2 and all(one.address for one in status.posts)
    await out.close()


async def test_a_mastodon_text_that_is_too_long_loses_sources_and_never_credits(tmp_path: Path, services: Any) -> None:
    out = Outside(tmp_path, *services)
    env, mastodon = out.env, services[1]
    many = [
        env.evidence.add(WS, PROG, f"Fact {n}.", supporting=1, proof=proof("Weld News", f"https://weld.example/{n}"))
        for n in range(8)
    ]
    env.pipeline.stable_claims.update(many)
    env.pipeline.lines = (
        Line(line_id="line-1", shot_id="shot-1", text="Welding is hard.", claim_ids=tuple(many)),
        Line(line_id="line-2", shot_id="shot-2", text="A person checks every seam."),
    )
    cycle, shown = await out.asked("mastodon")
    text = shown["mastodon"]["text"]
    kept = text.count("Source: Weld News")
    assert 0 < kept < 8 and env.pipeline.credits[0] in text and "Made with AI." in text
    cycle = await env.go_on(await env.answer(cycle))
    assert cycle.state == "completed", await env.last(cycle)
    (post,) = mastodon.posts.values()
    assert post["content"].count("Weld News") == kept
    # Credits that do not fit are told, and nothing is asked.
    env.pipeline.credits = ("Shot 1: " + "x" * 600 + ".",)
    cycle = await env.again()
    assert cycle.state == "held" and "it allows 500" in await env.last(cycle)
    assert await env.requests(cycle) == []
    await out.close()


async def test_a_refused_key_is_told_at_the_gate_without_the_key(tmp_path: Path, services: Any) -> None:
    out = Outside(tmp_path, *services)
    services[1].scopes = ["profile"]
    cycle = await out.env.start("approval", ["mastodon"], video_intent=intent())
    while cycle.state == "waiting":
        cycle = await out.env.answer(cycle)
    assert (cycle.state, cycle.stage) == ("held", "publish_gate")
    assert "The connection to Mastodon lacks a right it needs" in await out.env.last(cycle)
    told = str(await out.env.store.list_events(cycle.cycle_id)) + str(await out.env.notices())
    assert "hush" not in told
    services[1].scopes = ["read", "write"]
    assert (await out.env.orch.resume(cycle.cycle_id, OWNER)).state == "waiting"
    await out.close()


async def test_the_places_say_since_when_a_post_is_there(tmp_path: Path, services: Any) -> None:
    youtube, mastodon = services
    video, post = youtube.add_video("Robots"), mastodon.add_post("Robots")
    out = Outside(tmp_path, youtube, mastodon)
    assert await YouTube.there_since(out.env.places["youtube"], f"UCown/{video}") == youtube.now  # type: ignore[arg-type]
    place = out.env.places["mastodon"]
    assert isinstance(place, Mastodon)
    handle = place.handle_at(mastodon.posts[post]["url"])
    assert handle is not None and await place.there_since(handle) == mastodon.now
    page = OwnPage({"OWN_PAGE_DIR": str(tmp_path / "page")})
    (tmp_path / "files").mkdir(exist_ok=True)
    made = await page.send(a_post(tmp_path / "files"), "key", KeptNotes())
    since = await page.there_since(made.handle or "")
    assert since is not None and abs((utcnow() - since).total_seconds()) < 60
    await out.close()


@pytest.mark.parametrize(
    ("address", "outside"),
    [
        ("", False), ("http://127.0.0.1:8000", False), ("http://localhost:9000", False), ("http://[::1]:8000", False),
        ("https://videos.example.com", True), ("http://127.0.0.1.example.com", True), ("http://192.168.1.4:8000", True),
        ("http://localhost@example.com", True), ("http://[broken", True),
    ],
)
async def test_an_own_page_that_others_can_reach_is_outside(tmp_path: Path, address: str, outside: bool) -> None:
    page = OwnPage({"OWN_PAGE_DIR": str(tmp_path / "page"), "OWN_PAGE_ADDRESS": address})
    assert page.card.outside is outside
    env = PostingEnv(tmp_path, {"own-page": page})
    cycle = await env.start("autonomous")
    assert cycle.state == ("waiting" if outside else "running")
    if outside:
        subject = (await env.request(cycle)).subject
        assert is_about_posts(subject) and subject["posts"][0]["who_can_see"] == "only_me"
