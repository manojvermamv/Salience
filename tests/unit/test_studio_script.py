"""Every line of a script rests on its claims, and a person's own words are never replaced."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.contracts import Character
from salience.studio.production import Production, SetLine, VideoSettings
from salience.studio.script import own_words, tidy, without_last_words, write
from salience.studio.writing import ScriptClaim
from support.studio_bench import bench, step
from support.studio_productions import intent, production
from support.studio_standins import Writer

pytestmark = pytest.mark.asyncio

CLAIMS = (
    ScriptClaim(claim_id="c1", text="The arm learned to weld in 40 hours."),
    ScriptClaim(claim_id="c2", text="The plant in Leeds uses twelve arms.", said_by="Weld News"),
)
SHOTS: list[dict[str, Any]] = [
    {"action": 1, "wanted": "A robot arm welds a car door", "search": ["robot welding"]},
    {"action": 2, "wanted": "A person checks the weld", "search": ["weld inspection"]},
]
FIRST = ("This arm learned to weld in 40 hours.", [1], 1)
SECOND = ("Weld News says the plant in Leeds uses twelve arms.", [2], 2)


def script(*lines: tuple[str, list[int], int], **changes: Any) -> dict[str, Any]:
    told = [{"text": text, "claims": claims, "shot": shot} for text, claims, shot in lines]
    return {"headline": "Robots that weld", "lines": told, "shots": SHOTS} | changes


GOOD = script(FIRST, SECOND)


class World:
    def __init__(self, folder: Path, answer: Any, claims: tuple[ScriptClaim, ...] = CLAIMS) -> None:
        self.writer = Writer(answer)
        self.bench = bench(folder, [self.writer], claims=claims)

    async def begin(self, **changes: Any) -> Step:
        empty: dict[str, Any] = {"lines": (), "shots": (), "music": None, "headline": ""}
        return step(self.bench, await self.bench.store.create(production(**empty | changes)))


async def written(folder: Path, answer: Any, **changes: Any) -> tuple[Production, World]:
    world = World(folder, answer)
    return await write(await world.begin(**changes)), world


def said(video: Production) -> list[str]:
    return [line.text for line in video.lines]


async def test_a_right_script_becomes_the_lines_and_shots(tmp_path: Path) -> None:
    video, world = await written(tmp_path, GOOD)
    assert said(video) == [FIRST[0], SECOND[0]]
    assert [line.claim_ids for line in video.lines] == [("c1",), ("c2",)]
    assert [(shot.wanted, shot.search, shot.action, shot.seconds) for shot in video.shots] == [
        ("A robot arm welds a car door", ("robot welding",), 0, 6),
        ("A person checks the weld", ("weld inspection",), 1, 6),
    ]
    assert [line.shot_id for line in video.lines] == [shot.shot_id for shot in video.shots]
    assert (video.headline, video.music is not None, len(world.writer.asked("script"))) == ("Robots that weld", True, 1)
    # The writer is asked apart about each line, and only shown the claims that it rests on.
    # Who says it stands before the claim, or the name would count as something that the line added.
    assert [given["claims"] for given in world.writer.asked("same_meaning")] == [
        [CLAIMS[0].text],
        [f"Weld News says: {CLAIMS[1].text}"],
    ]


async def test_a_line_that_fails_once_is_written_again(tmp_path: Path) -> None:
    bad = script(("This arm learned to weld in 14 hours.", [1], 1))
    video, world = await written(tmp_path, [bad, GOOD])
    assert said(video)[0] == FIRST[0]
    assert len(world.writer.asked("script")) == 2


async def test_after_two_failures_the_claims_own_words_are_used(tmp_path: Path) -> None:
    bad = script(("This arm learned to weld in 14 hours.", [1], 1), ("A plant uses twelve arms.", [2], 2))
    video, world = await written(tmp_path, bad)
    assert said(video) == [CLAIMS[0].text, "According to Weld News, the plant in Leeds uses twelve arms."]
    assert [line.claim_ids for line in video.lines] == [("c1",), ("c2",)]
    assert len(world.writer.asked("script")) == 2


async def test_a_line_that_says_more_than_its_claims_fails(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    world.writer.answers["same_meaning"] = lambda given: {
        "adds_nothing": "This arm" not in given["line"],
        "added": "a boast",
    }
    assert said(await write(await world.begin())) == [CLAIMS[0].text, SECOND[0]]


async def test_an_accusation_is_never_told_as_a_fact(tmp_path: Path) -> None:
    """A small model takes the one for the other, so its yes alone is not enough."""
    accused = ScriptClaim(claim_id="c1", text="Inspectors accuse the plant of skipping 40 checks.")
    told = ("The plant skipped 40 checks.", [1, 2], 1)
    world = World(tmp_path, script(told), claims=(accused, ScriptClaim(claim_id="c2", text="The plant is in Leeds.")))
    video = await write(await world.begin())
    assert said(video) == [accused.text]
    assert len(world.writer.asked("script")) == 2
    assert world.writer.asked("same_meaning") == []
    again = World(tmp_path, script(("Inspectors accuse it of skipping 40 checks.", [1], 1)), claims=(accused,))
    assert said(await write(await again.begin())) == ["Inspectors accuse it of skipping 40 checks."]


async def test_a_line_that_cannot_be_checked_fails(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    world.writer.answers["same_meaning"] = None
    video = await write(await world.begin())
    assert said(video) == [CLAIMS[0].text, "According to Weld News, the plant in Leeds uses twelve arms."]


async def test_a_line_without_claims_must_state_no_fact(tmp_path: Path) -> None:
    world = World(tmp_path, script(("Watch this.", [], 1), ("Robots never get tired.", [], 1), FIRST, SECOND))
    world.writer.answers["same_meaning"] = lambda given: {
        "adds_nothing": "tired" not in given["line"],
        "added": "that they never get tired",
    }
    assert said(await write(await world.begin())) == ["Watch this.", FIRST[0], SECOND[0]]


async def test_a_claim_that_does_not_exist_is_not_rested_on(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, script((FIRST[0], [1, 7], 1)))
    assert (said(video), video.lines[0].claim_ids) == ([CLAIMS[0].text], ("c1",))


async def test_shots_out_of_order_are_put_right(tmp_path: Path) -> None:
    answer = script((FIRST[0], [1], 2), (SECOND[0], [2], 1), shots=[SHOTS[1], SHOTS[0]])
    video, _ = await written(tmp_path, answer)
    assert [shot.action for shot in video.shots] == [0, 1]
    assert [(line.text, line.shot_id) for line in video.lines] == [(FIRST[0], "shot-1"), (SECOND[0], "shot-2")]


async def test_an_action_without_a_shot_gets_one(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, script(FIRST, shots=[SHOTS[0]]))
    assert [shot.wanted for shot in video.shots] == ["A robot arm welds a car door", "A person checks the weld"]


async def test_without_a_usable_script_the_claims_speak_for_themselves(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, None)
    assert said(video) == [CLAIMS[0].text, "According to Weld News, the plant in Leeds uses twelve arms."]
    assert [shot.wanted for shot in video.shots] == list(video.intent.required_actions)
    assert (video.headline, video.shots[0].search) == ("Robots that weld", ("robot arm",))


async def test_a_wrong_headline_is_replaced_by_the_topic(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, GOOD | {"headline": "300 robots that weld"})
    assert (video.headline, len(video.lines)) == ("Robots that weld", 2)


async def test_long_shots_are_split(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, GOOD, intent=intent(duration_seconds=36))
    assert [shot.action for shot in video.shots] == [0, 0, 1, 1]
    assert [line.shot_id for line in video.lines] == ["shot-1", "shot-3"]


async def test_a_shot_that_names_a_character_shows_them(tmp_path: Path) -> None:
    cast = (Character(character_id="maya", name="Maya", looks="a welder"),)
    shots = [SHOTS[0], SHOTS[1] | {"wanted": "Maya checks the weld"}]
    video, _ = await written(tmp_path, GOOD | {"shots": shots}, settings=VideoSettings(cast=cast, music="none"))
    assert ([shot.characters for shot in video.shots], video.music) == ([(), ("maya",)], None)


async def test_without_checked_claims_nothing_may_be_said(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD, claims=())
    with pytest.raises(Held, match="no checked claims"):
        await write(await world.begin())


async def test_writing_again_changes_nothing(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    at = await world.begin()
    first = await write(at)
    assert await write(at) == first
    assert len(world.writer.asked("script")) == 1


# --- What a person changed


async def changed(folder: Path, text: str, **change: Any) -> tuple[Step, World]:
    world = World(folder, GOOD)
    at = await world.begin()
    video = await write(at)
    world.writer.orders.clear()
    await at.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text=text, **change)],
        changed_by="owner",
    )
    return at, world


async def test_a_persons_words_are_checked_like_the_writers(tmp_path: Path) -> None:
    at, world = await changed(tmp_path, "It took 40 hours to learn to weld.")
    assert said(await write(at))[0] == "It took 40 hours to learn to weld."
    assert [given["line"] for given in world.writer.asked("same_meaning")] == ["It took 40 hours to learn to weld."]


async def test_a_persons_words_that_say_too_much_hold_the_video_and_stay(tmp_path: Path) -> None:
    at, world = await changed(tmp_path, "It took 4 hours to learn to weld.")
    # 4 is no part of 40 for a reader, and the claim says 40.
    world.writer.answers["same_meaning"] = {"adds_nothing": False, "added": "that it took 4 hours"}
    with pytest.raises(Held, match="Line 1 cannot be said as it was changed. It "):
        await write(at)
    assert said(await at.video())[0] == "It took 4 hours to learn to weld."
    assert world.writer.asked("script") == []


async def test_a_person_cannot_rest_a_line_on_an_unchecked_claim(tmp_path: Path) -> None:
    at, _ = await changed(tmp_path, "It took 40 hours to learn to weld.", claim_ids=("another",))
    with pytest.raises(Held, match="Line 1 rests on a claim that is not one of the brief's checked claims."):
        await write(at)


async def test_a_claim_that_was_turned_down_since_holds_the_video(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    at = await world.begin()
    await write(at)
    world.bench.claims.claims = CLAIMS[:1]  # type: ignore[attr-defined]
    with pytest.raises(Held, match="Line 2 rests on a claim"):
        await write(at)


# --- Small things


@pytest.mark.parametrize(
    ("text", "said_by", "line"),
    [
        ("The plant opened.", "Reuters", "According to Reuters, the plant opened."),
        ("Leeds has a plant.", "Reuters", "According to Reuters, Leeds has a plant."),
        ("Reuters says so.", "Reuters", "Reuters says so."),
        ("The plant opened.", "", "The plant opened."),
        ("Theo opened it.", "Reuters", "According to Reuters, Theo opened it."),
    ],
)
async def test_who_says_it_is_said_with_it(text: str, said_by: str, line: str) -> None:
    assert own_words(ScriptClaim(claim_id="c", text=text, said_by=said_by)) == line


async def test_search_phrases_are_short_and_at_most_three() -> None:
    long = ["small industrial robot arm", "Robot", "robot", "car door", "", "welding sparks", "night shift"]
    assert tidy(long) == ("small industrial robot", "Robot", "car door")
    assert tidy(long, tried=("ROBOT", "car door")) == ("small industrial robot", "welding sparks", "night shift")
    assert without_last_words(("small industrial robot", "car door", "robot")) == ("small industrial", "car")
