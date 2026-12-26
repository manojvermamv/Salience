"""A scene in the shared project: a person or an agent chooses one for a shot, it is made, and it goes when it no longer
says what is said."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from salience.api.routes.videos import ChangesRequest
from salience.base.contracts import subject_digest
from salience.base.videos import _NOT_THE_RESULT, _how, wishes_sha256
from salience.studio import price
from salience.studio.bench import NotMade, Step
from salience.studio.contracts import Job, Limits, Option, Order, Plan, ShotOrder
from salience.studio.finish import assembled, edit_list, graphics_in
from salience.studio.inspect import notes
from salience.studio.maker import Maker
from salience.studio.orders import SETTLED_SECONDS
from salience.studio.production import (
    Change,
    ChangeRefused,
    ChooseTake,
    Line,
    LockShot,
    MoveShot,
    Production,
    RedoShot,
    SetLook,
    SetLine,
    SetScene,
    SetShot,
    Shot,
    Take,
    VideoSettings,
    apply,
    current_take,
    recipe,
    scene_of,
    shot_part,
    words_over,
)
from salience.studio.scenes import SCENES, Scene, scene_from
from salience.studio.shoot import shoot
from support.studio_bench import bench
from support.studio_clips import needs_ffmpeg
from support.studio_productions import intent, production, take
from support.studio_shots import World, make_clips
from support.studio_standins import Footage, Graphics, Voice
from support.studio_whole import CLAIMS, Studio, make_all, wanted

WORDS = "It learned to weld in 40 hours."
FORTY = scene_from("number", {"figure": "40 hours"})
STILLS_TOO = {"requires_subject_motion": False, "allow_still_fallback": True, "duration_seconds": 8}


def video(**changes: Any) -> Production:
    shots = tuple(Shot(shot_id=name, wanted=f"A {name} thing", search=("a thing",), seconds=4) for name in "ab")
    lines = (
        Line(line_id="one", shot_id="a", text=f"According to CIO in May 2026: {WORDS}"),
        Line(line_id="two", shot_id="b", text="It cost 3 million dollars."),
    )
    fields = {"intent": intent(**STILLS_TOO), "shots": shots, "lines": lines}
    fields |= {"settings": VideoSettings(music="none"), "music": None}
    return production(**fields | changes)


def choose(scene: Scene | None = FORTY, shot_id: str = "a") -> SetScene:
    return SetScene(shot_id=shot_id, scene=scene)


def refusal(of: Production, change: Change, takes: tuple[Take, ...] = ()) -> str:
    with pytest.raises(ChangeRefused) as raised:
        apply(of, change, takes)
    return str(raised.value)


# --- The change


def test_a_scene_is_chosen_and_let_go_again() -> None:
    before = video()
    after = apply(before, choose())
    assert after.shots[0].scene == FORTY and after.shots[1] == before.shots[1]
    assert recipe(after, "shot:a") != recipe(before, "shot:a") and recipe(after, "shot:b") == recipe(before, "shot:b")
    # Without one the shot is wanted as before, so what was made for it then counts again.
    assert apply(after, choose(None)) == before
    assert Production.model_validate_json(after.model_dump_json()) == after


def test_a_scene_with_what_is_not_said_there_is_refused_in_a_sentence() -> None:
    before = video()
    says = refusal(before, choose(scene_from("number", {"figure": "50 hours"})))
    assert says == f"“50 hours” is not in what is said: “{WORDS}”"
    assert "is not in what is said" in refusal(before, choose(shot_id="b"))  # it is said over the other shot
    assert "no such shot" in refusal(before, choose(shot_id="c"))
    for card in SCENES:
        refusal(before, choose(scene_from(card.scene, {k: v for k, v in card.example.items() if k != "scene"})))


def test_where_only_footage_counts_or_the_words_cannot_be_read_there_is_no_scene() -> None:
    assert "only have footage" in refusal(video(intent=intent(duration_seconds=8)), choose())
    assert "another language" in refusal(video(intent=intent(**STILLS_TOO | {"language": "de"})), choose())
    assert "Nothing is said" in refusal(video(lines=(), headline=""), choose())


def test_where_the_goal_names_its_tools_one_that_draws_scenes_has_to_be_among_them() -> None:
    def named(*tools: str) -> Production:
        return video(settings=VideoSettings(music="none", tools={"shot": tools}))

    assert "none of them draws scenes" in refusal(named("stand-in-shot", "mac-graphic"), choose())
    assert apply(named("stand-in-shot", "three-scene"), choose()).shots[0].scene == FORTY
    with pytest.raises(ValueError, match="ends in -scene"):
        Scenes(tool_id="my-globe")


def test_a_scene_leaves_no_trace_in_what_was_allowed_without_one() -> None:
    """A person's yes is kept by the digest of what they said yes to, so shots without a scene have the one of old."""
    before = video()
    wishes = before.model_dump(mode="json", exclude=_NOT_THE_RESULT)
    for shot in wishes["shots"]:
        del shot["scene"]  # there was no such thing
    del wishes["text"]  # nor were there texts
    assert wishes_sha256(before) == subject_digest(wishes) != wishes_sha256(apply(before, choose()))


