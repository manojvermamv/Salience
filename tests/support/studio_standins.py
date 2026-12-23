"""Free stand-in tools for everything a video needs. Sounds and clips are made by FFmpeg on the spot."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from salience.studio.contracts import (
    Ability,
    Cancelled,
    EarOrder,
    EyeOrder,
    Job,
    Limits,
    MadeFile,
    MusicOrder,
    Option,
    Order,
    Plan,
    ShotOrder,
    Source,
    TitlesOrder,
    ToolCard,
    VoiceOrder,
    WordTime,
    WriterOrder,
)
from support.studio_clips import ffmpeg, png
from support.studio_tools import FREE

READ_AT = datetime(2026, 12, 23, tzinfo=UTC)
SAID: dict[str, str] = {}  # by take, what the stand-in voice spoke, since its sounds are only tones


class StandIn:
    """Finishes every job within `start`. `hook`, when set, is awaited first with the order: to wait, count or fail."""

    ability: Ability
    limits = Limits()

    def __init__(self, tool_id: str = "", **card: Any) -> None:
        fields: dict[str, Any] = {
            "tool_id": tool_id or f"stand-in-{self.ability}",
            "version": "1",
            "name": f"Stand-in {self.ability}",
            "ability": self.ability,
            "origin": "recorded" if self.ability in ("shot", "music") else None,
            "limits": self.limits,
            "charge": FREE,
            "cancel": "never",
            "same_key_same_job": True,
        }
        self.card = ToolCard.model_validate(fields | card)
        self.orders: list[Any] = []
        self.hook: Callable[[Any], Any] | None = None

    async def check(self) -> str | None:
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.orders.append(order)
        if self.hook is not None:
            answer = await self.hook(order)
            if isinstance(answer, Job):
                return answer
        job = await self.make(order, option, key, out_dir)
        (out_dir / "job.json").write_text(job.model_dump_json(), encoding="utf-8")
        return job

    async def make(self, order: Any, option: Option, key: str, out_dir: Path) -> Job:
        raise NotImplementedError

    async def look(self, job_id: str, out_dir: Path) -> Job:
        kept = out_dir / "job.json"
        if not kept.is_file():
            return Job(job_id=job_id, state="unknown", reason="It never did this.")
        return Job.model_validate_json(kept.read_text(encoding="utf-8"))

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        pass


def says_no(why: str = "It cannot do that.") -> Job:
    return Job(job_id="no", state="failed", reason=why, again="never", charged_micros=0)


class Writer(StandIn):
    """Answers each task with what the test sets: an answer, or a function of what was given."""

    ability = "writer"

    def __init__(self, script: Any = None, **card: Any) -> None:
        super().__init__(**card)
        self.answers: dict[str, Any] = {
            "script": script,
            "same_meaning": {"adds_nothing": True, "added": ""},
            "search_words": {"phrases": ["robot arm"]},
            "shorten": lambda given: {"line": " ".join(given["line"].split()[:-1])},
        }

    async def make(self, order: WriterOrder, option: Option, key: str, out_dir: Path) -> Job:
        answer = self.answers[order.task]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(order.given)
        if answer is None:
            return says_no()
        return Job(job_id=key, state="done", answer=json.loads(json.dumps(answer)))

    def asked(self, task: str) -> list[dict[str, Any]]:
        return [order.given for order in self.orders if order.task == task]


class Voice(StandIn):
    """Speaks a tone as long as the words take at `rate` words a second, and says when each word comes."""

    ability = "voice"
    limits = Limits(languages=("en",), speed=(0.8, 1.2), word_times=True)

    def __init__(self, *args: Any, rate: float = 2.4, voice: str = "Daniel", **card: Any) -> None:
        super().__init__(*args, **card)
        self.rate = rate
        self.voice = voice
        self.gone: str | None = None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, VoiceOrder)
        if self.gone is not None:
            return Plan(why_not=self.gone)
        price = 0 if self.card.free else 100 * len(order.text)
        return Plan(options=(Option(settings={"voice": order.voice or self.voice}, price_micros=price),))

    async def make(self, order: VoiceOrder, option: Option, key: str, out_dir: Path) -> Job:
        SAID[key] = order.text
        words = order.text.split()
        each = 1000 / self.rate / order.speed
        path = out_dir / "speech.wav"
        await asyncio.to_thread(tone, path, len(words) * each / 1000)
        times = tuple(
            WordTime(text=word, start_ms=round(at * each), end_ms=round((at + 1) * each))
            for at, word in enumerate(words)
        )
        return Job(job_id=key, state="done", files=(MadeFile(path=path, media_type="audio/wav"),), words=times)


def tone(path: Path, seconds: float, hz: int = 440) -> None:
    # It swells and glides, so that no stretch of it looks like another when sounds are compared.
    swell = f"0.3*(1+sin(7*t+t*t))/2*sin(2*PI*({hz}+90*t)*t)"
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='{swell}':s=48000:d={seconds:.3f}", path)


class Footage(StandIn):
    """Offers the clips it is given, best first, for any words. A find that was refused is not offered again."""

    ability = "shot"

    def __init__(self, clips: Sequence[Path], *args: Any, **card: Any) -> None:
        super().__init__(*args, **card)
        self.clips = list(clips)
        self.planned: list[ShotOrder] = []
        self.finds: Callable[[ShotOrder], Sequence[Path]] | None = None
        self.source: dict[str, Any] = {}

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder)
        self.planned.append(order)
        clips = self.clips if self.finds is None else self.finds(order)
        options = [self._option(clip, out_dir) for clip in clips if clip.stem not in order.already_refused]
        return Plan(options=tuple(options)) if options else Plan(why_not="It has nothing for these words.")

    def _option(self, clip: Path, out_dir: Path) -> Option:
        previews = [out_dir / f"preview-{clip.stem}-{number}.jpg" for number in range(3)]
        for preview in previews:
            preview.write_bytes(f"a small picture called {preview.name}".encode())
        source = Source.model_validate(
            {
                "item": clip.stem,
                "page_url": f"https://footage.example/{clip.stem}",
                "title": f"The clip {clip.stem}",
                "author": "Ada Example",
                "licence": "cc-by",
                "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                "read_at": READ_AT,
            }
            | self.source
        )
        return Option(settings={"clip": str(clip)}, price_micros=0, source=source, previews=tuple(previews))

    async def make(self, order: ShotOrder, option: Option, key: str, out_dir: Path) -> Job:
        to = out_dir / "clip.mp4"
        shutil.copy(option.settings["clip"], to)
        return Job(job_id=key, state="done", files=(MadeFile(path=to, media_type="video/mp4"),))


class Tunes(StandIn):
    ability = "music"

    def __init__(self, *args: Any, seconds: float = 6, **card: Any) -> None:
        super().__init__(*args, **card)
        self.seconds = seconds
        self.nothing = False

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, MusicOrder)
        if self.nothing or "tune" in order.already_refused:
            return Plan(why_not="It has nothing for these words.")
        source = Source(
            item="tune",
            page_url="https://tunes.example/tune",
            title="A calm tune",
            author="Bo Example",
            licence="cc-by",
            licence_url="https://creativecommons.org/licenses/by/4.0/",
            read_at=READ_AT,
        )
        return Plan(options=(Option(settings={}, price_micros=0, source=source),))

    async def make(self, order: MusicOrder, option: Option, key: str, out_dir: Path) -> Job:
        path = out_dir / "tune.wav"
        await asyncio.to_thread(tone, path, self.seconds, 180)
        return Job(job_id=key, state="done", files=(MadeFile(path=path, media_type="audio/wav"),))


class Eye(StandIn):
    """Sees what was asked in every picture, judges each, and sees no harm, unless a test says other for a picture."""

    ability = "eye"

    def __init__(self, *args: Any, **card: Any) -> None:
        super().__init__(*args, **card)
        self.sees: Callable[[str, Path], bool] | None = None
        self.judges: Callable[[Path], bool] = lambda _: True
        self.harm: Callable[[Path], str] | None = lambda _: "none"  # None for an eye that knows nothing of harm
        self.overlay: Callable[[Path], str] | None = lambda _: "none"  # None for one that knows nothing of it
        self.made: Callable[[Path], str] | None = lambda _: "filmed"  # None for one that knows nothing of it
        self.by_itself: float | None = 0.4
        self.same: bool | None = True

    @property
    def asked(self) -> list[Path]:
        """Every picture that it was shown, in order."""
        return [picture.path for order in self.orders for picture in order.pictures]

    async def make(self, order: EyeOrder, option: Option, key: str, out_dir: Path) -> Job:
        def seen(picture: Path) -> dict[str, Any]:
            judged = self.judges(picture)
            matches = self.sees is None or self.sees(order.wanted, picture)
            told: dict[str, Any] = {"judged": judged, "harm": self.harm(picture)} if self.harm is not None else {}
            return told | {
                "shows": "a coloured pattern" if judged else "",
                "matches": judged and matches,
                "focus": [0.4, 0.5],
                "same": self.same if order.same_as else None,
            }

        measured = order.clip is not None and self.by_itself is not None
        return Job(
            job_id=key,
            state="done",
            answer={
                "pictures": [seen(picture.path) for picture in order.pictures],
                "motion": {"by_itself": self.by_itself, "camera": 0.1} if measured else None,
            }
            | ({"overlay": self.overlay(order.pictures[0].path)} if self.overlay is not None else {})
            | ({"made": self.made(order.pictures[0].path)} if self.made is not None else {}),
        )


class Ear(StandIn):
    """Hears in a finished video what a test tells it to, and in a single take what was spoken, unless `mishears` says
    something else for those words."""

    ability = "ear"

    def __init__(self, *args: Any, **card: Any) -> None:
        super().__init__(*args, **card)
        self.hears = ""
        self.mishears: Callable[[str], str] = lambda said: said

    async def make(self, order: EarOrder, option: Option, key: str, out_dir: Path) -> Job:
        assert order.sound.is_file()
        said = SAID.get(order.sound.stem.removeprefix("take-"))
        text = self.hears if said is None else self.mishears(said)
        return Job(job_id=key, state="done", answer={"text": text, "language": order.language})


class Titles(StandIn):
    ability = "titles"

    async def make(self, order: TitlesOrder, option: Option, key: str, out_dir: Path) -> Job:
        files = []
        for number, card in enumerate(order.cards):
            top = order.height // 2 if card.role == "caption" else order.height // 5
            box = (order.width // 4, top, order.width * 3 // 4, top + order.height // 20)
            path = png(out_dir / f"card-{number}.png", order.width, order.height, (255, 255, 255, 255), box=box)
            files.append(MadeFile(path=path, media_type="image/png"))
        return Job(job_id=key, state="done", files=tuple(files))
