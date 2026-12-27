"""Every line of a script rests on its claims, and a person's own words are never replaced."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Character, VoiceOrder
from salience.studio.line_checks import check_lines
from salience.studio.own_words import brief_claim, fronted, month_left_out, own_words, without_front, without_months
from salience.studio.production import ConfirmWords, Production, SetLine, VideoSettings
from salience.studio.script import not_told, shorter, write
from salience.studio.search import tidy, without_last_words
from salience.studio.timeless import is_timeless
from salience.studio.writing import WORDS_A_SECOND, ScriptClaim
from support.studio_bench import bench, step
from support.studio_productions import intent, production, take
from support.studio_standins import Footage, Graphics, Pictures, Writer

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
SECOND = ("In Leeds the plant uses twelve arms.", [2], 2)
SECOND_TOLD = "According to Weld News: In Leeds the plant uses twelve arms."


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
    assert said(video) == [FIRST[0], SECOND_TOLD]
    assert [line.claim_ids for line in video.lines] == [("c1",), ("c2",)]
    assert [(shot.wanted, shot.search, shot.action, shot.seconds) for shot in video.shots] == [
        ("A robot arm welds a car door", ("robot arm",), 0, 6),
        ("A person checks the weld", ("robot arm",), 1, 6),
    ]
    assert [line.shot_id for line in video.lines] == [shot.shot_id for shot in video.shots]
    assert (video.headline, video.music is not None, len(world.writer.asked("script"))) == ("Robots that weld", True, 1)
    # The writer is asked apart about each line, and only shown the claims that it rests on.
    # Who says it is put in front by code, so the writer sees it neither there nor here.
    assert [given["claims"] for given in world.writer.asked("same_meaning")] == [
        [CLAIMS[0].text],
        [CLAIMS[1].text],
    ]


async def test_a_line_that_fails_once_is_written_again(tmp_path: Path) -> None:
    bad = script(("This arm learned to weld in 14 hours.", [1], 1))
    video, world = await written(tmp_path, [bad, GOOD])
    assert said(video)[0] == FIRST[0]
    assert len(world.writer.asked("script")) == 2


async def test_after_two_failures_the_claims_own_words_are_used(tmp_path: Path) -> None:
    bad = script(("This arm learned to weld in 14 hours.", [1], 1), ("The plant uses 13 arms.", [2], 2))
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
    assert said(await write(await world.begin())) == [CLAIMS[0].text, SECOND_TOLD]


# --- What is not settled


PLAN = ScriptClaim(
    claim_id="c1", text="Acme expects to replace 300 welders with robots by 2030.", said_by="Weld News"
)
OWN = "According to Weld News: Acme expects to replace 300 welders with robots by 2030."
FACT = ScriptClaim(claim_id="c2", text="The plant in Leeds uses twelve arms.", said_by="Weld News")
FACTS_OWN = "According to Weld News, the plant in Leeds uses twelve arms."


async def told(folder: Path, *lines: tuple[str, list[int], int], **changes: Any) -> tuple[Production, World]:
    """What becomes of these lines about a plan and a fact, by a writer whose judge says yes to everything."""
    headline = changes.pop("headline", "Robots that weld")
    claims = changes.pop("claims", (PLAN, FACT))
    world = World(folder, script(*lines, headline=headline), claims=claims)
    return await write(await world.begin(**changes)), world


@pytest.mark.parametrize(
    "line",
    [
        "Acme will replace 300 welders with robots by 2030.",
        "Weld News says that Acme expects to replace 300 welders with robots by 2030.",  # even one that is right
        "Acme expects it.",
    ],
)
async def test_what_a_claim_holds_back_is_told_in_its_own_words(tmp_path: Path, line: str) -> None:
    video, world = await told(tmp_path, (line, [1], 1), SECOND)
    assert said(video) == [OWN, SECOND_TOLD]
    assert video.lines[0].claim_ids == ("c1",)
    # Code puts the words there, so the writer is neither asked again nor asked about them.
    assert len(world.writer.asked("script")) == 1
    assert all(OWN not in given["line"] for given in world.writer.asked("same_meaning"))


async def test_a_line_on_several_claims_becomes_one_for_each(tmp_path: Path) -> None:
    video, _ = await told(tmp_path, ("Acme replaces 300 welders, and its plant in Leeds uses twelve arms.", [1, 2], 1))
    assert [(line.text, line.claim_ids) for line in video.lines] == [(OWN, ("c1",)), (FACTS_OWN, ("c2",))]


async def test_a_claim_that_a_later_line_tells_is_not_told_twice(tmp_path: Path) -> None:
    video, _ = await told(tmp_path, ("Acme replaces welders in Leeds.", [1, 2], 1), SECOND)
    assert said(video) == [OWN, SECOND_TOLD]


async def test_a_bad_line_on_several_plain_claims_loses_none_of_them(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, script(("The arm took 14 hours and the plant has 13 arms.", [1, 2], 1)))
    assert said(video) == [CLAIMS[0].text, FACTS_OWN]


@pytest.mark.parametrize("claims", [[], [2]])
async def test_no_line_gets_round_that_by_naming_another_claim_or_none(tmp_path: Path, claims: list[int]) -> None:
    round_it = ("Weld News says that Acme has replaced its welders with robots.", claims, 1)
    video, _ = await told(tmp_path, round_it, ("Whatever Acme does.", [1], 1), topic="Acme robots")
    assert all("has replaced" not in line for line in said(video)) and OWN in said(video)


CAREFUL = [
    (
        "Prosecutors suspect that the company may have bribed officials in Leeds to win the contract.",
        "The company bribed officials.",
    ),
    (
        "Inspectors accuse the plant in Leeds of skipping 40 safety checks last winter, the union said on Friday.",
        "The plant skipped safety checks.",
    ),
    (
        "Researchers hope that the new implant will one day let paralysed patients walk again without help.",
        "The implant lets paralysed patients walk.",
    ),
]


@pytest.mark.parametrize(("claim", "line"), CAREFUL)
@pytest.mark.parametrize("claims", [[], [2]])
async def test_a_short_line_does_not_tell_a_long_and_careful_claim_as_a_fact(
    tmp_path: Path, claim: str, line: str, claims: list[int]
) -> None:
    careful = ScriptClaim(claim_id="c1", text=claim)
    plain = ScriptClaim(claim_id="c2", text="The arm learned to weld in 40 hours.")
    answer = script((line, claims, 1), (plain.text, [2], 2), headline=f"How {line[0].lower()}{line[1:-1]}")
    world = World(tmp_path, answer, claims=(careful, plain))
    video = await write(await world.begin())
    # The careful one is told too, since there is room for it, but only as it is.
    assert sorted(said(video)) == sorted([plain.text, claim]) and video.headline == "Robots that weld"


@pytest.mark.parametrize(
    ("headline", "shown"),
    [
        ("Robots have replaced all welders", "Robots that weld"),
        ("Robots Kill Welders At Acme", "Robots that weld"),
        ("300 robots that weld", "Robots that weld"),
        ("Twelve arms in Leeds", "Twelve arms in Leeds"),
    ],
)
async def test_a_headline_does_not_speak_of_it_either(tmp_path: Path, headline: str, shown: str) -> None:
    """The topic is in the owner's own words and claims nothing, so it may stand there also beside the plan."""
    video, _ = await told(tmp_path, (OWN, [1], 1), headline=headline)
    assert video.headline == shown


async def test_a_headline_that_the_judge_does_not_accept_is_not_used(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD | {"headline": "Why robots never make a mistake"})
    world.writer.answers["same_meaning"] = lambda given: {
        "adds_nothing": "mistake" not in given["line"],
        "added": "that they make none",
    }
    video = await write(await world.begin())
    assert video.headline == "Robots that weld"
    asked = [given for given in world.writer.asked("same_meaning") if "mistake" in given["line"]]
    # It is held against every claim, and the script is not written again for its sake.
    assert [len(given["claims"]) for given in asked] == [2] and len(world.writer.asked("script")) == 1


