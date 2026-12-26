"""What the tools that order clips from a video AI have in common: how an order is said in words, and how a job is told."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from salience.studio.contracts import Job, MadeFile, PictureFile, ShotOrder
from salience.studio.tools.http import kind_of

# From words alone, from a first picture, or with pictures of who and what is in it.
Way = Literal["text", "picture", "characters"]
CLIP_BYTES = 500_000_000
LOOK_AGAIN_SECONDS = 5.0

_FRAMING = {"wide": "wide shot", "medium": "medium shot", "close": "close-up"}
_MOVES = {
    "still": "not moving",
    "pan": "slowly panning",
    "tilt": "slowly tilting",
    "push_in": "slowly moving in",
    "pull_out": "slowly moving back",
    "follow": "following what happens",
    "orbit": "circling around",
    "handheld": "handheld",
}
_SHAPES = {"9:16": 9 / 16, "16:9": 16 / 9, "1:1": 1.0, "4:5": 4 / 5, "3:4": 3 / 4}


def way_of(order: ShotOrder) -> Way:
    if order.first_frame is not None:
        return "picture"
    return "characters" if order.pictures else "text"


def pictures_for(order: ShotOrder, way: Way) -> list[PictureFile]:
    if way == "picture":
        return [picture for picture in (order.first_frame, order.last_frame) if picture is not None]
    return list(order.pictures) if way == "characters" else []


def in_words(order: ShotOrder, way: Way) -> str:
    """The whole order in words, since the models have no other field for style, camera, cast or what to avoid."""
    parts = [order.wanted]
    places = {picture.sha256: number for number, picture in reversed(list(enumerate(order.pictures, start=1)))}
    for character in order.characters:
        shown = [f"image {places[sha]}" for sha in character.pictures if sha in places] if way == "characters" else []
        parts.append(f"{character.name}{' is shown in ' + ' and '.join(shown) if shown else ''}: {character.looks}")
    parts += _spoken(order)
    if order.style:
        parts.append(f"Style: {order.style}")
    camera = [_FRAMING[order.camera.framing]] if order.camera.framing else []
    camera += [_MOVES[order.camera.move]] if order.camera.move else []
    if camera:
        parts.append(f"Camera: {', '.join(camera)}")
    if order.avoid:
        parts.append(f"Do not show: {order.avoid}")
    return " ".join(part.strip().rstrip(".") + ("" if part.strip().endswith("”") else ".") for part in parts)


def _spoken(order: ShotOrder) -> list[str]:
    """Who says what, and when. Whoever has a recording too is told of it by the tool, in the words of its service."""
    if not order.speech:
        return []
    names = {one.character_id: one.name for one in order.characters}
    language = LANGUAGES.get(order.language.split("-")[0].casefold(), order.language)
    said = [
        f"At second {one.start_seconds:.1f} {names.get(one.speaker, one.speaker)} says in {language}: “{one.text}”"
        for one in order.speech
    ]
    only = "One continuous shot without a cut. The lips of whoever speaks move with the words. Nobody says anything else. No music, no captions"
    return [*said, only]


def cut_to(words: str, most: int) -> str:
    """The words, or as many whole sentences or at least whole words of them as fit."""
    if _length(words) <= most:
        return words
    kept = words
    while _length(kept) > most:
        kept = kept[: len(kept) - max(1, (_length(kept) - most) // 2)]
    for end in (". ", " "):
        if (at := kept.rfind(end)) > len(kept) // 2:
            return kept[: at + 1].strip()
    return kept


def _length(words: str) -> int:
    """As services count it, in the units of UTF-16."""
    return len(words.encode("utf-16-le")) // 2


def lasting(seconds: float, allowed: Sequence[int]) -> int | None:
    """The shortest length that the model makes and that is long enough, or None when there is none."""
    return min((one for one in allowed if one >= math.ceil(seconds - 1e-6)), default=None)


def shape_of(width: int, height: int) -> str:
    return min(_SHAPES, key=lambda name: abs(math.log(_SHAPES[name] * height / width)))


def said_of(order: ShotOrder, way: Way, duration: int, shape: str, *, seed: bool, lines: int, best: int) -> list[str]:
    """What will differ from the order, each as a sentence."""
    differs = []
    if duration > order.seconds:
        differs.append(f"The clip is {duration} seconds long, a little longer than asked.")
    if way == "picture":
        differs.append("Its shape is that of the first picture.")
        if order.pictures:
            differs.append("It starts from the first picture, so the characters' own pictures are not used.")
    elif shape != order.aspect:
        differs.append(f"It is made in the shape {shape} and has to be cut to {order.aspect}.")
    if order.seed is not None and not seed:
        differs.append("It takes no seed, so making it again gives another clip.")
    if lines < best:
        softer = "a little softer" if lines >= 720 else "soft, as a draft is"
        differs.append(f"It is made with {lines} lines, so it is {softer}.")
    return differs


# As the makers of these models name them in English.
LANGUAGES = {
    "ar": "Arabic", "bn": "Bengali", "de": "German", "en": "English", "es": "Spanish", "fr": "French", "gu": "Gujarati",
    "hi": "Hindi", "id": "Indonesian", "it": "Italian", "ja": "Japanese", "kn": "Kannada", "ko": "Korean",
    "ml": "Malayalam", "mr": "Marathi", "pa": "Punjabi", "pl": "Polish", "pt": "Portuguese", "ru": "Russian",
    "ta": "Tamil", "te": "Telugu", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "vi": "Vietnamese",
    "zh": "Chinese",
}  # fmt: skip


# --- How a job stands


def working(job_id: str) -> Job:
    return Job(job_id=job_id, state="working", wait_seconds=LOOK_AGAIN_SECONDS)


def done(job_id: str, clip: Path, charged: int | None = None) -> Job:
    file = MadeFile(path=clip, media_type=kind_of(clip) or "video/mp4")
    return Job(job_id=job_id, state="done", files=(file,), charged_micros=charged)


def failed(job_id: str, reason: str, again: Literal["now", "later", "never"], charged: int | None = None) -> Job:
    return Job(job_id=job_id, state="failed", reason=reason, again=again, charged_micros=charged)

