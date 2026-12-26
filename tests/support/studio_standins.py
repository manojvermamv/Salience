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
    MotionOrder,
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
from support.studio_clips import H264, ffmpeg, png
from support.studio_tools import FREE

READ_AT = datetime(2026, 12, 23, tzinfo=UTC)
# What the stand-in eye says of a picture. It has a word of every wish in these tests, so that code finds it likely.
A_PATTERN = "a coloured pattern, like a thing that a robot arm welds and a person checks"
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
            "pick": lambda given: {"numbers": list(range(1, len(given["descriptions"]) + 1))},
            "picture_of": lambda given: {"wanted": f"A thing of: {given['line']}"[:400], "search": ["robot arm"]},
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


class Pictures(Footage):
    """Free pictures, each as a clip as long as the shot, in which the picture moves gently."""

    def __init__(self, clips: Sequence[Path], tool_id: str = "free-pictures", **card: Any) -> None:
        super().__init__(clips, tool_id, **{"origin": "picture", "name": "Free pictures"} | card)


class Graphics(StandIn):
    """Draws the words that are said over a shot. Here it is a pattern that moves, as long as the shot."""

    ability = "shot"

    def __init__(self, tool_id: str = "mac-graphic", **card: Any) -> None:
        super().__init__(tool_id, **{"origin": "graphic", "name": "Graphic"} | card)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder)
        if order.words is None:
            return Plan(why_not="It has no words to show.")
        return Plan(options=(Option(settings={"graphic": True}, price_micros=0),))

    async def make(self, order: ShotOrder, option: Option, key: str, out_dir: Path) -> Job:
        assert order.words is not None
        path = out_dir / "graphic.mp4"
        hue = sum(order.words.text.encode()) % 360  # other words, another file
        source = f"testsrc2=s=480x270:r=30:d={order.seconds:.3f},hue=h={hue}"
        await asyncio.to_thread(ffmpeg, "-f", "lavfi", "-i", source, *H264, path)
        return Job(job_id=key, state="done", files=(MadeFile(path=path, media_type="video/mp4"),))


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
    """Sees what was asked in every picture, judges each, and sees no harm, unless a test says other for a picture.

    As the Mac's own eye does, it is asked about several pictures at once. Without a wish it only describes them. Of
    lettering it says the worst of them all."""

    ability = "eye"

    def __init__(self, *args: Any, **card: Any) -> None:
        super().__init__(*args, **card)
        self.sees: Callable[[str, Path], bool] | None = None
        self.tells: Callable[[Path], str] = lambda _: A_PATTERN  # what it says that a picture shows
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
        shown = [picture.path for picture in order.pictures]
        harm = {picture: self.harm(picture) for picture in shown} if self.harm is not None else {}
        # Where nobody can tell of a doubt, it says no more once it has one.
        is_over = order.ends_at_doubt and any(harm.get(picture, "unclear") != "none" for picture in shown)

        def seen(picture: Path) -> dict[str, Any]:
            would_judge = self.judges(picture)
            judged = would_judge and bool(order.wanted) and not is_over
            matches = judged and (self.sees is None or self.sees(order.wanted, picture))
            return ({"harm": harm[picture]} if harm else {}) | {
                "shows": self.tells(picture) if would_judge else "",
                "matches": matches,
                "judged": judged,
                "focus": [0.4, 0.5],
                "same": self.same if order.same_as else None,
                "made": self.made(picture) if matches and self.made is not None else None,
            }

        pictures = [seen(picture) for picture in shown]
        match = [picture for picture, one in zip(shown, pictures, strict=True) if one["matches"]]
        measured = order.clip is not None and self.by_itself is not None
        answer: dict[str, Any] = {
            "pictures": pictures,
            "motion": {"by_itself": self.by_itself, "camera": 0.1} if measured else None,
        }
        if self.overlay is not None:
            answer["overlay"] = max(map(self.overlay, shown), key=("none", "unclear", "seen").index)
        if self.made is not None:
            made = map(self.made, match)
            answer["made"] = max(made, key=("filmed", "unclear", "drawn").index, default="unclear")
        return Job(job_id=key, state="done", answer=answer)


class Ear(StandIn):
    """Hears in a finished video what a test tells it to, and in a single take what was spoken, unless `mishears` says
    something else for those words."""

    ability = "ear"

    def __init__(self, *args: Any, **card: Any) -> None:
        super().__init__(*args, **card)
        self.hears = ""
        self.mishears: Callable[[str], str] = lambda said: said
        self.word_ms: int | None = None  # how long each word takes, for an ear that says when it hears each

    async def make(self, order: EarOrder, option: Option, key: str, out_dir: Path) -> Job:
        assert order.sound.is_file()
        said = SAID.get(order.sound.stem.removeprefix("take-"))
        text = self.hears if said is None else self.mishears(said)
        answer: dict[str, Any] = {"text": text, "language": order.language}
        if (each := self.word_ms) is not None:
            heard = enumerate(text.lower().split())
            answer["words"] = [{"text": word, "start_ms": at * each, "end_ms": (at + 1) * each} for at, word in heard]
        return Job(job_id=key, state="done", answer=answer)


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


class Motion(StandIn):
    """Draws a bar for every text for all of its time: yellow for captions, pink for headlines. `filters` can spoil it."""

    ability = "motion"
    filters = ""
    keeps_places = True

    async def make(self, order: MotionOrder, option: Option, key: str, out_dir: Path) -> Job:
        colour, usual = ("yellow", order.height // 2) if order.role == "caption" else ("magenta", order.height // 5)
        bars = []
        for one in order.texts:
            top, tall = (one.place.top, one.place.bottom - one.place.top) if one.place and self.keeps_places else (usual, order.height // 20)
            when = f"between(t,{one.start_ms / 1000 - 0.01},{one.end_ms / 1000 - 0.01})"
            bar = f"x=iw/4:y={top}:w=iw/2:h={tall}:c={colour}:t=fill:replace=1:enable='{when}'"
            bars.append(f"drawbox={bar}")
        source = f"color=black@0:s={order.width}x{order.height}:r={order.fps}:d={order.seconds},format=rgba"
        clip = out_dir / "moving.mov"
        ffmpeg("-f", "lavfi", "-i", ",".join([source, *bars, *filter(None, [self.filters])]), "-c:v", "qtrle", clip)
        return Job(job_id=key, state="done", files=(MadeFile(path=clip, media_type="video/quicktime"),))