@pytest.mark.parametrize(
    ("topic", "headline"),
    [
        ("Acme expects robots to replace 300 welders by 2030", "Acme expects robots to replace 300 welders by 2030"),
        ("How Acme bribed officials", ""),
    ],
)
async def test_only_a_topic_that_names_a_wrong_is_no_headline(tmp_path: Path, topic: str, headline: str) -> None:
    video, _ = await told(tmp_path, (OWN, [1], 1), topic=topic, headline="Acme replaces welders")
    assert video.headline == headline


async def test_an_accusation_and_its_denial_are_told_together_or_not_at_all(tmp_path: Path) -> None:
    accused = ScriptClaim(claim_id="c1", text="Inspectors accuse Acme of skipping 40 checks.")
    denied = ScriptClaim(claim_id="c2", text="The company denies this.")
    claims = (accused, denied, ScriptClaim(claim_id="c3", text="The plant is in Leeds."))
    plant = ("The plant is in Leeds.", [3], 2)
    alone, _ = await told(tmp_path / "1", ("Acme skipped 40 checks.", [1], 1), plant, claims=claims)
    assert said(alone) == ["The plant is in Leeds."]
    both, _ = await told(tmp_path / "2", ("It skipped 40.", [1], 1), ("It denies it.", [2], 1), plant, claims=claims)
    assert said(both) == [accused.text, denied.text, "The plant is in Leeds."]


async def test_what_sources_disagree_about_is_told_as_such(tmp_path: Path) -> None:
    disputed = brief_claim("c1", "The arm welds 40 doors.", "en", said_by="Weld News", is_disputed=True)
    video, _ = await told(tmp_path, ("The arm welds 40 doors.", [1], 1), claims=(disputed,))
    assert said(video) == ["Sources disagree about this: According to Weld News, the arm welds 40 doors."]


async def test_a_claim_that_no_line_can_hold_is_left_out_whole(tmp_path: Path) -> None:
    long = ScriptClaim(claim_id="c1", text=f"Acme expects {'very ' * 113}much.", said_by="The Weld News Daily")
    video, _ = await told(tmp_path / "1", ("Acme expects much.", [1], 1), ("It is so.", [2], 1), claims=(long, FACT))
    assert [line.claim_ids for line in video.lines] == [("c2",)]
    (left,) = not_told(video, [brief_claim(one.claim_id, one.text, "en", said_by=one.said_by) for one in (long, FACT)])
    assert (left["text"], left["why"]) == (long.text, "It is too long for one line, and is not cut.")
    # And when there is nothing else to say, that is a sentence and no error.
    for number, answer in enumerate((None, script(("Acme expects much.", [1], 1))), 2):
        world = World(tmp_path / str(number), answer, claims=(long,))
        with pytest.raises(Held, match="None of the brief's claims"):
            await write(await world.begin())


async def test_the_end_of_a_long_claim_is_compared_too(tmp_path: Path) -> None:
    """Its last words can say when it does not hold."""
    text = "The arm welds one door after the other in the hall. " * 11 + "In rain it stops."
    long = ScriptClaim(claim_id="c1", text=text, said_by="Weld News Daily")
    video, world = await told(tmp_path, ("The arm welds.", [1], 1), claims=(long,))
    assert [given["claims"] for given in world.writer.asked("same_meaning")][0] == [long.text]
    at = step(world.bench, video)
    await persons_change(at, SetLine(line_id="line-1", text="Weld News Daily says: The arm welds."))
    await write(at)
    assert world.writer.asked("same_meaning")[-1]["claims"] == [long.text, "Weld News Daily says this."]


@pytest.mark.parametrize(("language", "held"), [("ja", True), ("hi-IN", True), ("pt-BR", False)])
async def test_only_languages_in_which_it_can_be_said_whose_word_it_is(
    tmp_path: Path, language: str, held: bool
) -> None:
    world = World(tmp_path, None)
    at = await world.begin(intent=intent(language=language))
    if held:
        with pytest.raises(Held, match="English, German, French, Spanish, Italian and Portuguese so far"):
            await write(at)
    else:
        assert said(await write(at))[1].startswith("Segundo Weld News: The plant")


async def test_a_german_noun_is_no_name(tmp_path: Path) -> None:
    claims = (ScriptClaim(claim_id="c1", text="Der Roboter schweißt 40 Türen."),)
    line = ("Der Roboter schweißt 40 Türen, ganz ohne Pause.", [1], 1)
    world = World(tmp_path, script(line), claims=claims)
    assert said(await write(await world.begin(intent=intent(language="de")))) == [line[0]]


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
    assert said(await write(await world.begin())) == ["Watch this.", FIRST[0], SECOND_TOLD]


async def test_a_claim_that_does_not_exist_is_not_rested_on(tmp_path: Path) -> None:
    video, _ = await written(tmp_path, script((FIRST[0], [1, 7], 1)))
    assert (said(video)[0], video.lines[0].claim_ids) == (CLAIMS[0].text, ("c1",))


async def test_shots_out_of_order_are_put_right(tmp_path: Path) -> None:
    answer = script((FIRST[0], [1], 2), (SECOND[0], [2], 1), shots=[SHOTS[1], SHOTS[0]])
    video, _ = await written(tmp_path, answer)
    assert [shot.action for shot in video.shots] == [0, 1]
    assert [(line.text, line.shot_id) for line in video.lines] == [(FIRST[0], "shot-1"), (SECOND_TOLD, "shot-2")]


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


async def test_a_shot_that_names_a_character_shows_them(tmp_path: Path) -> None:
    cast = (Character(character_id="maya", name="Maya", looks="a welder"),)
    actions = ("A robot arm welds a car door", "Maya checks the weld")
    settings = VideoSettings(cast=cast, music="none")
    video, _ = await written(tmp_path, GOOD, settings=settings, intent=intent(required_actions=actions))
    assert ([shot.characters for shot in video.shots], video.music) == ([(), ("maya",)], None)


# --- More to say, while there is room


async def test_the_time_that_is_left_is_filled_with_more_of_the_claims(tmp_path: Path) -> None:
    video, _ = await told(tmp_path / "1", FREE[0], claims=tuple(DATED), intent=intent(duration_seconds=60))
    assert said(video) == [FRONTED[0], *IN_ORDER[1:]]  # each once, in its own words
    assert [line.claim_ids for line in video.lines] == [("c1",), ("c2",), ("c3",), ("c4",)]
    # But only as much as there is time to say.
    video, _ = await told(tmp_path / "2", FREE[0], claims=tuple(DATED), intent=intent(duration_seconds=15))
    words = sum(len(line.split()) for line in said(video))
    assert len(video.lines) == 2 and words <= 15 * WORDS_A_SECOND


async def test_what_is_only_fair_beside_another_claim_does_not_fill_a_gap(tmp_path: Path) -> None:
    accused = ScriptClaim(claim_id="c1", text="Inspectors accuse Acme of skipping 40 checks.")
    denied = ScriptClaim(claim_id="c2", text="The company denies this.")
    plant = ScriptClaim(claim_id="c3", text="The plant is in Leeds.")
    video, _ = await told(tmp_path, (plant.text, [3], 1), claims=(accused, denied, plant))
    assert (accused.text in said(video)) <= (denied.text in said(video))


# --- Shots


class Studio(World):
    """A writer, and tools that show things."""

    def __init__(self, folder: Path, *tools: Any, claims: tuple[ScriptClaim, ...] = CLAIMS) -> None:
        super().__init__(folder, GOOD, claims)
        self.bench = bench(folder, [self.writer, *tools], claims=claims)


