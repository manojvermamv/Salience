"""Every built-in place passes the suite that all places share."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest

from salience.posting.contracts import Anything, Post, Words
from salience.posting.places import BUILT_IN
from salience.posting.places.mastodon import Mastodon
from salience.posting.places.own_page import OwnPage
from salience.posting.places.youtube import YouTube
from salience.posting import kinds
from tests.support.place_contract import Case, check_place, check_slides, check_words
from tests.support.places import make_slides, make_words
from tests.support.place_services import KeptNotes, MastodonStandIn, YouTubeStandIn, a_post


class OwnPageCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post = a_post(folder / "made", size=500)
        self.words = make_words("Bees dance.", "They tell the way.", "The others follow.")
        self.slides = make_slides(folder / "drawn")
        self.folder = folder / "page"

    def make(self) -> OwnPage:
        return OwnPage({"OWN_PAGE_DIR": str(self.folder)})

    def posts(self) -> int:
        return len(list((self.folder / "videos").glob("*")))

    def writes(self) -> int:
        return len(list(self.folder.rglob("*")))

    def is_live(self) -> bool:
        return True  # A page is seen from the moment it is there.

    async def pass_time(self, seconds: float) -> None:
        """A folder forgets nothing."""

    async def go_down(self) -> None:
        self.folder.chmod(0)

    async def look_alike(self) -> str:
        return str((await kinds.send(self.make(), self.post, "somebody else's", KeptNotes())).address)

    async def close(self) -> None:
        if self.folder.exists():
            self.folder.chmod(0o700)


class YouTubeCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500, who_can_see="only_me")
        self.service = YouTubeStandIn()
        self.service.__enter__()
        self.begun: dict[str, datetime] = {}  # when each upload was first seen
        settings = self.service.settings
        self.secrets = (settings["YOUTUBE_CLIENT_SECRET"], settings["YOUTUBE_REFRESH_TOKEN"], "access-token-hush")

    def make(self) -> YouTube:
        return YouTube(self.service.settings, test_url=self.service.url)

    def posts(self) -> int:
        return len(self.service.videos)

    def writes(self) -> int:
        def changes(method: str, path: str, body: bytes) -> bool:
            # An empty part of an upload only asks how much has arrived.
            return method != "GET" and path != "/token" and not (method == "PUT" and not body)

        return sum(changes(each.method, each.path, each.body) for each in self.service.asked)

    async def finish(self) -> None:
        for video in self.service.videos.values():
            video["status"]["uploadStatus"] = "processed"

    def is_live(self) -> bool:
        return [video["status"]["uploadStatus"] for video in self.service.videos.values()][-1] == "processed"

    async def pass_time(self, seconds: float) -> None:
        for upload in self.service.sessions:
            self.begun.setdefault(upload, self.service.now)
        self.service.now += timedelta(seconds=seconds)
        self.service.forget_tokens()
        for upload, begun in self.begun.items():
            if self.service.now - begun > timedelta(days=1):
                self.service.sessions.pop(upload, None)

    async def lose_answer(self) -> None:
        self.service.upset("PUT", "/videos", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://www.youtube.com/watch?v={self.service.add_video(self.post.title)}"

    async def other_account(self) -> None:
        self.service.channel = {"id": "UCother", "title": "Other", "customUrl": "@other"}

    async def keep_removed(self) -> None:
        self.service.slow_to_delete = True

    async def forget_numbers(self) -> None:
        for video in self.service.videos.values():
            video["statistics"] = {}

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


class MastodonCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Anything = a_post(folder, size=500)
        self.words = make_words("Bees dance.", "They tell the way.\n\nIt is far.", "The others follow.")
        self.slides = make_slides(folder / "drawn")
        self.service = MastodonStandIn()
        self.service.__enter__()
        self.service.looks_until_ready = 1
        self.secrets = (self.service.settings["MASTODON_TOKEN"],)

    def make(self) -> Mastodon:
        service = self.service
        return Mastodon(service.settings, test_url=service.url, pause_seconds=0.01, clock=lambda: service.now)

    def posts(self) -> int:
        return len(self.service.posts)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # A post is public in the same step that makes it.

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/api/v1/statuses", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        text = self.post.parts[0] if isinstance(self.post, Words) else self.post.title
        return f"https://sky.example/@skyfacts/{self.service.add_post(text)}"

    async def meets(self, call: int, what: Literal["lost", "refused"]) -> None:
        self.service.meets[self.service.calls_to_post + call] = what

    async def thread(self) -> list[str]:
        by_parent = {post.get("in_reply_to_id"): number for number, post in self.service.posts.items()}
        texts, at = [], by_parent.get(None)
        while at is not None:
            texts.append(self.service.texts[at])
            at = by_parent.get(at)
        return texts

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        for post in self.service.posts.values():
            for count in ("favourites_count", "replies_count", "reblogs_count"):
                del post[count]

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


# What cannot be staged on a folder of one's own: there is no answer to lose, nobody else's account, a removal cannot
# be ignored, and it always has its numbers.
NOT_THERE = ("another account", "a lost answer", "going on after a lost answer", "taking down in vain", "numbers")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "left_out"), [(OwnPageCase, NOT_THERE), (YouTubeCase, ()), (MastodonCase, ())], ids=["own-page", "youtube", "mastodon"]
)
async def test_a_built_in_place_keeps_the_rules_all_places_share(
    tmp_path: Path, case: Callable[[Path], Any], left_out: tuple[str, ...]
) -> None:
    if case is OwnPageCase and os.geteuid() == 0:
        pytest.skip("a folder cannot be closed to root")
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return case(tmp_path / str(made))

    assert await check_place(lambda each: each.make(), fresh) == left_out


@pytest.mark.asyncio
async def test_the_own_page_takes_words(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("a folder cannot be closed to root")
    made = iter(range(1000))
    left_out = await check_words(lambda each: each.make(), lambda: OwnPageCase(tmp_path / str(next(made))))
    assert left_out == NOT_THERE


@pytest.mark.asyncio
async def test_the_own_page_takes_slides(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("a folder cannot be closed to root")
    made = iter(range(1000))
    left_out = await check_slides(lambda each: each.make(), lambda: OwnPageCase(tmp_path / str(next(made))))
    assert left_out == NOT_THERE


@pytest.mark.parametrize("name", list(BUILT_IN))
def test_every_built_in_place_is_named_proven_and_quiet_without_its_keys(name: str) -> None:
    """The others run the shared suite in a file of their own."""
    if name not in ("own-page", "youtube", "mastodon"):
        proof = (Path(__file__).parent / f"test_place_{name}.py").read_text()
        # Threads takes no video, and `check_words` runs all of the suite with words.
        assert ("check_words(" if name == "threads" else "check_place(") in proof
    place = BUILT_IN[name]({"OWN_PAGE_DIR": "page"})
    assert place.card.place_id == name
    assert place.card.takes_replies == (place.card.limit("reply_characters") is not None)
    assert not place.card.takes_replies or "check_talk(" in (Path(__file__).parent / f"test_place_{name}.py").read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [name for name in BUILT_IN if name != "own-page"])
async def test_a_place_without_its_keys_says_what_to_do_and_asks_nobody(name: str) -> None:
    place = BUILT_IN[name]({})
    try:
        usable = await place.check()
        assert usable.cause == "needs_setup" and usable.problem and usable.problem.endswith(".")
    finally:
        await place.aclose()
