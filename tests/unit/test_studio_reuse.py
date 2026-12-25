"""A film that this video has already serves its other shots, and the same shot when it grows. Whatever happens on the
way, no two shots show the same seconds, and nothing is lost or done twice."""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check, ShotOrder
from salience.studio.finish import assembled, edit_list, notes_on_films
from salience.studio.production import ChangeRefused, ChooseTake, SetShot, Take, VideoSettings, apply
from salience.studio.shoot import may_be_taken, shoot, shots_to_make
from salience.studio.tools.recorded import says_it_is_drawn
from support.studio_bench import bench, step
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_productions import intent
from support.studio_shots import World, item, make_clips, shown_by
from support.studio_standins import Footage

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]
Make = Callable[..., World]


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("clips")
    source = "testsrc2=s=854x480:r=30:d=40"
    ffmpeg("-f", "lavfi", "-i", source, "-t", 40, *H264, folder / "film.mp4")
    return make_clips(folder)


@pytest.fixture
def world(tmp_path: Path, clips: dict[str, Path]) -> Make:
    def made(*names: str, **card: Any) -> World:
        return World(tmp_path, [Footage([clips[name] for name in names], **card)])

    return made


async def change(at: Step, *changes: Any) -> None:
    video = await at.video()
    await at.store.change(
        video.production_id, expected_revision=video.revision, changes=changes, changed_by="owner"
    )
    at.revision = None


async def lasting(at: Step, seconds: int) -> None:
    video = await at.video()
    longer = video.intent.model_copy(update={"duration_seconds": seconds})
    await at.store.save(video.model_copy(update={"intent": longer}))


# --- After a crash


class Dies(BaseException):
    pass


@pytest.mark.parametrize("where", ["start_begun", "job_started", "take_ended"])
@pytest.mark.parametrize("is_saved", [False, True])
async def test_a_crash_while_a_film_from_here_is_taken_loses_nothing(
    world: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str, is_saved: bool
) -> None:
    here = world("long", "red")
    at = await here.begin()
    await shoot(at, "a")
    real = getattr(at.store, where)

    async def dies(*given: Any, **more: Any) -> Any:
        if is_saved:
            await real(*given, **more)
        raise Dies

    monkeypatch.setattr(at.store, where, dies)
    with pytest.raises(Dies):
        await shoot(at, "b")
    monkeypatch.setattr(at.store, where, real)
    (_, claimed), asked = await at.takes(), len(here.eye.orders)
    other = step(bench(tmp_path, [here.footage, here.eye, here.writer], store=at.store), await at.video())
    made = await shoot(other, "b")
    # The same take of the same film, and nothing was fetched or asked again for it.
    assert (made.take_id, made.state, item(made)) == (claimed.take_id, "ready", "long")
    assert len(await at.takes()) == 2 and len(here.footage.orders) == 1 and len(here.eye.orders) == asked


# --- Harm and doubt


async def test_harm_that_is_seen_in_a_film_from_here_keeps_it_out(world: Make) -> None:
    here = world("long", "red", "green", "blue")
    at = await here.begin()
    assert item(await shoot(at, "a")) == "long"
    here.eye.harm = lambda picture: (
        "seen" if len(here.footage.orders) == 1 and "preview" not in picture.name else "none"
    )
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    assert item(await shoot(at, "b")) == "red"
    (harmful,) = [take for take in await at.takes() if take.state == "refused"]
    assert item(harmful) == "long" and "being hurt" in (harmful.reason or "")
    # The older take of it is clean, and that changes nothing.
    asked = len(here.eye.orders)
    assert item(await shoot(at, "c")) != "long"
    assert len([one for one in await at.takes() if item(one) == "long"]) == 2 and len(here.eye.orders) > asked


async def test_an_older_take_without_it_does_not_undo_harm(world: Make) -> None:
    """The film was fetched twice, and only the newer take saw it."""
    here = world("long", "red", "green")
    at = await here.begin()
    first = await shoot(at, "a")
    harm = Check(name="nobody_is_harmed", status="fail", says="It may show someone being hurt.", by="eye")
    newer = first.model_copy(
        update={
            "take_id": "newer", "part": "shot:c", "state": "refused", "checks": (harm,), "reason": harm.says,
            "made_at": first.made_at + timedelta(seconds=1),
        }
    )  # fmt: skip
    at.store._takes["newer"] = newer  # type: ignore[attr-defined]
    assert item(await shoot(at, "b")) == "red"


UNCLEAR = "It cannot be ruled out that someone is hurt in it, or that it shows something shocking."


