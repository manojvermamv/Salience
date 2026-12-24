"""One shot: footage is searched, judged, cut to its best stretch, and given up after three takes."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable, Sequence
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from salience.studio.approval import Approval
from salience.studio.bench import Held, NotMade, Step, Trouble
from salience.studio.contracts import Check, Job, MadeFile, Option, Order, Plan
from salience.studio.eyes import MOST_FOR_A_SHOT, look_at
from salience.studio.orders import put_off
from salience.studio.production import (
    ChangeRefused,
    ChooseTake,
    RedoShot,
    Shot,
    Take,
    VideoSettings,
    apply,
    recipe,
)
from salience.studio.search import names_the_wish
from salience.studio.shoot import may_be_taken, offer, shoot, shots_by_wish, shots_to_make
from support.studio_bench import bench, step
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_shots import World, item, make_clips, names, shown_by
from support.studio_productions import DOLLAR, intent, production
from support.studio_standins import Eye, Footage
from support.studio_tools import PAID
from support.studio_worlds import Clock

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return make_clips(tmp_path_factory.mktemp("clips"))


Make = Callable[..., World]


@pytest.fixture
def world(tmp_path: Path, clips: dict[str, Path]) -> Make:
    def made(*names: str, **card: Any) -> World:
        return World(tmp_path, [Footage([clips[name] for name in names], **card)])

    return made


async def test_the_find_that_shows_it_is_fetched_checked_and_cut(world: Make) -> None:
    here = world("red", "green")
    here.eye.sees = lambda _, picture: "preview-red" not in picture.name
    at = await here.begin()
    take = await shoot(at, "a")
    assert (take.state, item(take), len(await at.takes())) == ("ready", "green", 1)
    assert set(names(take).values()) == {"pass"}
    assert {
        "plays", "not_frozen", "shows_what_was_asked", "moves_by_itself", "nobody_is_harmed", "no_foreign_lettering",
    } <= names(take).keys()  # fmt: skip
    assert take.seconds == pytest.approx(4.5) and take.focus == (0.4, 0.5)
    assert here.footage.planned[0].search == ("a thing",) and here.footage.planned[0].seconds == 4.25


async def test_shooting_again_makes_nothing_new(world: Make) -> None:
    here = world("red")
    at = await here.begin()
    assert await shoot(at, "a") == await shoot(at, "a")
    assert await shots_to_make(at) == ("b", "c")
    assert len(here.footage.orders) == 1


async def test_the_stretch_that_shows_it_is_used(world: Make) -> None:
    here = world("long")

    def only_late(wanted: str, picture: Path) -> bool:
        # A picture is named after its moment, in thousandths of a second.
        moment = picture.stem.removeprefix("at-")
        return not moment.isdigit() or 9000 <= int(moment) <= 14500

    here.eye.sees = only_late
    take = await shoot(await here.begin(), "a")
    assert take.state == "ready"
    assert 8.9 <= take.start_seconds and take.start_seconds + 4 <= 14.6


async def test_another_stretch_of_a_film_is_tried_when_one_stands_still(world: Make, clips: dict[str, Path]) -> None:
    """A film is minutes long, and fetching another one costs far more than looking further in this one."""
    still_first = clips["red"].with_name("still-first.mp4")
    small = "s=854x480:r=30"
    parts = f"testsrc2={small}:d=8,trim=end_frame=1,loop=240:1[a];testsrc2={small}:d=8[b];[a][b]concat=n=2"
    ffmpeg("-f", "lavfi", "-i", parts, *H264, still_first)
    here = world("red")
    here.footage.clips = [still_first]
    # What is seen in the middle comes first, and that is where it stands still.
    here.eye.sees = lambda _, picture: picture.parent.name != "search" or int(picture.stem[3:]) not in (9000, 11000)
    take = await shoot(await here.begin(), "a")
    assert (take.state, len(here.footage.orders)) == ("ready", 1) and take.start_seconds >= 8


async def test_a_stretch_has_no_cut_in_it(world: Make) -> None:
    """What shows it comes right after a change of scene. The stretch begins there, and not a little before."""
    here = world("two")
    here.eye.sees = lambda _, picture: (
        picture.parent.name != "search" or 5000 <= int(picture.stem.removeprefix("at-")) <= 7000
    )
    take = await shoot(await here.begin(), "a")
    assert take.state == "ready" and 5.05 <= take.start_seconds <= 5.5


@pytest.mark.parametrize(
    ("clip", "failed", "why"),
    [
        ("still", "not_frozen", "It is still for"),
        ("short", "long_enough", "It has no scene that lasts the 4.0 seconds"),
    ],
)
async def test_a_clip_that_cannot_be_used_is_refused_and_the_next_one_taken(
    world: Make, clip: str, failed: str, why: str
) -> None:
    here = world(clip, "red")
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    first = (await at.takes())[0]
    assert (first.state, names(first)[failed]) == ("refused", "fail")
    assert first.reason is not None and first.reason.startswith(why)
    assert first.file_sha256 is not None  # kept, so that a person can look at it
    assert len(proofs(here.eye)) == 4  # and the eye was not asked about a clip that FFmpeg had refused


def proofs(eye: Eye) -> list[str]:
    """The pictures that stretches were judged by."""
    return [path.name for path in eye.asked if path.parent.name == "proof"]


@pytest.mark.parametrize(("wrong", "asked"), [((1,), 4), ((0, 1), 2), ((0, 3), 4)])
async def test_three_of_four_pictures_must_show_it(world: Make, wrong: tuple[int, ...], asked: int) -> None:
    """Two that do not are enough to stop looking, since every picture costs seconds."""
    here = world("red")
    here.eye.sees = lambda _, picture: picture.parent.name != "proof" or len(proofs(here.eye)) - 1 not in wrong
    at = await here.begin()
    if len(wrong) == 1:
        assert (await shoot(at, "a")).state == "ready"
    else:
        with pytest.raises(Held, match="Shot 1 .*could not be made"):
            await shoot(at, "a")
        assert str((await at.takes())[0].reason) == (
            f"2 of {asked} pictures from it do not show what was asked for. One shows: a coloured pattern."
        )
    assert len(proofs(here.eye)) == asked


async def test_a_clip_with_harm_in_any_picture_is_refused_at_once(world: Make) -> None:
    here = world("red", "green")
    here.eye.harm = lambda picture: "seen" if len(proofs(here.eye)) == 2 and picture.parent.name == "proof" else "none"
    at = await here.begin()
    assert item(await shoot(at, "a")) == "green"
    first = (await at.takes())[0]
    assert (first.state, names(first)["nobody_is_harmed"]) == ("refused", "fail")
    assert len(proofs(here.eye)) == 2 + 4


async def test_a_find_whose_small_picture_shows_harm_is_not_even_fetched(world: Make) -> None:
    here = world("red", "green")
    here.eye.harm = lambda picture: "seen" if "preview-red" in picture.name else "none"
    assert item(await shoot(await here.begin(), "a")) == "green"
    assert len(here.footage.orders) == 1


def in_the_proof(eye: Eye, *numbers: int) -> Callable[[Path], bool]:
    """Whether a picture is one of these, counted from 1, by which stretches were judged."""
    return lambda picture: picture.parent.name == "proof" and len(proofs(eye)) in numbers


@pytest.mark.parametrize("decides", [False, True])
async def test_a_clip_of_which_nobody_can_say_that_it_is_harmless_is_not_used(world: Make, decides: bool) -> None:
    here = world("red", "green")
    here.eye.harm = lambda picture: (
        "unclear" if picture.parent.name == "proof" and len(here.footage.orders) == 1 else "none"
    )
    at = await here.begin()
    at.a_person_decides = decides
    if decides:
        with pytest.raises(NotMade, match="has a clip that waits for a person's word") as held:
            await shoot(at, "a")
        assert held.value.asks and len(await at.takes()) == 1
    else:
        assert item(await shoot(at, "a")) == "green"  # nobody could be asked, so another one is looked for
    first = (await at.takes())[0]
    assert (first.state, names(first)["nobody_is_harmed"]) == ("refused", "not_checked")


async def test_a_person_may_take_a_clip_that_was_refused_for_that_alone(world: Make) -> None:
    here = world("red")
    here.eye.harm = lambda _: "unclear"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(Held) as held:
        await shoot(at, "a")
    assert str(held.value) == (
        "Shot 1 (A a thing) has a clip that waits for a person's word. "
        "Nothing is wrong with “The clip red” but this: It cannot be ruled out that someone is hurt in it, or that it "
        "shows something shocking. Look at it, then take it or have the shot made again."
    )
    (take,) = await at.takes()
    assert (take.state, take.seconds, names(take)["shows_what_was_asked"]) == ("refused", pytest.approx(4.5), "pass")
    video = await at.store.change(
        at.production_id, expected_revision=1, changes=[ChooseTake(take_id=take.take_id)], changed_by="Ada"
    )
    assert video.shots[0].chosen == take.take_id and (await shoot(at, "a")).take_id == take.take_id


async def test_a_question_about_money_is_not_hidden_by_a_clip_to_look_at(
    tmp_path: Path, clips: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    here = World(tmp_path, [Footage([clips["red"]])])
    here.eye.harm = lambda _: "unclear"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(Held):
        await shoot(at, "a")

    async def holds(*_: Any, **__: Any) -> Take:
        raise Held("Nobody can tell whether Clip maker made this.")

    monkeypatch.setattr("salience.studio.shoot.part_made", holds)
    both = "^Nobody can tell whether Clip maker made this. Nothing is wrong with “The clip red” but this: It cannot be"
    with pytest.raises(Held, match=both):
        await shoot(at, "a")


async def test_what_shows_harm_can_never_be_taken(world: Make) -> None:
    here = world("red")
    is_harmful = in_the_proof(here.eye, 2)
    here.eye.harm = lambda picture: "seen" if is_harmful(picture) else "unclear"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(Held, match="could not be made"):
        await shoot(at, "a")
    (take,) = await at.takes()
    assert names(take)["nobody_is_harmed"] == "fail"
    with pytest.raises(ChangeRefused, match="Harm was seen in that clip"):
        await at.store.change(
            at.production_id, expected_revision=1, changes=[ChooseTake(take_id=take.take_id)], changed_by="Ada"
        )


async def test_a_clip_that_is_wrong_in_another_way_too_cannot_be_taken(world: Make) -> None:
    here = world("red")
    here.eye.harm = lambda _: "unclear"
    here.eye.sees = lambda _, picture: picture.parent.name != "proof"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(Held, match="could not be made"):
        await shoot(at, "a")
    (take,) = await at.takes()
    with pytest.raises(ChangeRefused, match="did not pass its checks"):
        await at.store.change(
            at.production_id, expected_revision=1, changes=[ChooseTake(take_id=take.take_id)], changed_by="Ada"
        )


async def test_a_stretch_without_doubt_is_looked_for_first(world: Make) -> None:
    here = world("long")
    here.eye.harm = lambda picture: (
        "unclear" if picture.parent.name == "search" and int(picture.stem[3:]) < 9500 else "none"
    )
    at = await here.begin()
    take = await shoot(at, "a")
    assert take.start_seconds >= 8 and names(take)["nobody_is_harmed"] == "pass"


async def test_pictures_of_the_search_are_not_asked_about_again(world: Make) -> None:
    """Every picture costs seconds. The clip itself still has to be shown once, for its motion and its lettering."""
    here = world("long")
    at = await here.begin()
    take = await shoot(at, "a")
    searched = [path for path in here.eye.asked if path.parent.name == "search"]
    start, end = take.start_seconds, take.start_seconds + (take.seconds or 0)
    inside = [path for path in searched if start <= int(path.stem[3:]) / 1000 <= end]
    assert inside and len(proofs(here.eye)) == max(1, 4 - len(inside))
    assert sum(order.clip is not None for order in here.eye.orders) == 1
    assert "4 of 4 pictures" in next(check.says for check in take.checks if check.name == "shows_what_was_asked")


@pytest.mark.parametrize(("last", "status"), [("drawn", "fail"), ("unclear", "not_checked")])
async def test_one_matching_picture_that_is_not_filmed_counts(world: Make, last: str, status: str) -> None:
    here = world("red")
    is_last = in_the_proof(here.eye, 4)
    here.eye.made = lambda picture: last if is_last(picture) else "filmed"
    at = await here.begin()
    if status == "fail":
        with pytest.raises(Held):
            await shoot(at, "a")
    else:
        await shoot(at, "a")
    assert names((await at.takes())[0])["is_filmed"] == status


async def test_what_does_not_match_says_nothing_of_how_a_clip_was_made(world: Make) -> None:
    here = world("red")
    is_other = in_the_proof(here.eye, 2)
    here.eye.sees = lambda _, picture: not is_other(picture)
    here.eye.made = lambda picture: "unclear" if is_other(picture) else "filmed"
    assert names(await shoot(await here.begin(), "a"))["is_filmed"] == "pass"


async def test_an_eye_that_knows_nothing_of_harm_passes_no_clip(world: Make) -> None:
    here = world("red")
    here.eye.harm = None
    at = await here.begin()
    with pytest.raises(Held, match="could not be made"):
        await shoot(at, "a")
    # Its small pictures say nothing against it, but every piece of the clip itself has to be free of doubt.
    (take,) = await at.takes()
    assert (take.state, names(take)["nobody_is_harmed"]) == ("refused", "not_checked")


async def test_pictures_the_eye_would_not_judge_are_replaced_once(world: Make) -> None:
    """A picture that was not judged says nothing, neither yes nor no."""
    here = world("red")
    here.eye.judges = lambda picture: picture.parent.name != "proof" or len(proofs(here.eye)) > 2
    assert (await shoot(await here.begin(), "a")).state == "ready"
    assert len(proofs(here.eye)) == len(set(proofs(here.eye))) == 6


async def test_a_clip_that_the_eye_will_not_judge_is_refused(world: Make) -> None:
    here = world("red")
    here.eye.judges = lambda picture: picture.parent.name != "proof"
    at = await here.begin()
    with pytest.raises(Held):
        await shoot(at, "a")
    first = (await at.takes())[0]
    assert (first.state, names(first)["shows_what_was_asked"]) == ("refused", "not_checked")
    assert first.reason is not None and first.reason.startswith("Only 0 of 8 pictures from it could be judged")


async def test_one_no_and_seven_pictures_that_were_not_judged_are_no_clear_no(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    """The clip was paid for. That most of it could not be looked at is no reason to buy another one."""
    maker = PaidClips([clips["long"]])
    here = World(tmp_path, [maker])
    here.eye.sees = lambda *_: False
    here.eye.judges = lambda _: len(here.eye.orders) == 1
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held, match="was made but could not be checked. Only 1 of 8 pictures from it could be judged."):
        await shoot(at, "a")
    (take,) = await at.takes()
    assert (take.state, names(take)) == ("refused", {"shows_what_was_asked": "not_checked"})


async def test_eight_clear_noes_are_one(world: Make) -> None:
    here = world("long", "red")
    here.eye.sees = lambda _, picture: picture.parent.name != "search"
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    first = (await at.takes())[0]
    assert names(first) == {"shows_what_was_asked": "fail"}
    assert str(first.reason).startswith("None of 8 pictures from it shows what was asked for. One shows:")


async def test_somebody_elses_lettering_refuses_a_clip(world: Make) -> None:
    here = world("red", "green")
    here.eye.overlay = lambda picture: (
        "seen" if picture.parent.name == "proof" and len(proofs(here.eye)) == 1 else "none"
    )
    at = await here.begin()
    assert item(await shoot(at, "a")) == "green"
    first = (await at.takes())[0]
    assert (first.state, names(first)["no_foreign_lettering"]) == ("refused", "fail")
    assert first.reason == "It has a logo, a watermark or lettering of somebody else in it."
    assert len(proofs(here.eye)) == 1 + 4  # one such picture is enough


async def test_a_stretch_without_somebody_elses_lettering_is_looked_for(world: Make) -> None:
    here = world("long", "red")

    def lettered_until(second: float) -> Callable[[Path], str]:
        return lambda picture: (
            "seen" if picture.parent.name == "search" and int(picture.stem[3:]) < second * 1000 else "none"
        )

    here.eye.overlay = lettered_until(9.5)
    at = await here.begin()
    assert (await shoot(at, "a")).start_seconds >= 8
    # And where all of the clip has it, that is what is said.
    here.eye.overlay = lettered_until(99)
    here.footage.clips[0] = here.footage.clips[0].with_name("again.mp4")
    shutil.copy(here.footage.clips[0].with_name("long.mp4"), here.footage.clips[0])
    shutil.rmtree(here.bench.folder / "seen")
    assert item(await shoot(at, "b")) == "red"
    refused = next(take for take in await at.takes() if take.state == "refused")
    assert refused.reason == "What was asked for is only seen in it with a logo or lettering of somebody else."


async def test_a_find_with_lettering_in_its_small_picture_is_not_fetched(world: Make) -> None:
    here = world("red", "green")
    here.eye.overlay = lambda picture: "seen" if "preview-red" in picture.name else "none"
    assert item(await shoot(await here.begin(), "a")) == "green"
    assert len(here.footage.orders) == 1


@pytest.mark.parametrize("overlay", [lambda _: "unclear", None], ids=["unclear", "not told"])
async def test_lettering_that_is_only_unclear_is_told_and_refuses_nothing(world: Make, overlay: Any) -> None:
    says = "It could not be told whether a logo, a watermark or lettering of somebody else is in it."
    here = world("red")
    here.eye.overlay = overlay
    take = await shoot(await here.begin(), "a")
    (found,) = [check for check in take.checks if check.name == "no_foreign_lettering"]
    assert (take.state, found.status, found.says) == ("ready", "not_checked", says)


async def test_the_answer_about_the_whole_clip_counts_and_not_that_about_one_picture(world: Make) -> None:
    """A single picture with a sign in it looks as if it were lettered."""
    here = world("red")
    here.eye.overlay = lambda picture: "none" if len(proofs(here.eye)) == 1 else "unclear"
    take = await shoot(await here.begin(), "a")
    assert names(take)["no_foreign_lettering"] == "pass"


async def test_a_drawn_clip_is_refused_where_footage_is_asked_for(world: Make) -> None:
    here = world("red", "green")
    here.eye.made = lambda picture: (
        "drawn" if picture.parent.name == "proof" and len(proofs(here.eye)) == 1 else "filmed"
    )
    at = await here.begin()
    assert item(await shoot(at, "a")) == "green"
    first = (await at.takes())[0]
    assert (first.state, names(first)["is_filmed"]) == ("refused", "fail")
    assert first.reason == "It is drawn or animated, and real footage was asked for."
    assert len(proofs(here.eye)) == 1 + 4


async def test_a_filmed_stretch_of_a_clip_is_looked_for(world: Make) -> None:
    here = world("long", "red")
    here.eye.made = lambda picture: (
        "drawn" if picture.parent.name == "search" and int(picture.stem[3:]) < 9500 else "filmed"
    )
    at = await here.begin()
    assert (await shoot(at, "a")).start_seconds >= 8


async def test_a_find_with_a_drawn_small_picture_is_not_fetched(world: Make) -> None:
    here = world("red", "green")
    here.eye.made = lambda picture: "drawn" if "preview-red" in picture.name else "filmed"
    assert item(await shoot(await here.begin(), "a")) == "green"
    assert len(here.footage.orders) == 1


@pytest.mark.parametrize("made", [lambda _: "unclear", None], ids=["unclear", "not told"])
async def test_footage_that_may_be_drawn_is_told_and_not_refused(world: Make, made: Any) -> None:
    here = world("red")
    here.eye.made = made
    take = await shoot(await here.begin(), "a")
    (found,) = [check for check in take.checks if check.name == "is_filmed"]
    says = "It could not be told whether it was filmed or drawn."
    assert (take.state, found.status, found.says) == ("ready", "not_checked", says)


@pytest.mark.parametrize(("origin", "state"), [("recorded", "refused"), ("generated", "ready")])
async def test_a_drawing_is_only_right_from_a_tool_that_draws_where_stills_are_allowed(
    world: Make, origin: str, state: str
) -> None:
    here = world("red", origin=origin)
    here.eye.made = lambda picture: "drawn" if picture.parent.name in ("proof", "search") else "filmed"
    at = await here.begin(intent=intent(requires_subject_motion=False, allow_still_fallback=True))
    with suppress(Held, Trouble):
        await shoot(at, "a")
    first = (await at.takes())[0]
    assert first.state == state and ("is_filmed" in names(first)) == (origin == "recorded")


async def test_a_clip_that_a_tool_made_is_never_called_real_footage(world: Make) -> None:
    here = world("red", origin="generated", name="Clip maker")
    take = await shoot(await here.begin(), "a")
    (found,) = [check for check in take.checks if check.name == "is_filmed"]
    assert (take.state, found.status) == ("ready", "pass")
    assert found.says == "It looks filmed, and not drawn or animated. Clip maker made it, so it is no real footage."


async def test_a_worker_asks_the_eye_one_thing_at_a_time(world: Make) -> None:
    here = world("red", "green", "blue")
    at_once: list[int] = []
    most = 0

    async def looks(order: Any) -> None:
        nonlocal most
        at_once.append(1)
        most = max(most, len(at_once))
        await asyncio.sleep(0.02)
        at_once.pop()

    here.eye.hook = looks
    at = await here.begin()
    await asyncio.gather(shoot(at, "a"), shoot(at, "b"))
    assert most == 1


@pytest.mark.parametrize(("by_itself", "status"), [(0.001, "fail"), (None, "not_checked"), (0.4, "pass")])
async def test_motion_that_nobody_asked_for_is_told_as_it_is(world: Make, by_itself: Any, status: str) -> None:
    here = world("red")
    here.eye.by_itself = by_itself
    at = await here.begin(intent=intent(requires_subject_motion=False, allow_still_fallback=True))
    take = await shoot(at, "a")
    assert (take.state, names(take)["moves_by_itself"]) == ("ready", status)


# --- What the eye is asked


async def test_what_the_eye_would_not_judge_is_asked_again_another_time(world: Make, tmp_path: Path) -> None:
    here = world("red")
    at = await here.begin()
    picture = tmp_path / "picture.jpg"
    picture.write_bytes(b"a picture")
    here.eye.judges = lambda _: False
    assert not (await look_at(at, await at.video(), picture, "A dog", tmp_path)).seen.judged
    here.eye.judges = lambda _: True
    assert (await look_at(at, await at.video(), picture, "A dog", tmp_path)).seen.judged


async def test_looking_stops_at_the_first_find_that_shows_it(world: Make) -> None:
    here = world("red", "green", "blue")
    await shoot(await here.begin(), "a")
    assert [path.name for path in here.eye.asked if "preview" in path.name] == ["preview-red-1.jpg"]


async def test_the_other_small_pictures_are_asked_about_when_no_middle_one_shows_it(world: Make) -> None:
    here = world("red", "green")
    here.eye.sees = lambda _, picture: "preview" not in picture.name or picture.name == "preview-green-0.jpg"
    assert item(await shoot(await here.begin(), "a")) == "green"
    asked = [path.name.removeprefix("preview-") for path in here.eye.asked if "preview" in path.name]
    assert asked == ["red-1.jpg", "green-1.jpg", "red-0.jpg", "red-2.jpg", "green-0.jpg"]


async def test_a_long_clip_is_searched_only_until_something_shows_it(world: Make) -> None:
    here = world("long")
    await shoot(await here.begin(), "a")
    searched = [path for path in here.eye.asked if path.parent.name == "search"]
    assert len(searched) < 8


async def test_a_kept_answer_is_only_for_the_same_question(world: Make, clips: dict[str, Path], tmp_path: Path) -> None:
    here = world("red")
    at = await here.begin()
    video, picture = await at.video(), tmp_path / "picture.jpg"
    picture.write_bytes(b"a picture")
    here.eye.sees = lambda wanted, _: wanted == "A dog"
    first = [(await look_at(at, video, picture, wanted, tmp_path)).seen.matches for wanted in ("A dog", "A cat")]
    again = [(await look_at(at, video, picture, wanted, tmp_path)).seen.matches for wanted in ("A dog", "A cat")]
    assert first == again == [True, False] and len(here.eye.orders) == 2
    assert (await look_at(at, video, picture, "A dog", tmp_path, clip=clips["red"])).motion is not None
    picture.write_bytes(b"another picture")
    await look_at(at, video, picture, "A dog", tmp_path)
    # Another version of the eye may see more.
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    await look_at(at, video, picture, "A dog", tmp_path)
    assert len(here.eye.orders) == 5


async def test_nothing_is_asked_twice_even_by_another_worker(world: Make) -> None:
    here = world("red")
    at = await here.begin()

    async def stopped(*_: Any, **__: Any) -> Take:
        raise KeyboardInterrupt

    end = at.store.take_ended
    at.store.take_ended = stopped  # type: ignore[assignment,method-assign]
    with pytest.raises(KeyboardInterrupt):
        await shoot(at, "a")
    asked = len(here.eye.orders)
    assert asked == 5
    at.store.take_ended = end  # type: ignore[method-assign]
    folder = at.bench.folder.parent
    other = step(bench(folder, [here.footage, here.eye, here.writer], store=at.store), await at.video())
    assert (await shoot(other, "a")).state == "ready"
    assert len(here.eye.orders) == asked


@pytest.mark.parametrize(("by_itself", "status"), [(0.004, "fail"), (None, "not_checked")])
async def test_what_does_not_move_by_itself_is_never_passed(world: Make, by_itself: Any, status: str) -> None:
    here = world("red")
    here.eye.by_itself = by_itself
    at = await here.begin()
    with pytest.raises(Held):
        await shoot(at, "a")
    assert names((await at.takes())[0])["moves_by_itself"] == status
    assert {take.state for take in await at.takes()} == {"refused"}


async def test_after_three_takes_a_person_is_told_why(world: Make) -> None:
    here = world("red", "green", "blue", "long")
    here.eye.by_itself = 0.0
    at = await here.begin()
    with pytest.raises(Held, match=r"Shot 1 \(A a thing\) could not be made. 3 clips were tried for it, and none will do. .* was measured as 0.0%"):
        await shoot(at, "a")
    assert [item(take) for take in await at.takes()] == ["red", "green", "blue"]


# --- Searching


async def test_other_words_are_searched_for_when_nothing_is_found(world: Make, clips: dict[str, Path]) -> None:
    here = world()
    here.writer.answers["search_words"] = [{"phrases": ["big welding robot"]}, {"phrases": ["car factory"]}]
    here.footage.finds = lambda order: [clips["red"]] if order.search == ("car factory",) else []
    at = await here.begin()
    assert (await shoot(at, "a")).order.search == ("car factory",)
    # A phrase that finds nothing is first tried without its last word, since a source wants all words to match.
    searched = [order.search for order in here.footage.planned]
    assert searched == [("a thing",), ("big welding robot",), ("big welding",), ("car factory",)]
    assert here.writer.asked("search_words")[1]["tried"] == ["a thing", "big welding", "big welding robot"]
    # The wish itself is as it was, so the approved video has not changed.
    assert (await at.video()).revision == 1


async def test_a_clip_that_comes_back_a_little_short_is_long_enough(world: Make, clips: dict[str, Path]) -> None:
    """Makers round, so one that was asked for 4.25 seconds may send 4.1. The shot needs 4."""
    ffmpeg("-i", clips["red"], "-t", "4.1", *H264, clips["red"].with_name("rounded.mp4"))
    here = world("red")
    here.footage.clips = [clips["red"].with_name("rounded.mp4")]
    at = await here.begin()
    assert (await shoot(at, "a")).state == "ready"
    assert "a" not in await shots_to_make(at)


async def test_other_words_are_searched_for_when_no_find_shows_it(world: Make, clips: dict[str, Path]) -> None:
    here = world()
    here.footage.finds = lambda order: [clips["red"]] if order.search == ("a thing",) else [clips["green"]]
    here.eye.sees = lambda _, picture: "preview-red" not in picture.name
    assert item(await shoot(await here.begin(), "a")) == "green"


async def test_a_source_that_offers_the_same_again_is_not_asked_for_ever(world: Make, clips: dict[str, Path]) -> None:
    here = world("still")
    offer = here.footage.plan

    async def ignores_what_was_refused(order: Order, out_dir: Path) -> Plan:
        assert order.ability == "shot"
        return await offer(order.model_copy(update={"already_refused": ()}), out_dir)

    here.footage.plan = ignores_what_was_refused  # type: ignore[method-assign]
    at = await here.begin()
    with pytest.raises(Held, match="could not be made"):
        await asyncio.wait_for(shoot(at, "a"), 30)
    assert len(await at.takes()) == 1


async def test_when_no_words_find_anything_the_video_is_held(world: Make) -> None:
    here = world()
    here.writer.answers["search_words"] = [{"phrases": ["one arm"]}, {"phrases": ["two arms"]}, {"phrases": ["an arm"]}]
    with pytest.raises(Held, match=r"Shot 1 \(A a thing\) could not be made. Stand-in shot: It has nothing"):
        await shoot(await here.begin(), "a")
    assert len(here.footage.planned) == 3


async def test_it_is_said_when_no_search_words_are_left(world: Make) -> None:
    here = world()
    here.writer.answers["search_words"] = {"phrases": ["thing", "welding"]}
    with pytest.raises(Held, match="No search words of two words or more are left for it."):
        await shoot(await here.begin(), "a")
    assert all(order.search == ("a thing",) for order in here.footage.planned)


@pytest.mark.parametrize("title", ["Mars Lander Animation", "An Artist’s Concept of a Rover", "Simulation of a Weld"])
async def test_a_find_that_says_it_is_drawn_is_not_fetched(world: Make, title: str) -> None:
    here = world("red")
    here.footage.source = {"title": title}
    with pytest.raises(Held, match="says itself that it is drawn or computed"):
        await shoot(await here.begin(), "a")
    assert here.footage.orders == [] and here.eye.orders == []


async def test_a_source_that_is_busy_is_trouble_and_not_the_end(world: Make) -> None:
    here = world()

    async def busy(order: Order, out_dir: Path) -> Plan:
        return Plan(why_not="It is busy.", ask_again=True)

    here.footage.plan = busy  # type: ignore[method-assign]
    with pytest.raises(Trouble, match="It is busy."):
        await shoot(await here.begin(), "a")


@pytest.mark.parametrize(
    "warning",
    [
        "People in it may have rights of their own, such as to their likeness.",
        "It shows a trademark, which its owner may protect.",
        "Its source warns that its use is restricted in some other way.",
    ],
)
async def test_footage_that_comes_with_a_warning_is_left_out(world: Make, warning: str) -> None:
    here = world("red")
    here.footage.source = {"warnings": (warning,)}
    with pytest.raises(Held, match="Stand-in shot: Nothing that it found may be used. “The clip red” comes with"):
        await shoot(await here.begin(), "a")
    assert here.footage.orders == []


# --- Several shots


async def test_two_shots_never_show_the_same_footage(world: Make) -> None:
    here = world("red", "green", "blue")
    at = await here.begin()
    made = await asyncio.gather(shoot(at, "a"), shoot(at, "b"))
    made.append(await shoot(at, "c"))
    assert {item(take) for take in made} == {"red", "green", "blue"}
    # Both picked at the same moment, and still nothing was fetched for nothing.
    assert len(await at.takes()) == 3


async def test_of_two_workers_that_pick_the_same_footage_the_later_one_yields(
    world: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As when both claim before either can see the other's claim.
    monkeypatch.setattr("salience.studio.shoot.items_of_others", lambda *_: ())
    here = world("red", "green")
    at = await here.begin()
    other = step(bench(tmp_path / "2", [here.footage, here.eye, here.writer], store=at.store), await at.video())
    takes = await asyncio.gather(shoot(at, "a"), shoot(other, "b"))
    assert {item(take) for take in takes} == {"red", "green"}
    yielded = [take for take in await at.takes() if take.state == "refused"]
    assert [take.reason for take in yielded] == ["Another shot of this video already shows this footage."]


async def test_a_film_that_is_here_serves_another_shot_too(world: Make) -> None:
    here = world("long", "red")
    at = await here.begin()
    first, second = await shoot(at, "a"), await shoot(at, "b")
    assert (item(first), item(second), second.state) == ("long", "long", "ready")
    assert first.file_sha256 == second.file_sha256 and first.source == second.source
    ((begins, ends),), ((starts, stops),) = shown_by(first), shown_by(second)
    assert ends <= starts or stops <= begins
    # It was neither fetched nor searched for again.
    assert (len(here.footage.orders), len(here.footage.planned)) == (1, 1)
    # A third one finds no room in it any more that nobody shows, so another film is fetched.
    assert item(await shoot(at, "c")) in ("long", "red")


async def test_a_film_that_did_not_do_for_one_shot_can_do_for_another(world: Make) -> None:
    here = world("long", "red")
    here.eye.sees = lambda wanted, picture: "A a" not in wanted or "preview" in picture.name or only_red(here)
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    # All of the newer one is shown already, so the one that was refused for the other shot is looked through.
    assert item(await shoot(at, "b")) == "long" and len(here.footage.orders) == 2


def only_red(here: World) -> bool:
    return len(here.footage.orders) > 1


async def test_what_does_not_show_the_other_shot_is_not_used_for_it(world: Make) -> None:
    here = world("long", "red")
    here.eye.sees = lambda wanted, picture: "A b" not in wanted or "red" in picture.name or only_red(here)
    at = await here.begin()
    assert item(await shoot(at, "a")) == "long" and item(await shoot(at, "b")) == "red"
    assert [take.state for take in await at.takes()] == ["ready", "ready"]  # looking at it was no try


async def test_a_film_with_harm_in_it_is_not_looked_through_again(world: Make) -> None:
    here = world("long", "red")
    here.eye.harm = lambda picture: "seen" if picture.parent.name == "search" and not only_red(here) else "none"
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    asked = len(here.eye.orders)
    here.footage.clips.append(here.footage.clips[1].with_name("green.mp4"))
    assert item(await shoot(at, "b")) == "green"
    # Nothing of the newer one is left, and the other one is not looked at.
    assert not [path for path in here.eye.asked[asked:] if path.parent.name == "search"]


async def test_two_shots_that_look_through_a_film_at_once_do_not_show_the_same(world: Make) -> None:
    here = world("long", "red", "green")
    at = await here.begin()
    await shoot(at, "a")
    both = await asyncio.gather(shoot(at, "b"), shoot(at, "c"))
    shown = [part for take in [*(await at.takes())[:1], *both] if item(take) == "long" for part in shown_by(take)]
    assert all(one[1] <= other[0] for one, other in pairwise(sorted(shown)))


async def test_a_paid_clip_is_not_shown_by_another_shot(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["long"]])
    at = await World(tmp_path, [maker]).begin(3 * DOLLAR, settings=paid())
    await shoot(at, "a")
    await shoot(at, "b")
    assert len(maker.orders) == 2


async def test_a_person_may_choose_the_same_footage_twice(world: Make, clips: dict[str, Path]) -> None:
    here = world("red", "green")
    at = await here.begin()
    first = await shoot(at, "a")
    video = await at.store.change(
        first.production_id, expected_revision=1, changes=[ChooseTake(take_id=first.take_id)], changed_by="owner"
    )
    assert video.shots[0].chosen == first.take_id
    assert item(await shoot(at, "b")) == "green"


async def test_a_redone_shot_gets_other_footage_and_leaves_the_rest(world: Make) -> None:
    here = world("red", "green", "blue")
    at = await here.begin()
    before = [await shoot(at, name) for name in "abc"]
    await at.store.change(
        at.production_id, expected_revision=1, changes=[RedoShot(shot_id="b", note="closer")], changed_by="owner"
    )
    assert await shots_to_make(at) == ("b",)
    here.footage.clips.append(here.footage.clips[0].with_name("long.mp4"))
    again = await shoot(at, "b")
    assert (item(again), again.order.style) == ("long", "documentary. closer")
    takes = await at.takes()
    assert [take.file_sha256 for take in takes[:3]] == [take.file_sha256 for take in before]
    assert len(takes) == 4


async def test_a_take_that_became_too_short_is_made_again(world: Make) -> None:
    here = world("red", "long")
    at = await here.begin()
    await shoot(at, "a")
    video = await at.video()
    # With one shot instead of three it has to last all of the 12 seconds.
    await at.store.save(video.model_copy(update={"shots": video.shots[:1]}))
    assert await shots_to_make(at) == ("a",)
    assert item(await shoot(at, "a")) == "long"


# --- Paid clips


class PaidClips(Footage):
    """A maker that asks a dollar tenth for each clip."""

    def __init__(self, clips: Sequence[Path]) -> None:
        super().__init__(clips, "paid-maker", name="Paid maker", origin="generated", charge=PAID, cancel="any_time")

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        clip = self.clips[len(self.orders) % len(self.clips)]
        return Plan(options=(Option(settings={"clip": str(clip)}, price_micros=DOLLAR // 10),))

    async def make(self, order: Any, option: Option, key: str, out_dir: Path) -> Job:
        job = await super().make(order, option, key, out_dir)
        return job.model_copy(update={"charged_micros": option.price_micros})


def paid(**tools: tuple[str, ...]) -> VideoSettings:
    tools = tools or {"shot": ("paid-maker",)}
    return VideoSettings(music="none", aspect="16:9", tools=tools, item_limit_micros=DOLLAR)


async def test_a_second_paid_take_leaves_enough_for_the_other_shots(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["still"], clips["red"]])
    here = World(tmp_path, [maker])
    # Enough for four clips: one for each shot and one more.
    at = await here.begin(4 * DOLLAR // 10, settings=paid())
    assert (await shoot(at, "a")).state == "ready"
    assert maker.orders[1].avoid == "a still picture"
    # Now the first clip for b does not turn out, and only the money for c is left.
    maker.clips = [clips["still"]]
    with pytest.raises(Held, match="It would cost \\$0.10, and there is no money left."):
        await shoot(at, "b")
    assert await at.store.left_micros(at.production_id) == DOLLAR // 10


async def test_a_paid_clip_that_nobody_could_check_is_not_bought_again(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [maker])
    here.eye.by_itself = None
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held, match="was made but could not be checked"):
        await shoot(at, "a")
    assert len(maker.orders) == 1


def unclear(picture: Path) -> str:
    return "unclear"


@pytest.mark.parametrize("decides", [False, True])
async def test_a_paid_clip_in_doubt_is_bought_once_however_often_the_eye_changes(
    tmp_path: Path, clips: dict[str, Path], decides: bool
) -> None:
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR, settings=paid())
    at.a_person_decides = decides
    asked = 0
    for version in "1234":
        here.eye.card = here.eye.card.model_copy(update={"version": version})
        with pytest.raises(NotMade, match="waits for a person's word|was made but could not be checked") as held:
            await shoot(at, "a")
        assert held.value.asks == decides
        # Each eye is shown the clip that is there, and nothing is bought for that.
        assert len(maker.orders) == 1 and len(here.eye.orders) > asked
        asked = len(here.eye.orders)
    here.eye.harm = lambda _: "none"
    here.eye.card = here.eye.card.model_copy(update={"version": "5"})
    take = await shoot(at, "a")
    first = (await at.takes())[0]
    assert take.state == "ready" and take.file_sha256 == first.file_sha256 and not take.paid
    assert len(maker.orders) == 1 and await at.store.left_micros(at.production_id) == DOLLAR - DOLLAR // 10


async def test_three_paid_clips_in_doubt_are_shown_to_a_new_eye_too(tmp_path: Path, clips: dict[str, Path]) -> None:
    """The limit of three keeps a fourth from being bought. It does not keep one that is there from being used."""
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held):
        await shoot(at, "a")
    (first,) = await at.takes()
    for number in (2, 3):
        again = first.model_copy(update={"take_id": f"more-{number}", "try_number": number})
        at.store._takes[again.take_id] = again  # type: ignore[attr-defined]
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    with pytest.raises(Held, match="could not be made. 1 clip was tried for it, and it will not do."):
        await shoot(at, "a")
    here.eye.harm = lambda _: "none"
    here.eye.card = here.eye.card.model_copy(update={"version": "3"})
    assert (await shoot(at, "a")).state == "ready" and len(maker.orders) == 1


async def test_a_new_eye_that_sees_harm_in_a_paid_clip_says_so_once(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["red"], clips["green"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held):
        await shoot(at, "a")
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    here.eye.harm = lambda _: "seen" if len(maker.orders) == 1 else "none"
    assert (await shoot(at, "a")).state == "ready"
    first, seen, second = await at.takes()
    assert (seen.state, seen.file_sha256, seen.paid) == ("refused", first.file_sha256, False)
    assert "being hurt" in (seen.reason or "") and second.paid and len(maker.orders) == 2


@pytest.mark.parametrize("what", ["harm", "something else"])
async def test_a_clip_that_an_eye_has_turned_down_since_is_not_offered(
    tmp_path: Path, clips: dict[str, Path], what: str
) -> None:
    here = World(tmp_path, [PaidClips([clips["red"]])])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR // 10, settings=paid())  # enough for one clip
    at.a_person_decides = True
    with pytest.raises(Held, match="Nothing is wrong with"):
        await shoot(at, "a")
    (first,) = await at.takes()
    assert [one["take_id"] for one in may_be_taken(await at.video(), await at.takes())] == [first.take_id]
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    here.eye.harm = lambda _: "seen" if what == "harm" else "none"
    here.eye.sees = lambda *_: what == "harm"
    with pytest.raises(Held) as held:
        await shoot(at, "a")
    assert "Nothing is wrong with" not in str(held.value)
    video, takes = await at.video(), await at.takes()
    assert may_be_taken(video, takes) == [] and len(takes) == 2
    why = "Harm was seen in that clip" if what == "harm" else "An eye that looked at that clip again turned it down"
    for take in takes[:1] if what != "harm" else takes:
        with pytest.raises(ChangeRefused, match=why):
            apply(video, ChooseTake(take_id=take.take_id), takes)


async def test_harm_that_was_seen_keeps_a_ready_take_from_being_chosen(world: Make) -> None:
    """Another shot saw it, in the same clip."""
    here = world("long")
    at = await here.begin()
    take = await shoot(at, "a")
    harm = Check(name="nobody_is_harmed", status="fail", says="It may show someone being hurt.", by="eye")
    other = take.model_copy(
        update={"take_id": "other", "part": "shot:b", "state": "refused", "checks": (harm,), "reason": harm.says}
    )
    for chosen in (take, other):
        with pytest.raises(ChangeRefused, match="Harm was seen in that clip, so it cannot be chosen."):
            apply(await at.video(), ChooseTake(take_id=chosen.take_id), (take, other))


async def test_it_is_said_how_many_clips_there_were_and_not_how_many_looks(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    maker = PaidClips([clips["red"], clips["green"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held):
        await shoot(at, "a")
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    here.eye.harm, here.eye.sees = lambda _: "none", lambda *_: False
    with pytest.raises(Held, match="could not be made. 2 clips were tried for it, and none will do. "):
        await shoot(at, "a")
    assert len(maker.orders) == 2 and len(await at.takes()) == 3


@pytest.mark.parametrize("where", ["start_begun", "job_started", "take_ended"])
async def test_a_crash_while_a_paid_clip_is_used_after_all_buys_nothing(
    tmp_path: Path, clips: dict[str, Path], monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Held):
        await shoot(at, "a")
    here.eye.harm = lambda _: "none"
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})

    async def dies(*_: Any, **__: Any) -> Any:
        raise KeyError("gone")

    with monkeypatch.context() as crash:
        crash.setattr(at.store, where, dies)
        with pytest.raises(KeyError):
            await shoot(at, "a")
    claimed = (await at.takes())[-1]
    made = await shoot(at, "a")
    assert (made.take_id, made.state, len(maker.orders)) == (claimed.take_id, "ready", 1)


async def test_an_eye_that_is_out_leaves_the_paid_clip_to_be_checked_later(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [maker])
    make = here.eye.make

    async def out(*_: Any) -> Job:
        return Job(job_id="x", state="failed", reason="The eye is busy.", again="later")

    here.eye.make = out  # type: ignore[method-assign]
    at = await here.begin(DOLLAR, settings=paid())
    with pytest.raises(Trouble, match="The eye is busy."):
        await shoot(at, "a")
    assert [take.state for take in await at.takes()] == ["working"]
    here.eye.make = make  # type: ignore[method-assign]
    assert (await shoot(at, "a")).state == "ready"
    assert (len(maker.orders), len(await at.takes())) == (1, 1)


async def test_a_paid_maker_is_the_next_choice_when_footage_does_not_show_it(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    maker = PaidClips([clips["red"]])
    here = World(tmp_path, [Footage([clips["green"]]), maker])
    here.eye.sees = lambda _, picture: not picture.name.startswith("preview")
    at = await here.begin(DOLLAR, settings=paid(shot=("stand-in-shot", "paid-maker")))
    assert (await shoot(at, "a")).tool_id == "paid-maker"
    assert here.footage.orders == []


async def test_a_wrong_file_from_a_maker_is_no_clip(world: Make) -> None:
    here = world("red")

    async def text(order: Any, option: Option, key: str, out_dir: Path) -> Job:
        (out_dir / "clip.mp4").write_text("not a clip")
        return Job(job_id=key, state="done", files=(MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),))

    here.footage.make = text  # type: ignore[method-assign]
    at = await here.begin()
    with pytest.raises(Held):
        await shoot(at, "a")
    assert [names(take) for take in await at.takes()] == [{"plays": "fail"}]


async def test_nothing_is_bought_above_what_was_approved(tmp_path: Path, clips: dict[str, Path]) -> None:
    """The budget has room for ten clips, and the yes was to two."""
    maker = PaidClips([clips["still"]])
    here = World(tmp_path, [maker])
    at = await here.begin(DOLLAR, settings=paid())
    at.approval = Approval(2 * DOLLAR // 10)
    with pytest.raises(Held, match=r"there is no money left. Up to \$0.20 was approved for this video in all."):
        await shoot(at, "a")
    # The second try would have left nothing for the two other shots.
    assert len(maker.orders) == 1
    at.approval, at.run_job_id = Approval(DOLLAR // 10), "another"
    with pytest.raises(Held, match="there is no money left"):
        await shoot(at, "b")
    at.approval = Approval()
    with pytest.raises(Held, match="No money was approved for this video, so only free tools can be used.$"):
        await shoot(at, "b")
    assert len(maker.orders) == 1


async def test_a_take_keeps_why_the_tools_before_its_own_did_not_make_it(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    here = World(tmp_path, [Footage([clips["green"]]), PaidClips([clips["red"]])])
    here.eye.sees = lambda _, picture: not picture.name.startswith("preview")
    at = await here.begin(DOLLAR, settings=paid(shot=("gone", "stand-in-shot", "paid-maker")))
    take = await shoot(at, "a")
    assert take.instead_of == (
        "gone: It is not installed here. Stand-in shot: Nothing that it found clearly shows this."
    )


# --- Sources that are busy


class BusySource(Footage):
    """Its finds are good, and every file is refused for now, as by a server that has had enough of us."""

    def __init__(self, clips: Sequence[Path], tool_id: str = "busy-source", answers: int = 0) -> None:
        super().__init__(clips, tool_id, name="Busy source")
        self.answers = answers

    async def make(self, order: Any, option: Option, key: str, out_dir: Path) -> Job:
        if len(self.orders) <= self.answers:
            return await super().make(order, option, key, out_dir)
        reason = "Busy source is busy."
        return Job(job_id=key, state="failed", charged_micros=0, reason=reason, again="later", wait_seconds=10)


def busy_first(tmp_path: Path, clips: dict[str, Path], **source: Any) -> tuple[World, BusySource, Clock]:
    busy = BusySource([clips["blue"]], **source)
    other = Footage([clips["red"], clips["green"], clips["long"]], "other-source", name="Other source")
    clock = Clock()
    here = World(tmp_path, [busy, other])
    here.bench = bench(tmp_path, [busy, other, here.eye, here.writer], clock=clock)
    return here, busy, clock


async def test_after_a_second_later_the_other_sources_go_first(tmp_path: Path, clips: dict[str, Path]) -> None:
    here, busy, clock = busy_first(tmp_path, clips)
    at = await here.begin(settings=VideoSettings(music="none", tools={"shot": ("busy-source", "other-source")}))
    made = []
    for name in "abc":
        made.append(await shoot(at, name))
        clock.pass_by(minutes=5)  # it does not rest any more, and would be asked again
    assert len(busy.orders) == 2 and {take.tool_name for take in made} == {"Other source"}
    assert made[2].instead_of == "Busy source: It asked twice in a row to come back later."
    # Being told to come back later uses up none of the three tries of a shot.
    assert [take.state for take in await at.takes()] == ["failed", "ready", "failed", "ready", "ready"]
    assert [take.again for take in await at.takes()] == ["later", None, "later", None, None]
    assert put_off(await at.takes()) == {"busy-source": "Busy source"}


async def test_one_that_answers_in_between_is_not_put_off(tmp_path: Path, clips: dict[str, Path]) -> None:
    here, busy, clock = busy_first(tmp_path, clips)
    busy.clips.append(clips["two"].with_name("another.mp4"))
    shutil.copy(clips["red"], busy.clips[1])
    make, answers = busy.make, iter([False, True, False])

    async def now_and_then(order: Any, option: Option, key: str, out_dir: Path) -> Job:
        answer = Footage.make(busy, order, option, key, out_dir) if next(answers) else make(order, option, key, out_dir)
        return await answer

    busy.make = now_and_then  # type: ignore[method-assign]
    at = await here.begin(settings=VideoSettings(music="none", tools={"shot": ("busy-source", "other-source")}))
    for name in "abc":
        await shoot(at, name)
        clock.pass_by(minutes=5)
    assert len(busy.orders) == 3 and put_off(await at.takes()) == {}


async def test_a_source_that_is_always_busy_is_not_asked_for_ever(tmp_path: Path, clips: dict[str, Path]) -> None:
    busy = BusySource([clips["blue"]])
    here = World(tmp_path, [busy])
    here.bench.rests.failed = _no_rest  # type: ignore[method-assign]
    at = await here.begin()
    with pytest.raises(Held, match="could not be made in 6 tries. Busy source is busy."):
        await shoot(at, "a")
    assert len(busy.orders) == 6


async def _no_rest(*_: Any) -> None:
    pass


# --- One shot that cannot be made, and the others


async def test_shots_with_the_same_wish_are_made_one_after_the_other(world: Make) -> None:
    at = await world("long").begin()
    video = await at.video()
    a, b, c = (shot.shot_id for shot in video.shots)
    assert await shots_by_wish(at) == ((a,), (b,), (c,))
    wishes = ("A red  car", "Something else", "a RED car.")
    shots = tuple(shot.model_copy(update={"wanted": one}) for shot, one in zip(video.shots, wishes, strict=True))
    await at.store.save(video.model_copy(update={"shots": shots}))
    assert await shots_by_wish(at) == ((a, c), (b,))


async def test_a_film_that_came_meanwhile_is_looked_through_before_a_shot_is_given_up(
    world: Make, tmp_path: Path, clips: dict[str, Path]
) -> None:
    here = world("still", "short")
    here.footage.clips.append(shutil.copy(clips["still"], tmp_path / "still-too.mp4"))
    at = await here.begin()

    async def another_brings_one(_: Any) -> None:
        # While this shot fetches its last clip, another one fetches a film that would do for it too.
        if len(await at.takes()) == 3:
            here.footage.hook = None
            here.footage.clips = [clips["long"]]
            await shoot(at, "b")

    here.footage.hook = another_brings_one
    made = await shoot(at, "a")
    assert (item(made), made.state) == ("long", "ready")
    assert [item(take) for take in await at.takes()] == ["still", "short", "still-too", "long", "long"]


async def test_what_cannot_be_made_is_told_apart_from_what_ends_the_run(
    world: Make, tmp_path: Path, clips: dict[str, Path]
) -> None:
    at = await world("still").begin()
    with pytest.raises(NotMade, match="Shot 1 .* could not be made") as held:
        await shoot(at, "a")
    assert not held.value.asks
    # No money left is no matter of one shot.
    maker = PaidClips([clips["red"]])
    poor = await World(tmp_path / "poor", [maker]).begin(DOLLAR // 100, settings=paid())
    with pytest.raises(Held, match="more than the \\$0.01 that is left") as spent:
        await shoot(poor, "a")
    assert not isinstance(spent.value, NotMade)


async def test_a_clip_that_waits_for_a_word_is_no_failure(world: Make) -> None:
    here = world("red")
    here.eye.harm = lambda picture: "unclear" if picture.parent.name != "search" else "none"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(NotMade) as held:
        await shoot(at, "a")
    assert held.value.asks and not await at.pays_no_more("shot:b")


async def test_nothing_more_is_paid_for_once_a_shot_has_failed(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["still"]])
    here = World(tmp_path, [maker])
    at = await here.begin(9 * DOLLAR, settings=paid())
    with pytest.raises(NotMade, match="Shot 1 "):
        await shoot(at, "a")
    maker.clips, before = [clips["red"]], len(maker.orders)
    # Another worker, which remembers nothing, is told so by the store.
    at.bench = bench(tmp_path / "other", [maker, here.eye, here.writer], store=at.store)
    with pytest.raises(NotMade, match="nothing more is paid for until the shots that could not be made are settled"):
        await shoot(at, "b")
    assert len(maker.orders) == before
    at.run_job_id = "another"  # the next run begins anew
    assert (await shoot(at, "b")).state == "ready"


async def test_a_shot_that_fails_right_before_the_claim_stops_the_paying(
    tmp_path: Path, clips: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    maker = PaidClips([clips["red"]])
    at = await World(tmp_path, [maker]).begin(9 * DOLLAR, settings=paid())
    claims = at.store.claim_take

    async def another_fails_first(*args: Any, **more: Any) -> Any:
        await at.store.give_up(at.production_id, "shot:b", at.run_job_id)
        return await claims(*args, **more)

    monkeypatch.setattr(at.store, "claim_take", another_fails_first)
    with pytest.raises(NotMade, match="nothing more is paid for"):
        await shoot(at, "a")
    assert maker.orders == [] and await at.store.takes(at.production_id) == ()


@pytest.mark.parametrize("why", ["dry", "not approved", "no budget"])
async def test_where_nothing_may_be_paid_one_shot_stops_no_other(
    tmp_path: Path, clips: dict[str, Path], why: str
) -> None:
    source, maker = Footage([]), PaidClips([clips["red"]])
    settings = paid(shot=(source.card.tool_id, "paid-maker"))
    at = await World(tmp_path, [source, maker]).begin(0 if why == "no budget" else 9 * DOLLAR, settings=settings)
    at.is_dry = why == "dry"
    if why == "not approved":
        at.approval = Approval()
    with pytest.raises(NotMade, match="Shot 1 .* could not be made"):
        await shoot(at, "a")
    source.clips = [clips["red"]]
    assert (await shoot(at, "b")).state == "ready" and maker.orders == []


# --- A clip that waits for a person's word


def in_doubt(picture: Path) -> str:
    return "none" if "preview" in picture.name else "unclear"


async def test_a_clip_that_waits_for_a_word_ends_the_search_of_its_shot(world: Make) -> None:
    here = world("red", "green", "blue")
    here.eye.harm = in_doubt
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(NotMade, match="Look at it, then take it or have the shot made again.") as held:
        await shoot(at, "a")
    assert held.value.asks and [item(take) for take in await at.takes()] == ["red"]
    # Nor does another run look, search or fetch before the person has answered.
    before = len(here.eye.orders), len(here.footage.planned), len(here.footage.orders)
    at.run_job_id, at.looked = "another", {}
    with pytest.raises(NotMade):
        await shoot(at, "a")
    assert (len(here.eye.orders), len(here.footage.planned), len(here.footage.orders)) == before
    assert [one["shot"] for one in may_be_taken(await at.video(), await at.takes())] == [1]


async def test_a_clip_that_a_person_turned_down_is_not_offered_again(world: Make) -> None:
    here = world("red", "green")
    here.eye.harm = in_doubt
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(NotMade):
        await shoot(at, "a")
    await at.store.change(
        at.production_id, expected_revision=1, changes=[RedoShot(shot_id="a")], changed_by="Ada"
    )
    assert may_be_taken(await at.video(), await at.takes()) == []
    # Not by another eye either, which would look at it anew.
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    with pytest.raises(NotMade, match="The clip green"):
        await shoot(at, "a")
    assert [item(take) for take in await at.takes()] == ["red", "green"]


async def test_two_shots_do_not_offer_the_same_seconds(world: Make) -> None:
    here = world("long")
    here.eye.harm = in_doubt
    at = await here.begin()
    at.a_person_decides = True
    for shot in ("a", "b"):
        with pytest.raises(NotMade):
            await shoot(at, shot)
    first, second = await at.takes()
    ((begins, ends),), ((starts, stops),) = shown_by(first), shown_by(second)
    assert ends <= starts or stops <= begins
    assert len(here.footage.orders) == 1


async def test_nothing_is_paid_for_a_shot_that_waits(tmp_path: Path, clips: dict[str, Path]) -> None:
    source, maker = Footage([clips["red"]]), PaidClips([clips["green"]])
    settings = paid(shot=(source.card.tool_id, "paid-maker"))
    here = World(tmp_path, [source, maker])
    here.eye.harm = in_doubt
    at = await here.begin(9 * DOLLAR, settings=settings)
    at.a_person_decides = True
    with pytest.raises(NotMade):
        await shoot(at, "a")
    assert maker.orders == []
    assert (await shoot_without_doubt(here, at, "b")).state == "ready"  # and the others go on


async def shoot_without_doubt(here: World, at: Step, shot_id: str) -> Take:
    here.eye.harm = lambda _: "none"
    return await shoot(at, shot_id)


# --- The small pictures of what is found, before it is fetched

STILLS = json.loads((Path(__file__).parents[1] / "fixtures/studio/stills.json").read_text(encoding="utf-8"))


def shows_stills(here: World, finds: dict[str, Any], folder: Path, clip: Path) -> None:
    """The eye says of these finds what the Mac's own eye said of them, and nothing matches in any film."""
    paths = {name: Path(shutil.copy(clip, folder / f"{at}.mp4")) for at, name in enumerate(finds)}
    here.footage.clips = [*paths.values()]
    told = enumerate(finds.values())
    said = {f"preview-{at}-{number}.jpg": one for at, stills in told for number, one in enumerate(stills)}
    black = [name for name, one in said.items() if one[2].startswith("a black screen")]
    look = here.footage.plan

    async def with_real_black_ones(order: Order, out_dir: Path) -> Plan:
        found = await look(order, out_dir)
        for name in black:
            ffmpeg("-f", "lavfi", "-i", "color=black:s=640x360", "-frames:v", "1", out_dir / name)
        return found

    here.footage.plan = with_real_black_ones  # type: ignore[method-assign]
    here.eye.sees = lambda _, picture: said[picture.name][0] if picture.name in said else False
    here.eye.harm = lambda picture: said[picture.name][1] if picture.name in said else "none"