def test_a_yes_from_before_captions_followed_the_words_still_counts() -> None:
    old = video().model_dump(mode="json")
    del old["settings"]["captions"], old["settings"]["titles"], old["settings"]["sound"]
    before = Production.model_validate(old)
    wishes = before.model_dump(mode="json", exclude=_NOT_THE_RESULT)
    del wishes["settings"]["captions"], wishes["settings"]["titles"], wishes["settings"]["sound"], wishes["text"]
    for shot in wishes["shots"]:
        del shot["scene"]
    assert wishes_sha256(before) == subject_digest(wishes) != wishes_sha256(video(production_id=before.production_id))
    assert not any("word" in one or "headline" in one.lower() for one in _how(before))
    assert any("word that is spoken" in one for one in _how(video()))


def test_a_yes_from_before_a_video_had_a_full_sound_still_counts() -> None:
    """Captions followed the words by then, so that is in what was allowed, and nothing about the sound."""
    old = video().model_dump(mode="json")
    del old["settings"]["sound"]
    before = Production.model_validate(old)
    wishes = before.model_dump(mode="json", exclude=_NOT_THE_RESULT)
    del wishes["settings"]["sound"], wishes["text"]
    for shot in wishes["shots"]:
        del shot["scene"]
    assert wishes["settings"]["captions"] == before.settings.captions
    assert wishes_sha256(before) == subject_digest(wishes) != wishes_sha256(video(production_id=before.production_id))
    assert not any("room" in one for one in _how(before))
    assert any("a quiet room" in one for one in _how(video()))


def test_a_yes_from_before_there_were_short_captions_still_counts() -> None:
    """Lit words were in what was allowed by their name, and a video that has them says the same as it did."""
    before = apply(video(), SetLook(captions="words"))
    kept = Production.model_validate(before.model_dump(mode="json"))
    wishes = kept.model_dump(mode="json", exclude=_NOT_THE_RESULT)
    del wishes["text"]
    for shot in wishes["shots"]:
        del shot["scene"]
    assert wishes["settings"]["captions"] == "words" and wishes_sha256(kept) == subject_digest(wishes)
    short = apply(kept, SetLook(captions="pop"))
    assert wishes_sha256(short) != wishes_sha256(kept)
    assert "In the captions the word that is spoken is lit." in _how(kept)
    assert "The captions show a few large words at a time, and the word that is spoken is lit." in _how(short)


def test_whoever_chooses_a_take_gets_that_take_and_no_scene_beside_it() -> None:
    before = video()
    order = ShotOrder(wanted="A thing", seconds=4, aspect="9:16", words=words_over(before, "a"))
    filmed = take(before, "shot:a", recipe(before, "shot:a"), order=order)
    chosen = apply(apply(before, choose()), ChooseTake(take_id=filmed.take_id), (filmed,))
    assert chosen.shots[0].scene is None and current_take(chosen, "shot:a", (filmed,)) == filmed
    with_one = apply(before, choose())
    drawn = take(with_one, "shot:a", recipe(with_one, "shot:a"), order=order.model_copy(update={"scene": FORTY}))
    again = apply(before, ChooseTake(take_id=drawn.take_id), (drawn,))
    assert again.shots[0].scene == FORTY and current_take(again, "shot:a", (drawn,)) == drawn