FOOTAGE_ONLY = {"requires_subject_motion": True, "allow_still_fallback": False}
ANYTHING = {"requires_subject_motion": False, "allow_still_fallback": True}


LONG = "The arm welds one door after the other in the hall while nobody helps it and nobody has to stand beside it all day long"
SPOKEN = (
    ScriptClaim(claim_id="c1", text="The arm learned to weld in 40 hours."),
    ScriptClaim(claim_id="c2", text=f"{LONG}."),
    ScriptClaim(claim_id="c3", text="The hall is tall."),
)


async def storyboard(folder: Path, *tools: Any, **answers: Any) -> Production:
    """What becomes of three lines, of 8 words, 25 and 4, in a video of 24 seconds that may show anything."""
    world = Studio(folder, Footage([]), *tools, claims=SPOKEN)
    world.writer.answers |= {"script": None, **answers}
    video = await write(await world.begin(intent=intent(duration_seconds=24, **ANYTHING)))
    assert [len(line.split()) for line in said(video)] == [8, 25, 4]
    return video


async def test_a_new_shot_comes_every_few_seconds_and_a_line_runs_on_over_them(tmp_path: Path) -> None:
    video = await storyboard(tmp_path, Pictures([]), Graphics())
    assert [line.shot_id for line in video.lines] == ["shot-1", "shot-2", "shot-4"] and len(video.shots) == 4
    # The actions keep their order, and are spread over the video.
    assert [shot.action for shot in video.shots] == [0, None, 1, None]


async def test_a_shot_without_an_action_shows_what_its_line_is_about(tmp_path: Path) -> None:
    def picture(given: dict[str, Any]) -> dict[str, Any]:
        return {"wanted": f"Picture {given['nth']} of {given['line'][:7]}", "search": ["welding robot arm at night"]}

    video = await storyboard(tmp_path / "1", Pictures([]), picture_of=picture)
    second = video.shots[1]
    assert (second.wanted, second.search, second.is_graphic) == ("Picture 1 of The arm", ("welding robot arm",), False)
    # A writer that cannot tell is no reason to stop: then it is what the video is about.
    video = await storyboard(tmp_path / "2", Pictures([]), picture_of=None)
    assert video.shots[1].wanted == video.topic


async def test_a_line_with_room_for_it_has_its_words_as_a_graphic_too(tmp_path: Path) -> None:
    video = await storyboard(tmp_path, Pictures([]), Graphics())
    assert [shot.is_graphic for shot in video.shots] == [False, True, False, False]
    assert video.shots[1].wanted == f"{LONG}."


@pytest.mark.parametrize("tools", [(), (Pictures([]), Graphics())], ids=["footage", "all"])
async def test_where_only_footage_may_be_shown_every_shot_shows_an_action(tmp_path: Path, tools: Any) -> None:
    world = Studio(tmp_path, Footage([]), *tools, claims=SPOKEN)
    video = await write(await world.begin(intent=intent(duration_seconds=24, **FOOTAGE_ONLY)))
    actions = [shot.action for shot in video.shots]
    assert actions == [0, 0, 1, 1]
    assert not any(shot.is_graphic for shot in video.shots) and world.writer.asked("picture_of") == []


async def test_every_action_has_a_shot_however_little_is_said(tmp_path: Path) -> None:
    actions = tuple(f"A robot does thing {number}" for number in range(8))
    for number, still in enumerate((ANYTHING, FOOTAGE_ONLY)):
        world = Studio(tmp_path / str(number), Footage([]), Pictures([]), Graphics())
        goal = intent(required_actions=actions, duration_seconds=12, **still)
        video = await write(await world.begin(intent=goal))
        assert [shot.action for shot in video.shots] == list(range(8))


async def test_a_video_can_open_with_a_scene_before_the_first_word(tmp_path: Path) -> None:
    world = Studio(tmp_path, Footage([]), Pictures([]))
    settings = VideoSettings(opening="scene", music="none")
    video = await write(await world.begin(intent=intent(**ANYTHING), settings=settings))
    assert video.lines[0].shot_id == video.shots[1].shot_id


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


async def person_says(folder: Path, text: str, **change: Any) -> Step:
    world = World(folder, script((OWN, [1], 1), (FACTS_OWN, [2], 2)), claims=(PLAN, FACT))
    at = await world.begin()
    video = await write(at)
    await persons_change(at, SetLine(line_id=video.lines[0].line_id, text=text, **change))
    return at


async def persons_change(at: Step, *changes: Any) -> None:
    now = await at.video()
    await at.store.change(now.production_id, expected_revision=now.revision, changes=changes, changed_by="owner")


async def test_a_person_answers_for_their_own_words_about_what_is_not_settled(tmp_path: Path) -> None:
    mine = "Weld News writes: Acme expects to replace 300 welders with robots by 2030."
    at = await person_says(tmp_path, mine)
    at.a_person_decides = True
    with pytest.raises(Held) as held:
        await write(at)
    assert str(held.value) == (
        "Line 1 cannot be said as it was changed. It is about something that is not settled, which may only be said in "
        f"these words: “{OWN}” It rests on “Acme expects to replace 300 welders with robots by 2030.” (Weld News). "
        "If you answer for these very words, confirm them: "
        "“content base video confirm-words VIDEO 1”."
    )
    await persons_change(at, ConfirmWords(line_id="line-1", text=mine, objection=str(held.value)))
    assert said(await write(at))[0] == mine
    # It counts for this text only.
    await persons_change(at, SetLine(line_id="line-1", text=mine.replace("300", "all")))
    with pytest.raises(Held, match="not settled"):
        await write(at)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Weld News writes: Acme expects to replace 900 welders.", "the number 900"),
        ("Acme expects to replace 300 welders.", "does not say that this comes from Weld News"),
    ],
)
async def test_a_person_is_told_all_that_is_said_against_their_words_before_they_answer_for_them(
    tmp_path: Path, text: str, why: str
) -> None:
    at = await person_says(tmp_path, text)
    at.a_person_decides = True
    with pytest.raises(Held, match=f"is not settled.*{why}") as held:
        await write(at)
    await persons_change(at, ConfirmWords(line_id="line-1", text=text, objection=str(held.value)))
    assert said(await write(at))[0] == text


async def test_a_claims_own_words_need_nobody_to_answer_for_them(tmp_path: Path) -> None:
    at = await person_says(tmp_path, "Look at this.", claim_ids=())
    await write(at)
    await persons_change(at, SetLine(line_id="line-1", text=OWN, claim_ids=("c1",)))
    assert said(await write(at))[0] == OWN


