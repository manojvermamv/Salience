"""What every place that can talk must do, run against a stand-in for its service.

    await check_talk(lambda case: MyPlace(case.url, case.key), MyTalkCase)

The case is the one of `place_contract`, with the few things more that are named in `TalkCase`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from salience.posting import kinds
from salience.posting.contracts import Place, PlaceBroken, Post, Talks
from tests.support.place_services import KeptNotes


class TalkCase(Protocol):
    post: Post
    secrets: tuple[str, ...]

    async def somebody_says(self, handle: str, text: str) -> str:
        """Somebody else writes this under the post; gives the comment's id as the place under test names it."""
        ...

    async def lose_reply(self) -> None:
        """The next reply arrives there, but its answer does not come back."""
        ...

    async def finish(self) -> None: ...

    async def go_down(self) -> None: ...

    async def close(self) -> None: ...


async def check_talk(make: Callable[[Any], Place], cases: Callable[[], Any]) -> None:
    case = cast(TalkCase, cases())
    place = make(case)
    talks = cast(Talks, place)
    try:
        assert place.card.takes_replies, "the card does not say that it takes replies"
        assert isinstance(place.card.limit("reply_characters"), int), "the card does not say how long a reply can be"
        sent = await kinds.send(place, case.post, "key", KeptNotes())
        await case.finish()
        handle = sent.handle
        assert handle is not None
        assert await talks.comments(handle) == (), "there are comments where nobody wrote one"
        asked = await case.somebody_says(handle, "Why is it not violet? <b>Tell</b> me & them")
        (comment,) = await talks.comments(handle)
        assert (comment.comment_id, comment.is_ours) == (asked, False)
        assert comment.text == "Why is it not violet? <b>Tell</b> me & them", "the words of a comment came out changed"
        assert comment.author, "nobody is named as the author"
        said = await talks.reply(handle, asked, "Our eyes see violet badly. More: https://example.org/a?b=1&c=2")
        ours = [one for one in await talks.comments(handle) if one.is_ours]
        assert [one.comment_id for one in ours] == [said], "the reply is not among the comments as our own"
        assert ours[0].answers == asked, "the reply does not say which comment it answers"
        assert ours[0].text == "Our eyes see violet badly. More: https://example.org/a?b=1&c=2"
        assert ours[0].written_at is None or abs((datetime.now(UTC) - ours[0].written_at).days) < 3650
        await case.lose_reply()
        try:
            await talks.reply(handle, asked, "A second answer")
            raise AssertionError("a lost answer was taken for a good one")
        except PlaceBroken as broken:
            assert broken.may_have_sent, "a lost answer must say that the reply may be there"
        again = [one for one in await talks.comments(handle) if one.text == "A second answer"]
        assert len(again) == 1, "a reply was made more than once, or not found again"
        await case.go_down()
        for ask in (lambda: talks.comments(handle), lambda: talks.reply(handle, asked, "A third answer")):
            try:
                await ask()
                raise AssertionError("a place that is down gave an answer")
            except PlaceBroken as broken:
                assert not any(secret in str(broken) for secret in case.secrets), "a secret is in an error"
        await place.aclose()
    finally:
        await case.close()
