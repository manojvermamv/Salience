"""Proves the shared suite: good tools pass, and for each rule there are tools that break only it and are caught."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from salience.studio.contracts import (
    Cancelled,
    EarAnswer,
    EarOrder,
    EyeOrder,
    Job,
    Licence,
    Limits,
    MadeFile,
    Option,
    Order,
    PictureFile,
    Plan,
    ShotOrder,
    Source,
    TitleCard,
    TitlesOrder,
    ToolBroken,
    ToolCard,
    VoiceOrder,
)
from support.studio_tools import (
    FREE,
    FreeVoice,
    PaidMaker,
    PretendService,
    free_voice_cases,
    paid_maker_cases,
)
from support.tool_contract import RuleBroken, ToolCases, check_tool

SECRET = "sk-made-up-4711"
Change = Callable[[ToolCases], ToolCases]


async def try_voice(tool: type[FreeVoice], out_dir: Path, change: Change = lambda cases: cases) -> None:
    spoken: list[str] = []
    cases = change(free_voice_cases(out_dir, spoken))
    await check_tool(lambda: tool(spoken), replace(cases, wait_seconds=0.3))


async def try_maker(tool: type[PaidMaker], out_dir: Path, change: Change = lambda cases: cases) -> None:
    service = PretendService()
    cases = change(paid_maker_cases(out_dir, service, SECRET))
    await check_tool(lambda: tool(service, SECRET), replace(cases, wait_seconds=0.3))


# --- Good tools


@pytest.mark.asyncio
async def test_good_tools_pass(tmp_path: Path) -> None:
    await try_voice(FreeVoice, tmp_path / "voice")
    await try_maker(PaidMaker, tmp_path / "maker")


class Letterer(FreeVoice):
    CARD = ToolCard(
        tool_id="letterer",
        version="1",
        name="Letterer",
        ability="titles",
        charge=FREE,
        cancel="never",
        same_key_same_job=True,
    )

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        assert isinstance(order, TitlesOrder)
        if not (out_dir / "1.png").exists():
            self.spoken.append(key)
            for number, card in enumerate(order.cards, 1):
                (out_dir / f"{number}.png").write_bytes(b"\x89PNG" + card.text.encode())
        return await self.look(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        made = sorted(out_dir.glob("*.png"))
        if not made:
            return Job(job_id=job_id, state="unknown")
        files = tuple(MadeFile(path=path, media_type="image/png") for path in made)
        return Job(job_id=job_id, state="done", files=files)


class Ear(FreeVoice):
    CARD = Letterer.CARD.model_copy(
        update={"tool_id": "ear", "name": "Ear", "ability": "ear", "limits": Limits(word_times=True)}
    )
    ANSWER: dict[str, Any] = {"text": "Robots weld.", "words": [{"text": "Robots", "start_ms": 0, "end_ms": 300}]}

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not (out_dir / "heard.txt").exists():
            self.spoken.append(key)
            (out_dir / "heard.txt").touch()
        return await self.look(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not (out_dir / "heard.txt").exists():
            return Job(job_id=job_id, state="unknown")
        return Job(job_id=job_id, state="done", answer=self.ANSWER)


class EarWithoutTimes(Ear):
    ANSWER = {"text": "Robots weld."}


@pytest.mark.asyncio
async def test_an_ear_that_promises_word_times_gives_them_in_its_answer(tmp_path: Path) -> None:
    def listens(cases: ToolCases) -> ToolCases:
        return replace(cases, order=EarOrder(sound=tmp_path / "line.wav", language="en"))

    await try_voice(Ear, tmp_path / "good", listens)
    with pytest.raises(RuleBroken, match="promises the time of each word"):
        await try_voice(EarWithoutTimes, tmp_path / "bad", listens)


def test_what_an_ear_says_may_leave_out_the_times_and_say_more_than_is_asked() -> None:
    assert EarAnswer.model_validate({"text": "Hello", "language": "en", "model": "x"}) == EarAnswer(text="Hello")
    assert EarAnswer.model_validate(Ear.ANSWER).words[0].end_ms == 300


class Eye(FreeVoice):
    CARD = Letterer.CARD.model_copy(update={"tool_id": "eye", "name": "Eye", "ability": "eye"})

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not (out_dir / "seen.txt").exists():
            self.spoken.append(key)
            (out_dir / "seen.txt").write_text("a robot")
        return await self.look(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not (out_dir / "seen.txt").exists():
            return Job(job_id=job_id, state="unknown")
        return Job(job_id=job_id, state="done", answer={"shows": "a robot"})


class Footage(FreeVoice):
    """Finds clips that others filmed. Each is under its own licence."""

    CARD = Letterer.CARD.model_copy(
        update={"tool_id": "footage", "name": "Footage", "ability": "shot", "origin": "recorded"}
    )
    CLIPS: Mapping[str, Licence] = {"weld-1": "cc-by", "weld-2": "public-domain"}

    def may_offer(self, item: str, order: ShotOrder) -> bool:
        return self.CLIPS[item] in order.licences and item not in order.already_refused

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder)
        if order.characters or order.first_frame or order.last_frame:
            return Plan(why_not="Recorded footage cannot follow a cast or a given picture.")
        differs = ("It cannot follow a camera move.",) if order.camera.move else ()
        options = tuple(
            Option(settings={"item": item}, price_micros=0, differs=differs, source=self.source(item))
            for item in self.CLIPS
            if self.may_offer(item, order)
        )
        return Plan(options=options) if options else Plan(why_not="It has nothing that may be used.")

    def source(self, item: str) -> Source | None:
        return Source(
            item=item,
            page_url=f"https://footage.example/{item}",
            title="Welding",
            author="A. Person",
            licence=self.CLIPS[item],
            read_at=datetime(2026, 12, 23, tzinfo=UTC),
        )

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not (out_dir / "clip.mp4").exists():
            self.spoken.append(key)
            (out_dir / "clip.mp4").write_bytes(b"moving picture")
        return await self.look(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not (out_dir / "clip.mp4").exists():
            return Job(job_id=job_id, state="unknown")
        files = (MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),)
        return Job(job_id=job_id, state="done", files=files)


def filming(cases: ToolCases) -> ToolCases:
    return replace(cases, order=ShotOrder(wanted="A robot arm welds a car door", seconds=4, aspect="9:16"))


def lettering(cases: ToolCases) -> ToolCases:
    cards = (TitleCard(text="Robots", role="headline"), TitleCard(text="weld", role="caption"))
    return replace(cases, order=TitlesOrder(cards=cards, width=1080, height=1920))


def looking(cases: ToolCases) -> ToolCases:
    picture = PictureFile(sha256="0" * 64, path=Path("/studio/frame.png"))
    return replace(cases, order=EyeOrder(pictures=(picture,), wanted="A robot"))


@pytest.mark.asyncio
async def test_good_tools_of_other_kinds_pass(tmp_path: Path) -> None:
    await try_voice(Letterer, tmp_path / "titles", lettering)
    await try_voice(Eye, tmp_path / "eye", looking)
    await try_voice(Footage, tmp_path / "footage", filming)


class CannotPriceItsBestOption(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plan = await super().plan(order, out_dir)
        dearer = tuple(option.model_copy(update={"price_micros": None}) for option in plan.options)
        return plan.model_copy(update={"options": dearer + plan.options})


@pytest.mark.asyncio
async def test_a_paid_tool_may_leave_one_option_without_a_price(tmp_path: Path) -> None:
    # The studio only leaves that option out.
    await try_maker(CannotPriceItsBestOption, tmp_path)


@pytest.mark.asyncio
async def test_a_tool_can_be_made_asynchronously(tmp_path: Path) -> None:
    spoken: list[str] = []

    async def make() -> FreeVoice:
        return FreeVoice(spoken)

    await check_tool(make, free_voice_cases(tmp_path, spoken))


def test_the_guides_program_and_test_work_as_they_are_written(tmp_path: Path) -> None:
    root = Path(__file__).parents[2]
    guide = (root / "docs" / "dev" / "studio-tools.md").read_text(encoding="utf-8")
    program, test = (part.split("```")[0] for part in guide.split("```python\n")[1:])
    command = tmp_path / "drone"
    command.write_text(program.replace("/usr/bin/env python3", f"{sys.executable} -IS"), encoding="utf-8")
    command.chmod(0o755)
    assert "/full/path/to/drone" in test
    (tmp_path / "test_drone.py").write_text(test.replace("/full/path/to/drone", str(command)), encoding="utf-8")

    run = subprocess.run(
        # The guide keeps the file in tests/unit, where pytest finds `support` by itself.
        [sys.executable, "-m", "pytest", "-q", "-c", root / "pyproject.toml", tmp_path / "test_drone.py"],
        env=os.environ | {"PYTHONPATH": str(root / "tests")},
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert "1 passed" in run.stdout, run.stdout


# --- Bad voices: a free tool that has finished when `start` answers


class CardChanges(FreeVoice):
    reads = 0

    @property
    def card(self) -> ToolCard:
        type(self).reads += 1
        return self.CARD.model_copy(update={"version": str(self.reads)})


class CardOfItsOwnForEachTool(FreeVoice):
    made = 0

    def __init__(self, spoken: list[str]) -> None:
        super().__init__(spoken)
        type(self).made += 1
        self.CARD = FreeVoice.CARD.model_copy(update={"version": str(self.made)})


class CardChangesOnceItHasSpoken(FreeVoice):
    @property
    def card(self) -> ToolCard:
        return self.CARD.model_copy(update={"cancel": "any_time"}) if self.spoken else self.CARD


class CardIsNotValid(FreeVoice):
    CARD = FreeVoice.CARD.model_copy(update={"name": ""})


class CardHasAnOriginThatIsNotForVoices(FreeVoice):
    CARD = FreeVoice.CARD.model_copy(update={"origin": "generated"})


class CheckSpeaks(FreeVoice):
    async def check(self) -> str | None:
        self.spoken.append("a test")
        return None


class PlanSpeaks(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        self.spoken.append("to know how long it is")
        return await super().plan(order, out_dir)


class PlanSpeaksLater(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        asyncio.get_running_loop().call_later(0.01, self.spoken.append, "in advance")
        plan = await super().plan(order, out_dir)
        await asyncio.sleep(0.001)
        return plan


class LookSpeaksAgain(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not (out_dir / "speech.wav").exists():
            self.spoken.append(job_id)
        return await super().look(job_id, out_dir)


class ClosingSpeaks(FreeVoice):
    async def aclose(self) -> None:
        self.spoken.append("goodbye")


class CheckBreaks(FreeVoice):
    async def check(self) -> str | None:
        raise ToolBroken("It does not know how it is.")


class PlanBreaks(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        raise ToolBroken("It cannot think.")


class CheckAlwaysSaysNo(FreeVoice):
    async def check(self) -> str | None:
        return "It is not ready."


class PlanHangs(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        await asyncio.sleep(60)
        return await super().plan(order, out_dir)


class PlanRefusesEverything(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(why_not="It does not feel like it.")


class FailsWhatItPlanned(FreeVoice):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.spoken.append(key)
        return Job(job_id=key, state="failed", reason="It lost its voice.", again="now")


class AnswersInAShapeOfItsOwn(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return {"job_id": job_id, "state": "done"}  # type: ignore[return-value]


class SaysDoneWithNothingToShow(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return Job.model_construct(job_id=job_id, state="done", files=(), answer=None)


class SettingsCannotBeSaved(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plan = await super().plan(order, out_dir)
        return _with_options(plan, settings={"folder": out_dir})


class FreeButAsksForMoney(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return _with_options(await super().plan(order, out_dir), price_micros=1)


class FreeButCharges(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return (await super().look(job_id, out_dir)).model_copy(update={"charged_micros": 1})


class SpeaksTwice(FreeVoice):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not (out_dir / "speech.wav").exists():
            self.spoken.append("a first try")
        return await super().start(order, option, key, out_dir)


class OneIdForEveryJob(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return (await super().look(job_id, out_dir)).model_copy(update={"job_id": "speech"})

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        return await super().start(order, option, "speech", out_dir)


class SpeaksAgainForTheSameKey(FreeVoice):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        (out_dir / "speech.wav").unlink(missing_ok=True)
        return await super().start(order, option, key, out_dir)


class NoWordTimes(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return (await super().look(job_id, out_dir)).model_copy(update={"words": ()})


class FileOf(FreeVoice):
    """Names some other file than the one it made."""

    def name_file(self, out_dir: Path) -> Path:
        raise NotImplementedError

    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        if job.state != "done":
            return job
        return job.model_copy(update={"files": (MadeFile(path=self.name_file(out_dir), media_type="audio/wav"),)})


class FileIsMissing(FileOf):
    def name_file(self, out_dir: Path) -> Path:
        return out_dir / "nothing.wav"


class FileIsEmpty(FileOf):
    def name_file(self, out_dir: Path) -> Path:
        (out_dir / "empty.wav").touch()
        return out_dir / "empty.wav"


class FileIsAFolder(FileOf):
    def name_file(self, out_dir: Path) -> Path:
        return out_dir


class FileIsElsewhere(FileOf):
    def name_file(self, out_dir: Path) -> Path:
        (out_dir.parent / "speech.wav").write_bytes(b"RIFF")
        return out_dir.parent / "speech.wav"


class FileIsALinkOutside(FileOf):
    def name_file(self, out_dir: Path) -> Path:
        (out_dir.parent / "speech.wav").write_bytes(b"RIFF")
        if not (out_dir / "link.wav").is_symlink():
            (out_dir / "link.wav").symlink_to(out_dir.parent / "speech.wav")
        return out_dir / "link.wav"


class FileIsNotSound(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        files = tuple(MadeFile(path=file.path, media_type="text/plain") for file in job.files)
        return job.model_copy(update={"files": files})


class AnswersInsteadOfSpeaking(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job if job.state != "done" else Job(job_id=job_id, state="done", answer={"said": "Robots weld."})


class ForgetsWhatItMadeWhenRestarted(FreeVoice):
    def __init__(self, spoken: list[str]) -> None:
        super().__init__(spoken)
        self.mine: set[str] = set()

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.mine.add(key)
        return await super().start(order, option, key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        return await super().look(job_id, out_dir) if job_id in self.mine else Job(job_id=job_id, state="unknown")


class AnswersAboutAnotherJob(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return (await super().look(job_id, out_dir)).model_copy(update={"job_id": f"{job_id}-b"})


class KnowsJobsThatNeverWere(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return Job(job_id=job_id, state="working") if job.state == "unknown" else job


class CancelsWhatHasEnded(FreeVoice):
    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="cancelled")


class RaisesForAnUnknownJob(FreeVoice):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        return Job(
            job_id=job_id,
            state="done",
            files=(MadeFile(path=next(out_dir.glob("*.wav")), media_type="audio/wav"),),
            words=(await super().look(job_id, out_dir)).words,
        )


class RaisesInsteadOfRefusing(FreeVoice):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plan = await super().plan(order, out_dir)
        if plan.why_not:
            raise ToolBroken(plan.why_not)
        return plan


class IgnoresLimit(FreeVoice):
    """Plans the plain order whatever it is asked, for one kind of limit."""

    instead: Mapping[str, object] = {}

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return await super().plan(order.model_copy(update=self.instead), out_dir)


class IgnoresLength(IgnoresLimit):
    instead = {"text": "Robots."}


class IgnoresLanguage(IgnoresLimit):
    instead = {"language": "en"}


class IgnoresSpeed(IgnoresLimit):
    instead = {"speed": 1.0}


class CannotBeClosed(FreeVoice):
    async def aclose(self) -> None:
        raise OSError("still busy")


def _with_options(plan: Plan, **update: object) -> Plan:
    return plan.model_copy(update={"options": tuple(option.model_copy(update=update) for option in plan.options)})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rule", "tool"),
    [
        ("card", CardChanges),
        ("card", CardOfItsOwnForEachTool),
        ("card", CardChangesOnceItHasSpoken),
        ("card", CardIsNotValid),
        ("card", CardHasAnOriginThatIsNotForVoices),
        ("starts nothing", CheckSpeaks),
        ("starts nothing", PlanSpeaks),
        ("starts nothing", PlanSpeaksLater),
        ("starts nothing", LookSpeaksAgain),
        ("starts nothing", ClosingSpeaks),
        ("answers", CheckBreaks),
        ("answers", PlanBreaks),
        ("answers", CheckAlwaysSaysNo),
        ("answers", PlanHangs),
        ("answers", PlanRefusesEverything),
        ("answers", FailsWhatItPlanned),
        ("answers", AnswersInAShapeOfItsOwn),
        ("answers", SaysDoneWithNothingToShow),
        ("saved", SettingsCannotBeSaved),
        ("price", FreeButAsksForMoney),
        ("price", FreeButCharges),
        ("one job", SpeaksTwice),
        ("one job", OneIdForEveryJob),
        ("same key", SpeaksAgainForTheSameKey),
        ("result", NoWordTimes),
        ("result", FileIsMissing),
        ("result", FileIsEmpty),
        ("result", FileIsAFolder),
        ("result", FileIsElsewhere),
        ("result", FileIsALinkOutside),
        ("result", FileIsNotSound),
        ("result", AnswersInsteadOfSpeaking),
        ("look", ForgetsWhatItMadeWhenRestarted),
        ("look", AnswersAboutAnotherJob),
        ("look", KnowsJobsThatNeverWere),
        ("cancel", CancelsWhatHasEnded),
        ("errors", RaisesForAnUnknownJob),
        ("errors", CannotBeClosed),
        ("limits", RaisesInsteadOfRefusing),
        ("limits", IgnoresLength),
        ("limits", IgnoresLanguage),
        ("limits", IgnoresSpeed),
    ],
    ids=lambda value: value if isinstance(value, str) else value.__name__,
)
async def test_a_bad_free_tool_is_caught_by_the_rule_it_breaks(
    rule: str, tool: type[FreeVoice], tmp_path: Path
) -> None:
    with pytest.raises(RuleBroken) as caught:
        await try_voice(tool, tmp_path)

    assert caught.value.rule == rule, caught.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "says"),
    [
        (CheckSpeaks, "`check` started a job"),
        (PlanSpeaks, "`plan` started a job"),
        (LookSpeaksAgain, "`look` started a job"),
        (CheckBreaks, "`check` broke: It does not know how it is."),
    ],
)
async def test_the_call_at_fault_is_named(tool: type[FreeVoice], says: str, tmp_path: Path) -> None:
    with pytest.raises(RuleBroken, match=says):
        await try_voice(tool, tmp_path)


class OneCardShort(Letterer):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"files": job.files[1:]})


class EyeThatMakesFiles(Eye):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        files = (MadeFile(path=out_dir / "seen.txt", media_type="text/plain"),)
        return job.model_copy(update={"answer": None, "files": files if job.state == "done" else ()})


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "order"), [(OneCardShort, lettering), (EyeThatMakesFiles, looking)])
async def test_a_result_of_the_wrong_kind_is_caught(tool: type[FreeVoice], order: Change, tmp_path: Path) -> None:
    with pytest.raises(RuleBroken) as caught:
        await try_voice(tool, tmp_path, order)

    assert caught.value.rule == "result", caught.value


class FootageOfNobody(Footage):
    def source(self, item: str) -> Source | None:
        return None


class FootageUnderAnyLicence(Footage):
    def may_offer(self, item: str, order: ShotOrder) -> bool:
        return item not in order.already_refused


class FootageOfferedAgain(Footage):
    def may_offer(self, item: str, order: ShotOrder) -> bool:
        return self.CLIPS[item] in order.licences


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", [FootageOfNobody, FootageUnderAnyLicence, FootageOfferedAgain])
async def test_footage_that_may_not_be_used_or_credited_is_caught(tool: type[Footage], tmp_path: Path) -> None:
    with pytest.raises(RuleBroken) as caught:
        await try_voice(tool, tmp_path, filming)

    assert caught.value.rule == "source", caught.value


class OnlineVoice(FreeVoice):
    """Speaks through a service that asks for no key, and lets that service's own error out."""

    CARD = FreeVoice.CARD.model_copy(update={"hosts": ("voice.example",)})
    down = False

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if self.down:
            raise ConnectionError("no route to voice.example")
        return await super().plan(order, out_dir)

    @classmethod
    @contextmanager
    def out_of_reach(cls) -> Iterator[None]:
        cls.down = True
        try:
            yield
        finally:
            cls.down = False