async def test_the_makers_lines_follow_when_sources_come_to_disagree(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    at = await world.begin()
    await write(at)
    told_now = brief_claim("c2", CLAIMS[1].text, "en", said_by="Weld News", is_disputed=True)
    world.bench.claims.claims = (CLAIMS[0], told_now)  # type: ignore[attr-defined]
    with pytest.raises(Held, match="What line 2 tells is not settled any more, so plan the video again."):
        await check_lines(at, await at.video(), await world.bench.claims.of(await at.video()))
    assert said(await write(at))[1] == f"Sources disagree about this: {FACTS_OWN}"


async def test_a_chosen_take_that_says_other_words_holds_the_video(tmp_path: Path) -> None:
    """As in a video that was stored before such a choice was refused."""
    world = World(tmp_path, GOOD)
    at = await world.begin()
    video = await write(at)
    older = take(video, "line:line-1", "a" * 64, order=VoiceOrder(text="It took 14 hours.", language="en"))
    at.store._takes[older.take_id] = older  # type: ignore[attr-defined]
    line = video.lines[0].model_copy(update={"chosen": older.take_id})
    await at.save(video.model_copy(update={"lines": (line, *video.lines[1:])}))
    with pytest.raises(Held, match="The take that was chosen for line 1 says other words than the line does now."):
        await write(at)


async def test_a_person_cannot_rest_a_line_on_an_unchecked_claim(tmp_path: Path) -> None:
    at, _ = await changed(tmp_path, "It took 40 hours to learn to weld.", claim_ids=("another",))
    with pytest.raises(Held, match="Line 1 .* It rests on a claim that is not one of the brief's checked claims."):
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
        ("Leeds has a plant.", "Reuters", "According to Reuters: Leeds has a plant."),
        ("Theo opened it.", "Reuters", "According to Reuters: Theo opened it."),
        ("Researchers found a way.", "Reuters", "According to Reuters, researchers found a way."),
        ("One Direction sold out.", "Reuters", "According to Reuters: One Direction sold out."),
        ("Reuters says so.", "Reuters", "According to Reuters: Reuters says so."),
        ("According to Reuters, it opened.", "Reuters", "According to Reuters, it opened."),
        ("The plant opened.", "", "The plant opened."),
        # A name in the words is not yet somebody who says them, and its letters are not even the name.
        ("Nvidia's chip uses less power.", "Nvidia", "According to Nvidia: Nvidia's chip uses less power."),
        ("The rapid charger fills a bus.", "AP", "According to AP, the rapid charger fills a bus."),
        ("Real-time translation works.", "Time", "According to Time: Real-time translation works."),
        ("The robot arm welds doors.", "ARM", "According to ARM, the robot arm welds doors."),
        ("The firm said wired networks fail.", "Wired", "According to Wired, the firm said wired networks fail."),
        ("The union says time is up.", "Time", "According to Time, the union says time is up."),
        ("The robot arm reports 40 faults.", "ARM", "According to ARM, the robot arm reports 40 faults."),
        ("Material science shows it works.", "Science", "According to Science: Material science shows it works."),
        ("Rivals said Nvidia misled them.", "Nvidia", "According to Nvidia: Rivals said Nvidia misled them."),
        (
            "Nvidia's chip saves power, and Nvidia says that it ships in May.",
            "Nvidia",
            "According to Nvidia: Nvidia's chip saves power, and Nvidia says that it ships in May.",
        ),
        ("It ships in May, Nvidia said.", "Nvidia", "According to Nvidia, it ships in May, Nvidia said."),
        ("Nvidia said that it ships.", "Nvidia", "According to Nvidia: Nvidia said that it ships."),
        ("Research shows that it ships.", "Research", "According to Research: Research shows that it ships."),
        ("It ships in May, according to Nvidia.", "Nvidia", "It ships in May, according to Nvidia."),
        # A word that opens a sentence has a capital in any case.
        ("Science shows that arms are fast.", "Science", "According to Science: Science shows that arms are fast."),
        ("Time says little.", "Time", "According to Time: Time says little."),
        ("Nature says no.", "nature", "According to nature: Nature says no."),
        ("According to Science, arms are fast.", "Science", "According to Science, arms are fast."),
    ],
)
async def test_who_says_it_is_said_with_it(text: str, said_by: str, line: str) -> None:
    assert own_words(ScriptClaim(claim_id="c", text=text, said_by=said_by), "en") == line


@pytest.mark.parametrize(
    ("text", "said_by", "when", "language", "line"),
    [
        ("The plant opened.", "CIO", "March 2025", "en", "According to CIO in March 2025: The plant opened."),
        ("Acme sells arms.", "CIO", "March", "en", "According to CIO in March: Acme sells arms."),
        ("The plant opened.", "", "March 2025", "en", "As reported in March 2025: The plant opened."),
        ("Acme sells arms.", "", "March 2025", "en", "As reported in March 2025: Acme sells arms."),
        ("CIO says it opened.", "CIO", "March", "en", "According to CIO in March: CIO says it opened."),
        ("In May 2026 it opened.", "CIO", "May 2026", "en", "According to CIO in May 2026: In May 2026 it opened."),
        # The date of what will happen is not the month in which it was said.
        ("It opens in May 2026.", "CIO", "May 2026", "en", "According to CIO in May 2026: It opens in May 2026."),
        ("It opens in May 2026.", "", "May 2026", "en", "As reported in May 2026: It opens in May 2026."),
        ("CIO said it opens.", "CIO", "May 2026", "en", "According to CIO in May 2026: CIO said it opens."),
        ("Acme, according to CIO.", "CIO", "May 2026", "en", "As reported in May 2026: Acme, according to CIO."),
        ("In May it opened.", "", "May", "en", "As reported in May: In May it opened."),
        ("Das Werk ist offen.", "CIO", "März 2025", "de", "Laut CIO im März 2025: Das Werk ist offen."),
        ("Das Werk ist offen.", "", "März", "de-AT", "Wie im März berichtet: Das Werk ist offen."),
        ("L'usine est ouverte.", "CIO", "mars 2025", "fr", "Selon CIO en mars 2025 : L'usine est ouverte."),
        ("La planta abrió.", "CIO", "marzo de 2025", "es", "Según CIO en marzo de 2025: La planta abrió."),
        ("La planta abrió.", "", "marzo de 2025", "es", "Según se informó en marzo de 2025: La planta abrió."),
        ("L'usine est ouverte.", "", "mars 2025", "fr", "Comme rapporté en mars 2025 : L'usine est ouverte."),
        ("La fabbrica è aperta.", "", "marzo 2025", "it", "Come riportato a marzo 2025: La fabbrica è aperta."),
        ("A fábrica abriu.", "", "março de 2025", "pt", "Como noticiado em março de 2025: A fábrica abriu."),
        ("La fabbrica è aperta.", "CIO", "marzo 2025", "it", "Secondo CIO a marzo 2025: La fabbrica è aperta."),
        ("A fábrica abriu.", "CIO", "março de 2025", "pt", "Segundo CIO em março de 2025: A fábrica abriu."),
        (
            "The plant opened.",
            "a press release on finance.yahoo.com",
            "",
            "en",
            "According to a press release on finance.yahoo.com, the plant opened.",
        ),
    ],
)
async def test_when_it_was_said_is_said_with_who_says_it(
    text: str, said_by: str, when: str, language: str, line: str
) -> None:
    claim = brief_claim("c", text, language, said_by=said_by, said_when=when)
    assert own_words(claim, language) == line


OLD = brief_claim("c1", "The arm learned to weld in 40 hours.", "en", said_when="March 2025")
OLD_TOLD = "As reported in March 2025: The arm learned to weld in 40 hours."


async def test_the_month_is_put_there_by_code_and_not_shortened_away(tmp_path: Path) -> None:
    fact = brief_claim("c2", FACT.text, "en", said_by=FACT.said_by)
    video, world = await told(tmp_path, FIRST, claims=(OLD, fact), headline="Welding in 40 hours")
    assert said(video)[0] == "As reported in March 2025: This arm learned to weld in 40 hours."
    # It has a figure, and a headline has no room for the month that this figure is from.
    assert video.headline != "Welding in 40 hours"
    world.writer.answers["shorten"] = {"line": "It learned to weld in 40 hours."}
    at = step(world.bench, video)
    async with at.scratch() as folder:
        short = await shorter(at, video, video.lines[0], {"c1": OLD, "c2": fact}, 60, folder)
    assert short == "As reported in March 2025: It learned to weld in 40 hours."


DATED = [
    brief_claim(f"c{number}", text, "en", said_by=who, said_when=when)
    for number, (text, who, when) in enumerate(
        [
            ("The arm learned to weld in 40 hours.", "CIO", "December 2026"),
            ("The plant in Leeds uses twelve arms.", "CIO", "December 2026"),
            ("The arm welds one door after the other.", "CIO", "May 2026"),
            ("The hall is as tall as a house.", "Weld News", "May 2026"),
        ],
        1,
    )
]
IN_ORDER = [
    "According to CIO in December 2026: The arm learned to weld in 40 hours.",
    "According to CIO, the plant in Leeds uses twelve arms.",
    "According to CIO in May 2026: The arm welds one door after the other.",
    "According to Weld News in May 2026: The hall is as tall as a house.",
]