async def test_an_old_doubt_does_not_keep_a_film_out(world: Make) -> None:
    """A doubt was once kept as a no. It was one about a picture, and no other eye need have it."""
    here = world("long", "red", "green")
    at = await here.begin()
    first = await shoot(at, "a")
    doubt = Check(name="nobody_is_harmed", status="fail", says=UNCLEAR, by="eye")
    old = first.model_copy(update={"state": "refused", "checks": (doubt,), "reason": UNCLEAR})
    at.store._takes[first.take_id] = old  # type: ignore[attr-defined]
    assert item(await shoot(at, "b")) == "long" and len(here.footage.orders) == 1


@pytest.mark.xfail(strict=True, reason="reuse._is_of_another_eye does not know a film whose scenes were in doubt")
async def test_a_doubt_goes_with_the_eye_that_had_it(world: Make) -> None:
    here = world("long", "red", "green")
    here.eye.harm = lambda picture: "none" if "preview" in picture.name else "unclear"
    at = await here.begin()
    with pytest.raises(Held, match="3 clips were tried for it, and none will do."):
        await shoot(at, "a")
    fetched = len(here.footage.orders)
    with pytest.raises(Held):  # the same eye says the same
        await shoot(at, "a")
    here.eye.harm = lambda picture: "none"
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    take = await shoot(at, "a")
    assert take.state == "ready" and len(here.footage.orders) == fetched


@pytest.mark.parametrize("what", ["something else", "drawn"])
async def test_a_film_that_a_later_eye_turned_down_is_not_offered_as_one_in_doubt(world: Make, what: str) -> None:
    here = world("long")
    here.eye.harm = lambda picture: "none" if "preview" in picture.name else "unclear"
    at = await here.begin()
    at.a_person_decides = True
    with pytest.raises(Held, match="Nothing is wrong with"):
        await shoot(at, "a")
    (first,) = await at.takes()
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    here.eye.harm = lambda _: "none"
    if what == "drawn":
        here.eye.made = lambda _: "drawn"
    else:
        here.eye.sees = lambda *_: False
    with pytest.raises(Held) as held:
        await shoot(at, "a")
    assert "Nothing is wrong with" not in str(held.value)
    video, takes = await at.video(), await at.takes()
    assert may_be_taken(video, takes) == [] and [take.state for take in takes] == ["refused"] * 2
    with pytest.raises(ChangeRefused, match="looked at that clip again turned it down"):
        apply(video, ChooseTake(take_id=first.take_id), takes)
    # That look was no try: three films can still be fetched.
    here.eye.sees, here.eye.made = None, lambda _: "filmed"
    here.footage.clips += [here.footage.clips[0].with_name(f"{name}.mp4") for name in ("still", "short", "red")]
    assert item(await shoot(at, "a")) == "red"


async def test_a_look_that_was_cut_short_takes_no_clip_from_a_person(world: Make) -> None:
    here = world("film")
    here.eye.harm = lambda picture: "none" if "preview" in picture.name else "unclear"
    at = await here.begin(intent=intent(duration_seconds=36))
    at.a_person_decides = True
    with pytest.raises(Held, match="Nothing is wrong with"):
        await shoot(at, "a")
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    again = step(at.bench, await at.video())
    again.a_person_decides, again.looked["shot:a"] = True, 58  # an eye that is in doubt too, and 2 pictures left
    with pytest.raises(Held, match="Nothing is wrong with"):
        await shoot(again, "a")
    video, takes = await at.video(), await at.takes()
    (offered,) = may_be_taken(video, takes)
    assert len(takes) == 1 and offered["take_id"] == takes[0].take_id
    assert apply(video, ChooseTake(take_id=takes[0].take_id), takes).shots[0].chosen == takes[0].take_id


# --- What says that it is drawn


@pytest.mark.parametrize(
    ("title", "text", "is_drawn"),
    [
        ("Mars Lander Animation", "", True),
        ("Launch highlights", "It ends with an artist's concept of the station.", True),
        ("Launch highlights", "Includes animation of the landing.", True),
        ("Simulation of a Landing", "", True),
        ("A Visualization of the Winds", "", True),
        ("Training in the pool", "Astronauts practice in a simulation of lunar gravity.", False),
        ("Wind tunnel", "The test gives data for a visualization.", False),
    ],
)
async def test_a_description_may_speak_of_a_simulation(title: str, text: str, is_drawn: bool) -> None:
    order = ShotOrder(wanted="An astronaut trains for a spacewalk", seconds=5, aspect="9:16")
    assert says_it_is_drawn(title, order, text=text) == is_drawn


