"""Voices and ears that the owner connects: a voice is paid by the video that allows it, and an ear listens only when it was
chosen, before every other, and is counted against what artists may cost in a day."""

from __future__ import annotations

import wave
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from salience.base.paid import NOBODY_CHOSEN, with_artists
from salience.studio.bench import SaysNo, Step
from salience.studio.connected_tool import ConnectedTool
from salience.studio.contracts import EarAnswer, EarOrder, Tool, VoiceOrder
from salience.studio.production import VideoSettings
from salience.studio.router import InMemoryRests, Router, ToolRules
from salience.studio.services import SERVICES, Artists
from salience.studio.toolbox import Toolbox
from salience.studio.tools.elevenlabs import ElevenLabsEar, ElevenLabsVoice
from salience.studio.tools.google_speech import GeminiVoice
from salience.studio.tools.sarvam import SarvamVoice
from salience.told import Refused
from support.studio_bench import bench, step
from support.studio_productions import production
from support.studio_standins import Ear
from tests.support.studio_services import ElevenLabs, GoogleSpeech, Reply, Sarvam, StandIn, json_reply

pytestmark = pytest.mark.asyncio


@pytest.fixture
def service() -> Iterator[ElevenLabs]:
    with ElevenLabs() as running:
        yield running


@pytest.fixture
def artists(tmp_path: Path) -> Artists:
    made = Artists(tmp_path / "connections", {})
    made.keep_key("ELEVENLABS_API_KEY", ElevenLabs.KEY)
    return made


def at[T](make: Callable[..., T], server: StandIn) -> Callable[[Mapping[str, str]], T]:
    return lambda settings: make(settings, base_url=server.url)


def ear_of(service: ElevenLabs, artists: Artists) -> ConnectedTool:
    return ConnectedTool(at(ElevenLabsEar, service), "elevenlabs", artists)


async def asked(tmp_path: Path, *tools: Tool) -> tuple[Step, EarOrder]:
    on = bench(tmp_path, tools)
    sound = tmp_path / "line.wav"
    with wave.open(str(sound), "wb") as file:
        file.setparams((1, 2, 16_000, 0, "NONE", ""))
        file.writeframes(bytes(36 * 32_000))  # 2000 millionths of a dollar for this ear
    return step(on, await on.store.create(production())), EarOrder(sound=sound, language="en")


async def heard(at_work: Step, order: EarOrder, folder: Path, settings: VideoSettings | None = None) -> str:
    job = await at_work.ask(order, settings or VideoSettings(), folder)
    return EarAnswer.model_validate(job.answer).text


def here(name: str) -> Ear:
    ear = Ear(name)
    ear.hears = "It is heard here."
    return ear


# --- An ear by key


async def test_an_ear_listens_only_when_the_owner_chose_it(service: ElevenLabs, artists: Artists, tmp_path: Path) -> None:
    by_key, mac = ear_of(service, artists), here("mac-ear")
    toolbox = Toolbox([mac, by_key], ["elevenlabs-ear"])
    assert toolbox.with_ability("ear") == (mac,)  # a key alone, given for its voice, is no choice
    artists.use("elevenlabs/voice")
    assert toolbox.with_ability("ear") == (mac,)
    artists.use("elevenlabs/hearing")
    assert toolbox.with_ability("ear") == (by_key, mac)  # before the others, wherever it is listed
    artists.leave("ear")
    assert toolbox.with_ability("ear") == (mac,)
    # One that is listed by its name is always there, and listens no sooner.
    says = "It listens only once you choose it: `content artist use elevenlabs/hearing`."
    order = (await asked(tmp_path, mac))[1]
    assert await by_key.check() == says and (await by_key.plan(order, tmp_path)).why_not == says
    assert service.asked == []
    await by_key.aclose()


async def test_a_chosen_ear_needs_no_yes_and_is_counted_against_the_day(
    service: ElevenLabs, artists: Artists, tmp_path: Path
) -> None:
    artists.use("elevenlabs/hearing")
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, here("mac-ear"), by_key)
    assert await heard(at_work, order, tmp_path) == service.heard
    assert artists.spent_today() == 2_000
    assert await at_work.takes() == ()  # nothing is booked on the video
    assert by_key.card.free and not by_key.tool.card.free
    (option,) = (await by_key.plan(order, tmp_path)).options
    assert option.price_micros == 0
    await by_key.aclose()


async def test_the_goals_own_list_of_ears_is_kept(service: ElevenLabs, artists: Artists, tmp_path: Path) -> None:
    artists.use("elevenlabs/hearing")
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, here("mac-ear"), by_key)
    only = VideoSettings(tools={"ear": ("mac-ear",)})
    assert await heard(at_work, order, tmp_path, only) == "It is heard here."
    assert service.paid == []
    await by_key.aclose()


