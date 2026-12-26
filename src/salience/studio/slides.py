"""Slides from the brief's checked claims: a cover, one claim on each slide, and the sources on the last one.

They are written and checked line by line as a text is (see `texts`), and each post of that text is one slide. Here the
lines become slides, and here it is looked at in plain code whether every one can be read: before anything is drawn by
its words, and after it by where the browser put them. A text that does not fit is a fault with a sentence. It is never
cut, and nobody is asked for a yes before it is mended.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, NamedTuple, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from salience.shared.wording import listed
from salience.studio.own_words import BriefClaim, in_english
from salience.studio.production import FEWEST_SLIDES, MOST_SLIDES, Line, Production, posts_of, words_of
from salience.studio.quoting import statements
from salience.studio.scenes import NumberScene, why_not

WIDTH, HEIGHT = 1080, 1350  # points of each picture. Every network that shows several takes this shape whole
MARGIN = 80  # points at each side on which nothing stands. Tools for slides keep 60 to 80
# Words. No study says how many are best: makers of slides advise fewer than 10 in the hook and 35 to 45 on a slide.
MOST_HOOK_WORDS = 10
MOST_WORDS = 40
SHORT_LETTERS = 240  # in how many letters the writer is asked to say what has more words than that
_LONGEST_ADDRESS = 60  # letters. Of a longer one only the site is named on the slide

Role = Literal["hook", "figure", "text", "source", "heading", "entry"]


class Letters(NamedTuple):
    """How large the letters of a role may be, in points of the picture."""

    smallest: int
    largest: int


# A phone shows the 1080 points on a width of about 390 of its own, so 44 of them are 16 there, as in an app's texts,
# and 30 are 11, as in its small print.
LETTERS: dict[Role, Letters] = {
    "hook": Letters(72, 124),
    "figure": Letters(96, 160),
    "text": Letters(44, 84),
    "source": Letters(30, 40),
    "heading": Letters(56, 72),
    "entry": Letters(30, 40),
}
_SOURCES = {"de": "Quellen", "es": "Fuentes", "it": "Fonti", "pt": "Fontes"}  # in English and French it is the same


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Block(_Model):
    """A checked claim as a slide shows it: its words, and apart from them who says it and from when it is."""

    text: str
    source: str = ""


class Slide(_Model):
    kind: Literal["cover", "claim", "sources"]
    heading: str = ""  # the hook of the cover, and the word above the sources
    blocks: tuple[Block, ...] = ()  # more than one only where claims are only fair together
    figure: str = ""  # a number of the claim that is drawn large above its words
    lines: tuple[str, ...] = ()  # the sources, one for each article

    @property
    def says(self) -> str:
        """All its words, for whoever cannot see the picture. The large number stands in them already."""
        told = [part for block in self.blocks for part in (block.text, block.source)]
        return "\n".join(part for part in (self.heading, *told, *self.lines) if part)

    @property
    def texts(self) -> tuple[tuple[Role, str], ...]:
        """What is drawn, from top to bottom."""
        if self.kind == "cover":
            return (("hook", self.heading),)
        if self.kind == "sources":
            return (("heading", self.heading), *(("entry", line) for line in self.lines))
        told: list[tuple[Role, str]] = [("figure", self.figure)] if self.figure else []
        for block in self.blocks:
            told += [("text", block.text), *([("source", block.source)] if block.source else [])]  # type: ignore[list-item]
        return tuple(told)


class Lettered(_Model):
    """One text as it was drawn: its words, how large its letters are, and the place that they take."""

    role: Role
    text: str
    size: float
    left: float
    top: float
    right: float
    bottom: float


class Drawn(_Model):
    picture: bytes  # a JPEG file
    letters: tuple[Lettered, ...]


class SlideDrawer(Protocol):
    """What draws slides. It is asked on this computer and costs nothing."""

    async def check(self) -> str | None:
        """Why it cannot draw here, as a sentence, or None when it can."""
        ...

    async def draw(self, slides: Sequence[Slide]) -> tuple[Drawn, ...]:
        """Each slide as a picture, with where its words are. Raises BrowserMissing or BrowserFailed."""
        ...


# --- What stands on them


def deck_of(
    video: Production, claims: Sequence[BriefClaim], stored: Mapping[str, Mapping[str, Any]]
) -> tuple[Slide, ...]:
    """The slides of a text whose lines are written. `stored` are the claims under them, with the article of each."""
    known = {claim.claim_id: claim for claim in claims}
    slides = [Slide(kind="cover", heading=" ".join(video.headline.split()))]
    where: dict[str, list[str]] = {}
    for number, post in enumerate(posts_of(video), 2):
        blocks = []
        for line in post:
            named = [
                (_named(stored.get(one, {}), known.get(one)), sources_line(stored.get(one, {}), known.get(one)))
                for one in line.claim_ids
            ]
            for _, entry in named:
                if entry and str(number) not in where.setdefault(entry, []):
                    where[entry].append(str(number))
            blocks.append(_block(line, listed([name for name, _ in named if name])))
        figure = _figure(blocks[0].text, video.intent.language) if len(blocks) == 1 else ""
        slides.append(Slide(kind="claim", blocks=tuple(blocks), figure=figure))
    heading = _SOURCES.get(video.intent.language.split("-")[0].lower(), "Sources")
    entries = tuple(f"{', '.join(numbers)}. {entry}" for entry, numbers in where.items())
    return (*slides, Slide(kind="sources", heading=heading, lines=entries))


def _block(line: Line, article: str) -> Block:
    """A line whose words say themselves who says it has that apart, as a graphic has. Any other names its article."""
    words = words_of(line.text)
    return Block(text=" ".join(words.text.split()), source=" ".join(words.source.split()) or article)


def _figure(text: str, language: str) -> str:
    """The first number that may stand alone. It is asked by the rule for graphics, which knows English only: a number
    that is a guess, a limit or somebody's hope is not drawn as a plain one."""
    if not in_english(language):
        return ""
    figures = (one.figure.text for one in statements(text) if one.figure is not None)
    return next((one for one in figures if why_not(NumberScene(figure=one), text) is None), "")