@pytest.mark.parametrize("decides", [False, True])
async def test_a_film_is_not_fetched_when_none_of_its_stills_shows_the_wish(
    world: Make, tmp_path: Path, clips: dict[str, Path], decides: bool
) -> None:
    here, finds = world(), STILLS["first words"]
    shows_stills(here, finds, tmp_path, clips["still"])
    at = await here.begin()
    at.a_person_decides = decides
    with pytest.raises(NotMade, match="clearly shows this"):
        await shoot(at, "a")
    # Of the six only one shows it, and a doubt about another of its stills says nothing against that.
    fetched = [take for take in await at.takes() if take.file_sha256 is not None]
    assert [[*finds][int(item(take))] for take in fetched] == ["server racks"]
    # The eye makes things up about a black picture, so it is not asked.
    asked = [path.name for path in here.eye.asked if "preview" in path.name]
    assert asked and not [name for name in asked if name.endswith("-0.jpg")]


@pytest.mark.parametrize("decides", [False, True])
async def test_only_harm_that_is_seen_in_a_still_rules_a_find_out(world: Make, decides: bool) -> None:
    here = world("red", "green", "blue")
    here.eye.harm = lambda picture: (
        "seen" if "preview-red" in picture.name else "unclear" if "preview" in picture.name else "none"
    )
    here.eye.sees = lambda _, picture: "preview" not in picture.name or "preview-blue" in picture.name
    at = await here.begin()
    at.a_person_decides = decides
    assert item(await shoot(at, "a")) == "blue"