async def test_when_the_day_is_spent_the_next_ear_is_asked(service: ElevenLabs, artists: Artists, tmp_path: Path) -> None:
    artists.use("elevenlabs/hearing")
    artists.limit(0.003)
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, here("mac-ear"), by_key)
    assert await heard(at_work, order, tmp_path) == service.heard
    assert await heard(at_work, order, tmp_path) == "It is heard here."
    plan = await by_key.plan(order, tmp_path)
    assert plan.why_not == (
        "This would cost $0.002, and $0.001 is left of the $0.003 a day for artists. It goes on tomorrow."
    )
    assert len(service.paid) == 1 and artists.spent_today() == 2_000
    await by_key.aclose()


async def test_an_answer_that_was_lost_is_counted_and_not_asked_for_again(
    service: ElevenLabs, artists: Artists, tmp_path: Path
) -> None:
    artists.use("elevenlabs/hearing")
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, by_key)
    service.instead(Reply(lost=True), method="POST", after_handling=True)
    with pytest.raises(SaysNo, match="may have been paid for, so it is not sent again"):
        await heard(at_work, order, tmp_path)
    assert len(service.paid) == 1 and artists.spent_today() == 2_000
    await by_key.aclose()


@pytest.mark.parametrize(("status", "code"), [(402, "insufficient_credits"), (429, "system_busy")])
async def test_an_ear_that_turns_a_sound_away_leaves_it_to_the_next(
    status: int, code: str, service: ElevenLabs, artists: Artists, tmp_path: Path
) -> None:
    artists.use("elevenlabs/hearing")
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, by_key, here("mac-ear"))
    service.instead(json_reply({"detail": {"code": code}}, status), method="POST")
    assert await heard(at_work, order, tmp_path) == "It is heard here."
    assert artists.spent_today() == 0
    await by_key.aclose()


async def test_a_count_that_cannot_be_read_orders_nothing(service: ElevenLabs, artists: Artists, tmp_path: Path) -> None:
    artists.use("elevenlabs/hearing")
    by_key = ear_of(service, artists)
    at_work, order = await asked(tmp_path, by_key)
    (artists.folder / "artists-spent.json").write_text("{")
    with pytest.raises(Exception, match="What was spent on artists cannot be read"):
        await heard(at_work, order, tmp_path)
    assert service.paid == []
    await by_key.aclose()


async def test_an_ear_is_no_artist_that_a_video_pays(tmp_path: Path) -> None:
    voice = {"tool_id": "gemini-voice", "ability": "voice", "name": "Voice", "free": False, "works": True}
    chosen: dict[Any, str] = {"voice": "gemini-voice", "ear": "gemini-ear"}
    assert with_artists(chosen, [voice], 1_000_000).first == {"voice": "gemini-voice"}
    with pytest.raises(Refused, match=NOBODY_CHOSEN.split(".")[0]):
        with_artists({"ear": "gemini-ear"}, [], 1_000_000)


# --- A voice by key


@pytest.mark.parametrize(
    ("make", "server", "name", "key"),
    [
        (ElevenLabsVoice, ElevenLabs, "elevenlabs", "ELEVENLABS_API_KEY"),
        (GeminiVoice, GoogleSpeech, "google", "GEMINI_API_KEY"),
        (SarvamVoice, Sarvam, "sarvam", "SARVAM_API_KEY"),
    ],
)
async def test_a_voice_is_paid_only_where_a_video_allows_it_and_within_the_day(
    make: Any, server: Any, name: str, key: str, tmp_path: Path
) -> None:
    artists = Artists(tmp_path / "connections", {})
    artists.keep_key(key, server.KEY)
    artists.use(f"{name}/voice")
    with server() as running:
        voice = ConnectedTool(at(make, running), name, artists)
        toolbox, tool_id = Toolbox([voice], [voice.card.tool_id]), SERVICES[name].tools["voice"]
        router = Router(toolbox, InMemoryRests(lambda: datetime.now(UTC)), lambda: datetime.now(UTC))
        order = VoiceOrder(text="It welds a car.", language="en")

        async def choose(rules: ToolRules) -> Any:
            return await router.choose(order, rules, left_micros=1_000_000, out_dir=tmp_path)

        nobody_said = await choose(ToolRules())
        assert nobody_said.tool is None and "It costs money" in nobody_said.passed_over[0].why
        assert (await choose(ToolRules(item_limit_micros=1, first={"voice": tool_id}))).tool is None
        allowed = await choose(ToolRules(item_limit_micros=1_000_000, first={"voice": tool_id}))
        (option,) = allowed.plan.options
        assert allowed.tool is voice and option.price_micros > 1

        artists.limit(option.price_micros / 1_000_000 - 0.000_001)
        refused = await voice.start(order, option, "line", tmp_path)
        assert refused.state == "failed" and "a day for artists" in (refused.reason or "")
        assert running.paid == []
        await voice.aclose()


async def test_the_model_that_films_is_not_mistaken_for_the_voice(tmp_path: Path) -> None:
    artists = Artists(tmp_path, {})
    artists.use("google/voice")
    assert "OMNI_MODEL" not in artists.settings_for("google")
    artists.use("google/gemini-omni-1.2-flash")
    assert artists.settings_for("google")["OMNI_MODEL"] == "gemini-omni-1.2-flash"
    assert artists.tools() == {"voice": "gemini-voice", "shot": "omni-video"}