async def dated(folder: Path) -> Step:
    lines = [(claim.text, [number], 1) for number, claim in enumerate(DATED, 1)]
    world = World(folder, script(*lines), claims=tuple(DATED))
    at = await world.begin()
    assert said(await write(at)) == IN_ORDER
    return at


# --- Lines in the writer's words, with who says it in front


FREE = [
    ("It took the arm 40 hours to learn to weld.", [1], 1),
    ("Twelve arms work in the plant in Leeds.", [2], 1),
    ("One door after the other is welded by the arm.", [3], 2),
    ("The hall stands as tall as a house.", [4], 2),
]
FRONTED = [
    "According to CIO in December 2026: It took the arm 40 hours to learn to weld.",
    "According to CIO: Twelve arms work in the plant in Leeds.",
    "According to CIO in May 2026: One door after the other is welded by the arm.",
    "According to Weld News in May 2026: The hall stands as tall as a house.",
]


async def test_code_says_who_and_when_in_front_of_the_writers_words(tmp_path: Path) -> None:
    video, world = await told(tmp_path, *FREE, claims=tuple(DATED))
    assert said(video) == FRONTED
    given, *_ = world.writer.asked("script")
    assert [set(claim) for claim in given["claims"]] == [{"claim_id", "text", "said_by"}] * 4
    assert {claim["said_by"] for claim in given["claims"]} == {""} and "never name a source" in given["rule"]
    assert 5 < given["seconds"] < 8  # of 12, since the words in front take time too
    # What stands in front is not the writer's, so the judge only sees the rest.
    asked = [(one["line"], one["claims"]) for one in world.writer.asked("same_meaning")][:4]
    assert asked == [(line[0], [claim.text]) for line, claim in zip(FREE, DATED, strict=True)]
    # Nothing of it is changed or refused when the video is planned again.
    assert (await write(step(world.bench, video))).lines == video.lines


@pytest.mark.parametrize(
    "line",
    [
        "CIO says twelve arms work in the plant in Leeds.",
        "Twelve arms work in the plant in Leeds, says CIO.",
        "According to CIO, twelve arms work in the plant.",
        "In the cio report, twelve arms work in the plant.",
    ],
)
async def test_a_writer_that_names_the_source_itself_is_not_used_for_that_line(tmp_path: Path, line: str) -> None:
    video, world = await told(tmp_path, (line, [2], 1), claims=tuple(DATED))
    assert said(video)[0] == "According to CIO in December 2026: The plant in Leeds uses twelve arms."
    assert line not in " ".join(said(video)) and len(world.writer.asked("script")) == 1


# --- What another claim says


ONE_SOURCE = brief_claim("c1", "The arms weigh less than a person.", "en", said_by="Wired", said_when="March 2025")
KNOWN = brief_claim("c2", "The plant in Leeds uses twelve arms.", "en", said_when="May 2026")
WEIGH = "According to Wired in March 2025: The arms weigh less than a person."
USES = "As reported in May 2026: The plant in Leeds uses twelve arms."


@pytest.mark.parametrize("text", [ONE_SOURCE.text, "Arms weigh less than people."])
async def test_a_line_under_no_claim_that_says_one_rests_on_it(tmp_path: Path, text: str) -> None:
    video, _ = await told(tmp_path, (text, [], 1), claims=(ONE_SOURCE, KNOWN))
    assert said(video) == [f"According to Wired in March 2025: {text}", USES]
    assert video.lines[0].claim_ids == ("c1",)


async def test_it_is_left_out_when_another_line_tells_that_claim(tmp_path: Path) -> None:
    lines = ("Arms weigh less than people.", [], 1), (ONE_SOURCE.text, [1], 1)
    video, _ = await told(tmp_path, *lines, claims=(ONE_SOURCE, KNOWN))
    assert said(video) == [WEIGH, USES]


async def test_a_line_under_another_claim_that_says_one_is_told_in_its_own_claims_words(tmp_path: Path) -> None:
    video, _ = await told(tmp_path, (ONE_SOURCE.text, [2], 1), claims=(ONE_SOURCE, KNOWN))
    assert said(video) == [USES, WEIGH]


async def test_words_that_both_claims_have_do_not_count(tmp_path: Path) -> None:
    other = brief_claim("c1", "The plant in Leeds uses few arms.", "en", said_by="Wired", said_when="March 2025")
    video, _ = await told(tmp_path, ("The Leeds plant has twelve arms in use.", [2], 1), claims=(other, KNOWN))
    assert said(video)[0] == "As reported in May 2026: The Leeds plant has twelve arms in use."


@pytest.mark.parametrize("claim_ids", [(), ("c2",)])
@pytest.mark.parametrize("confirms", [False, True])
async def test_a_person_says_it_without_its_source_only_when_they_answer_for_that(
    tmp_path: Path, claim_ids: tuple[str, ...], confirms: bool
) -> None:
    video, world = await told(tmp_path, (KNOWN.text, [2], 1), claims=(ONE_SOURCE, KNOWN))
    at = step(world.bench, video)
    at.a_person_decides = True
    text = f"{'As reported in May 2026: ' if claim_ids else ''}{ONE_SOURCE.text}"
    changes = [SetLine(line_id="line-1", text=text, claim_ids=claim_ids)]
    await persons_change(at, *changes)
    with pytest.raises(Held, match="It says what comes from Wired, so it has to rest on that claim") as held:
        await write(at)
    if confirms:
        await persons_change(at, ConfirmWords(line_id="line-1", text=text, objection=str(held.value)))
        assert said(await write(at))[0] == text


OPENS = brief_claim("c1", "The plant opens next to a school.", "en", said_by="CIO", said_when="December 2026")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("According to CIO, the plant opens next to a school in December 2026.", "is from December 2026"),
        ("In December 2026 the plant opens next to a school, according to CIO.", "is from December 2026"),
        ("According to CIO in December 2026: The plant opens in December 2026.", "the number 2026"),
        # Behind a comma more can be said about that month.
        ("According to CIO in December 2026, when it opened, the plant is next to a school.", "is from December 2026"),
        ("According to CIO in December 2026, the plant opens next to a school.", "is from December 2026"),
        ("CIO says in December 2026: The plant opens next to a school in 2026.", "the number 2026"),
        # After a comma, or without a colon, the month can belong to what follows.
        ("According to CIO, in December 2026 the plant opens next to a school.", "is from December 2026"),
        ("According to CIO in December 2026 the plant opens next to a school.", "is from December 2026"),
        ("CIO says in December 2026 the plant opens next to a school.", "comes from CIO"),
        ("CIO says: In December 2026 the plant opens next to a school.", "is from December 2026"),
        ("In December 2026, CIO said the plant opens next to a school.", "comes from CIO"),
        ("The plant opens next to a school, according to CIO in December 2026.", "is from December 2026"),
        ("CIO says in December 2026: The plant opens next to a school.", None),
        ("According to CIO in December 2026: Next to a school the plant opens.", None),
    ],
)
async def test_the_month_of_the_source_is_not_the_date_of_the_event(
    tmp_path: Path, text: str, why: str | None
) -> None:
    video, world = await told(tmp_path, (OPENS.text, [1], 1), claims=(OPENS,))
    at = step(world.bench, video)
    await persons_change(at, SetLine(line_id="line-1", text=text))
    if why is None:
        assert said(await write(at)) == [text]
        # The judge is not shown the month as something that the claim says.
        assert "2026" not in str(world.writer.asked("same_meaning")[-1])
    else:
        with pytest.raises(Held, match=why):
            await write(at)