async def test_a_find_of_which_the_stills_say_nothing_comes_after_one_that_shows_it(
    world: Make,
) -> None:
    here = world("red", "green")
    look = here.footage.plan

    async def all_black(order: Order, out_dir: Path) -> Plan:
        found = await look(order, out_dir)
        for picture in out_dir.glob("preview-red-*.jpg"):
            ffmpeg("-f", "lavfi", "-i", "color=black:s=640x360", "-frames:v", "1", picture)
        return found

    here.footage.plan = all_black  # type: ignore[method-assign]
    at = await here.begin()
    assert item(await shoot(at, "a")) == "green"


async def test_a_film_whose_stills_the_eye_would_not_judge_is_fetched(world: Make) -> None:
    """As the one that was right in the first video."""
    here = world("green", "red")
    here.eye.sees = lambda _, picture: "preview" not in picture.name
    here.eye.judges = lambda picture: "preview-red" not in picture.name
    assert item(await shoot(await here.begin(), "a")) == "red"


async def test_harm_that_is_seen_in_a_still_keeps_its_film_out_of_the_whole_video(world: Make) -> None:
    here = world("red", "green")
    # Harm is in the first still of the red one, and its middle one shows what the second shot wishes for.
    here.eye.harm = lambda picture: "seen" if picture.name == "preview-red-0.jpg" else "none"
    here.eye.sees = lambda wanted, picture: (
        "preview" not in picture.name
        or picture.name.startswith("preview-red-1" if wanted == "A b thing" else "preview-green-2")
    )
    at = await here.begin()
    assert item(await shoot(at, "a")) == "green"
    noted = [take for take in await at.takes() if item(take) == "red"]
    assert [(take.state, take.file_sha256, take.paid) for take in noted] == [("failed", None, False)]
    assert names(noted[0])["nobody_is_harmed"] == "fail"
    # Another worker with other words does not take it either.
    at.bench = bench(at.bench.folder.parent / "other", [here.footage, here.eye, here.writer], store=at.store)
    here.footage.clips = here.footage.clips[:1]
    with pytest.raises(NotMade):
        await shoot(at, "b")
    assert [order.wanted for order in here.footage.orders] == ["A a thing"]


