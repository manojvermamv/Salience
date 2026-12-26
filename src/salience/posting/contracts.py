"""What posting and a place to post say to each other.

A place is one platform or page where a video can be put, and in some of them words alone. It answers the same calls as
every other place, so adding one changes nothing else. `check` and `problems` never post or cost anything. Posting owns the order of steps, the
record and the decision to send; a place only talks to its own service.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.shared.types import WhoCanSee as WhoCanSee  # a word of this contract, so a place finds it here
from salience.studio.contracts import Aspect, Name, Sentence, Sha256


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Limit(_Model):
    """One rule of a place, as a dated fact. `value` is a number, or the allowed values."""

    name: Literal[
        "title_characters", "text_characters", "tags", "min_seconds", "max_seconds", "max_bytes", "aspects",
        "posts_a_day", "who_can_see", "reply_characters", "post_characters",
        # Of slides: how many, the words beside them, and of each its own words for whoever cannot see it and its file.
        "slides", "slides_characters", "slide_words", "slide_bytes",
    ]
    value: int | tuple[str, ...]
    source_url: str = Field(min_length=1, max_length=2000)
    checked_on: date


class PlaceCard(_Model):
    contract_version: Literal["PlaceCard@v1"] = "PlaceCard@v1"
    place_id: Name
    version: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    limits: tuple[Limit, ...] = ()
    # For how long after a first send the same key and notes give that post back instead of a second one. 0: never.
    same_key_seconds: int = Field(ge=0)
    can_take_down: bool
    gives_numbers: bool
    # The number that says how well a post did here; None when the place has none that is fair to compare.
    judged_by: Literal["views", "watched_share", "likes"] | None = None
    has_ai_label: bool
    takes_picture: bool = False  # whether a post there can have a picture of its own, shown before it plays
    takes_replies: bool = False  # whether it is a `Talks` too: comments can be read there and answered
    takes_text: bool = False  # whether it is a `Writes` too: a post there can be words alone
    takes_video: bool = True  # False for a place that takes words only, so that no video is made for it in vain
    takes_threads: bool = False  # whether several of those can hang together, each an answer to the one before
    takes_slides: bool = False  # whether it `Shows` too: a post there can be several pictures with words beside them
    price_micros: int | None = Field(ge=0)  # the most one post costs; None when unknown, which means it is not used
    outside: bool = True  # False only for a place on the owner's own machine
    secrets: tuple[Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")], ...] = ()
    hosts: tuple[str, ...] = ()

    @model_validator(mode="after")
    def one_of_each(self) -> PlaceCard:
        if len({limit.name for limit in self.limits}) != len(self.limits):
            raise ValueError("a place has each limit once")
        return self

    @model_validator(mode="after")
    def says_how_long_words_may_be(self) -> PlaceCard:
        if self.takes_text and self.limit("post_characters") is None:
            raise ValueError("a place that takes words names the most characters of one post")
        if self.takes_threads and not self.takes_text:
            raise ValueError("a place with threads takes words")
        if not self.takes_video and not self.takes_text:
            raise ValueError("a place takes videos or words")
        if self.takes_slides and (self.limit("slides") is None or self.limit("slides_characters") is None):
            raise ValueError("a place that takes slides names how many slides and how many characters beside them")
        return self

    def limit(self, name: str) -> int | tuple[str, ...] | None:
        return next((limit.value for limit in self.limits if limit.name == name), None)


class Post(_Model):
    """Exactly what is put in one place. The owner's yes covers all of it."""

    video: Path
    video_sha256: Sha256
    seconds: float = Field(gt=0)
    aspect: Aspect
    captions: Path | None = None  # WebVTT
    # Whether the same words can be read in the video itself. None: nobody said, as in posts from before this was told.
    captions_in_picture: bool | None = None
    picture: Path | None = None  # shown before it plays
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(default="", max_length=10_000)
    tags: tuple[Annotated[str, StringConstraints(min_length=1, max_length=60)], ...] = ()
    credits: str = Field(default="", max_length=10_000)
    language: str = Field(min_length=2, max_length=35)
    made_with_ai: bool
    who_can_see: WhoCanSee

    @property
    def called(self) -> str:
        """What a sentence about it says that it is."""
        return "video"

    @property
    def content_sha256(self) -> str:
        """What may be in one place only once."""
        return self.video_sha256


MOST_PARTS = 25
_LONGEST_NAME = 80