def test_the_choice_stays_when_the_shot_is_made_again() -> None:
    chosen = apply(video(), choose())
    again = apply(chosen, RedoShot(shot_id="a", note="slower"))
    assert again.shots[0].scene == FORTY and recipe(again, "shot:a") != recipe(chosen, "shot:a")


def test_a_scene_goes_when_the_words_over_it_no_longer_have_what_it_shows() -> None:
    chosen = apply(video(), choose())
    kept = apply(chosen, SetLine(line_id="one", text="It learned to weld in 40 hours and carried 9 doors."))
    assert kept.shots[0].scene == FORTY
    for text in ("It learned to weld in 14 hours.", "It learned to weld in nearly 40 hours.", "It needs no 40 hours."):
        gone = apply(chosen, SetLine(line_id="one", text=text))
        assert gone.shots[0].scene is None
    # A shot without a line of its own shows the one before it.
    silent = apply(video(lines=video().lines[:1]), choose(shot_id="b"))
    assert silent.shots[1].scene == FORTY
    assert apply(silent, MoveShot(shot_id="b", to=1)).shots[0].scene == FORTY  # before the first line it is that one


def test_words_that_were_changed_by_nobody_in_person_end_it_too() -> None:
    """The studio shortens lines itself. Then no change is made, and still nothing wrong may be shown."""
    chosen = apply(video(), choose())
    lines = (chosen.lines[0].model_copy(update={"text": "It learned to weld fast."}), chosen.lines[1])
    shortened = chosen.model_copy(update={"lines": lines})
    assert scene_of(shortened, shortened.shots[0]) is None
    assert recipe(shortened, "shot:a") == recipe(video(lines=lines), "shot:a")


def test_whoever_says_what_else_is_to_be_seen_gets_that() -> None:
    assert apply(apply(video(), choose()), SetShot(shot_id="a", wanted="Sparks")).shots[0].scene is None


def test_a_locked_shot_gets_no_scene_and_a_chosen_take_gives_way_to_one() -> None:
    before = video()
    order = ShotOrder(wanted="A robot", seconds=4, aspect="9:16")
    filmed = take(before, "shot:a", recipe(before, "shot:a"), order=order)
    chosen = apply(before, ChooseTake(take_id=filmed.take_id), (filmed,))
    assert current_take(apply(chosen, choose(), (filmed,)), "shot:a", (filmed,)) is None
    locked = apply(chosen, LockShot(shot_id="a"), (filmed,))
    assert "locked" in refusal(locked, choose(), (filmed,))


# --- Making it


class Scenes(Graphics):
    """Draws scenes, and refuses a shot without one as the real tool does."""

    def __init__(self, **card: Any) -> None:
        limits = Limits(scenes=tuple(one.scene for one in SCENES))
        super().__init__(card.pop("tool_id", "three-scene"), **{"name": "A scene in space", "limits": limits} | card)
        self.broken: str | None = None
        self.fails = False

    async def check(self) -> str | None:
        return self.broken

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder) and order.scene is not None, "it was asked for a shot without a scene"
        return await super().plan(order, out_dir)

    async def make(self, order: ShotOrder, option: Option, key: str, out_dir: Path) -> Job:
        assert order.scene is not None
        if self.fails:
            return Job(job_id=key, state="failed", charged_micros=0, reason="The browser did not start.", again="later")
        return await super().make(order, option, key, out_dir)


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return make_clips(tmp_path_factory.mktemp("clips"))


class Stage(World):
    def __init__(
        self, folder: Path, clips: dict[str, Path], *, with_scenes: bool = True, with_words: bool = True
    ) -> None:
        self.scenes, self.graphics = Scenes(), Graphics()
        more = [*([self.scenes] if with_scenes else []), *([self.graphics] if with_words else []), Voice()]
        super().__init__(folder, [Footage([clips["red"], clips["green"]])], *more)

    async def goal(self, *changes: Change, **fields: Any) -> Step:
        wanted = video(settings=VideoSettings(music="none", aspect="16:9"), **fields)
        given = {"shots": wanted.shots, "lines": wanted.lines, "intent": wanted.intent, "settings": wanted.settings}
        at = await self.begin(**given)
        if changes:
            await at.store.change(at.production_id, expected_revision=1, changes=changes, changed_by="an agent")
        return at


Make = Callable[..., Stage]