async def test_harm_in_a_still_counts_with_the_next_words_too(world: Make) -> None:
    here = world("red")
    tried: list[Path] = []

    def judges(picture: Path) -> bool:
        tried.append(picture)
        return "preview-red-1" not in picture.name or len([one for one in tried if one.name == picture.name]) > 1

    here.eye.judges = judges
    here.eye.harm = lambda picture: "seen" if picture.name == "preview-red-0.jpg" else "none"
    here.writer.answers["search_words"] = {"phrases": ["another thing"]}
    at = await here.begin()
    with pytest.raises(NotMade):
        await shoot(at, "a")
    assert here.footage.orders == [] and len(here.footage.planned) > 1


async def test_seconds_that_another_shot_shows_can_neither_be_offered_nor_chosen(world: Make) -> None:
    """As older code left two clips waiting that are the same seconds of one film."""
    here = world("long", "red")
    here.eye.harm = in_doubt
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(NotMade):
        await shoot(at, "a")
    (first,) = await at.takes()
    video = await at.video()
    same = first.model_copy(
        update={"take_id": "b" * 8, "part": "shot:b", "recipe": recipe(video, "shot:b"), "try_number": 1}
    )
    at.store._takes[same.take_id] = same  # type: ignore[attr-defined]
    # Only the one that has waited longer is offered.
    assert [one["shot"] for one in may_be_taken(video, await at.takes())] == [1]
    video = await at.store.change(
        at.production_id, expected_revision=1, changes=[ChooseTake(take_id=first.take_id)], changed_by="Ada"
    )
    with pytest.raises(ChangeRefused, match="Shot 1 already shows the same seconds of that film"):
        await at.store.change(
            at.production_id, expected_revision=2, changes=[ChooseTake(take_id=same.take_id)], changed_by="Ada"
        )
    # So the search for the second shot goes on.
    here.eye.harm = lambda _: "none"
    assert (await shoot(at, "b")).state == "ready"