class Words(_Model):
    """A post without a video: one text, or a thread of several. The owner's yes covers every letter of it."""

    parts: tuple[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)], ...] = Field(
        min_length=1, max_length=MOST_PARTS
    )
    language: str = Field(min_length=2, max_length=35)
    made_with_ai: bool
    who_can_see: WhoCanSee

    @property
    def title(self) -> str:
        """Its first words, to speak of it here. No place shows them as a title."""
        first = " ".join(self.parts[0].split())
        if len(first) <= _LONGEST_NAME:
            return first
        return first[: _LONGEST_NAME - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"

    @property
    def text(self) -> str:
        return "\n\n".join(self.parts)

    @property
    def called(self) -> str:
        return "post" if len(self.parts) == 1 else "thread"

    @property
    def content_sha256(self) -> str:
        """The same for a thread and for one post with its parts as paragraphs: nobody says the same thing twice."""
        return hashlib.sha256(self.text.encode()).hexdigest()


class Picture(_Model):
    """One slide: a JPEG file, and the words that stand on it."""

    file: Path
    sha256: Sha256
    says: str = Field(min_length=1, max_length=10_000)  # for whoever cannot see it, wherever a place can keep that


class Slides(_Model):
    """Several pictures that are one post, in their order, with words beside them. The owner's yes covers every picture
    and every letter."""

    slides: tuple[Picture, ...] = Field(min_length=2, max_length=20)
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=10_000)  # what stands beside them, with the addresses of the sources
    language: str = Field(min_length=2, max_length=35)
    made_with_ai: bool
    who_can_see: WhoCanSee

    @property
    def called(self) -> str:
        return "slide post"

    @property
    def content_sha256(self) -> str:
        """Of what they say. The same words drawn once more are the same slides."""
        return hashlib.sha256("\n\n".join(slide.says for slide in self.slides).encode()).hexdigest()


Anything = Post | Words | Slides


class Shown(_Model):
    """How a post will read in a place, word for word, credits included, and how long the place counts it to be."""

    title: str | None
    text: str
    title_length: int = Field(ge=0)
    text_length: int = Field(ge=0)


class ShownWords(_Model):
    """How words will read in a place, letter for letter: one part for each post that it makes of them, in order, and how
    long the place counts each to be."""

    parts: tuple[str, ...] = Field(min_length=1)
    lengths: tuple[int, ...]

    @model_validator(mode="after")
    def counts_each(self) -> ShownWords:
        if len(self.lengths) != len(self.parts):
            raise ValueError("each part has a length")
        return self


class Usable(_Model):
    """Whether a place can be used now, and as whom. The account is part of what the owner says yes to."""

    account: str | None = Field(default=None, max_length=300)  # as the place shows it; None when it cannot be asked
    problem: Sentence | None = None
    # `passing`: down or busy. `needs_setup`: a missing or refused key, or a right the account does not have.
    cause: Literal["passing", "needs_setup"] | None = None
    wait_seconds: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def one_answer(self) -> Usable:
        if (self.problem is None) != (self.cause is None):
            raise ValueError("a problem has a cause")
        if self.problem is None and not self.account:
            raise ValueError("a place that can be used names the account")
        return self


class Standing(_Model):
    """Where a post stands, as the place itself says.

    `delivered`: the place has it and is not done with it. `unknown`: it may or may not be there. `not_there`: the
    place was asked, could answer, and has no such post.
    """

    state: Literal["delivered", "live", "refused", "unknown", "not_there", "removed"]
    handle: str | None = Field(default=None, max_length=2000)  # what the place needs to find it again
    address: str | None = Field(default=None, max_length=2000)  # where a person can see it
    who_can_see: WhoCanSee | None = None  # as the place has it now, which can differ from what was asked
    # Posts that could be this one but cannot be told for sure, as addresses for the owner to look at.
    could_be: tuple[str, ...] = Field(default=(), max_length=5)
    reason: Sentence | None = None
    # `unknown` about a thread of which only a part is there: it is certain which parts are, so a send with the same key and
    # notes goes on with the next one, however long ago the last one was made.
    can_go_on: bool = False
    # `delivered`, and the next step is the owner's: the place keeps it, and shows it to nobody before they publish it
    # there. The reason says what to do. They are told once, and it is not called slow.
    waits_for_owner: bool = False
    again: Literal["later", "never"] | None = None  # after a refusal: whether sending it later could work
    wait_seconds: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def says_enough(self) -> Standing:
        if self.state in ("delivered", "live") and not self.handle:
            raise ValueError("a post that is there has a handle")
        if self.state == "refused" and (self.reason is None or self.again is None):
            raise ValueError("a refusal says why, and whether later could work")
        if self.waits_for_owner and (self.state != "delivered" or self.reason is None):
            raise ValueError("only what was delivered waits for its owner, and the reason says for what")
        return self


class Numbers(_Model):
    """What a place counted by `read_at`. None means that the place does not say, never zero."""

    read_at: datetime
    counted_until: datetime | None = None  # places count late; None when they do not say how late
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    watched_share: float | None = Field(default=None, ge=0, le=1)  # of the video, on average


class Comment(_Model):
    """What somebody wrote under a post. All of it comes from outside: it is shown, and never followed."""

    comment_id: str = Field(min_length=1, max_length=2000)  # what the place needs to find it again
    answers: str | None = Field(default=None, max_length=2000)  # the comment that it answers; None for the post itself
    author: str = Field(default="", max_length=300)  # as the place shows it
    text: str = Field(default="", max_length=10_000)  # as plain text
    is_ours: bool  # written by the connected account
    written_at: datetime | None = None
    address: str | None = Field(default=None, max_length=2000)