async def test_a_person_is_told_the_words_that_count(tmp_path: Path) -> None:
    video, world = await told(tmp_path, (OPENS.text, [1], 1), claims=(OPENS,))
    at = step(world.bench, video)
    await persons_change(at, SetLine(line_id="line-1", text="CIO says the plant opens next to a school."))
    with pytest.raises(Held) as held:
        await write(at)
    assert str(held.value).startswith(
        "Line 1 cannot be said as it was changed. It does not say that this comes from CIO. "
        "Begin it like this: “According to CIO in December 2026: …”"
    )


async def test_a_shorter_line_cannot_bring_the_month_in_as_a_date(tmp_path: Path) -> None:
    video, world = await told(tmp_path, ("The plant opens right next to a school.", [1], 1), claims=(OPENS,))
    world.writer.answers["shorten"] = {"line": "It opens in December 2026."}
    at = step(world.bench, video)
    async with at.scratch() as folder:
        assert await shorter(at, video, video.lines[0], {"c1": OPENS}, 70, folder) is None


async def test_a_writer_that_gives_the_line_back_is_not_asked_to_shorten_it_again(tmp_path: Path) -> None:
    line = "The plant opens right next to a school."
    video, world = await told(tmp_path, (line, [1], 1), claims=(OPENS,))
    world.writer.answers["shorten"] = {"line": line}
    at = step(world.bench, video)
    async with at.scratch() as folder:
        assert await shorter(at, video, video.lines[0], {"c1": OPENS}, 70, folder) is None
    assert len(world.writer.asked("shorten")) == 1


async def test_words_that_add_something_behind_the_front_are_not_used(tmp_path: Path) -> None:
    lines = ("The arm learned to weld in 14 hours.", [1], 1), ("Twelve arms work well in Leeds.", [2], 2)
    world = World(tmp_path, script(*lines), claims=tuple(DATED))
    world.writer.answers["same_meaning"] = lambda given: {"adds_nothing": "well" not in given["line"], "added": "well"}
    video = await write(await world.begin())
    assert said(video) == IN_ORDER[:2] and len(world.writer.asked("script")) == 2


async def test_a_line_on_several_claims_has_one_front_or_is_told_apart(tmp_path: Path) -> None:
    same = ("Twelve arms in Leeds learned to weld in 40 hours.", [1, 2], 1)
    video, _ = await told(tmp_path / "1", same, claims=tuple(DATED))
    assert said(video) == [f"According to CIO in December 2026: {same[0]}"]
    video, _ = await told(tmp_path / "2", ("The arm welds doors in a tall hall.", [3, 4], 1), claims=tuple(DATED))
    assert said(video) == IN_ORDER[2:]


async def test_a_line_that_is_too_long_with_its_front_is_told_in_the_claims_words(tmp_path: Path) -> None:
    line = f"Twelve arms work in {'Leeds ' * 95}plant."
    assert len(line) < 600 < len(f"According to CIO in December 2026: {line}")
    video, _ = await told(tmp_path, (line, [2], 1), claims=tuple(DATED))
    assert said(video)[0] == "According to CIO in December 2026: The plant in Leeds uses twelve arms."


async def test_only_what_follows_the_front_is_shortened(tmp_path: Path) -> None:
    video, world = await told(tmp_path, *FREE, claims=tuple(DATED))
    world.writer.answers["shorten"] = {"line": "Twelve arms work in Leeds."}
    at, known = step(world.bench, video), {claim.claim_id: claim for claim in DATED}
    async with at.scratch() as folder:
        short = await shorter(at, video, video.lines[1], known, 50, folder)
        assert short == "According to CIO: Twelve arms work in Leeds."
        assert world.writer.asked("shorten") == [{"line": FREE[1][0], "max_characters": 50 - len("According to CIO: ")}]
        assert await shorter(at, video, video.lines[1], known, 10, folder) is None  # no room behind the front


async def test_a_line_keeps_the_writers_words_when_it_gets_its_month_back(tmp_path: Path) -> None:
    video, world = await told(tmp_path, *FREE, claims=tuple(DATED))
    at = step(world.bench, video)
    await at.save(video.model_copy(update={"lines": video.lines[1:]}))
    assert said(await write(at)) == [f"According to CIO in December 2026: {FREE[1][0]}", *FRONTED[2:]]


async def test_a_month_is_not_said_again_right_after_the_same_source_and_month(tmp_path: Path) -> None:
    at = await dated(tmp_path)
    assert (await write(at)).revision == (await at.video()).revision  # and it stays so


async def test_a_line_gets_its_month_back_when_the_one_before_it_is_gone(tmp_path: Path) -> None:
    at = await dated(tmp_path)
    video = await at.video()
    await at.save(video.model_copy(update={"lines": video.lines[1:]}))
    with pytest.raises(Held, match="What line 1 tells cannot be said like that any more, so plan the video again."):
        await check_lines(at, await at.video(), DATED)
    assert said(await write(at)) == [
        "According to CIO in December 2026: The plant in Leeds uses twelve arms.", *IN_ORDER[2:]
    ]


@pytest.mark.parametrize(
    ("line", "text", "why"),
    [
        (2, "CIO also says the plant in Leeds uses twelve arms.", "does not say that this comes from CIO"),
        (2, "CIO also says: The plant in Leeds uses twelve arms.", None),
        (2, "The plant in Leeds uses twelve arms.", "does not say that this comes from CIO"),
        (3, "CIO also says: The arm welds one door after the other.", "does not say that this is from May 2026"),
        (4, "Weld News says: The hall is as tall as a house.", "does not say that this is from May 2026"),
    ],
)
async def test_a_person_may_leave_the_month_out_there_and_nowhere_else(
    tmp_path: Path, line: int, text: str, why: str | None
) -> None:
    at = await dated(tmp_path)
    await persons_change(at, SetLine(line_id=f"line-{line}", text=text))
    if why is None:
        assert said(await write(at))[line - 1] == text
    else:
        with pytest.raises(Held, match=why):
            await write(at)


@pytest.mark.parametrize(
    ("headline", "is_used"),
    [
        ("How a plant uses its arms", True),
        ("A plant with twelve arms", False),
        ("The plant now uses arms", False),
        ("Arms in the plant since May", False),
        ("The arm learned in 40 hours", False),
    ],
)
async def test_a_headline_from_dated_claims_holds_no_figure_and_no_time(
    tmp_path: Path, headline: str, is_used: bool
) -> None:
    video, _ = await told(tmp_path, (DATED[1].text, [2], 1), claims=tuple(DATED), headline=headline, topic="A topic")
    assert video.headline == (headline if is_used else "A topic")


@pytest.mark.parametrize(
    ("text", "language", "is_timeless_"),
    [
        ("Roboter schweißen Türen", "de", True),
        ("Roboter schweißen seit Mai", "de", False),
        ("Des bras soudent des portes", "fr", True),
        ("Des bras soudent cette année", "fr", False),
        ("Los brazos sueldan puertas", "es", True),
        ("Hoy sueldan los brazos", "es", False),
        ("Un braccio annuncia una porta", "it", True),
        ("Un braccio salda a maggio", "it", False),
        ("Os braços soldam portas", "pt-BR", True),
        ("Os braços soldam agora", "pt-BR", False),
        ("Ramiona spawają drzwi", "pl", False),
    ],
)
async def test_a_word_of_time_is_known_in_each_language(text: str, language: str, is_timeless_: bool) -> None:
    assert is_timeless(text, language) is is_timeless_


