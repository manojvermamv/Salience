"""The plan that a person says yes to: words that fit, tools that can, and the whole price."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.approval import Approval, Planned
from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Option, Order, Plan
from salience.studio.maker import Maker
from salience.studio.own_words import brief_claim
from salience.studio.price import _without_one
from salience.studio.production import ChooseTake, Line, Production, SetLine, VideoSettings, recipe, shot_part
from salience.studio.store import Ending
from salience.studio.writing import ScriptClaim
from support.studio_bench import bench
from support.studio_clips import needs_ffmpeg
from support.studio_productions import CLIP, DOLLAR, ORDER, card, intent, option, production
from support.studio_standins import Eye, Footage, Tunes, Voice
from support.studio_tools import PAID
from support.studio_whole import CLAIMS, SCRIPT, Studio, wanted

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


class World:
    def __init__(self, folder: Path, **changes: Any) -> None:
        self.studio = Studio([folder / "one.mp4", folder / "two.mp4"])
        for name, tool in changes.items():
            setattr(self.studio, name, tool)
        self.folder = folder

    async def written(
        self, limit: int | None = None, claims: tuple[ScriptClaim, ...] = CLAIMS, **changes: Any
    ) -> tuple[Maker, Step]:
        on = bench(self.folder, self.studio.tools, claims=claims)
        if limit is not None:
            on.store.money.limits["budget"] = limit  # type: ignore[attr-defined]
            changes["budget_id"] = "budget"
        maker = Maker(on)
        step = maker.step((await on.store.create(wanted(**changes))).production_id, run_job_id="run")
        await maker.write(step)
        return maker, step


def said(video: Production) -> list[str]:
    return [line.text for line in video.lines]


async def test_the_plan_says_who_makes_what_and_that_it_is_free(tmp_path: Path) -> None:
    maker, step = await World(tmp_path).written()
    plan = await maker.price(step)
    video = await step.video()
    assert (plan["price_micros"], plan["limit_micros"], plan["revision"]) == (0, 0, video.revision)
    assert [(shot["wanted"], shot["tool"]) for shot in plan["shots"]] == [
        ("A robot arm welds a car door", "Stand-in shot"),
        ("A person checks the weld", "Stand-in shot"),
    ]
    # As long as what is said, of the 12 seconds that the goal allows. What is free is not searched for yet.
    first, second = (shot["seconds"] for shot in plan["shots"])
    assert 9 < first + second < 11 and maker.bench.toolbox.with_ability("shot")[0].planned == []  # type: ignore[attr-defined]
    assert [(line["text"], line["claim_ids"], line["tool"]) for line in plan["lines"]] == [
        (TOLD[0], ["c1"], "Stand-in voice"),
        (TOLD[1], ["c2"], "Stand-in voice"),
    ]
    assert plan["lines"][1]["start_ms"] == pytest.approx(first * 1000, abs=10)
    assert (plan["music"]["tool"], plan["headline"]) == ("Stand-in music", "Robots that weld")
    # Free lines were spoken to measure them, and no footage was fetched.
    assert {take.part for take in await step.takes()} == {"line:line-1", "line:line-2"}
    assert video.settings.voices == {"stand-in-voice": "Daniel"}


async def test_planning_again_gives_the_same_plan(tmp_path: Path) -> None:
    maker, step = await World(tmp_path).written()
    assert await maker.price(step) == await maker.price(step)


def paid(limit: int) -> dict[str, Any]:
    tools: Any = {"voice": ("paid-voice",)}
    return {"settings": VideoSettings(tools=tools, item_limit_micros=DOLLAR), "limit": limit}


TOLD = ["This arm learned to weld in 40 hours.", "According to Weld News, the plant in Leeds uses twelve arms."]
LETTERS = sum(map(len, TOLD))


async def test_a_paid_voice_is_priced_and_not_used(tmp_path: Path) -> None:
    world = World(tmp_path, voice=Voice("paid-voice", charge=PAID))
    maker, step = await world.written(**paid(100 * LETTERS))
    plan = await maker.price(step)
    assert plan["price_micros"] == plan["limit_micros"] == 100 * LETTERS
    assert [line["price_micros"] for line in plan["lines"]] == [3700, 6000]
    assert await step.takes() == ()


async def test_what_is_made_already_costs_nothing_more(tmp_path: Path) -> None:
    world = World(tmp_path, voice=Voice("paid-voice", charge=PAID))
    maker, step = await world.written(**paid(100 * LETTERS))
    await maker.price(step)
    await maker.speak(step)
    video = await step.video()
    # A later wish for one line has that one line made again, and only it is priced.
    await step.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text="The arm learned to weld.")],
        changed_by="owner",
    )
    with pytest.raises(Held, match="would cost up to \\$0.0024, but only \\$0.00 may be spent"):
        await maker.price(step)


async def test_a_clip_that_is_too_short_now_is_priced_again(tmp_path: Path) -> None:
    """What has to be made again has to be paid for again, so the plan must not call it made."""
    maker, step = await World(tmp_path).written()
    video = await step.video()
    for shot, seconds in zip(video.shots, (9.0, 1.0), strict=True):
        made, _ = await step.store.claim_take(
            video.production_id,
            shot_part(shot.shot_id),
            recipe(video, shot_part(shot.shot_id)),
            try_number=1,
            card=card(),
            order=ORDER,
            option=option(),
        )
        await step.store.start_begun(made.take_id)
        await step.store.job_started(made.take_id, made.take_id)
        ending = Ending(state="ready", charged_micros=0, file_sha256=CLIP, seconds=seconds)
        await step.store.take_ended(made.take_id, ending)
    shots = (await maker.price(step))["shots"]
    assert [shot["tool"] for shot in shots] == ["Free maker", "Stand-in shot"]
    assert [shot["kept_take_id"] is None for shot in shots] == [False, True]


async def test_a_plan_above_the_limit_is_refused_with_both_amounts(tmp_path: Path) -> None:
    world = World(tmp_path, voice=Voice("paid-voice", charge=PAID))
    maker, step = await world.written(**paid(100 * LETTERS - 1))
    with pytest.raises(Held) as held:
        await maker.price(step)
    assert str(held.value) == (
        "One take of everything would cost up to $0.0097, but only $0.009699 may be spent on this video."
    )


def beside_a_paid_maker(folder: Path) -> tuple[World, dict[str, Any]]:
    """Free footage, and a paid maker that can make nothing: then the plan has to know whether something is found."""
    world, maker = World(folder), PaidClips()
    maker.why_not = Plan(why_not="It cannot make this.")
    world.studio.more = [maker]
    settings = VideoSettings(tools={"shot": ("stand-in-shot", "paid-maker")}, item_limit_micros=DOLLAR)
    return world, {"settings": settings, "limit": DOLLAR}


async def test_other_search_words_found_while_planning_belong_to_the_plan(tmp_path: Path) -> None:
    world, changes = beside_a_paid_maker(tmp_path)
    world.studio.writer.answers["search_words"] = lambda given: {
        "phrases": ["welding robot" if given["tried"] else "robot arm"]
    }
    world.studio.footage.finds = lambda order: [] if order.search == ("robot arm",) else [tmp_path / "one.mp4"]
    maker, step = await world.written(**changes)
    plan = await maker.price(step)
    video = await step.video()
    assert [shot.search for shot in video.shots] == [("welding robot",)] * 2
    assert plan["revision"] == video.revision


async def test_a_shot_that_nothing_can_make_is_named(tmp_path: Path) -> None:
    world, changes = beside_a_paid_maker(tmp_path)
    world.studio.footage.finds = lambda order: []
    maker, step = await world.written(**changes)
    with pytest.raises(Held, match=r"Shot 1 \(A robot arm welds a car door\) cannot be made. No tool could make shots"):
        await maker.price(step)


async def test_missing_music_is_told_and_does_not_stop_the_plan(tmp_path: Path) -> None:
    tunes = Tunes()
    tunes.nothing = True
    maker, step = await World(tmp_path, tunes=tunes).written()
    assert (await maker.price(step))["music"]["differs"] == [
        "The video will have no music. Stand-in music: It has nothing for these words."
    ]


async def test_music_whose_source_is_down_is_not_called_missing(tmp_path: Path) -> None:
    async def down(order: Order, out_dir: Path) -> Plan:
        return Plan(why_not="It would not answer.", ask_again=True)

    tunes = Tunes()
    tunes.plan = down  # type: ignore[method-assign]
    maker, step = await World(tmp_path, tunes=tunes).written()
    assert (await maker.price(step))["music"]["differs"] == [
        "The video will have no music. Stand-in music: It would not answer."
    ]


@pytest.mark.parametrize(
    ("missing", "what"),
    [("eye", "look at pictures"), ("ear", "write down what is said"), ("titles", "letter captions")],
)
async def test_without_a_tool_to_check_or_finish_it_nothing_is_planned(
    tmp_path: Path, missing: str, what: str
) -> None:
    world = World(tmp_path)

    async def out() -> str:
        return "It is not installed."

    getattr(world.studio, missing).check = out
    maker, step = await world.written()
    with pytest.raises(Held, match=f"no tool can {what}. Stand-in {missing}: It is not installed."):
        await maker.price(step)


async def test_only_free_tools_look_listen_and_write(tmp_path: Path) -> None:
    """Nothing books what an eye costs, so one that costs money is not used, and the plan says so in time."""
    maker, step = await World(tmp_path, eye=Eye("paid-eye", charge=PAID)).written()
    video = await step.video()
    tools: Any = {"eye": ("paid-eye",)}
    await step.store.save(video.model_copy(update={"settings": VideoSettings(tools=tools)}))
    with pytest.raises(Held, match="no tool can look at pictures"):
        await maker.price(step)


class PaidClips(Footage):
    """A maker that asks ten cents for each second."""

    def __init__(self, tool_id: str = "paid-maker", cents: int = 10) -> None:
        super().__init__([], tool_id, name=tool_id.replace("-", " ").capitalize(), origin="generated", charge=PAID)
        self.cents = cents
        self.why_not: Plan | None = None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert order.ability == "shot"
        price = round(order.seconds) * self.cents * DOLLAR // 100
        return self.why_not or Plan(options=(Option(settings={}, price_micros=price),))


async def planned_with(
    folder: Path, *makers: PaidClips, limit: int = 100 * DOLLAR, tools: tuple[str, ...] = (), **changes: Any
) -> dict[str, Any]:
    world = World(folder)
    names = tools or ("stand-in-shot", *(maker.card.tool_id for maker in makers))
    settings = VideoSettings(tools={"shot": names}, item_limit_micros=DOLLAR, **changes)
    on = bench(folder, [*world.studio.tools, *makers], claims=CLAIMS)
    on.store.money.limits["budget"] = limit  # type: ignore[attr-defined]
    maker = Maker(on)
    video = await on.store.create(wanted(settings=settings, budget_id="budget"))
    step = maker.step(video.production_id, run_job_id="run")
    await maker.write(step)
    return await maker.price(step)


async def test_the_plan_names_what_may_step_in_and_the_most_it_can_cost(tmp_path: Path) -> None:
    """The first tool is free. When nothing it finds shows the shot, a paid one is bought from."""
    plan = await planned_with(tmp_path, PaidClips())
    assert [(shot["tool"], shot["price_micros"]) for shot in plan["shots"]] == [("Stand-in shot", 0)] * 2
    # For each second of a shot and a quarter more ten cents are asked.
    cost = [round(shot["seconds"] + 0.25) * DOLLAR // 10 for shot in plan["shots"]]
    assert [shot["may_step_in"] for shot in plan["shots"]] == [
        [{"tool": "Paid maker", "price_micros": micros}] for micros in cost
    ]
    assert (plan["price_micros"], plan["most_micros"], plan["spent_micros"]) == (0, 3 * sum(cost), 0)
    assert plan["lines"][0]["may_step_in"] == [] and plan["music"]["may_step_in"] == []


async def test_the_most_counts_the_dearest_tool_and_never_more_than_the_limit(tmp_path: Path) -> None:
    makers = PaidClips("cheap-maker", 1), PaidClips("dear-maker", 12)
    plan = await planned_with(tmp_path, *makers, tools=("cheap-maker", "dear-maker", "stand-in-shot"))
    seconds = sum(round(shot["seconds"] + 0.25) for shot in plan["shots"])
    assert (plan["price_micros"], plan["most_micros"]) == (seconds * DOLLAR // 100, 3 * 12 * seconds * DOLLAR // 100)
    assert [one["tool"] for one in plan["shots"][0]["may_step_in"]] == ["Dear maker", "Stand-in shot"]
    little = tmp_path / "little"
    plan = await planned_with(little, *makers, tools=("cheap-maker", "dear-maker"), limit=DOLLAR)
    assert (plan["limit_micros"], plan["most_micros"]) == (DOLLAR, DOLLAR)


@pytest.mark.parametrize(
    ("ask_again", "others"), [(True, [{"tool": "Dear maker", "price_micros": DOLLAR}]), (False, [])]
)
async def test_a_tool_that_cannot_say_its_price_now_may_still_take_all_that_one_item_may_cost(
    tmp_path: Path, ask_again: bool, others: list[Any]
) -> None:
    dear = PaidClips("dear-maker")
    dear.why_not = Plan(why_not="It cannot do this now.", ask_again=ask_again)
    plan = await planned_with(tmp_path, PaidClips(), dear, tools=("paid-maker", "dear-maker"))
    assert plan["shots"][0]["may_step_in"] == others


async def test_a_yes_covers_what_was_spent_before_it_and_what_the_plan_can_cost() -> None:
    plan = {
        "lines": [{"line_id": "one", "tool": "Voice", "price_micros": 5}],
        "shots": [{"shot_id": "arm", "tool": "Paid maker", "price_micros": 7, "kept_take_id": "a-take"}],
        "music": {"tool": None, "price_micros": 0},
        "spent_micros": 100,
        "most_micros": 1000,
    }
    approval = Approval.of(plan)
    assert approval.most_micros == 1100
    assert approval.parts == {"line:one": Planned("Voice", 5), "shot:arm": Planned("Paid maker", 7, "a-take")}


# --- Words that are too long


def long_script(words: int) -> dict[str, Any]:
    """Two lines of so many words, which are all in the claims."""
    lines = [{"text": " ".join(["The arm welds"] * (words // 3)), "claims": [n], "shot": n} for n in (1, 2)]
    return {**SCRIPT, "lines": lines}


async def long(folder: Path, words: int, shorten: Any = None) -> tuple[Maker, Step]:
    world = World(folder)
    world.studio.writer.answers |= {"script": long_script(words), "shorten": shorten}
    return await world.written(claims=tuple(ScriptClaim(claim_id=f"c{n}", text="The arm welds.") for n in (1, 2)))


async def test_words_that_are_too_long_are_shortened_before_anyone_says_yes(tmp_path: Path) -> None:
    def half(given: dict[str, Any]) -> dict[str, str]:
        kept = given["line"][: given["max_characters"]].rsplit(" ", 1)[0]
        return {"line": kept}

    maker, step = await long(tmp_path, 18, half)  # 15 seconds
    plan = await maker.price(step)
    video = await step.video()
    assert len(video.lines) == 2 and all(len(line.text.split()) <= 14 for line in video.lines)
    assert max(line["end_ms"] for line in plan["lines"]) <= 12_000


async def test_a_little_too_long_is_left_to_faster_speech(tmp_path: Path) -> None:
    maker, step = await long(tmp_path, 15)  # 12.5 seconds, and the writer cannot shorten it
    before = said(await step.video())
    plan = await maker.price(step)
    assert said(await step.video()) == before
    # Whoever says yes to the words is told how they will be spoken.
    assert plan["speech_speed"] == 1.05
    assert plan["notes"][0] == "Speech will be 5% faster than normal, so that all of it fits."


async def test_shots_that_can_never_fit_cost_no_line(tmp_path: Path) -> None:
    """9 shots need 13.5 seconds, however little is said over them."""
    world = World(tmp_path)
    actions = tuple(f"Action number {number}" for number in range(1, 10))
    world.studio.writer.answers["script"] = {
        **SCRIPT,
        "shots": [{"action": number, "wanted": one, "search": ["x"]} for number, one in enumerate(actions, 1)],
    }
    with pytest.raises(Held, match="^9 shots of at least 1.5 seconds each do not fit into 12 seconds. Ask for fewer"):
        await world.written(intent=intent(required_actions=actions))
    # It is said before anything is written or spoken.
    assert world.studio.writer.orders == [] and world.studio.voice.orders == []


FOUR = (
    "The arm learned to weld in 40 hours now.",
    "The plant in Leeds uses twelve arms every day.",
    "Another arm welds nine doors in a minute.",
    "People check every tenth door by hand.",
)


async def spoken_before(folder: Path, longer: str, seconds: int = 14) -> tuple[Maker, Step, World, tuple[Line, ...]]:
    """Four lines spoken for money. Then a person chose the take of line 2, the longest, and made line 1 longer."""
    world = World(folder, voice=Voice("paid-voice", charge=PAID))
    claims = tuple(ScriptClaim(claim_id=f"c{number}", text=text) for number, text in enumerate(FOUR, 1))
    world.studio.writer.answers["script"] = {
        **SCRIPT,
        "lines": [{"text": text, "claims": [n], "shot": 1 if n < 3 else 2} for n, text in enumerate(FOUR, 1)],
    }
    maker, step = await world.written(claims=claims, intent=intent(duration_seconds=seconds), **paid(DOLLAR))
    await maker.price(step)
    await maker.speak(step)
    chosen = next(take for take in await step.takes() if take.part == "line:line-2")
    video = await step.store.change(
        step.production_id,
        expected_revision=(await step.video()).revision,
        changes=[ChooseTake(take_id=chosen.take_id), SetLine(line_id="line-1", text=longer)],
        changed_by="owner",
    )
    world.studio.writer.orders.clear()
    return maker, step, world, video.lines


async def test_one_longer_line_is_first_met_with_faster_speech(tmp_path: Path) -> None:
    longer = "The arm learned to weld in 40 hours, only 40 hours now."
    maker, step, world, lines = await spoken_before(tmp_path, longer)
    plan = await maker.price(step)
    await maker.speak(step)
    assert (await step.video()).lines == lines and world.studio.writer.asked("shorten") == []
    # Only the changed line was paid for again.
    assert len(await step.takes()) == 5 and plan["speech_speed"] > 1


async def test_then_as_few_lines_as_can_be_are_shortened(tmp_path: Path) -> None:
    longer = f"The arm learned to weld in 40 hours{', only 40 hours' * 2}."  # one word too many at any speed
    maker, step, world, before = await spoken_before(tmp_path, longer)
    await maker.price(step)
    after = (await step.video()).lines
    changed = [new.line_id for new, old in zip(after, before, strict=True) if new.text != old.text]
    # The longest first. Neither the person's own line nor the one whose take they chose.
    assert changed == ["line-3"] and after[1].chosen is not None
    await maker.speak(step)
    assert len(await step.takes()) == 6


async def test_a_line_that_answers_another_goes_with_it(tmp_path: Path) -> None:
    """What a firm denies must not be left standing without its denial."""
    claims = (
        ScriptClaim(claim_id="c1", text="The arm welds one door after the other in the hall."),
        ScriptClaim(claim_id="c2", text="Inspectors accuse the plant in Leeds of skipping 40 checks."),
        ScriptClaim(claim_id="c3", text="The company in Leeds denies this."),
    )
    world = World(tmp_path)
    lines = [{"text": claim.text, "claims": [number], "shot": 1} for number, claim in enumerate(claims, 1)]
    world.studio.writer.answers |= {"script": {**SCRIPT, "lines": lines}, "shorten": None}
    # Without the denial alone everything would fit.
    maker, step = await world.written(claims=claims, intent=intent(duration_seconds=10))
    plan = await maker.price(step)
    assert said(await step.video()) == [claims[0].text]
    # What is held back is not put in fewer words, so the writer is not even asked to.
    assert {given["line"] for given in world.studio.writer.asked("shorten")} == {claims[0].text}
    assert [one["text"] for one in plan["not_told"]] == [claims[1].text, claims[2].text]
    assert {one["why"] for one in plan["not_told"]} == {"There was no time for it, or it is not needed here."}


async def test_a_line_left_out_takes_no_month_with_it() -> None:
    texts = ("The plant accuses a rival of skipping checks.", "The rival denies this.", "The hall is tall.")
    claims = {
        f"c{number}": brief_claim(f"c{number}", text, "en", said_by="CIO", said_when="May 2026")
        for number, text in enumerate(texts, 1)
    }
    told = [("c1", f"According to CIO in May 2026: {texts[0]}"), ("c3", "According to CIO, the hall is tall.")]
    told.append(("c2", "According to CIO, the rival denies this."))
    lines = [Line(line_id=one, shot_id="arm", text=text, claim_ids=(one,)) for one, text in told]
    video = production(lines=tuple(lines))
    # The denial goes, the accusation with it, and that said the month.
    left = _without_one(video, (), claims)
    assert left is not None and [line.text for line in left] == ["According to CIO in May 2026: The hall is tall."]
    # A line that has to stay as it is keeps the one that says its month.
    assert _without_one(video, {"c3"}, claims) is None


async def test_the_plan_says_what_of_a_long_brief_no_script_could_hold(tmp_path: Path) -> None:
    claims = tuple(ScriptClaim(claim_id=f"c{number}", text=f"The arm welds door {number}.") for number in range(1, 15))
    maker, step = await World(tmp_path).written(claims=(*CLAIMS, *claims[2:]))
    told = (await maker.price(step))["not_told"]
    assert len(told) + sum(len(line.claim_ids) for line in (await step.video()).lines) == 14
    assert [one["claim_id"] for one in told if "first 12 claims" in one["why"]] == ["c13", "c14"]


async def test_whole_lines_are_left_out_rather_than_words(tmp_path: Path) -> None:
    maker, step = await long(tmp_path, 18)
    before = said(await step.video())
    await maker.price(step)
    assert said(await step.video()) == before[:1]


async def test_the_plan_names_what_nobody_compared(tmp_path: Path) -> None:
    claims = [
        brief_claim("c1", CLAIMS[0].text, "en", is_compared=False),
        brief_claim("c2", CLAIMS[1].text, "en", said_by="Weld News"),
        brief_claim("c3", "The hall is tall.", "en", is_compared=False),  # there is room for it too
    ]
    world = World(tmp_path)
    maker, step = await world.written(claims=tuple(claims))
    notes = (await maker.price(step))["notes"]
    assert notes == [
        f"Nobody compared this with other sources: “{text}”" for text in (CLAIMS[0].text, "The hall is tall.")
    ]
    assert "compared" not in str(world.studio.writer.asked("script"))


async def test_a_writer_that_shortens_nothing_is_no_reason_to_stop(tmp_path: Path) -> None:
    maker, step = await long(tmp_path, 18)
    writer = step.bench.toolbox.with_ability("writer")[0]
    plan = writer.plan

    async def refuses(order: Order, out_dir: Path) -> Plan:
        is_asked = order.ability == "writer" and order.task == "shorten"
        return Plan(why_not="It shortens nothing.") if is_asked else await plan(order, out_dir)

    writer.plan = refuses  # type: ignore[method-assign]
    before = said(await step.video())
    told = (await maker.price(step))["not_told"]
    assert said(await step.video()) == before[:1] and len(told) == 1


async def test_words_of_a_person_are_neither_shortened_nor_left_out(tmp_path: Path) -> None:
    maker, step = await long(tmp_path, 18)
    video = await step.video()
    changes = [SetLine(line_id=line.line_id, text=f"{line.text} now") for line in video.lines]
    await step.store.change(
        video.production_id, expected_revision=video.revision, changes=changes, changed_by="owner"
    )
    with pytest.raises(Held, match="no words are cut off"):
        await maker.price(step)
    assert said(await step.video()) == [change.text for change in changes]


async def test_only_the_makers_own_lines_are_shortened(tmp_path: Path) -> None:
    def half(given: dict[str, Any]) -> dict[str, str]:
        return {"line": given["line"][: given["max_characters"]].rsplit(" ", 1)[0]}

    maker, step = await long(tmp_path, 18, half)
    video = await step.video()
    mine = f"{video.lines[0].text} now"
    await step.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text=mine)],
        changed_by="owner",
    )
    await maker.price(step)
    first, second = (await step.video()).lines
    assert first.text == mine and len(second.text) < len(video.lines[1].text)


async def test_the_only_fact_is_never_left_out(tmp_path: Path) -> None:
    """A video that says nothing of what was found out is not what anybody asked for."""
    world = World(tmp_path)
    script = long_script(36)
    greeting = {"text": "Look at this.", "claims": [], "shot": 1}
    world.studio.writer.answers |= {"script": {**script, "lines": [greeting, script["lines"][0]]}, "shorten": None}
    maker, step = await world.written(claims=(ScriptClaim(claim_id="c1", text="The arm welds."),))
    video = await step.video()
    # The greeting is a person's now, so it stays. That is no reason to let go of the fact.
    await step.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text="Look at that.")],
        changed_by="owner",
    )
    with pytest.raises(Held, match="no words are cut off"):
        await maker.price(step)
    assert said(await step.video()) == ["Look at that.", video.lines[1].text]


async def test_a_busy_source_does_not_make_a_plan_impossible_for_good(tmp_path: Path) -> None:
    world, changes = beside_a_paid_maker(tmp_path)

    async def busy(order: Order, out_dir: Path) -> Plan:
        return Plan(why_not="It is busy.", ask_again=True)

    world.studio.footage.plan = busy  # type: ignore[method-assign]
    maker, step = await world.written(**changes)
    with pytest.raises(Trouble, match="It is busy."):
        await maker.price(step)


# --- What is still hard to listen to


HARD_TO_HEAR = "This arm learned to weld in 40 hours and it stands in the hall of the plant."


async def test_the_plan_says_what_is_still_hard_to_listen_to(tmp_path: Path) -> None:
    claims = (ScriptClaim(claim_id="c1", text=HARD_TO_HEAR), CLAIMS[1])
    maker, step = await World(tmp_path).written(claims=claims)
    video = await step.video()
    hard = video.lines[0].model_copy(update={"text": HARD_TO_HEAR})
    await step.save(video.model_copy(update={"lines": (hard, *video.lines[1:])}))
    (note,) = [one for one in (await maker.price(step))["notes"] if "listen to" in one]
    assert note == (
        "The words could be easier to listen to. Line 1 opens with 17 words in one sentence: say in at most 10 what "
        "this is about, so that people stay."
    )


async def test_it_says_nothing_of_what_is_easy_to_listen_to_or_of_a_persons_own_words(tmp_path: Path) -> None:
    claims = (ScriptClaim(claim_id="c1", text=HARD_TO_HEAR), CLAIMS[1])
    maker, step = await World(tmp_path).written(claims=claims)
    assert not [one for one in (await maker.price(step))["notes"] if "listen to" in one]
    video = await step.video()
    await step.bench.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text=HARD_TO_HEAR)],
        changed_by="owner",
    )
    plan = await maker.price(step)
    assert plan["lines"][0]["text"] == HARD_TO_HEAR and not [one for one in plan["notes"] if "listen to" in one]