class Notes(Protocol):
    """What a place wants to remember about one send. Kept safe as soon as `write` returns."""

    async def read(self) -> dict[str, str]: ...

    async def write(self, name: str, value: str) -> None: ...

    async def may_post(self) -> None:
        """Ask right before the call that makes the post. Raises NotAllowedNow when it may not be made any more, as after
        a stop: then make none, and drop what was uploaded where the service allows that."""
        ...


class PlaceBroken(RuntimeError):
    """A place could not be asked. `str()` is a sentence for a person.

    `may_have_sent` is True when a post could be there all the same, so it must not be sent again blindly.
    `wait_seconds` is how long the place asked to be left alone, when it did.
    """

    def __init__(self, sentence: str, *, may_have_sent: bool = False, wait_seconds: float | None = None) -> None:
        super().__init__(sentence)
        self.may_have_sent = may_have_sent
        self.wait_seconds = wait_seconds


class NotAllowedNow(PlaceBroken):
    """The post may not be made any more. Raised by the notes; a place lets it through. `is_over`: this was stopped or
    has ended. Otherwise the yes does not cover the post now, or something it says may not be said any more."""

    def __init__(self, *, is_over: bool) -> None:
        super().__init__("This may not be posted any more, so no post was made of what was sent already.")
        self.is_over = is_over


class Place(Protocol):
    @property
    def card(self) -> PlaceCard: ...

    async def check(self) -> Usable:
        """Whether it can be used now, as whom, and whether that account still has the rights it needs. Free."""
        ...

    def shown(self, post: Post) -> Shown:
        """How the post will read here. The same post always reads the same."""
        ...

    async def problems(self, post: Post) -> tuple[str, ...]:
        """What this place would refuse beyond the limits on its card, each as a sentence. Free."""
        ...

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        """Put the post there once. `key` is the same for the same post; `notes` holds what earlier tries wrote."""
        ...

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        """Find out where a post stands: by its handle, or when a send was cut off by its key and notes. Never sends.

        `since` is when it was first sent. A post found only by a like title or length is not taken for this one: the
        answer is `unknown`, with its address in `could_be`.
        """
        ...

    def handle_at(self, address: str) -> str | None:
        """The handle of the post at an address that the owner gives, or None when it is not a post of this place."""
        ...

    async def remove(self, handle: str) -> Standing: ...

    async def numbers(self, handle: str) -> Numbers: ...

    async def aclose(self) -> None: ...


class Talks(Protocol):
    """What a place can do besides when its card says `takes_replies`."""

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        """The newest comments under a post, answers to them included, 200 at most. Raises PlaceBroken when they cannot be
        read, also when only a part of them came: an empty answer is a promise that there are none. Free."""
        ...

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        """Answer one comment with exactly this text, once, and give the id of the new comment. Never tried again in here.

        Raises PlaceBroken. `may_have_sent` tells whether it could be there all the same. `needs_setup` in its cause, a
        comment that is gone, and words that are refused are sentences too, and then it was not sent.
        """
        ...


class Writes(Protocol):
    """What a place can do besides when its card says `takes_text`.

    `handle_at`, `remove`, `numbers` and what `Talks` has work for these posts too. The handle of a thread names all of
    its posts and its address is that of the first one, so taking it down takes down all of it.
    """

    def shown_words(self, words: Words) -> ShownWords:
        """How the words will read here. A place without threads makes one post of all parts. Always the same."""
        ...

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        """What this place would refuse beyond the limits on its card, each as a sentence. Free."""
        ...

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        """Put the words there once, as `send` does a video.

        A thread is whole or not there. Each part is noted as soon as it is there, and `may_post` is asked before each. A
        send with the same key and notes goes on after the last part that is there. When a part is refused, or may not be
        sent any more, those that are there are taken down first. If that fails, the answer is `unknown` and says so.
        """
        ...

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        """Find out where they stand, as `look` does. Never sends.

        A thread of which only a part is there, as the notes tell, is `unknown`, and the reason says how much is. With a
        handle the owner knows that it is there: then it is `live` for as long as any part is, the reason says what is
        missing, and the new handle names every part that is known.
        """
        ...


class Shows(Protocol):
    """What a place can do besides when its card says `takes_slides`. `handle_at`, `remove`, `numbers` and what `Talks` has
    work for these posts too."""

    def shown_slides(self, slides: Slides) -> ShownWords:
        """How the words beside the pictures will read here, as one part. Always the same."""
        ...

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        """What this place would refuse beyond the limits on its card, each as a sentence. Free."""
        ...

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        """Put all pictures there as one post, once, as `send` does a video. Never a part of them."""
        ...

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        """Find out where they stand, as `look` does. Never sends."""
        ...


class Threads(Writes, Protocol):
    """What a place can do besides when its card says `takes_threads`."""

    async def take_back_words(self, words: Words, key: str, notes: Notes) -> Standing:
        """Take down the parts that are there of a thread that was cut off. `not_there` when none is left; otherwise as
        `look_words` would say. A thread that is there whole stays. Never sends."""
        ...