async def test_a_person_has_to_say_the_month_too(tmp_path: Path) -> None:
    world = World(tmp_path, script(FIRST), claims=(OLD,))
    at = await world.begin()
    await write(at)
    await persons_change(at, SetLine(line_id="line-1", text="It took 40 hours to learn to weld."))
    with pytest.raises(Held, match="as it was changed. It does not say that this is from March 2025"):
        await write(at)
    with pytest.raises(Held, match="Begin it like this: “As reported in March 2025: …”"):
        await write(at)
    mine = "In March 2025 it took 40 hours to learn to weld."
    await persons_change(at, SetLine(line_id="line-1", text=mine))
    with pytest.raises(Held, match="is from March 2025"):  # it could be when the arm learned it
        await write(at)
    mine = "As reported in March 2025: It took 40 hours to learn to weld."
    await persons_change(at, SetLine(line_id="line-1", text=mine))
    assert said(await write(at)) == [mine]


async def test_who_says_it_is_said_in_the_videos_language() -> None:
    claim = ScriptClaim(claim_id="c", text="Der Roboter lernt.", said_by="Heise")
    begins = {language: own_words(claim, language).split("Heise")[0] for language in ("de", "fr", "es", "it", "pt-BR")}
    assert begins == {"de": "Laut ", "fr": "Selon ", "es": "Según ", "it": "Secondo ", "pt-BR": "Segundo "}


async def test_search_phrases_are_short_and_at_most_three() -> None:
    long = ["small industrial robot arm", "Robot", "robot", "car door", "", "welding sparks", "night shift"]
    # One word alone finds everything and nothing: "works" brought films of the space station.
    assert tidy(long) == ("small industrial robot", "car door", "welding sparks")
    assert tidy(long, tried=("CAR DOOR",)) == ("small industrial robot", "welding sparks", "night shift")
    assert without_last_words(("small industrial robot", "car door", "robot")) == ("small industrial",)


# --- How it opens

QUESTION = ("Can an arm learn to weld?", [], 1)
SHOTS_3 = [SHOTS[0], *SHOTS]


async def test_the_writer_is_told_how_the_video_opens(tmp_path: Path) -> None:
    asked = script(QUESTION, FIRST, SECOND)
    video, world = await written(tmp_path, asked, settings=VideoSettings(opening="question"))
    assert said(video)[0] == QUESTION[0]
    (given,) = world.writer.asked("script")
    assert given["opening"] == "question"
    # Without a wish the order says nothing of it, for a writer that does not know the word.
    _, world = await written(tmp_path / "b", GOOD)
    assert "opening" not in world.writer.asked("script")[0]


@pytest.mark.parametrize(
    ("opening", "wrong", "right"),
    [
        ("question", GOOD, script(QUESTION, FIRST, SECOND)),
        ("fact", script(QUESTION, FIRST, SECOND), GOOD),
        ("scene", GOOD, script(("This arm learned to weld in 40 hours.", [1], 2), (SECOND[0], [2], 3), shots=SHOTS_3)),
    ],
)
async def test_a_script_that_opens_otherwise_is_written_again(
    tmp_path: Path, opening: Any, wrong: Any, right: Any
) -> None:
    video, world = await written(tmp_path, [wrong, right], settings=VideoSettings(opening=opening))
    assert len(world.writer.asked("script")) == 2
    assert said(video) == said((await written(tmp_path / "b", right))[0])


async def test_a_good_script_with_another_opening_is_better_than_a_bad_one(tmp_path: Path) -> None:
    bad = script(("Can this arm weld in 14 hours?", [1], 1), ("The plant uses 13 arms.", [2], 2))
    video, _ = await written(tmp_path, [GOOD, bad], settings=VideoSettings(opening="question"))
    assert said(video) == [FIRST[0], SECOND_TOLD]


# --- A claim that fell after the lines were written


def fell(at: Any, claim_id: str, status: str) -> None:
    """As `StoredClaims` tells it: gone from the brief's checked claims, and still under the line."""
    given = at.bench.claims
    text = {claim.claim_id: claim.text for claim in CLAIMS}[claim_id]
    given.claims = tuple(claim for claim in given.claims if claim.claim_id != claim_id)
    before = given.under

    async def under(video: Production) -> Any:
        stored = {"id": claim_id, "text": text, "verification_status": status, "provenance": {}}
        return {**await before(video), claim_id: stored}

    given.under = under