@pytest.fixture
def stage(tmp_path: Path, clips: dict[str, Path]) -> Make:
    return lambda **has: Stage(tmp_path, clips, **has)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_person_and_an_agent_take_turns_and_each_change_is_a_revision(stage: Make) -> None:
    here = stage()
    at = await here.goal(choose())
    three = scene_from("number", {"figure": "3 million dollars"})
    after = await at.store.change(
        at.production_id, expected_revision=2, changes=[choose(three, "b"), choose(None)], changed_by="Ada"
    )
    assert after.revision == 4 and [shot.scene for shot in after.shots] == [None, three]
    changes = await at.store.changes(at.production_id)
    assert [(one.revision, one.changed_by, one.change.kind) for one in changes] == [
        (2, "an agent", "set_scene"), (3, "Ada", "set_scene"), (4, "Ada", "set_scene"),
    ]  # fmt: skip


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_shot_with_a_scene_is_made_by_the_tool_for_it_and_looks_for_nothing(stage: Make) -> None:
    here = stage()
    at = await here.goal(choose())
    made = await shoot(at, "a")
    assert (made.tool_id, made.state, made.instead_of) == ("three-scene", "ready", None)
    (order,) = here.scenes.orders
    assert order.scene == FORTY and order.words.text == WORDS and order.words.source == "According to CIO in May 2026"
    assert here.footage.planned == [] and here.eye.orders == [] and here.graphics.orders == []
    # The other shot has none, so nothing of this is asked for it.
    assert (await shoot(at, "b")).tool_id == "stand-in-shot"
    assert len(here.scenes.orders) == 1


@needs_ffmpeg
@pytest.mark.asyncio
async def test_without_a_choice_nothing_is_other_than_before(stage: Make) -> None:
    here = stage()
    here.footage.clips = []
    assert (await shoot(await here.goal(), "a")).tool_id == "mac-graphic"
    assert here.scenes.orders == []


@needs_ffmpeg
@pytest.mark.asyncio
async def test_where_scenes_cannot_be_drawn_the_words_stand_there_and_it_says_why(stage: Make) -> None:
    here = stage()
    here.scenes.broken = "Google Chrome was not found."
    made = await shoot(await here.goal(choose()), "a")
    assert made.tool_id == "mac-graphic" and made.instead_of == "A scene in space: Google Chrome was not found."


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_browser_that_keeps_failing_holds_up_no_video(stage: Make) -> None:
    here = stage()
    here.scenes.fails = True
    at = await here.goal(choose())
    made = await shoot(at, "a")
    assert (made.tool_id, made.state) == ("mac-graphic", "ready") and "A scene in space" in str(made.instead_of)
    assert [take.tool_id for take in await at.takes()] == ["three-scene", "three-scene", "mac-graphic"]


@needs_ffmpeg
@pytest.mark.asyncio
async def test_where_no_tool_for_scenes_is_there_it_says_so(stage: Make) -> None:
    made = await shoot(await stage(with_scenes=False).goal(choose()), "a")
    assert made.tool_id == "mac-graphic" and made.instead_of == "No tool that draws scenes may be used here."
    with pytest.raises(NotMade, match="No tool that draws scenes may be used here"):
        await shoot(await stage(with_scenes=False, with_words=False).goal(choose()), "a")


@needs_ffmpeg
@pytest.mark.asyncio
async def test_the_plan_names_the_tool_that_will_draw_it(stage: Make, tmp_path: Path) -> None:
    at = await stage().goal(choose())
    now = await at.video()
    _, drawn = await price._plan_a_shot(at, now, now.shots[0], 4, tmp_path)
    _, other = await price._plan_a_shot(at, now, now.shots[1], 4, tmp_path)
    assert drawn.tool == "A scene in space" and drawn.may_step_in == (("Graphic", 0),)
    assert "A scene in space" not in (other.tool, *(name for name, _ in other.may_step_in))


async def planned(folder: Path, *more: Any) -> tuple[Maker, Step]:
    """A video of graphics alone, written, planned and spoken. The first two shots have the same words."""
    folder.mkdir(exist_ok=True)
    studio = Studio([])
    studio.more = [*more]
    maker = Maker(bench(folder, studio.tools, claims=CLAIMS))
    settings = VideoSettings(aspect="1:1", music="none", opening="scene")
    goal = intent(requires_subject_motion=False, allow_still_fallback=True)
    whole = await maker.bench.store.create(wanted(settings=settings, intent=goal))
    at = maker.step(whole.production_id, run_job_id="run")
    await maker.write(at)
    await maker.price(at)
    await maker.speak(at)
    return maker, at