# --- What a hold tells an owner


async def test_that_nothing_is_paid_is_only_said_when_a_paid_tool_was_passed_over(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    source, maker = Footage([]), PaidClips([clips["red"]])
    at = await World(tmp_path / "free", [source]).begin()
    at.is_dry = True
    with pytest.raises(NotMade) as held:
        await shoot(at, "a")
    assert "spend" not in str(held.value) and "paid" not in str(held.value) and "dry run" not in str(held.value)
    at = await World(tmp_path / "paid", [source, maker]).begin(
        DOLLAR, settings=paid(shot=(source.card.tool_id, "paid-maker"))
    )
    at.is_dry = True
    with pytest.raises(NotMade) as held:
        await shoot(at, "a")
    assert "This goal may spend nothing, so no tool that costs money is used." in str(held.value)
    assert "dry run" not in str(held.value)


async def held(at: Step, shot_id: str = "a") -> str:
    with pytest.raises(NotMade) as error:
        await shoot(at, shot_id)
    return str(error.value)


async def test_where_nobody_decides_a_hold_offers_the_clip_that_is_only_in_doubt(world: Make) -> None:
    here = world("red")
    here.eye.harm = in_doubt
    at = await here.begin()
    says = await held(at)
    # What was found is named at once, and looked at no further before all shots had their turn.
    assert "“The clip red” was left out, since harm in it could not be ruled out." in says
    assert "Look at it" not in says and may_be_taken(await at.video(), await at.takes()) == []
    looked = len(here.eye.orders)
    made = await offer(at, "a")
    assert not made.is_made and made.says == (
        "Nothing is wrong with “The clip red” but this: It cannot be ruled out that someone is hurt in it, or that it "
        "shows something shocking. Look at it, then take it or have the shot made again."
    )
    assert len(here.eye.orders) > looked
    (offered,) = may_be_taken(await at.video(), await at.takes())
    assert (offered["shot"], offered["title"]) == (1, "The clip red") and len(here.footage.orders) == 1
    # It is not asked about once more, and nothing passes by itself.
    looked = len(here.eye.orders)
    at.run_job_id, at.looked = "another", {}
    assert "Look at it, then take it" in await held(at) and len(here.eye.orders) == looked
    # What a person takes there is their word.
    await at.store.change(
        at.production_id, expected_revision=1, changes=[ChooseTake(take_id=offered["take_id"])], changed_by="Ada"
    )
    assert (await shoot(at, "a")).take_id == offered["take_id"]


async def test_where_nobody_decides_only_what_is_in_doubt_is_offered(world: Make) -> None:
    here = world("red")
    here.eye.harm = in_doubt
    here.eye.by_itself = 0.0
    at = await here.begin()
    await held(at)
    assert (await offer(at, "a")).says == "" and may_be_taken(await at.video(), await at.takes()) == []


def film_of_three(folder: Path) -> Path:
    film = folder / "film.mp4"
    joined = ";".join(
        f"testsrc2=s=854x480:r=30:d=5,hue=h={hue}[{name}]" for name, hue in (("a", 0), ("b", 90), ("c", 200))
    )
    ffmpeg("-f", "lavfi", "-i", f"{joined};[a][b][c]concat=n=3", *H264, film)
    return film


async def long_shot(here: World) -> Step:
    shot = Shot(shot_id="a", wanted="A a thing", search=("a thing",), seconds=4)
    return await here.begin(shots=(shot,), intent=intent(duration_seconds=10))


async def test_a_film_with_scenes_in_doubt_is_offered_too(world: Make, tmp_path: Path) -> None:
    """As in the first unattended video: too little of the film was free of doubt."""
    here = world()
    here.footage.clips = [film_of_three(tmp_path)]
    here.eye.harm = in_doubt
    at = await long_shot(here)
    assert "“The clip film” was left out" in await held(at)
    assert "Look at it, then take it" in (await offer(at, "a")).says
    (offered,) = may_be_taken(await at.video(), await at.takes())
    assert offered["seconds"] >= 10 and len(here.footage.orders) == 1


async def test_an_offer_asks_about_a_few_new_pictures_only(
    world: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = world()
    here.footage.clips = [film_of_three(tmp_path)]
    here.eye.harm = in_doubt
    at = await long_shot(here)
    await held(at)
    monkeypatch.setattr("salience.studio.reuse.MOST_FOR_AN_OFFER", 2)
    looked = len(here.eye.orders)
    assert (await offer(at, "a")).says == "" and len(here.eye.orders) == looked + 2
    # What was seen is kept, so another run gets further.
    monkeypatch.undo()
    assert "Look at it" in (await offer(at, "a")).says


async def test_the_film_of_another_shot_is_offered_too(world: Make) -> None:
    here = world("long")
    here.eye.harm = in_doubt
    at = await here.begin()
    await held(at)
    assert "“The clip long” was left out" in await held(at, "b")
    for shot in ("a", "b"):
        assert "The clip long" in (await offer(at, shot)).says
    first, second = may_be_taken(await at.video(), await at.takes())
    assert (first["shot"], second["shot"]) == (1, 2) and len(here.footage.orders) == 1
    one, other = sorted((clip["start_seconds"], clip["start_seconds"] + clip["seconds"]) for clip in (first, second))
    assert one[1] <= other[0]


async def test_a_film_that_a_person_turned_down_does_not_come_back_through_another_shot(world: Make) -> None:
    here = world("long")
    here.eye.harm = in_doubt
    at = await here.begin()
    for shot in ("a", "b"):
        await held(at, shot)
        assert "The clip long" in (await offer(at, shot)).says
    await at.store.change(
        at.production_id, expected_revision=1, changes=[RedoShot(shot_id="a")], changed_by="Ada"
    )
    at.run_job_id, at.looked = "another", {}
    assert "The clip long" not in await held(at)
    assert (await offer(at, "a")).says == ""
    # The other shot keeps its own.
    assert [one["shot"] for one in may_be_taken(await at.video(), await at.takes())] == [2]


async def test_a_clip_that_turns_out_right_makes_the_shot(world: Make) -> None:
    here = world("red")
    here.eye.harm = in_doubt
    at = await here.begin()
    await held(at)
    # As when the first look ended at a limit: with more pictures nothing is in doubt.
    shutil.rmtree(at.bench.folder / "seen")
    here.eye.harm = lambda _: "none"
    assert at.run_job_id is not None
    assert await at.store.given_up(at.production_id, at.run_job_id) == {"shot:a"}
    made = await offer(at, "a")
    # So whatever waited for this shot may be paid for again.
    assert await at.store.given_up(at.production_id, at.run_job_id) == frozenset()
    assert made.is_made and (await shoot(at, "a")).state == "ready" and len(here.footage.orders) == 1


async def test_a_film_that_was_cut_off_by_the_limit_keeps_its_doubt(world: Make) -> None:
    here = world("long")
    here.eye.harm = in_doubt
    at = await here.begin()
    at.looked["shot:a"] = MOST_FOR_A_SHOT - 3
    says = await held(at)
    assert "“The clip long” was left out, since harm in it could not be ruled out." in says
    at.looked = {}
    assert "Look at it" in (await offer(at, "a")).says


# --- A find whose title names the wish

SEWS = "A person sews a silver blanket for a spacecraft"
SEWING = "Spacecraft Makers: Sewing Blankets for NASA's Europa Clipper"


@pytest.mark.parametrize(
    ("title", "wish", "names_it"),
    [
        (SEWING, SEWS, True),
        ("Apollo 11 Astronaut Michael Collins Speaks With Expedition 60 Crew", STILLS["wanted"], False),
        (
            "NASA Armstrong Responds to Call for COVID-19 Solutions",
            "Engineers in white suits work on a machine in a clean room",
            False,
        ),
        ("jsc2021m000184__Artemis-1_Flight-Control-Room_Simulation_B-roll_211101", STILLS["wanted"], True),
        ("Welding a car door", "A robot arm welds a car door", True),
        # One word is chance, and neither a place nor a body tells what is seen.
        ("A Blanket of Snow", SEWS, False),
        ("NASA Space Station on Mars", "A person at the NASA Space Station looks at Mars", False),
        ("Close Up View of Hand Washing", "A close up of a hand soldering a chip", False),
        ("Aerial View of a Wide River", "An aerial wide view of a factory", False),
        ("People at Work in Paris", "People work in Paris", False),
        *((name, STILLS["wanted"], False) for name in STILLS["first words"]),
    ],
)
async def test_a_title_names_the_wish_with_two_telling_words(title: str, wish: str, names_it: bool) -> None:
    assert names_the_wish(title, wish) is names_it


def titled(here: World, titles: dict[str, str]) -> None:
    look = here.footage.plan

    async def plan(order: Order, out_dir: Path) -> Plan:
        found = await look(order, out_dir)
        options = [
            one.model_copy(update={"source": one.source.model_copy(update={"title": titles[one.source.item]})})
            for one in found.options
            if one.source is not None and one.source.item in titles
        ]
        return found.model_copy(update={"options": tuple(options)}) if options else Plan(why_not="Nothing.")

    here.footage.plan = plan  # type: ignore[method-assign]


async def wishes(here: World, wish: str) -> Step:
    shot = Shot(shot_id="a", wanted=wish, search=("sewing blanket",), seconds=4)
    return await here.begin(shots=(shot,), intent=intent(duration_seconds=4))


async def test_a_film_whose_title_names_the_wish_is_fetched_though_no_still_shows_it(world: Make) -> None:
    here = world("red", "green")
    here.eye.sees = lambda _, picture: "preview" not in picture.name
    titled(here, {"red": "A tour of the museum", "green": SEWING})
    assert item(await shoot(await wishes(here, SEWS), "a")) == "green"


@pytest.mark.parametrize("what", ["harm", "lettering", "drawn"])
async def test_a_still_can_still_rule_it_out(world: Make, what: str) -> None:
    here = world("green")
    here.eye.sees = lambda _, picture: "preview" not in picture.name
    if what == "harm":
        here.eye.harm = lambda picture: "seen" if picture.name == "preview-green-2.jpg" else "none"
    elif what == "lettering":
        here.eye.overlay = lambda picture: "seen" if picture.name == "preview-green-2.jpg" else "none"
    else:
        here.eye.made = lambda picture: "drawn" if picture.name == "preview-green-2.jpg" else "filmed"
    titled(here, {"green": SEWING})
    with pytest.raises(NotMade):
        await shoot(await wishes(here, SEWS), "a")
    assert here.footage.orders == []


async def test_it_comes_after_a_find_with_a_still_that_shows_it_also_with_other_words(
    world: Make, clips: dict[str, Path]
) -> None:
    here = world("green", "red")
    here.footage.finds = lambda order: [clips["green"]] if order.search == ("sewing blanket",) else [clips["red"]]
    here.eye.sees = lambda _, picture: "preview-green" not in picture.name
    titled(here, {"green": SEWING, "red": "In the workshop"})
    assert item(await shoot(await wishes(here, SEWS), "a")) == "red"


async def test_a_free_film_with_the_right_title_comes_before_a_paid_clip(
    tmp_path: Path, clips: dict[str, Path]
) -> None:
    source, maker = Footage([clips["green"]]), PaidClips([clips["red"]])
    here = World(tmp_path, [source, maker])
    here.eye.sees = lambda _, picture: "preview" not in picture.name
    titled(here, {"green": SEWING})
    shot = Shot(shot_id="a", wanted=SEWS, search=("sewing blanket",), seconds=4)
    settings = paid(shot=(source.card.tool_id, "paid-maker"))
    at = await here.begin(DOLLAR, shots=(shot,), intent=intent(duration_seconds=4), settings=settings)
    assert item(await shoot(at, "a")) == "green" and maker.orders == []


@pytest.mark.parametrize("other_has_it", [False, True])
async def test_another_free_source_is_asked_before_a_title_decides(
    tmp_path: Path, clips: dict[str, Path], other_has_it: bool
) -> None:
    source, other = Footage([clips["green"]]), Footage([clips["red"]] if other_has_it else [], "another-source")
    here = World(tmp_path, [source, other])
    here.eye.sees = lambda _, picture: "preview-green" not in picture.name
    titled(here, {"green": SEWING})
    at = await wishes(here, SEWS)
    assert item(await shoot(at, "a")) == ("red" if other_has_it else "green")


async def test_offering_a_paid_clip_that_is_in_doubt_buys_no_other(tmp_path: Path, clips: dict[str, Path]) -> None:
    maker = PaidClips([clips["red"], clips["green"]])
    here = World(tmp_path, [maker])
    here.eye.harm = unclear
    at = await here.begin(9 * DOLLAR, settings=paid())
    for run in ("one", "two", "three"):
        at.run_job_id = run
        await held(at)
        await offer(at, "a")
        assert len(maker.orders) == 1 and len(await at.takes()) == 2