async def test_a_person_answers_once_for_words_about_a_claim_that_is_only_disputed(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    at = await world.begin()
    await write(at)
    at.a_person_decides = True
    fell(at, "c1", "contradicted")
    with pytest.raises(Held, match="cannot be said any more as it is.*sources disagree about it.*confirm-words VIDEO 1") as held:
        await write(at)
    words = said(await at.video())[0]
    await persons_change(at, ConfirmWords(line_id="line-1", text=words, objection=str(held.value)))
    assert said(await write(at))[0] == words


async def test_nobody_can_answer_for_words_about_a_claim_that_a_person_turned_down(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    at = await world.begin()
    await write(at)
    at.a_person_decides = True
    fell(at, "c1", "rejected")
    for _ in range(2):
        with pytest.raises(Held, match="Line 1 says “The arm learned to weld in 40 hours”. .* that is final") as held:
            await write(at)
        words = said(await at.video())[0]
        await persons_change(at, ConfirmWords(line_id="line-1", text=words, objection=str(held.value)))
    await persons_change(at, SetLine(line_id="line-1", text="Look at this.", claim_ids=()))
    assert said(await write(at))[0] == "Look at this."


# --- Written for the ear

FLAT_OUT = "Twelve arms in Leeds weld what people there had welded by hand before, one door after the other."
EAR = (
    ScriptClaim(claim_id="c1", text="The arm learned to weld in 40 hours."),
    ScriptClaim(claim_id="c2", text=FLAT_OUT),
)
HARD = script((FLAT_OUT, [2], 1), (EAR[0].text, [1], 2))  # right, but it opens with 18 words
EASY = script(("The arm learned to weld in 40 hours.", [1], 1), (FLAT_OUT, [2], 2))


async def for_the_ear(folder: Path, answer: Any, **changes: Any) -> tuple[Production, World]:
    world = World(folder, answer, claims=changes.pop("claims", EAR))
    if "judge" in changes:
        world.writer.answers["same_meaning"] = changes.pop("judge")
    return await write(await world.begin(**changes)), world


async def test_a_script_that_is_hard_to_listen_to_is_written_once_more_with_what_was_found(tmp_path: Path) -> None:
    video, world = await for_the_ear(tmp_path, [HARD, EASY])
    first, second = world.writer.asked("script")
    assert said(video) == [EAR[0].text, FLAT_OUT]
    # The first question says nothing of it, for a writer that does not know the words.
    assert "findings" not in first and "before" not in first
    assert second["before"] == [FLAT_OUT, EAR[0].text]
    (found,) = second["findings"]
    assert found.startswith("Line 1 opens with 18 words")


async def test_that_costs_one_question_more_since_the_first_answer_is_not_compared_with_its_claims(tmp_path: Path) -> None:
    reworded = script(("This arm learned to weld in 40 hours.", [1], 1), (FLAT_OUT, [2], 2))
    spoken = script((f"In Leeds, {FLAT_OUT[0].lower()}{FLAT_OUT[1:]}", [2], 1), ("The arm learned welding in 40 hours.", [1], 2))
    _, world = await for_the_ear(tmp_path, [spoken, reworded])
    assert len(world.writer.asked("script")) == 2
    assert [given["line"] for given in world.writer.asked("same_meaning")] == ["This arm learned to weld in 40 hours."]


async def test_craft_never_holds_a_video_up(tmp_path: Path) -> None:
    video, world = await for_the_ear(tmp_path, HARD)
    assert said(video) == [FLAT_OUT, EAR[0].text]
    assert len(world.writer.asked("script")) == 2


@pytest.mark.parametrize("second", [None, script(("The arm learned to weld in 14 hours.", [1], 1))])
async def test_a_right_script_stays_when_the_easier_one_is_wrong_or_never_comes(tmp_path: Path, second: Any) -> None:
    video, world = await for_the_ear(tmp_path, [HARD, second])
    assert said(video) == [FLAT_OUT, EAR[0].text]
    assert len(world.writer.asked("script")) == 2


async def test_it_stays_too_when_the_writer_breaks_down_on_the_way(tmp_path: Path, monkeypatch: Any) -> None:
    asked = Step.ask

    async def ask(self: Step, order: Any, *args: Any, **more: Any) -> Any:
        if order.ability == "writer" and "findings" in order.given:
            raise Trouble("It is gone.")
        return await asked(self, order, *args, **more)

    monkeypatch.setattr(Step, "ask", ask)
    video, _ = await for_the_ear(tmp_path / "1", HARD)
    assert said(video) == [FLAT_OUT, EAR[0].text]
    # But a script that is not right is no reason to go on without the writer.
    wrong = script((FLAT_OUT.replace("Twelve", "Thirteen"), [2], 1))
    with pytest.raises(Trouble):
        await for_the_ear(tmp_path / "2", wrong)


async def test_an_easier_script_that_says_more_than_its_claims_is_not_used(tmp_path: Path) -> None:
    boast = script(("So the arm beats people.", [1], 1), (FLAT_OUT, [2], 2))
    judge = lambda given: {"adds_nothing": "beats" not in given["line"], "added": "that it beats them"}  # noqa: E731
    video, _ = await for_the_ear(tmp_path, [HARD, boast], judge=judge)
    assert said(video) == [FLAT_OUT, EAR[0].text]


async def test_what_the_writer_may_not_change_is_not_found_fault_with(tmp_path: Path) -> None:
    """A claim that is held back is told in its own words, however long they are."""
    plan = ScriptClaim(claim_id="c1", text="Acme expects to replace all of its 300 welders in Leeds with robots by 2030.")
    _, world = await for_the_ear(tmp_path, script((plan.text, [1], 1), (EAR[1].text, [2], 2)), claims=(plan, EAR[1]))
    assert len(world.writer.asked("script")) == 1


async def test_who_says_it_is_put_there_by_code_and_not_held_against_the_writer(tmp_path: Path) -> None:
    claims = (ScriptClaim(claim_id="c1", text="The plant in Leeds uses twelve arms.", said_by="The Weld News of Leeds"),)
    video, world = await for_the_ear(tmp_path, script((claims[0].text, [1], 1)), claims=claims)
    assert len(said(video)[0].split()) > 11 and len(world.writer.asked("script")) == 1


async def test_a_writer_with_claims_left_is_told_that_there_is_time_for_more(tmp_path: Path) -> None:
    short = script((EAR[0].text, [1], 1))
    _, world = await for_the_ear(tmp_path / "1", [short, EASY])
    assert "too slow" in world.writer.asked("script")[1]["findings"][0]
    _, world = await for_the_ear(tmp_path / "2", short, claims=EAR[:1])  # nothing else could be told
    assert len(world.writer.asked("script")) == 1


WEBB = (
    ScriptClaim(
        claim_id="w1",
        text="Five years ago, on December 25, 2021, the James Webb Space Telescope—designed to observe the first stars "
        "and galaxies—was launched into space.",
        said_by="the website universemagazine.com",
    ),
    ScriptClaim(
        claim_id="w2",
        text="While Webb's planners had originally designed its mission to last five and a half years, with hopes of "
        "stretching it to ten, the advanced observatory now has an expected lifespan of up to 20 years.",
        said_by="Starlust",
    ),
)


async def test_a_question_opens_in_the_line_of_the_claim_that_answers_it(tmp_path: Path) -> None:
    """As the writer is told to open with one: the question and its answer are one line, and the claim is told once."""
    asked = script(
        ("What was Webb built to see? The James Webb Space Telescope was designed to observe the first stars and "
         "galaxies. It was launched into space five years ago, on December 25, 2021.", [1], 1),
        shots=SHOTS[:1],
    )  # fmt: skip
    world = World(tmp_path, asked, claims=WEBB)
    video = await write(await world.begin(intent=intent(duration_seconds=25, required_actions=("A telescope",))))
    told = said(video)
    # People stay for a question and leave at a footnote: the source comes behind the question, before what it says.
    assert told[0].startswith("What was Webb built to see? According to the website universemagazine.com")
    assert sum("December 25, 2021" in line for line in told) == 1, told


async def test_a_question_in_a_line_of_its_own_never_makes_a_claim_be_told_twice(tmp_path: Path) -> None:
    asked = script(
        ("What was Webb built to see?", [1], 1),
        ("The James Webb Space Telescope was designed to observe the first stars and galaxies. It was launched into "
         "space five years ago, on December 25, 2021.", [1], 1),
        shots=SHOTS[:1],
    )  # fmt: skip
    world = World(tmp_path, asked, claims=WEBB)
    video = await write(await world.begin(intent=intent(duration_seconds=25, required_actions=("A telescope",))))
    assert sum("December 25, 2021" in line for line in said(video)) == 1, said(video)


ACME = brief_claim("a1", "Acme opened a plant in Leeds.", "en", said_by="The Post", said_when="March 2026")


@pytest.mark.parametrize(
    ("text", "told"),
    [
        ("Who builds in Leeds? Acme opened a plant there.", "Who builds in Leeds? According to The Post in March 2026: Acme opened a plant there."),
        ("Acme opened a plant in Leeds.", "According to The Post in March 2026: Acme opened a plant in Leeds."),
        ("Who builds in Leeds?", "According to The Post in March 2026: Who builds in Leeds?"),
        ("Leeds? Why? Acme opened a plant there.", "According to The Post in March 2026: Leeds? Why? Acme opened a plant there."),
    ],
)  # fmt: skip
def test_the_source_comes_behind_one_opening_question_and_is_found_there_again(text: str, told: str) -> None:
    assert fronted(text, ACME, "en") == told
    assert without_front(told, [ACME], "en") == text


def test_a_month_that_the_line_before_said_is_left_out_behind_the_question_too() -> None:
    told = fronted("Who builds in Leeds? Acme opened a plant there.", ACME, "en", (ACME,))
    assert told == "Who builds in Leeds? According to The Post: Acme opened a plant there."
    assert without_front(told, [ACME], "en") == "Who builds in Leeds? Acme opened a plant there."


def test_what_sources_disagree_about_is_said_so_before_any_question() -> None:
    disputed = brief_claim("a2", "Acme opened a plant in Leeds.", "en", said_by="The Post", is_disputed=True)
    told = fronted("Who builds in Leeds? Acme opened a plant there.", disputed, "en")
    assert told.startswith("Sources disagree about this: ")


def test_a_month_behind_the_question_counts_as_said() -> None:
    told = fronted("Who builds in Leeds? Acme opened a plant there.", ACME, "en")
    assert month_left_out(told, [ACME], "en") == ""
    assert without_months(told, [ACME], "en") == "Who builds in Leeds? According to The Post: Acme opened a plant there."


async def test_a_question_before_a_source_with_a_month_keeps_the_writers_words(tmp_path: Path) -> None:
    """As in the second video with the new writer: the month stood behind the question, was not found there, and the
    line was told in the source's sentence after all."""
    claims = tuple(
        brief_claim(one.claim_id, one.text, "en", said_by=one.said_by, said_when="December 2026") for one in WEBB
    )
    asked = script(
        ("What was Webb built to see? The first stars and galaxies. The James Webb Space Telescope was launched into "
         "space five years ago, on December 25, 2021.", [1], 1),
        shots=SHOTS[:1],
    )  # fmt: skip
    world = World(tmp_path, asked, claims=claims)
    video = await write(await world.begin(intent=intent(duration_seconds=30, required_actions=("A telescope",))))
    assert said(video)[0] == (
        "What was Webb built to see? According to the website universemagazine.com in December 2026: The first stars "
        "and galaxies. The James Webb Space Telescope was launched into space five years ago, on December 25, 2021."
    )
