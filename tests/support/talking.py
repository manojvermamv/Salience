"""A stand-in place where people write under posts and are answered."""

from __future__ import annotations

from datetime import date
from typing import Any

from salience.posting.contracts import Comment, Limit, PlaceBroken
from support.places import ScriptedPlace

REPLY_LIMIT = Limit(
    name="reply_characters", value=100, source_url="https://paper.example/rules", checked_on=date(2026, 12, 25)
)


class TalkingPaper(ScriptedPlace):
    """`next_reply`: what the next reply meets: `lost` arrives but its answer does not, `down` does not arrive."""

    def __init__(self, **card: Any) -> None:
        super().__init__(**{"takes_replies": True, "limits": (REPLY_LIMIT,), **card})
        self.there: list[Comment] = []
        self.next_reply: str | BaseException = ""
        self.is_down = False
        self.said: list[str] = []

    def somebody_says(self, text: str, *, author: str = "Ada", answers: str | None = None) -> Comment:
        return self._add(text, author, answers, is_ours=False)

    def _add(self, text: str, author: str, answers: str | None, *, is_ours: bool) -> Comment:
        comment = Comment(comment_id=f"c{len(self.there) + 1}", answers=answers, author=author, text=text, is_ours=is_ours)
        self.there.append(comment)
        return comment

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        self.calls.append("comments")
        if self.is_down:
            raise PlaceBroken("Paper could not be reached.")
        return tuple(reversed(self.there))

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        self.calls.append("reply")
        meets, self.next_reply = self.next_reply, ""
        if isinstance(meets, BaseException):
            raise meets
        if meets == "down":
            raise PlaceBroken("Paper could not be reached.")
        made = self._add(text, "Bee Channel", comment_id, is_ours=True)
        self.said.append(text)
        if meets == "lost":
            raise PlaceBroken("The answer from Paper did not arrive.", may_have_sent=True)
        return made.comment_id
