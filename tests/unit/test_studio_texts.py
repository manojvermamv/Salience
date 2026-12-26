"""A text says no more than its claims, each post can be read alone, and no line is cut."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.maker import Maker
from salience.studio.own_words import brief_claim
from salience.studio.production import (
    ChangeRefused,
    ConfirmWords,
    Line,
    Production,
    RedoShot,
    SetLine,
    TextSettings,
    VideoSettings,
    apply,
    posts_of,
)
from salience.studio.texts import as_read
from support.studio_bench import bench, step
from support.studio_productions import intent, production
from support.studio_standins import Writer

pytestmark = pytest.mark.asyncio

ARM = brief_claim("c1", "The arm learned to weld in 40 hours.", "en")
PLANT = brief_claim("c2", "The plant in Leeds uses twelve arms.", "en", said_by="Weld News", said_when="May 2026")
SHIFT = brief_claim("c3", "The night shift in Leeds has nine welders.", "en", said_by="Weld News", said_when="May 2026")
SHOTS = [{"action": 1, "wanted": "Anything", "search": []}]


def script(*lines: tuple[str, list[int]]) -> dict[str, Any]:
    return {"headline": "", "lines": [{"text": text, "claims": claims, "shot": 1} for text, claims in lines], "shots": SHOTS}


GOOD = script(
    ("The arm learned to weld in 40 hours.", [1]),
    ("The plant in Leeds uses twelve arms.", [2]),
    ("The night shift in Leeds has nine welders.", [3]),
)


class World:
    def __init__(self, folder: Path, answer: Any, claims: tuple[Any, ...] = (ARM, PLANT, SHIFT)) -> None:
        self.writer = Writer(answer)
        self.bench = bench(folder, [self.writer], claims=claims)
        self.maker = Maker(self.bench)

    async def begin(self, posts: int = 1, characters: int = 500, **changes: Any) -> Step:
        text = TextSettings(posts=posts, characters=characters)
        empty: dict[str, Any] = {
            "lines": (), "shots": (), "music": None, "headline": "", "settings": VideoSettings(), "text": text,
            "intent": intent(required_actions=(), requires_subject_motion=False),
        }
        made = step(self.bench, await self.bench.store.create(production(**empty | changes)))
        made.is_planning = True
        return made


def read(video: Production) -> list[str]:
    return [as_read(post) for post in posts_of(video)]


async def test_one_post_tells_what_it_has_room_for_with_who_says_it_and_when(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    made = await world.begin()
    video = await world.maker.write(made)
    assert read(video) == [
        "The arm learned to weld in 40 hours.\n\n"
        "According to Weld News in May 2026: The plant in Leeds uses twelve arms.\n\n"
        "According to Weld News in May 2026: The night shift in Leeds has nine welders."
    ]
    assert [line.claim_ids for line in video.lines] == [("c1",), ("c2",), ("c3",)]
    assert (video.shots, video.music, video.called) == ((), None, "text")
    plan = await world.maker.price(made)
    assert (plan["contract_version"], plan["revision"], plan["notes"], plan["not_told"]) == ("TextPlan@v1", video.revision, [], [])
    assert [line["text"] for line in plan["lines"]] == [line.text for line in video.lines]


async def test_each_post_of_a_thread_can_be_read_alone(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    video = await world.maker.write(await world.begin(posts=4))
    assert read(video) == [
        "The arm learned to weld in 40 hours.",
        "According to Weld News in May 2026: The plant in Leeds uses twelve arms.",
        # In a video the month is not said twice in a row. Here somebody may share this post alone.
        "According to Weld News in May 2026: The night shift in Leeds has nine welders.",
    ]
    assert [line.shot_id for line in video.lines] == ["post-1", "post-2", "post-3"]


async def test_a_thread_keeps_its_last_post_for_the_sources(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    made = await world.begin(posts=3)
    assert len(read(await world.maker.write(made))) == 2
    assert [one["why"] for one in (await world.maker.price(made))["not_told"]] == ["There was no room for it, or it is not needed here."]


async def test_what_is_only_fair_together_is_in_one_post_or_not_told(tmp_path: Path) -> None:
    blame = brief_claim("c1", "The union says that Acme hid two accidents.", "en", said_by="Weld News")
    denial = brief_claim("c2", "Acme denies this.", "en", said_by="Weld News")
    told = script(("Acme hid accidents.", [1]), ("Twelve arms weld there.", [3]), ("Acme denies it.", [2]))
    claims = (blame, denial, brief_claim("c3", "Twelve arms weld in Leeds.", "en"))
    world = World(tmp_path, told, claims)
    video = await world.maker.write(await world.begin(posts=5))
    first = next(post for post in posts_of(video) if post[0].claim_ids == ("c1",))
    assert [line.claim_ids for line in first] == [("c1",), ("c2",)]
    assert "hid two accidents" in as_read(first) and "denies this" in as_read(first)
    # With room for one of the two and not for both, neither is told.
    tight = World(tmp_path / "tight", told, claims)
    video = await tight.maker.write(await tight.begin(posts=5, characters=100))
    assert all(set(line.claim_ids) == {"c3"} for line in video.lines)


async def test_a_line_that_is_too_long_is_shortened_and_checked_or_left_out(tmp_path: Path) -> None:
    long = brief_claim("c1", "The arm in the northern hall of the plant in Leeds learned to weld a whole car door in only 40 hours of work.", "en")
    told = script((long.text, [1]), ("Nine cooks work at night.", [2]))
    claims = (long, brief_claim("c2", "Nine cooks work at night.", "en"))
    world = World(tmp_path, told, claims)
    world.writer.answers["shorten"] = {"line": "The arm learned to weld a whole car door in only 40 hours."}
    video = await world.maker.write(await world.begin(posts=3, characters=100))
    assert read(video) == ["The arm learned to weld a whole car door in only 40 hours.", "Nine cooks work at night."]
    world = World(tmp_path / "no", told, claims)
    world.writer.answers["shorten"] = {"line": "The arm learned to weld in 14 hours."}  # says something else
    made = await world.begin(posts=3, characters=100)
    assert read(await world.maker.write(made)) == ["Nine cooks work at night."]
    assert (await world.maker.price(made))["not_told"][0]["why"] == "It is too long for one post, and is not cut."


async def test_when_no_line_fits_the_claims_that_do_are_told_in_their_own_words(tmp_path: Path) -> None:
    long = brief_claim("c1", "The arm in the northern hall of the plant in Leeds learned to weld a whole car door in only 40 hours of work.", "en")
    # The script leaves the second one out, since it is much the same as the first.
    claims = (long, brief_claim("c2", "Twelve arms weld in Leeds.", "en"))
    world = World(tmp_path, script((long.text, [1]), ("Twelve arms weld in Leeds.", [2])), claims)
    world.writer.answers["shorten"] = None
    assert read(await world.maker.write(await world.begin(characters=100))) == ["Twelve arms weld in Leeds."]


async def test_a_text_with_nothing_that_fits_is_held(tmp_path: Path) -> None:
    long = brief_claim("c1", "The arm " + "really " * 20 + "learned to weld.", "en")
    world = World(tmp_path, script((long.text, [1])), (long,))
    world.writer.answers["shorten"] = None
    with pytest.raises(Held, match="None of the brief's checked claims fits into a post of 100 characters"):
        await world.maker.write(await world.begin(characters=100))


async def test_a_line_that_states_no_fact_leads_to_the_next_one(tmp_path: Path) -> None:
    told = script(("How fast does a robot learn?", []), ("The arm learned to weld in 40 hours.", [1]))
    world = World(tmp_path, told, (ARM,))
    video = await world.maker.write(await world.begin(posts=3))
    assert read(video) == ["How fast does a robot learn?\n\nThe arm learned to weld in 40 hours."]


async def test_words_of_a_person_are_checked_and_never_replaced(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    made = await world.begin(posts=4)
    video = await world.maker.write(made)
    store = world.bench.store

    async def changed(text: str) -> Step:
        now = await store.get(video.production_id)
        await store.change(video.production_id, expected_revision=now.revision, changes=[SetLine(line_id="line-1", text=text)], changed_by="owner")
        again = step(world.bench, now)
        again.is_planning = True
        return again

    fine = await changed("In 40 hours the arm learned to weld.")
    assert read(await world.maker.write(fine))[0] == "In 40 hours the arm learned to weld."
    with pytest.raises(Held, match="Line 1 cannot be said as it was changed.*14"):
        await world.maker.write(await changed("In 14 hours the arm learned to weld."))
    long = await changed("The arm learned to weld in 40 hours. " * 14)
    world.writer.answers["same_meaning"] = {"adds_nothing": True, "added": ""}
    await world.maker.write(long)
    with pytest.raises(Held, match="Post 1 is 517 characters long, and 500 fit"):
        await world.maker.price(long)


async def test_only_the_lines_of_a_text_can_be_changed(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    video = await world.maker.write(await world.begin(posts=4))
    with pytest.raises(ChangeRefused, match="only its lines can be changed"):
        apply(video, RedoShot(shot_id="post-1"))
    with pytest.raises(ChangeRefused, match="Nobody speaks the lines of a text"):
        apply(video, SetLine(line_id="line-1", speaker="maya"))
    with pytest.raises(ChangeRefused, match="no such line in this text"):
        apply(video, SetLine(line_id="line-9", text="Anything."))
    assert apply(video, ConfirmWords(line_id="line-1", text=video.lines[0].text)) == video


@pytest.mark.parametrize(
    ("lines", "says"),
    [
        ((("post-2", "One."),), "do not follow its posts"),
        ((("post-1", "One."), ("post-2", "Two."), ("post-1", "Three.")), "do not follow its posts"),
        ((("post-1", "One."), ("post-2", "Two."), ("post-3", "Three.")), "more than 2 posts"),
    ],
)
async def test_a_text_hangs_together(lines: Any, says: str) -> None:
    told = tuple(Line(line_id=f"line-{at}", shot_id=post, text=text) for at, (post, text) in enumerate(lines))
    fields = {"shots": (), "music": None, "settings": VideoSettings(), "text": TextSettings(posts=2), "lines": told}
    with pytest.raises(ValueError, match=says):
        production(**fields)


# --- What is said against it


CLAIMED = brief_claim("c1", "The new welding arm in the northern hall of the plant in Leeds cuts the time for a car door by 40 percent.", "en")
AGAINST = brief_claim("c2", "Two other labs contradict this.", "en")


async def test_a_line_that_rests_on_both_sides_is_told_in_their_own_words(tmp_path: Path) -> None:
    """The writer named both claims and told one. Nothing else would show that the other was left out."""
    told = script(("The new welding arm cuts the time for a car door by 40 percent.", [1, 2]))
    video = await (world := World(tmp_path, told, (CLAIMED, AGAINST))).maker.write(await world.begin(posts=3))
    assert read(video) == [f"{CLAIMED.text}\n\n{AGAINST.text}"]
    # Where both do not fit into one post, neither is told, and no writer puts them in fewer words.
    tight = World(tmp_path / "tight", told, (CLAIMED, AGAINST, brief_claim("c3", "Nine cooks work at night.", "en")))
    video = await tight.maker.write(await tight.begin(posts=3, characters=120))
    assert read(video) == ["Nine cooks work at night."] and tight.writer.asked("shorten") == []


async def test_a_change_cannot_take_away_what_is_said_against_it(tmp_path: Path) -> None:
    told = script((CLAIMED.text, [1]), (AGAINST.text, [2]), ("Nine cooks work at night.", [3]))
    world = World(tmp_path, told, (CLAIMED, AGAINST, brief_claim("c3", "Nine cooks work at night.", "en")))
    made = await world.begin(posts=4)
    video = await world.maker.write(made)
    change = SetLine(line_id="line-2", text="Nine cooks work at night.", claim_ids=("c3",))
    changed = await world.bench.store.change(video.production_id, expected_revision=video.revision, changes=[change], changed_by="ai:scout")
    again = step(world.bench, changed)
    again.is_planning = True
    with pytest.raises(Held, match="Post 1 tells “The new welding arm.*without what belongs to it: “Two other labs contradict this.”"):
        await world.maker.write(again)


async def test_what_an_earlier_text_told_is_left_out(tmp_path: Path) -> None:
    world = World(tmp_path, GOOD)
    made = await world.begin(text=TextSettings(posts=4), leave_out=("c1", "c2"))
    video = await world.maker.write(made)
    assert {one for line in video.lines for one in line.claim_ids} == {"c3"}
    assert [one["why"] for one in (await world.maker.price(made))["not_told"]] == ["This goal has told it before."] * 2
    # What is newly said against something is told together with that.
    pair = World(tmp_path / "pair", script((CLAIMED.text, [1]), (AGAINST.text, [2])), (CLAIMED, AGAINST))
    video = await pair.maker.write(await pair.begin(text=TextSettings(posts=3), leave_out=("c1",)))
    assert {one for line in video.lines for one in line.claim_ids} == {"c1", "c2"}


async def test_what_is_only_read_is_not_written_again_for_the_ear(tmp_path: Path) -> None:
    long = brief_claim("c1", "The arm in the hall of the plant in Leeds learned to weld a whole car door in 40 hours.", "en")
    world = World(tmp_path, script((long.text, [1])), claims=(long,))
    made = await world.begin()
    assert read(await world.maker.write(made)) == [long.text]
    assert len(world.writer.asked("script")) == 1 and (await world.maker.price(made))["notes"] == []
