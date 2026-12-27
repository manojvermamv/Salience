"""One voice for each speaker, measured speech, and speech that fits without a word being cut."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.contracts import Character, Job, Limits, VoiceOrder
from salience.studio.production import (
    SAYS_THE_WORDS,
    ChooseTake,
    Line,
    Production,
    SetVoice,
    Take,
    VideoSettings,
)
from salience.studio.voices import laid_out, speak
from salience.studio.writing import ScriptClaim
from support.studio_bench import bench, step
from support.studio_clips import needs_ffmpeg
from support.studio_productions import DOLLAR, production
from support.studio_standins import Ear, Voice, Writer, says_no
from support.studio_tools import PAID

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]

CLAIMS = tuple(ScriptClaim(claim_id=f"c{n}", text=f"The arm at door {n} welds.") for n in (1, 2))
CAST = (Character(character_id="maya", name="Maya", looks="a welder"),)


class World:
    def __init__(self, folder: Path, *voices: Voice) -> None:
        self.voices = voices or (Voice(),)
        self.ear = Ear()
        self.bench = bench(folder, [*self.voices, self.ear, Writer()], claims=CLAIMS)

    async def begin(self, limit: int | None = None, **changes: Any) -> Step:
        defaults: dict[str, Any] = {
            "settings": VideoSettings(cast=CAST),
            "shots": tuple(shot.model_copy(update={"characters": ()}) for shot in production().shots),
        }
        if limit is not None:
            self.bench.store.money.limits["budget"] = limit  # type: ignore[attr-defined]
            defaults["budget_id"] = "budget"
        return step(self.bench, await self.bench.store.create(production(**defaults | changes)))


async def test_each_speaker_gets_one_voice_that_is_kept_with_its_tool(tmp_path: Path) -> None:
    world = World(tmp_path)
    at = await world.begin()
    video = await speak(at)
    assert video.settings.voices == {"stand-in-voice": "Daniel"}
    assert video.settings.cast[0].voices == {"stand-in-voice": "Daniel"}
    takes = await at.takes()
    assert [(take.part, take.state) for take in takes] == [
        (f"line:{name}", "ready") for name in ("one", "two", "three", "four")
    ]
    assert takes[0].seconds == pytest.approx(6 / 2.4, abs=0.05) and len(takes[0].words) == 6
    # Neither a neighbouring line nor the pace decides what is in a take, so neither is in its order.
    assert all((take.order.before, take.order.after, take.order.speed) == ("", "", 1.0) for take in takes)


async def test_speaking_again_makes_nothing_new(tmp_path: Path) -> None:
    world = World(tmp_path)
    at = await world.begin()
    first = await speak(at)
    assert await speak(at) == first
    assert len(world.voices[0].orders) == 4


async def test_the_voices_of_the_goal_are_kept(tmp_path: Path) -> None:
    world = World(tmp_path)
    cast = (CAST[0].model_copy(update={"voices": {"stand-in-voice": "Moira"}}),)
    at = await world.begin(settings=VideoSettings(voices={"stand-in-voice": "Serena"}, cast=cast, voice_manner="calm"))
    await speak(at)
    orders: list[VoiceOrder] = world.voices[0].orders
    assert [order.voice for order in orders] == ["Serena", "Serena", "Moira", "Serena"]
    assert {(order.manner, order.language) for order in orders} == {("calm", "en")}


async def test_of_several_named_voices_one_is_chosen_for_good(tmp_path: Path) -> None:
    first, second = Voice("first"), Voice("second")
    first.gone = "It is not installed."
    world = World(tmp_path, first, second)
    at = await world.begin(settings=VideoSettings(voices={"first": "A", "second": "B"}, cast=CAST))
    video = await speak(at)
    assert video.settings.voices == {"second": "B"}
    first.gone = None
    assert (await speak(at)).settings.voices == {"second": "B"}
    assert first.orders == []


async def test_a_voice_that_is_gone_later_holds_the_video(tmp_path: Path) -> None:
    world = World(tmp_path, Voice("first"), Voice("second"))
    at = await world.begin()
    await speak(at)
    world.voices[0].gone = "This voice is not installed here."
    video = await at.video()
    await at.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetVoice(manner="slowly")],
        changed_by="owner",
    )
    with pytest.raises(Held, match="The narrator's voice cannot be used any more. This voice is not installed here."):
        await speak(at)
    assert world.voices[1].orders == []


async def test_a_voice_tool_that_keeps_failing_stops_after_three_tries(tmp_path: Path) -> None:
    world = World(tmp_path)

    async def fails(order: VoiceOrder) -> Job:
        return says_no("It has no words for this.")

    world.voices[0].hook = fails
    at = await world.begin()
    with pytest.raises(Held, match="Line 1 could not be made in 3 tries. It has no words for this."):
        await speak(at)
    assert len(world.voices[0].orders) == 3


async def test_silence_is_not_speech(tmp_path: Path) -> None:
    from support.studio_clips import ffmpeg

    world = World(tmp_path)
    make = world.voices[0].make

    async def silent(order: Any, option: Any, key: str, out_dir: Path) -> Job:
        job = await make(order, option, key, out_dir)
        ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", 1, job.files[0].path)
        return job

    world.voices[0].make = silent  # type: ignore[method-assign]
    at = await world.begin()
    with pytest.raises(Held, match="Nothing can be heard in it."):
        await speak(at)
    assert {take.state for take in await at.takes()} == {"refused"}


async def test_a_paid_voice_is_held_and_charged(tmp_path: Path) -> None:
    paid = Voice("paid-voice", charge=PAID)
    world = World(tmp_path, paid)
    at = await world.begin(
        DOLLAR,
        settings=VideoSettings(cast=CAST, tools={"voice": ("paid-voice",)}, item_limit_micros=DOLLAR),
    )
    video = await speak(at)
    letters = sum(len(line.text) for line in video.lines)
    assert [take.charge_is_estimate for take in await at.takes()] == [True] * 4
    assert await at.store.left_micros(video.production_id) == DOLLAR - 100 * letters


# --- Whether the words are heard


def checked(take: Take) -> tuple[str, str]:
    found = next(check for check in take.checks if check.name == SAYS_THE_WORDS)
    return found.status, found.says


async def test_a_line_that_is_heard_otherwise_is_spoken_once_more(tmp_path: Path) -> None:
    world = World(tmp_path)
    slips = iter(["This arm has welded before.", "This arm has never welded before."])
    world.ear.mishears = lambda said: next(slips) if said.startswith("This arm") else said
    at = await world.begin()
    await speak(at)
    first, second, *others = await at.takes()
    assert (first.state, first.part) == ("refused", "line:one")
    assert checked(first) == (
        "fail",
        "“never” is not heard: a word like “not” is lost or added.",
    )
    assert (second.state, second.part) == ("ready", "line:one")
    assert {checked(take)[0] for take in (second, *others)} == {"pass"}


async def test_after_a_second_time_a_person_is_told_what_was_heard(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.ear.mishears = lambda said: said.replace("never", "")
    at = await world.begin()
    with pytest.raises(Held) as held:
        await speak(at)
    assert str(held.value).startswith("Line 1 was spoken 2 times and not heard as it is written. “never” is not heard:")
    assert len(world.voices[0].orders) == 2
    # Whoever listens to it can say that it is right all the same.
    video, takes = await at.video(), await at.takes()
    await at.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[ChooseTake(take_id=takes[0].take_id)],
        changed_by="owner",
    )
    await speak(at)
    assert len(world.voices[0].orders) == 5


@pytest.mark.parametrize("again", ["never", "later"])
async def test_a_line_that_nobody_can_listen_to_now_is_left_to_the_finished_file(tmp_path: Path, again: Any) -> None:
    """It may have been paid for, so it is not spoken again for that."""
    world = World(tmp_path)

    async def cannot(order: Any) -> Job:
        return Job(job_id="no", state="failed", reason="It cannot listen now.", again=again, charged_micros=0)

    world.ear.hook = cannot
    at = await world.begin()
    await speak(at)
    takes = await at.takes()
    assert [take.state for take in takes] == ["ready"] * 4
    assert checked(takes[0]) == (
        "not_checked", "It was not checked whether it says the words. It cannot listen now."
    )


async def test_where_no_tool_listens_the_lines_are_spoken_and_the_record_says_so(tmp_path: Path) -> None:
    """As on a computer with neither an ear by key nor one of its own."""
    world = World(tmp_path)
    world.bench = bench(tmp_path / "no-ear", [*world.voices, Writer()], claims=CLAIMS)
    at = await world.begin()
    await speak(at)
    takes = await at.takes()
    assert [take.state for take in takes] == ["ready"] * 4
    status, says = checked(takes[0])
    assert status == "not_checked" and "no tool that can" in says


# --- When each word is said


def without_times() -> Voice:
    """A voice that says nothing of when each word is."""
    voice = Voice(limits=Limits(languages=("en",)))
    make = voice.make

    async def silent_about_it(*asked: Any) -> Job:
        return (await make(*asked)).model_copy(update={"words": ()})

    voice.make = silent_about_it  # type: ignore[method-assign]
    return voice


async def test_the_ear_says_when_the_words_are_where_the_voice_does_not(tmp_path: Path) -> None:
    world = World(tmp_path, without_times())
    world.ear.word_ms = 300
    at = await world.begin()
    video = await speak(at)
    takes = await at.takes()
    for line, take in zip(video.lines, takes, strict=True):
        assert [word.text for word in take.words] == line.text.split()
        assert take.words[1].start_ms == 300
    assert len(world.ear.orders) == len(takes)  # it listens once to each line, for both


async def test_the_voices_own_times_stay(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.ear.word_ms = 300
    at = await world.begin()
    await speak(at)
    assert (await at.takes())[0].words[1].start_ms == round(1000 / 2.4)


async def test_an_ear_without_times_leaves_a_line_without_them(tmp_path: Path) -> None:
    world = World(tmp_path, without_times())
    at = await world.begin()
    await speak(at)
    assert {take.words for take in await at.takes()} == {()}


async def test_times_that_make_no_sense_do_not_lose_what_was_heard(tmp_path: Path) -> None:
    world = World(tmp_path, without_times())
    make = world.ear.make

    async def confused(*asked: Any) -> Job:
        job = await make(*asked)
        return job.model_copy(update={"answer": (job.answer or {}) | {"words": [{"text": "x", "start_ms": -4}]}})

    world.ear.make = confused  # type: ignore[method-assign]
    at = await world.begin()
    await speak(at)
    assert {(checked(take)[0], take.words) for take in await at.takes()} == {("pass", ())}


# --- Speech that has to fit


def twelve_seconds(words: int) -> dict[str, Any]:
    """Three lines over three shots with so many words in all, in a video of 12 seconds."""
    shots = tuple(shot.model_copy(update={"characters": ()}) for shot in production().shots)
    lines = tuple(
        Line(line_id=f"l{n}", shot_id=shot.shot_id, text=" ".join(["word"] * (words // 3)))
        for n, shot in enumerate(shots)
    )
    return {"lines": lines, "shots": shots, "settings": VideoSettings()}


async def fitted(folder: Path, words: int, rate: float = 2.4) -> tuple[Production, Any]:
    world = World(folder, Voice(rate=rate))
    at = await world.begin(**twelve_seconds(words))
    video = await speak(at)
    return video, laid_out(video, await at.takes())


async def test_speech_that_fits_is_left_as_it_is(tmp_path: Path) -> None:
    _, laid = await fitted(tmp_path, 24)
    assert (laid.speed, laid.places.why_not) == (1.0, None)


async def test_speech_that_is_a_little_long_is_sped_up_without_speaking_it_again(tmp_path: Path) -> None:
    video, laid = await fitted(tmp_path, 30, rate=2.3)  # 13.04 seconds
    assert 1.08 < laid.speed <= 1.12 and laid.places.why_not is None
    line = next(take for take in laid.takes if take.part == "line:l0")
    assert line.seconds == pytest.approx(10 / 2.3 / laid.speed, abs=0.02)
    assert line.words[-1].end_ms == pytest.approx(line.seconds * 1000, abs=30)
    assert sum(place.frames for place in laid.places.shots) == 360


async def test_speech_that_does_not_fit_ends_with_a_sentence(tmp_path: Path) -> None:
    with pytest.raises(Held) as held:
        await fitted(tmp_path, 36)  # 15 seconds
    assert str(held.value) == (
        "With at least 1.5 seconds for each shot, what is said needs 15.0 seconds, but the video lasts 12 seconds. "
        "Speaking up to 12% faster is not enough, and no words are cut off."
    )