@pytest.mark.asyncio
async def test_a_tool_with_a_service_but_no_key_is_tried_while_the_service_fails(tmp_path: Path) -> None:
    with pytest.raises(RuleBroken, match="troubles") as untested:
        await try_voice(OnlineVoice, tmp_path / "untested")
    with pytest.raises(RuleBroken) as caught:
        await try_voice(OnlineVoice, tmp_path / "tested", without(troubles=(OnlineVoice.out_of_reach,)))

    assert (untested.value.rule, caught.value.rule) == ("cases", "errors")


# --- Bad makers: a paid tool with a queue, a key and a service that can fail


class HasNoOrigin(PaidMaker):
    CARD = PaidMaker.CARD.model_copy(update={"origin": None})


class HidesThatItUsesASecret(PaidMaker):
    CARD = PaidMaker.CARD.model_copy(update={"secrets": ()})


class NamesNoPrice(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return _with_options(await super().plan(order, out_dir), price_micros=None)


class SaysItCostsNothing(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return _with_options(await super().plan(order, out_dir), price_micros=0)


class ChargesMoreThanItSaid(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": 200_001}) if job.state == "done" else job


class SaysAThousandthOfItsPrice(PaidMaker):
    """Its card says $0.05 a second, and for 4 seconds it says 200 millionths. It never says what it took."""

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return _with_options(await super().plan(order, out_dir), price_micros=200)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": None}) if job.state == "done" else job


class NamesASourceForWhatItMade(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return _with_options(await super().plan(order, out_dir), source=Footage([]).source("weld-1"))


class KnowsItsOwnJobs(PaidMaker):
    """Remembers what it started for as long as it is not made anew."""

    def __init__(self, service: PretendService, secret: str) -> None:
        super().__init__(service, secret)
        self.mine: set[str] = set()

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        job = await super().start(order, option, key, out_dir)
        self.mine.add(job.job_id)
        return job


class ForgetsRunningJobs(KnowsItsOwnJobs):
    """After a restart it knows a finished job by its file, and a running one not at all."""

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if job_id in self.mine or (out_dir / "clip.mp4").exists():
            return await super().look(job_id, out_dir)
        return Job(job_id=job_id, state="unknown", reason="It does not know this job.")


class ForgetsJobsThatAreBeingMade(KnowsItsOwnJobs):
    """After a restart it knows what waits and what has finished, but nothing in between."""

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if job_id not in self.mine and job_id in self.service.jobs and self.service.jobs[job_id].state == "running":
            return Job(job_id=job_id, state="unknown", reason="It does not know this job.")
        return await super().look(job_id, out_dir)


class CannotStopAfterRestart(KnowsItsOwnJobs):
    """After a restart it says of every job that it is too late to stop it, while it runs on and is charged."""

    async def cancel(self, job_id: str) -> Cancelled:
        return await super().cancel(job_id) if job_id in self.mine else Cancelled(result="too_late")


class IgnoresTheKey(PaidMaker):
    def submit(self, key: str, price: int, out_dir: Path) -> str:
        return self.service.add(self.secret, key, price)


class KnowsKeysOnlyUntilItIsRestarted(PaidMaker):
    def __init__(self, service: PretendService, secret: str) -> None:
        super().__init__(service, secret)
        self.sent: dict[str, str] = {}

    def submit(self, key: str, price: int, out_dir: Path) -> str:
        if key not in self.sent:
            self.sent[key] = self.service.add(self.secret, key, price)
        return self.sent[key]


class KnowsKeysOnlyOnceAnswered(PaidMaker):
    """Its record of the job is written when the answer comes, so a lost answer means a second job."""

    def submit(self, key: str, price: int, out_dir: Path) -> str:
        record = out_dir / "job.txt"
        if not record.exists():
            record.write_text(self.service.add(self.secret, key, price))
        return record.read_text()


class SaysThatALostStartNeverWas(PaidMaker):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        try:
            return await super().start(order, option, key, out_dir)
        except ToolBroken as error:
            raise ToolBroken(str(error)) from None


class SaysThatALostStartFailed(PaidMaker):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        try:
            return await super().start(order, option, key, out_dir)
        except ToolBroken as error:
            return Job(job_id="", state="failed", reason=str(error), again="now", charged_micros=0)


class SaysItWorksOnWhatWasNeverSent(PaidMaker):
    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        try:
            return await super().start(order, option, key, out_dir)
        except ToolBroken:
            return Job(job_id=f"later-{key}", state="working")


class SaysFailedWhenItCannotSee(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        try:
            return await super().look(job_id, out_dir)
        except ToolBroken as error:
            return Job(job_id=job_id, state="failed", reason=str(error), again="now")


class GivesNoReasonWhenOutOfReach(PaidMaker):
    async def check(self) -> str | None:
        return "" if await super().check() else None


class NeverFinishes(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return Job(job_id=job_id, state="working") if job.state == "done" else job


class FailsWhenItShouldHaveFinished(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        failed = Job(job_id=job_id, state="failed", reason="It did not turn out well.", again="now", charged_micros=0)
        return failed if job.state == "done" else job


class GivesAStillForAShot(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        files = tuple(MadeFile(path=file.path, media_type="image/png") for file in job.files)
        return job.model_copy(update={"files": files})


class CancelAnswers(PaidMaker):
    """Says one thing for a job in one state, whatever is true."""

    state = ""
    says: Any = ""

    async def cancel(self, job_id: str) -> Cancelled:
        if self.service.jobs[job_id].state == self.state:
            return Cancelled(result=self.says)
        return await super().cancel(job_id)


class SaysCancelledAndGoesOn(CancelAnswers):
    state, says = "queued", "cancelled"

    async def look(self, job_id: str, out_dir: Path) -> Job:
        return (await super().look(job_id, out_dir)).model_copy(update={"charged_micros": 0})


class SaysTwiceThatItAsked(CancelAnswers):
    state, says = "cancelled", "asked"


class LosesSightOfWhatItAskedToStop(CancelAnswers):
    state, says = "queued", "asked"

    def __init__(self, service: PretendService, secret: str) -> None:
        super().__init__(service, secret)
        self.asked: set[str] = set()

    async def cancel(self, job_id: str) -> Cancelled:
        answer = await super().cancel(job_id)
        if answer.result == "asked":
            self.asked.add(job_id)
        return answer

    async def look(self, job_id: str, out_dir: Path) -> Job:
        return Job(job_id=job_id, state="unknown") if job_id in self.asked else await super().look(job_id, out_dir)


class ThrowsAwayWhatWasFinished(PaidMaker):
    async def cancel(self, job_id: str) -> Cancelled:
        answer = await super().cancel(job_id)
        if answer.result == "too_late":
            self.service.jobs[job_id].state = "cancelled"
        return answer


class SaysCancelledWhenOutOfReach(PaidMaker):
    async def cancel(self, job_id: str) -> Cancelled:
        try:
            return await super().cancel(job_id)
        except ToolBroken:
            return Cancelled(result="cancelled")


class SaysTooLateForAWaitingJob(CancelAnswers):
    state, says = "queued", "too_late"


class SaysAWaitingJobGoesOn(CancelAnswers):
    state, says = "queued", "still_running"


class SaysCancelledWhileItRuns(CancelAnswers):
    state, says = "running", "cancelled"


class SaysAskedWhileItRuns(CancelAnswers):
    state, says = "running", "asked"


class SaysItGoesOnWhenItHasEnded(CancelAnswers):
    state, says = "done", "still_running"


class CannotStopAtAnyTimeAsItsCardSays(PaidMaker):
    CARD = PaidMaker.CARD.model_copy(update={"cancel": "any_time"})


class CanStopThoughItsCardSaysNever(PaidMaker):
    CARD = PaidMaker.CARD.model_copy(update={"cancel": "never"})


class ChargesForWhatItCancelled(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": 200_000}) if job.state == "cancelled" else job


class DoesNotSayThatCancelledIsFree(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": None}) if job.state == "cancelled" else job


class StopsWhatItSaysGoesOn(PaidMaker):
    async def cancel(self, job_id: str) -> Cancelled:
        if self.service.jobs[job_id].state == "running":
            self.service.jobs[job_id].state = "cancelled"
            return Cancelled(result="still_running")
        return await super().cancel(job_id)


class IgnoresPart(PaidMaker):
    """Plans as if one part of the order had not been asked for."""

    part = ""

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plain = ShotOrder(wanted="Anything", seconds=4, aspect="9:16")
        ignored = order.model_copy(update={self.part: getattr(plain, self.part)})
        return await super().plan(ignored, out_dir)


class IgnoresSeconds(IgnoresPart):
    part = "seconds"


class IgnoresAspect(IgnoresPart):
    part = "aspect"


class IgnoresPictures(IgnoresPart):
    part = "pictures"


class IgnoresCamera(IgnoresPart):
    part = "camera"


class IgnoresFirstFrame(IgnoresPart):
    part = "first_frame"


class IgnoresLastFrame(IgnoresPart):
    part = "last_frame"


class IgnoresSeed(IgnoresPart):
    part = "seed"


class IgnoresOnlyTheShortest(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder)
        return await super().plan(order.model_copy(update={"seconds": max(2, order.seconds)}), out_dir)


class LetsAnyErrorOut(PaidMaker):
    async def look(self, job_id: str, out_dir: Path) -> Job:
        try:
            self.service.ask("hidden")
        except ConnectionError as error:
            raise error from None
        return await super().look(job_id, out_dir)


class SecretInSettings(PaidMaker):
    async def plan(self, order: Order, out_dir: Path) -> Plan:
        settings = {"address": f"https://maker.example/?key={self.secret}"}
        return _with_options(await super().plan(order, out_dir), settings=settings)


class SecretInAnError(PaidMaker):
    async def check(self) -> str | None:
        try:
            self.service.ask(self.secret)
        except ConnectionError as error:
            raise ToolBroken(f"Paid maker did not answer: {error}") from None
        return None


class SecretBehindAnError(PaidMaker):
    async def check(self) -> str | None:
        try:
            self.service.ask(self.secret)
        except ConnectionError as error:
            raise ToolBroken("Paid maker did not answer.") from error
        return None


class SecretInAReason(PaidMaker):
    async def check(self) -> str | None:
        try:
            self.service.ask(self.secret)
        except ConnectionError as error:
            return str(error)
        return None


class SecretInTheLog(PaidMaker):
    async def check(self) -> str | None:
        logging.getLogger("maker.http").debug("asking with %s", {"key": self.secret})
        return await super().check()


class SecretInATracebackInTheLog(PaidMaker):
    async def check(self) -> str | None:
        try:
            self.service.ask(self.secret)
        except ConnectionError:
            logging.getLogger("maker.http").warning("no answer", exc_info=True)
            return "Its service cannot be reached."
        return None


class SecretPrinted(PaidMaker):
    async def check(self) -> str | None:
        print("asking with", self.secret)
        return await super().check()


class SecretKeptInAFile(PaidMaker):
    def submit(self, key: str, price: int, out_dir: Path) -> str:
        (out_dir / "sent.txt").write_text(f"Authorization: Key {self.secret}")
        return super().submit(key, price, out_dir)


class SecretKeptInAnotherSpelling(PaidMaker):
    def submit(self, key: str, price: int, out_dir: Path) -> str:
        login = base64.b64encode(f"user:{self.secret}".encode()).decode()
        (out_dir / "sent.txt").write_text(f"Authorization: Basic {login}")
        return super().submit(key, price, out_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rule", "tool"),
    [
        ("card", HasNoOrigin),
        ("card", HidesThatItUsesASecret),
        ("price", NamesNoPrice),
        ("price", SaysItCostsNothing),
        ("price", ChargesMoreThanItSaid),
        ("price", SaysAThousandthOfItsPrice),
        ("source", NamesASourceForWhatItMade),
        ("look", ForgetsRunningJobs),
        ("look", ForgetsJobsThatAreBeingMade),
        ("cancel", CannotStopAfterRestart),
        ("same key", IgnoresTheKey),
        ("same key", KnowsKeysOnlyUntilItIsRestarted),
        ("same key", KnowsKeysOnlyOnceAnswered),
        ("lost start", SaysThatALostStartNeverWas),
        ("lost start", SaysThatALostStartFailed),
        ("lost start", SaysItWorksOnWhatWasNeverSent),
        ("look", SaysFailedWhenItCannotSee),
        ("answers", GivesNoReasonWhenOutOfReach),
        ("answers", NeverFinishes),
        ("answers", FailsWhenItShouldHaveFinished),
        ("result", GivesAStillForAShot),
        ("cancel", SaysCancelledAndGoesOn),
        ("cancel", SaysTwiceThatItAsked),
        ("cancel", LosesSightOfWhatItAskedToStop),
        ("cancel", ThrowsAwayWhatWasFinished),
        ("cancel", SaysCancelledWhenOutOfReach),
        ("cancel", SaysTooLateForAWaitingJob),
        ("cancel", SaysAWaitingJobGoesOn),
        ("cancel", SaysCancelledWhileItRuns),
        ("cancel", SaysAskedWhileItRuns),
        ("cancel", SaysItGoesOnWhenItHasEnded),
        ("cancel", CannotStopAtAnyTimeAsItsCardSays),
        ("cancel", CanStopThoughItsCardSaysNever),
        ("cancel", ChargesForWhatItCancelled),
        ("cancel", DoesNotSayThatCancelledIsFree),
        ("cancel", StopsWhatItSaysGoesOn),
        ("limits", IgnoresSeconds),
        ("limits", IgnoresOnlyTheShortest),
        ("limits", IgnoresAspect),
        ("limits", IgnoresPictures),
        ("limits", IgnoresCamera),
        ("limits", IgnoresFirstFrame),
        ("limits", IgnoresLastFrame),
        ("limits", IgnoresSeed),
        ("errors", LetsAnyErrorOut),
        ("secrets", SecretInSettings),
        ("secrets", SecretInAnError),
        ("secrets", SecretBehindAnError),
        ("secrets", SecretInAReason),
        ("secrets", SecretInTheLog),
        ("secrets", SecretInATracebackInTheLog),
        ("secrets", SecretPrinted),
        ("secrets", SecretKeptInAFile),
        ("secrets", SecretKeptInAnotherSpelling),
    ],
    ids=lambda value: value if isinstance(value, str) else value.__name__,
)
async def test_a_bad_paid_tool_is_caught_by_the_rule_it_breaks(
    rule: str, tool: type[PaidMaker], tmp_path: Path
) -> None:
    with pytest.raises(RuleBroken) as caught:
        await try_maker(tool, tmp_path)

    assert caught.value.rule == rule, caught.value
    assert SECRET not in str(caught.value)


# --- A rule that cannot be checked is not a rule that is kept


def without(**changes: Any) -> Change:
    return lambda cases: replace(cases, **changes)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "says"),
    [
        (without(started=lambda: 0), "started"),
        (without(secrets={}), "MAKER_KEY"),
        (without(secrets={"MAKER_KEY": "short"}), "MAKER_KEY"),
        (without(troubles=()), "troubles"),
        (without(troubles=(nullcontext,)), "troubles"),
        (without(run=None), "run"),
        (without(order=VoiceOrder(text="Robots weld.", language="en")), "order"),
    ],
    ids=["count", "no secret", "short secret", "no trouble", "trouble without effect", "run", "order"],
)
async def test_cases_that_leave_a_rule_untested_are_refused(change: Change, says: str, tmp_path: Path) -> None:
    with pytest.raises(RuleBroken, match=says) as caught:
        await try_maker(PaidMaker, tmp_path, change)

    assert caught.value.rule == "cases", caught.value


class EndsBeforeItCanBeCancelled(PaidMaker):
    def submit(self, key: str, price: int, out_dir: Path) -> str:
        job_id = super().submit(key, price, out_dir)
        self.service.finish(job_id)
        return job_id


@pytest.mark.asyncio
async def test_a_job_too_quick_to_cancel_is_not_held_against_the_tool(tmp_path: Path) -> None:
    with pytest.raises(RuleBroken, match="takes longer") as caught:
        await try_maker(EndsBeforeItCanBeCancelled, tmp_path)

    assert caught.value.rule == "cases"


class SpeaksForAMinute(FreeVoice):
    CARD = FreeVoice.CARD.model_copy(
        update={"limits": FreeVoice.CARD.limits.model_copy(update={"max_seconds": 60.0})}
    )

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, VoiceOrder)
        if order.text.startswith("Long"):
            return Plan(why_not="It speaks for at most a minute.")
        return await super().plan(order, out_dir)


@pytest.mark.asyncio
async def test_a_limit_that_the_suite_cannot_go_beyond_needs_an_order_that_does(tmp_path: Path) -> None:
    long_order = VoiceOrder(text="Long and slow.", language="en")

    with pytest.raises(RuleBroken, match="max_seconds") as caught:
        await try_voice(SpeaksForAMinute, tmp_path / "without")
    await try_voice(SpeaksForAMinute, tmp_path / "with", without(beyond=(long_order,)))
    with pytest.raises(RuleBroken) as not_refused:
        await try_voice(FreeVoice, tmp_path / "not refused", without(beyond=(long_order,)))

    assert (caught.value.rule, not_refused.value.rule) == ("cases", "limits")