def _proof(stored: Mapping[str, Any]) -> Mapping[str, Any]:
    provenance = stored.get("provenance")
    proof = provenance.get("proof") if isinstance(provenance, dict) else None
    return proof if isinstance(proof, dict) else {}


def _named(stored: Mapping[str, Any], claim: BriefClaim | None) -> str:
    """Who published it and on which day, as far as it is known."""
    proof = _proof(stored)
    said_by = proof.get("said_by")
    who = said_by if isinstance(said_by, str) else (claim.said_at or claim.said_by) if claim is not None else ""
    try:
        day = datetime.fromisoformat(proof.get("published_at") or "").date().isoformat()
    except (TypeError, ValueError):
        day = ""
    return ", ".join(part for part in (" ".join(who.split()), day) if part)


def sources_line(stored: Mapping[str, Any], claim: BriefClaim | None) -> str:
    """An article as the last slide names it; empty when nothing is known of it. Nobody can click on a picture, so its
    address is as short as it can be found by, and the text beside the slides has it in full."""
    address = _proof(stored).get("address")
    try:
        parts = urlsplit(address if isinstance(address, str) else "")
        site = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return _named(stored, claim)
    whole = f"{site}{parts.path.rstrip('/')}"
    return ", ".join(part for part in (_named(stored, claim), whole if len(whole) <= _LONGEST_ADDRESS else site) if part)


# --- What is wrong with them


def count_words(text: str) -> int:
    return len(text.split())


def is_short(line: str) -> bool:
    """Whether a line has few enough words for a slide. Who says it stands apart and does not count."""
    return count_words(words_of(line).text) <= MOST_WORDS


def faults_in(slides: Sequence[Slide]) -> tuple[str, ...]:
    """What is wrong with a deck before it is drawn, each as a sentence."""
    return tuple(_faults_in(slides))


def _faults_in(slides: Sequence[Slide]) -> Iterator[str]:
    if len(slides) < FEWEST_SLIDES:
        yield f"There have to be at least {FEWEST_SLIDES} slides: a cover, a fact and the sources."
        return
    if len(slides) > MOST_SLIDES:
        yield f"There are {len(slides)} slides, and {MOST_SLIDES} are the most."
    if slides[0].kind != "cover":
        yield "The first slide has to be the cover."
    if slides[-1].kind != "sources":
        yield "The last slide has to list the sources."
    if any(slide.kind != "claim" for slide in slides[1:-1]):
        yield "Between the cover and the sources each slide has to tell a fact."
    said: dict[str, int] = {}
    for number, slide in enumerate(slides, 1):
        yield from _faults_of(number, slide)
        same = " ".join(re.findall(r"\w+", " ".join(block.text for block in slide.blocks).casefold()))
        if same and said.setdefault(same, number) != number:
            yield f"Slides {said[same]} and {number} say the same."


def _faults_of(number: int, slide: Slide) -> Iterator[str]:
    if slide.kind == "sources":
        if not slide.lines:
            yield f"Slide {number} names no source, since none is known for these facts."
        return
    words = slide.heading if slide.kind == "cover" else " ".join(block.text for block in slide.blocks)
    count, most = count_words(words), MOST_HOOK_WORDS if slide.kind == "cover" else MOST_WORDS
    if not count:
        yield f"Slide {number} has no words."
    elif count > most:
        yield f"Slide {number} has {count} words, and {most} are the most."
    if any(not block.source for block in slide.blocks):
        yield f"Slide {number} does not say where it is from."
    if slide.figure and slide.figure not in words:
        yield f"“{slide.figure}” on slide {number} is not in its words."


def faults_seen(number: int, slide: Slide, drawn: Drawn) -> tuple[str, ...]:
    """What is wrong with a slide as it was drawn, each as a sentence."""
    found = dict[str, None]()
    wanted = [(role, _joined(text)) for role, text in slide.texts]
    if [(one.role, _joined(one.text)) for one in drawn.letters] != wanted or not drawn.picture:
        found[f"Slide {number} did not come out with the words that were checked."] = None
    for one in drawn.letters:
        is_inside = (
            MARGIN <= one.left <= one.right <= WIDTH - MARGIN and MARGIN <= one.top <= one.bottom <= HEIGHT - MARGIN
        )
        if not is_inside:
            found[f"Slide {number} has more text than fits on it."] = None
        if one.size < LETTERS[one.role].smallest:
            found[f"The letters on slide {number} are too small to read on a phone."] = None
    return tuple(found)


def _joined(text: str) -> str:
    """Without the breaks between lines, which are wherever there was room."""
    return "".join(text.split())
