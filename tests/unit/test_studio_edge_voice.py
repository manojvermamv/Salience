"""The free voice from Microsoft Edge, against a stand-in for the library. Nothing here reaches the internet."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from salience.studio.contracts import Job, MusicOrder, Option, ToolBroken, VoiceOrder, WordTime
from salience.studio.tools import BUILT_IN
from salience.studio.tools import edge
from salience.studio.tools.edge import EdgeVoice
from salience.studio.tools.http import no_room
from tests.support.tool_contract import ToolCases, check_tool

VOICES = ("en-AU-NatashaNeural", "en-GB-OliverNeural", "en-US-EmmaNeural", "hi-IN-MadhurNeural", "hi-IN-SwaraNeural", "cy-GB-NiaNeural")
SOUND = b"\xff\xf3" + bytes(11_998)  # two seconds of it
LINE = VoiceOrder(text="नमस्ते, दुनिया।", language="hi")


class Refuses(Exception):
    status = 403


class Service:
    """What edge-tts gives, with the faults that a test asks for."""

    def __init__(self) -> None:
        self.asked = 0
        self.spoken: list[tuple[str, str]] = []
        self.tries = 0
        self.fails = 0  # how many of the next tries fail, after a part of the sound has come
        self.is_down = False

    async def voices(self) -> Sequence[Mapping[str, Any]]:
        self.asked += 1
        if self.is_down:
            raise Refuses
        return [{"ShortName": name, "Locale": name.rsplit("-", 1)[0]} for name in VOICES]

    async def speak(self, text: str, voice: str) -> AsyncIterator[Mapping[str, Any]]:
        self.tries += 1
        yield {"type": "WordBoundary", "offset": 1_000_000, "duration": 5_000_000, "text": "नमस्ते"}
        yield {"type": "audio", "data": SOUND[:5000]}
        if self.is_down or self.fails:
            self.fails = max(0, self.fails - 1)
            raise Refuses
        yield {"type": "WordBoundary", "offset": 7_500_000, "duration": 14_000_000, "text": "दुनिया"}
        yield {"type": "audio", "data": SOUND[5000:]}
        self.spoken.append((text, voice))

    def tool(self) -> EdgeVoice:
        return EdgeVoice({}, speak=self.speak, voices=self.voices)

    @contextmanager
    def down(self) -> Iterator[None]:
        self.is_down = True
        try:
            yield
        finally:
            self.is_down = False


@pytest.fixture
def service() -> Service:
    return Service()


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(edge, "_PAUSES", (0.0, 0.0))


async def planned(tool: EdgeVoice, order: VoiceOrder, folder: Path) -> Option:
    plan = await tool.plan(order, folder)
    assert plan.options, plan.why_not
    return plan.options[0]


async def started(service: Service, folder: Path, order: VoiceOrder = LINE, key: str = "line-1") -> Job:
    tool = service.tool()
    return await tool.start(order, await planned(tool, order, folder), key, folder)


def test_it_is_free_and_names_the_only_host_that_the_library_talks_to() -> None:
    from edge_tts.constants import VOICE_LIST, WSS_URL

    card = BUILT_IN["edge-voice"]({}).card
    assert (card.tool_id, card.ability, card.limits.word_times) == ("edge-voice", "voice", True)
    assert card.free and not card.secrets and "edge-tts" in card.version
    assert set(card.hosts) == {urlsplit(url).netloc for url in (VOICE_LIST, WSS_URL)}


@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(service: Service, tmp_path: Path) -> None:
    cases = ToolCases(order=LINE, out_dir=tmp_path, started=lambda: len(service.spoken), troubles=(service.down,))
    await check_tool(service.tool, cases)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "voice"),
    [
        ("hi", "hi-IN-SwaraNeural"),  # the usual one, not the first in the list
        ("hi-IN", "hi-IN-SwaraNeural"),
        ("en", "en-US-EmmaNeural"),
        ("en_gb", "en-GB-OliverNeural"),  # the country that was asked for
        ("en-ZW", "en-US-EmmaNeural"),  # a country without a voice
        ("cy", "cy-GB-NiaNeural"),  # a language without a usual voice
    ],
)
async def test_the_voice_speaks_the_language_of_the_order(service: Service, language: str, voice: str, tmp_path: Path) -> None:
    option = await planned(service.tool(), VoiceOrder(text="Hello.", language=language), tmp_path)
    assert (option.settings, option.price_micros, option.differs) == ({"voice": voice}, 0, ())


@pytest.mark.asyncio
async def test_a_usual_voice_that_is_gone_gives_way_to_another_of_its_language(service: Service, tmp_path: Path) -> None:
    async def fewer() -> Sequence[Mapping[str, Any]]:
        return [one for one in await service.voices() if one["ShortName"] != "hi-IN-SwaraNeural"]

    option = await planned(EdgeVoice({}, speak=service.speak, voices=fewer), LINE, tmp_path)
    assert option.settings["voice"] == "hi-IN-MadhurNeural"


@pytest.mark.asyncio
async def test_a_named_voice_is_kept(service: Service, tmp_path: Path) -> None:
    named = LINE.model_copy(update={"voice": "hi-IN-MadhurNeural"})
    assert (await planned(service.tool(), named, tmp_path)).settings["voice"] == "hi-IN-MadhurNeural"


@pytest.mark.asyncio
async def test_a_voice_of_edge_that_is_gone_is_never_swapped(service: Service, tmp_path: Path) -> None:
    plan = await service.tool().plan(LINE.model_copy(update={"voice": "hi-IN-NobodyNeural"}), tmp_path)
    assert (plan.why_not, plan.ask_again) == ("Microsoft Edge has no voice called hi-IN-NobodyNeural.", False)


@pytest.mark.asyncio
async def test_the_name_of_another_tools_voice_gives_the_usual_one_and_says_so(service: Service, tmp_path: Path) -> None:
    option = await planned(service.tool(), LINE.model_copy(update={"voice": "Charon"}), tmp_path)
    assert option.settings["voice"] == "hi-IN-SwaraNeural"
    assert option.differs == ("Charon is no voice of Microsoft Edge, so hi-IN-SwaraNeural speaks.",)


@pytest.mark.asyncio
async def test_what_it_cannot_do_is_said(service: Service, tmp_path: Path) -> None:
    tool = service.tool()
    unknown = await tool.plan(VoiceOrder(text="Hello.", language="tlh"), tmp_path)
    assert (unknown.why_not, unknown.ask_again) == ("Microsoft Edge has no voice for the language tlh.", False)
    named = await tool.plan(VoiceOrder(text="Hello.", language="pa-IN"), tmp_path)
    assert named.why_not == "Microsoft Edge has no voice for Punjabi."
    silent = await tool.plan(VoiceOrder(text="... !", language="en"), tmp_path)
    assert silent.why_not == "There is nothing in this text that can be spoken."
    assert (await tool.plan(MusicOrder(mood="calm", seconds=2), tmp_path)).why_not == "This tool only makes speech."


@pytest.mark.asyncio
async def test_what_it_leaves_out_is_said(service: Service, tmp_path: Path) -> None:
    order = LINE.model_copy(update={"manner": "cheerful", "speed": 1.2, "before": "And", "seed": 3})
    option = await planned(service.tool(), order, tmp_path)
    assert len(option.differs) == 4
    assert "It cannot change its manner of speaking, so that is left out." in option.differs


@pytest.mark.asyncio
async def test_a_service_that_refuses_is_worth_asking_later(service: Service, tmp_path: Path) -> None:
    tool = service.tool()
    with service.down():
        plan = await tool.plan(LINE, tmp_path)
        assert plan.why_not == "The voices of Microsoft Edge cannot be used now (Refuses, status 403)."
        assert plan.ask_again
        assert await tool.check() == plan.why_not
    assert await tool.check() is None


@pytest.mark.asyncio
async def test_a_service_that_does_not_answer_is_not_waited_for(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def never() -> Sequence[Mapping[str, Any]]:
        await asyncio.sleep(60)
        return []

    monkeypatch.setattr(edge, "_LIST_SECONDS", 0.01)
    plan = await EdgeVoice({}, voices=never).plan(LINE, tmp_path)
    assert plan.why_not and plan.ask_again


@pytest.mark.asyncio
async def test_the_list_of_voices_is_remembered_until_speaking_fails(service: Service, tmp_path: Path) -> None:
    tool = service.tool()
    option = await planned(tool, LINE, tmp_path)
    await planned(tool, LINE, tmp_path)
    assert service.asked == 1
    service.fails = 3
    await tool.start(LINE, option, "line-1", tmp_path)
    await planned(tool, LINE, tmp_path)
    assert service.asked == 2


@pytest.mark.asyncio
async def test_a_line_is_kept_as_sound_with_the_time_of_each_word(service: Service, tmp_path: Path) -> None:
    job = await started(service, tmp_path)
    assert (job.state, job.charged_micros, job.files[0].media_type) == ("done", 0, "audio/mpeg")
    assert job.files[0].path.parent == tmp_path and job.files[0].path.read_bytes() == SOUND
    # The last word is held inside the two seconds of sound.
    assert job.words == (
        WordTime(text="नमस्ते", start_ms=100, end_ms=600),
        WordTime(text="दुनिया", start_ms=750, end_ms=2000),
    )
    assert service.spoken == [(LINE.text, "hi-IN-SwaraNeural")]


@pytest.mark.asyncio
async def test_two_failed_tries_leave_nothing_in_the_third(service: Service, tmp_path: Path) -> None:
    service.fails = 2
    job = await started(service, tmp_path)
    assert (job.state, service.tries, len(job.words)) == ("done", 3, 2)
    assert job.files[0].path.read_bytes() == SOUND


@pytest.mark.asyncio
async def test_after_three_failed_tries_it_may_work_later(service: Service, tmp_path: Path) -> None:
    service.fails = 3
    job = await started(service, tmp_path)
    assert (job.state, job.again, job.charged_micros, service.tries) == ("failed", "later", 0, 3)
    assert job.reason == "The voices of Microsoft Edge cannot be used now (Refuses, status 403)."
    assert not list(tmp_path.iterdir())
    # The same name may be tried again, and then it works.
    assert (await started(service, tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_all_tries_together_end_in_time(service: Service, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def stuck(text: str, voice: str) -> AsyncIterator[Mapping[str, Any]]:
        await asyncio.sleep(60)
        yield {}

    monkeypatch.setattr(edge, "_SPEAK_SECONDS", 0.01)
    tool = EdgeVoice({}, speak=stuck, voices=service.voices)
    job = await tool.start(LINE, await planned(tool, LINE, tmp_path), "line-1", tmp_path)
    assert (job.state, job.again) == ("failed", "later")


@pytest.mark.asyncio
async def test_sound_that_never_comes_is_no_finished_line(service: Service, tmp_path: Path) -> None:
    async def silent(text: str, voice: str) -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "WordBoundary", "offset": 0, "duration": 1, "text": "नमस्ते"}

    tool = EdgeVoice({}, speak=silent, voices=service.voices)
    job = await tool.start(LINE, await planned(tool, LINE, tmp_path), "line-1", tmp_path)
    assert (job.state, job.again) == ("failed", "later")


@pytest.mark.asyncio
async def test_what_looks_like_markup_is_sent_as_plain_words(service: Service, tmp_path: Path) -> None:
    await started(service, tmp_path, VoiceOrder(text='Hello <break time="2s"/> world', language="en"))
    assert service.spoken[0][0] == 'Hello (break time="2s"/) world'


@pytest.mark.asyncio
async def test_a_full_disk_is_no_crash(service: Service, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def full(path: Path, content: bytes) -> None:
        raise no_room()

    monkeypatch.setattr(edge, "save", full)
    job = await started(service, tmp_path)
    assert (job.state, job.again, job.reason) == ("failed", "later", "There is not enough room left on the disk.")


@pytest.mark.asyncio
async def test_the_plan_of_another_tool_is_not_followed(service: Service, tmp_path: Path) -> None:
    with pytest.raises(ToolBroken):
        await service.tool().start(LINE, Option(settings={}, price_micros=0), "line-1", tmp_path)


@pytest.mark.asyncio
async def test_without_the_library_it_says_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "edge_tts", None)
    tool, says = EdgeVoice({}), "The Python package edge-tts is not installed."
    assert await tool.check() == says
    plan = await tool.plan(LINE, tmp_path)
    assert (plan.why_not, plan.ask_again) == (says, False)
    job = await tool.start(LINE, Option(settings={"voice": "hi-IN-SwaraNeural"}, price_micros=0), "line-1", tmp_path)
    assert (job.state, job.reason, job.again) == ("failed", says, "never")
