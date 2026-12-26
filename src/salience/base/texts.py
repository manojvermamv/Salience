"""A text that was written here: the words that are posted, with the sources of what they say.

The studio writes the lines and checks them. Here they become the posts that a person reads and that go out: the same in
every place, letter for letter, from the moment that the text is written.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from salience.base.payloads import ClaimRecord, SlideShown, TextFact, WordsOrder
from salience.base.post_words import sources_under
from salience.posting.letters import unseen
from salience.studio.production import Production, posts_of
from salience.studio.texts import PARAGRAPH, as_read

WRITTEN_HERE = "salience"
# "@name" in the words of an article would call somebody in many places. "name@mail" and addresses are left alone.
_CALLS = re.compile(r"(?<!\w)[@＠]+(?=[\w\[])")
_ADDRESS = re.compile(r"(https?://\S+)")


def order_of(video: Production, claims: Iterable[ClaimRecord]) -> WordsOrder:
    """The posts of a text. Each source stands under every post that tells something from it, where there is room, since
    each post can be shared alone. One that has room under none stands in a further post of the thread, as long as it may
    have more. One that fits nowhere is left out."""
    if video.text is None:
        raise ValueError("only a text becomes posts")
    most, known, language = video.text.characters, list(claims), video.intent.language
    parts: list[str] = []
    told, wanted = set[str](), dict[str, None]()
    for post in posts_of(video):
        body, between = _as_seen(as_read(post)), PARAGRAPH
        for source in map(_as_seen, sources_under(post, language, known)):
            wanted[source] = None
            if len(body) + len(between) + len(source) <= most:
                body, between = f"{body}{between}{source}", "\n"
                told.add(source)
        parts.append(body)
    for source in wanted:
        if source in told or len(source) > most:
            continue
        if len(parts) > len(posts_of(video)) and len(parts[-1]) + 1 + len(source) <= most:
            parts[-1] = f"{parts[-1]}\n{source}"
        elif len(parts) < video.text.posts:
            parts.append(source)
    return WordsOrder(parts=parts, language=language, made_with_ai=True, written_by=WRITTEN_HERE)


def order_of_slides(video: Production, claims: Iterable[ClaimRecord], drawn: Sequence[dict[str, Any]]) -> WordsOrder:
    """The slides that were drawn, with what the cover says beside them and as many addresses of sources as there is room
    for. The last slide names all of them, and nobody can click on that."""
    if video.text is None or not video.text.slides:
        raise ValueError("only slides become a post of slides")
    language = video.intent.language
    headline = body = _as_seen(video.headline)
    between = PARAGRAPH
    for source in map(_as_seen, sources_under(video.lines, language, claims)):
        if len(body) + len(between) + len(source) <= video.text.characters:
            body, between = f"{body}{between}{source}", "\n"
    return WordsOrder(
        parts=[body], language=language, made_with_ai=True, written_by=WRITTEN_HERE, headline=headline,
        slides=[SlideShown(sha256=one["sha256"], says=one["says"]) for one in drawn],
    )


def without_room(video: Production, claims: Iterable[ClaimRecord], order: WordsOrder) -> str | None:
    """That some sources are not named with their address, for whoever says yes; None when all are."""
    whole = "\n".join(order["parts"])
    known = map(_as_seen, sources_under(video.lines, order["language"], claims))
    count = sum(source not in whole for source in known)
    if not count:
        return None
    sources = "one source" if count == 1 else f"{count} sources"
    return f"There was no room for the address of {sources}. The request names {'it' if count == 1 else 'them'}."


def facts_under(video: Production, claims: Sequence[ClaimRecord]) -> list[TextFact]:
    """What the text rests on, in the order in which it is told."""
    known = {claim["claim_id"]: claim for claim in claims}
    return [
        TextFact(text=claim["text"], said_by=claim.get("said_by", ""), address=claim.get("address", ""))
        for claim_id in video.claim_ids
        if (claim := known.get(claim_id)) is not None
    ]


def written_sentence(order: WordsOrder) -> str:
    if "slides" in order:
        return f"The slides are written, checked and drawn: {len(order['slides'])} pictures."
    count = len(order["parts"])
    return f"The text is written and checked: {'one post' if count == 1 else f'a thread of {count} posts'}."


def _as_seen(text: str) -> str:
    """Without what a reader cannot see, since a yes is for what is read, and without what calls somebody by name."""
    while (letter := unseen(text)) is not None:
        text = text.replace(chr(int(letter.removeprefix("U+"), 16)), "")
    # Every second piece is an address, which has to stay as it is.
    return "".join(piece if at % 2 else _CALLS.sub("", piece) for at, piece in enumerate(_ADDRESS.split(text)))