async def test_a_film_from_here_that_says_it_is_drawn_is_left_out(world: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    here = world("long", "red")
    here.eye.made = lambda _: "unclear"
    here.footage.source = {"title": "Europa Clipper Animation"}
    at = await here.begin()
    with monkeypatch.context() as before:  # it was fetched when nobody read the titles
        before.setattr("salience.studio.shoot.says_it_is_drawn", lambda *_, **__: False)
        assert item(await shoot(at, "a")) == "long"
    here.footage.source = {}
    assert item(await shoot(at, "b")) == "red"


# --- The same seconds


async def wish(at: Step, wanted: str) -> None:
    at.bench.clock.now += timedelta(seconds=5)  # type: ignore[attr-defined]
    await change(at, SetShot(shot_id="a", wanted=wanted, search=("a thing",)))


async def test_a_wish_that_is_changed_back_never_shows_the_same_seconds_twice(world: Make) -> None:
    here = world("long", "red")
    at = await here.begin()
    first = await shoot(at, "a")
    await wish(at, "Another thing")
    second = await shoot(at, "b")
    assert item(second) == "long" and shown_by(second) == shown_by(first)
    await wish(at, "A a thing")
    assert await shots_to_make(at) == ("b", "c")
    again = await shoot(at, "b")
    assert again.take_id != second.take_id and await shots_to_make(at) == ("c",)
    ((begins, ends),), ((starts, stops),) = shown_by(first), shown_by(again)
    assert item(again) != "long" or ends <= starts or stops <= begins


async def test_it_is_said_when_there_is_nothing_else_to_show(world: Make) -> None:
    here = world("red")
    at = await here.begin()
    await shoot(at, "a")
    await wish(at, "Another thing")
    assert item(await shoot(at, "b")) == "red"
    await wish(at, "A a thing")
    with pytest.raises(Held, match="Its clip shows the same seconds of a film as shot 1"):
        await shoot(at, "b")
    with pytest.raises(Held, match="has no take that can be used yet"):
        assembled(await at.video(), await at.takes())


async def test_what_a_person_chose_stays_and_is_told(world: Make) -> None:
    here = world("long", "red", "green")
    at = await here.begin()
    first = await shoot(at, "a")
    await wish(at, "Another thing")
    second = await shoot(at, "b")
    await change(at, ChooseTake(take_id=second.take_id))
    await wish(at, "A a thing")
    # Only the one that nobody chose gives way.
    assert await shots_to_make(at) == ("a", "c")
    with pytest.raises(ChangeRefused, match="Shot 2 already shows the same seconds of that film"):
        await change(at, ChooseTake(take_id=first.take_id))
    # A video from before that was refused can have both.
    video = await at.video()
    shots = (video.shots[0].model_copy(update={"chosen": first.take_id}), *video.shots[1:])
    await at.store.save(video.model_copy(update={"shots": shots}))
    assert await shots_to_make(at) == ("c",)
    await shoot(at, "c")
    made = assembled(await at.video(), await at.takes())
    assert "Shots 1 and 2 show the same seconds of “The clip long”. A person chose both." in notes_on_films(
        made.video, made.takes
    )


async def test_it_is_told_when_shots_share_a_film(world: Make) -> None:
    here = world("film")
    at = await here.begin()
    for name in "abc":
        assert item(await shoot(at, name)) == "film"
    made = assembled(await at.video(), await at.takes())
    assert notes_on_films(made.video, made.takes) == [
        "Shots 1, 2 and 3 show different parts of one film, “The clip film”."
    ]


# --- A shot that grows


async def test_a_shot_that_grows_keeps_its_pieces_and_looks_on_in_its_own_film(world: Make) -> None:
    here = world("film", "red")
    at = await here.begin(intent=intent(duration_seconds=12))
    video = await at.video()
    await at.store.save(video.model_copy(update={"shots": video.shots[:1]}))
    first = await shoot(at, "a")
    await lasting(at, 18)
    assert await shots_to_make(at) == ("a",)
    second = await shoot(at, "a")
    assert item(second) == "film" and len(here.footage.orders) == 1 and (second.seconds or 0) >= 17.9
    for begins, ends in shown_by(first):
        assert any(starts <= begins + 0.01 and ends <= stops + 0.01 for starts, stops in shown_by(second))


# --- Limits


async def test_no_film_is_fetched_when_the_pictures_of_a_shot_are_used_up(world: Make) -> None:
    here = world("long", "red")
    at = await here.begin()
    at.looked["shot:a"] = 60
    with pytest.raises(Held, match="60 pictures of films were looked at for it"):
        await shoot(at, "a")
    assert here.footage.orders == []


async def test_no_picture_is_begun_that_the_step_cannot_finish(world: Make) -> None:
    here = world("long")
    at = await here.begin()
    at.ends = time.monotonic() + 90
    with pytest.raises(Trouble, match="time of this step is nearly over"):
        await shoot(at, "a")
    assert here.eye.orders == []


# --- Words


@pytest.mark.parametrize("is_a_persons", [False, True])
async def test_one_word_from_before_is_not_searched_for_again(world: Make, is_a_persons: bool) -> None:
    here = world("red")
    here.writer.answers["search_words"] = {"phrases": ["robot arm"]}
    at = await here.begin()
    video = await at.video()
    old = video.shots[0].model_copy(update={"search": ("works",)})
    await at.store.save(video.model_copy(update={"shots": (old, *video.shots[1:])}))
    if is_a_persons:
        await change(at, SetShot(shot_id="a", search=("works",)))
    assert (await shoot(at, "a")).state == "ready"
    assert [order.search for order in here.footage.planned] == [("works",) if is_a_persons else ("robot arm",)]


# --- Films of earlier videos


def proofs(here: World) -> int:
    """How many pieces were proved so far."""
    return sum(order.clip is not None for order in here.eye.orders)


async def test_a_film_of_an_earlier_video_is_used_and_not_fetched_again(world: Make) -> None:
    here = world("long", "red")
    first = await shoot(await here.begin(), "a")
    asked = len(here.eye.orders)
    at = await here.begin()
    take = await shoot(at, "a")
    assert (take.state, item(take), take.source) == ("ready", "long", first.source)
    # Neither fetched nor searched for, and the eye had said all of it already.
    assert (len(here.footage.orders), len(here.footage.planned)) == (1, 1) and len(here.eye.orders) == asked
    # It is a take of this video, whose two shots share nothing of it.
    assert [one.take_id for one in await at.takes()] == [take.take_id] and not take.paid
    second = await shoot(at, "b")
    ((begins, ends),), ((starts, stops),) = shown_by(take), shown_by(second)
    assert item(second) != "long" or ends <= starts or stops <= begins


async def test_the_likeliest_film_is_looked_through_first_and_at_most_two(world: Make) -> None:
    here = world("red", "green", "blue")
    at = await here.begin()
    for shot in "abc":
        await shoot(at, shot)
    here.writer.answers["pick"] = lambda given: {"numbers": list(range(len(given["descriptions"]), 0, -1))}
    assert item(await shoot(await here.begin(), "a")) == "red"  # the newest is first in the list
    # Where none of them will do, another one is searched for after two.
    shutil.rmtree(here.bench.folder / "seen")
    before = proofs(here)
    here.eye.sees = lambda _, picture: picture.parent.name != "proof"
    searched: list[int] = []
    here.footage.finds = lambda _: searched.append(proofs(here) - before) or []  # type: ignore[func-returns-value]
    with pytest.raises(Held):
        await shoot(await here.begin(), "b")
    assert searched[0] == 2 and proofs(here) - before == 3  # and all of them before it is given up


async def test_a_film_with_harm_in_it_is_out_for_later_videos_too(world: Make) -> None:
    here = world("long", "red", "green")
    here.eye.harm = lambda picture: "seen" if picture.parent.name == "proof" and len(here.footage.orders) == 1 else "none"
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    here.eye.harm = lambda _: "none"
    here.footage.clips = []
    at = await here.begin()
    assert item(await shoot(at, "a")) == "red"
    with pytest.raises(Held):
        await shoot(at, "b")


async def test_a_film_that_this_eye_has_no_notes_of_can_still_be_used(world: Make) -> None:
    """As every film from before there were notes, and all of them once the eye has a new version."""
    here = world("long")
    await shoot(await here.begin(), "a")
    here.eye.card = here.eye.card.model_copy(update={"version": "2"})
    assert item(await shoot(await here.begin(), "a")) == "long"


async def test_films_of_another_workspace_are_left_alone(world: Make) -> None:
    here = world("long")
    await shoot(await here.begin(), "a")
    await shoot(await here.begin(workspace_id="00000000-0000-0000-0000-000000000009"), "a")
    assert len(here.footage.orders) == 2


async def test_a_film_whose_licence_this_video_may_not_use_is_left_out(world: Make) -> None:
    here = world("long")
    await shoot(await here.begin(), "a")
    settings = VideoSettings(music="none", aspect="16:9", licences=("cc0",))
    with pytest.raises(Held):
        await shoot(await here.begin(settings=settings), "a")
    assert len(here.footage.orders) == 1


async def test_a_film_of_a_source_that_this_goal_does_not_name_is_left_out(world: Make) -> None:
    here = world("long")
    await shoot(await here.begin(), "a")
    settings = VideoSettings(music="none", aspect="16:9", tools={"shot": ("another-source",)})
    with pytest.raises(Held):
        await shoot(await here.begin(settings=settings), "a")
    assert len(here.footage.orders) == 1


# --- A crossfade


async def test_a_crossfade_uses_only_what_was_proved(world: Make, tmp_path: Path) -> None:
    here = world("film")
    at = await here.begin()
    takes: list[Take] = [await shoot(at, name) for name in "abc"]
    made = await edit_list(at, assembled(await at.video(), takes), tmp_path)
    assert [one.proved for one in made.shots] == [part for take in takes for part in shown_by(take)]