async def choose_for(at: Step, number: int) -> None:
    now = await at.video()
    words = words_over(now, now.shots[number].shot_id)
    assert words is not None and "40 hours" in words.text
    await at.store.change(
        at.production_id,
        expected_revision=now.revision,
        changes=[choose(shot_id=now.shots[number].shot_id)],
        changed_by="Ada",
    )


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_first_look_has_the_words_and_waits_for_no_scene(tmp_path: Path) -> None:
    scenes, graphics = Scenes(), Graphics()
    maker, at = await planned(tmp_path / "a", scenes, graphics)
    await choose_for(at, 0)
    assert await maker.preview(at) is not None
    assert scenes.orders == [] and len(graphics.orders) == len((await at.video()).shots)
    maker, at = await planned(tmp_path / "b", Scenes())
    assert await maker.preview(at) is None  # a tool for scenes alone draws no words


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_scene_is_seen_from_its_beginning_beside_a_graphic_with_the_same_words(tmp_path: Path) -> None:
    """Two graphics with the same words look like one that stays. A scene is another picture."""
    maker, at = await planned(tmp_path, Scenes(), Graphics())
    now = await at.video()
    assert words_over(now, now.shots[0].shot_id) == words_over(now, now.shots[1].shot_id)
    await choose_for(at, 1)
    await make_all(maker, at.production_id)
    assembly = assembled(await at.video(), await at.takes())
    assert assembly.takes[shot_part(now.shots[1].shot_id)].tool_id == "three-scene"
    cuts = (await edit_list(at, assembly, tmp_path)).shots
    # The first shot has its words from the first picture on, and the scene comes up as it was drawn.
    assert [cut.start_seconds for cut in cuts[:2]] == [SETTLED_SECONDS, 0]
    # The words stand in the scene too, so no caption repeats them over it.
    assert {graphic.shot_id for graphic in graphics_in(at, assembly)} == {shot.shot_id for shot in now.shots}


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chosen", "fails", "says"),
    [
        (False, False, "No free footage or picture was found of this, so a graphic stands for it"),
        (True, False, "A drawn scene was chosen for this, so no footage of it was looked for"),
        (True, True, "A scene was chosen for this and could not be drawn, so a graphic with the words stands for it"),
    ],
)
async def test_whoever_decides_is_told_that_an_action_is_only_drawn(
    tmp_path: Path, chosen: bool, fails: bool, says: str
) -> None:
    scenes = Scenes()
    scenes.fails = fails
    maker, at = await planned(tmp_path, scenes, Graphics())
    shots = (await at.video()).shots
    if chosen:
        for number, shot in enumerate(shots):
            if shot.action == 0:
                await choose_for(at, number)
    await make_all(maker, at.production_id)
    (render,) = await at.store.renders(at.production_id)
    action = (await at.video()).intent.required_actions[0]
    (told,) = [one for one in notes(await at.video(), render.checks) if action in one]
    assert told.startswith(says)


# --- Over the API


@pytest.mark.asyncio
async def test_a_wrong_scene_is_told_to_the_api_in_a_sentence_too() -> None:
    app = FastAPI()

    @app.post("/changes")
    async def changes(body: ChangesRequest) -> int:
        return len(body.changes)

    async def answer(scene: Any) -> tuple[int, Any]:
        body = {"expected_revision": 1, "changes": [{"kind": "set_scene", "shot_id": "a", "scene": scene}]}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://here") as client:
            got = await client.post("/changes", json=body)
        return got.status_code, got.json()

    assert await answer({"scene": "number", "figure": "40 hours"}) == (200, 1)
    assert await answer(None) == (200, 1)
    for scene, says in (
        ({"scene": "globe"}, "There is no scene “globe”. There are: number"),
        ({}, "There is no scene “”."),
        ({"scene": "number"}, "The scene “number” was told something wrong at “figure”. It is told `figure`:"),
    ):
        status, told = await answer(scene)
        assert status == 422 and told["detail"].startswith(says)
    assert (await answer("number"))[0] == 422
