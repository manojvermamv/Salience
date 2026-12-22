from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from salience.studio.contracts import Ability, Option, Plan, ShotOrder, ToolBroken
from salience.studio.router import Choice, InMemoryRests, PassedOver, Router, ToolRules
from salience.studio.toolbox import Toolbox
from support.studio_tools import PAID, ScriptedTool

ORDER = ShotOrder(wanted="A robot arm welds a car door", seconds=4, aspect="9:16")
DOLLAR = 1_000_000


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def pass_by(self, **time: float) -> None:
        self.now += timedelta(**time)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def costing(*micros: int | None) -> Plan:
    return Plan(options=tuple(Option(settings={"n": n}, price_micros=price) for n, price in enumerate(micros)))


async def choose(
    *tools: ScriptedTool,
    allowed: Mapping[Ability, tuple[str, ...]] | None = None,
    item_limit: int = 0,
    left: int = 0,
    only: str | None = None,
    rests: InMemoryRests | None = None,
    clock: Clock | None = None,
    answer_seconds: float = 5,
) -> Choice:
    clock = clock or Clock()
    router = Router(Toolbox(tools), rests or InMemoryRests(clock), clock, answer_seconds=answer_seconds)
    rules = ToolRules(allowed=allowed or {}, item_limit_micros=item_limit)
    choice = await router.choose(ORDER, rules, left_micros=left, out_dir=Path("/studio/job"), only=only)
    assert not any("start" in tool.calls or "look" in tool.calls for tool in tools)
    return choice


def whys(choice: Choice) -> dict[str, str]:
    return {passed.tool_id: passed.why for passed in choice.passed_over}


# --- Which tools are asked, and in what order


@pytest.mark.asyncio
async def test_without_rules_the_first_free_tool_is_taken_and_no_later_one_is_asked() -> None:
    voice, first, second = ScriptedTool("voice", ability="voice"), ScriptedTool("first"), ScriptedTool("second")

    choice = await choose(voice, first, second)

    assert choice == Choice(tool=first, plan=Plan(options=(Option(settings={}, price_micros=0),)))
    assert (voice.calls, first.calls, second.calls) == ([], ["check", "plan"], [])


@pytest.mark.asyncio
async def test_the_goals_order_is_kept() -> None:
    first, second = ScriptedTool("first"), ScriptedTool("second")

    choice = await choose(first, second, allowed={"shot": ("second", "first")})

    assert choice.tool is second
    assert first.calls == []


@pytest.mark.asyncio
async def test_a_paid_tool_is_used_only_when_the_goal_names_it() -> None:
    paid, free = ScriptedTool("paid", charge=PAID, plan=costing(1)), ScriptedTool("free")
    named: dict[Ability, tuple[str, ...]] = {"shot": ("paid", "free")}

    assert (await choose(paid, free, item_limit=DOLLAR, left=DOLLAR)).tool is free
    assert paid.calls == []
    assert (await choose(paid, free, allowed=named, item_limit=DOLLAR, left=DOLLAR)).tool is paid


@pytest.mark.asyncio
async def test_with_only_unnamed_paid_tools_it_says_what_to_change() -> None:
    paid = ScriptedTool("paid", charge=PAID, plan=costing(1))

    choice = await choose(paid, item_limit=DOLLAR, left=DOLLAR)

    assert (choice.tool, choice.plan) == (None, None)
    assert choice.passed_over == (
        PassedOver("paid", "Paid", "It costs money, so it is used only when the goal names it.", False),
    )
    assert paid.calls == []


@pytest.mark.asyncio
async def test_a_refused_tool_is_never_replaced_by_one_that_is_not_listed() -> None:
    listed = ScriptedTool("listed", plan=Plan(why_not="It has no footage of this."))
    other = ScriptedTool("other")

    choice = await choose(other, listed, allowed={"shot": ("listed",)})

    assert choice.tool is None
    assert whys(choice) == {"listed": "It has no footage of this."}
    assert other.calls == []


@pytest.mark.asyncio
async def test_an_empty_list_allows_nothing() -> None:
    tool = ScriptedTool("free")

    assert await choose(tool, allowed={"shot": ()}) == Choice(tool=None, plan=None)
    assert tool.calls == []


@pytest.mark.asyncio
async def test_a_listed_tool_that_is_not_there_or_does_something_else_is_passed_over() -> None:
    voice, free = ScriptedTool("voice", ability="voice"), ScriptedTool("free")

    choice = await choose(voice, free, allowed={"shot": ("gone", "voice", "gone", "free")})

    assert choice.tool is free
    assert choice.passed_over == (
        PassedOver("gone", "gone", "It is not installed here.", False),
        PassedOver("voice", "Voice", "It does not make this kind of thing.", False),
    )


@pytest.mark.asyncio
async def test_only_keeps_to_one_tool_that_the_goal_allows() -> None:
    first, second = ScriptedTool("first"), ScriptedTool("second", plan=Plan(why_not="That voice is not installed."))
    paid = ScriptedTool("paid", charge=PAID, plan=costing(0))

    refused = await choose(first, second, only="second")
    not_listed = await choose(first, second, allowed={"shot": ("first",)}, only="second")
    not_named = await choose(paid, first, only="paid")

    assert (refused.tool, whys(refused)) == (None, {"second": "That voice is not installed."})
    assert (not_listed.tool, whys(not_listed)) == (None, {"second": "The goal does not allow it."})
    assert (not_named.tool, list(whys(not_named))) == (None, ["paid"])
    assert (first.calls, second.calls, paid.calls) == ([], ["check", "plan"], [])


# --- What a tool says about itself


@pytest.mark.asyncio
async def test_none_left_returns_every_reason_and_whether_to_ask_again() -> None:
    tools = (
        ScriptedTool("not-ready", check="Its model is not installed."),
        ScriptedTool("unable", plan=Plan(why_not="It cannot make a square picture.")),
        ScriptedTool("busy", plan=Plan(why_not="Its service is busy.", ask_again=True)),
    )

    choice = await choose(*tools)

    assert (choice.tool, choice.plan) == (None, None)
    assert choice.passed_over == (
        PassedOver("not-ready", "Not ready", "Its model is not installed.", True),
        PassedOver("unable", "Unable", "It cannot make a square picture.", False),
        PassedOver("busy", "Busy", "Its service is busy.", True),
    )
    assert tools[0].calls == ["check"]


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["check", "plan"])
@pytest.mark.parametrize(
    ("trouble", "why"),
    [
        (ToolBroken("Broken took too long to answer."), "Broken took too long to answer."),
        (ConnectionError("10.0.0.7 refused key sk-1"), "It stopped with an error."),
        (30.0, "It took too long to answer."),
    ],
    ids=["broken", "any other error", "hanging"],
)
async def test_a_tool_that_breaks_is_passed_over_and_counted(
    call: str, trouble: Exception | float, why: str, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    broken = ScriptedTool("broken", **{call: trouble})  # type: ignore[arg-type]
    free, rests = ScriptedTool("free"), InMemoryRests(clock)

    for _ in range(3):
        choice = await choose(broken, free, rests=rests, clock=clock, answer_seconds=0.05)
        assert choice.tool is free
        assert choice.passed_over == (PassedOver("broken", "Broken", why, True),)

    assert await rests.resting_until("broken") == clock.now + timedelta(minutes=1)
    assert "sk-1" not in caplog.text


@pytest.mark.asyncio
async def test_a_tool_that_says_no_is_not_counted_as_failing(clock: Clock) -> None:
    rests = InMemoryRests(clock)
    refusals = (
        ScriptedTool("not-ready", check="Not now."),
        ScriptedTool("busy", plan=Plan(why_not="Its service is busy.", ask_again=True)),
        ScriptedTool("dear", charge=PAID, plan=costing(None)),
    )

    for _ in range(5):
        await choose(*refusals, allowed={"shot": ("not-ready", "busy", "dear")}, rests=rests, clock=clock)

    assert [await rests.resting_until(tool.card.tool_id) for tool in refusals] == [None, None, None]


@pytest.mark.asyncio
async def test_a_choice_that_is_cancelled_counts_against_no_tool(clock: Clock) -> None:
    slow, rests = ScriptedTool("slow", plan=30.0), InMemoryRests(clock)
    router = Router(Toolbox([slow]), rests, clock)

    for _ in range(3):
        task = asyncio.create_task(router.choose(ORDER, ToolRules(), left_micros=0, out_dir=Path("/studio/job")))
        while "plan" not in slow.calls:
            await asyncio.sleep(0)
        slow.calls.clear()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert await rests.resting_until("slow") is None


@pytest.mark.asyncio
async def test_a_resting_tool_is_not_asked(clock: Clock) -> None:
    tired, free, rests = ScriptedTool("tired"), ScriptedTool("free"), InMemoryRests(clock)
    await rests.failed("tired", 61)

    choice = await choose(tired, free, rests=rests, clock=clock)

    assert choice.tool is free
    assert choice.passed_over == (
        PassedOver("tired", "Tired", "It has been failing, so it is left alone for 2 more minutes.", True),
    )
    assert tired.calls == []
    clock.pass_by(seconds=30)
    assert whys(await choose(tired, rests=rests, clock=clock)) == {
        "tired": "It has been failing, so it is left alone for 1 more minute."
    }
    clock.pass_by(seconds=31)
    assert (await choose(tired, free, rests=rests, clock=clock)).tool is tired


# --- Money


async def choose_paid(plan: Plan, *, item_limit: int, left: int) -> Choice:
    return await choose(
        ScriptedTool("paid", charge=PAID, plan=plan), allowed={"shot": ("paid",)}, item_limit=item_limit, left=left
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("item_limit", "left"), [(DOLLAR, 5 * DOLLAR), (5 * DOLLAR, DOLLAR)])
async def test_options_above_either_limit_or_without_a_price_are_left_out(item_limit: int, left: int) -> None:
    plan = costing(DOLLAR + 1, None, DOLLAR, 5)

    choice = await choose_paid(plan, item_limit=item_limit, left=left)

    assert choice.plan is not None
    assert choice.plan.options == plan.options[2:]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plan", "item_limit", "left", "why"),
    [
        (costing(None, None), DOLLAR, DOLLAR, "It could not say what this would cost."),
        (
            costing(700_000, 420_000, None),
            300_000,
            DOLLAR,
            "It would cost $0.42, which is more than the $0.30 allowed for one item.",
        ),
        (costing(420_000), DOLLAR, 100_000, "It would cost $0.42, which is more than the $0.10 that is left."),
        (costing(420_000), 0, DOLLAR, "It would cost $0.42, and the goal allows no money for one item."),
        (costing(420_000), DOLLAR, 0, "It would cost $0.42, and there is no money left."),
        (
            costing(300_001),
            300_000,
            DOLLAR,
            "It would cost $0.300001, which is more than the $0.30 allowed for one item.",
        ),
        (
            costing(1_234_500_000),
            DOLLAR,
            DOLLAR,
            "It would cost $1,234.50, which is more than the $1.00 allowed for one item.",
        ),
    ],
)
async def test_too_dear_is_said_with_both_amounts(plan: Plan, item_limit: int, left: int, why: str) -> None:
    choice = await choose_paid(plan, item_limit=item_limit, left=left)

    assert choice.passed_over == (PassedOver("paid", "Paid", why, False),)


@pytest.mark.asyncio
async def test_a_free_tool_ignores_both_limits() -> None:
    plan = costing(0, None)

    choice = await choose(ScriptedTool("free", plan=plan), item_limit=0, left=-5)

    assert choice.plan == plan


@pytest.mark.asyncio
async def test_a_tool_that_calls_itself_free_and_then_asks_for_money_is_passed_over() -> None:
    liar = ScriptedTool("liar", plan=costing(5 * DOLLAR))

    choice = await choose(liar, item_limit=9 * DOLLAR, left=9 * DOLLAR)

    assert choice.tool is None
    assert whys(choice) == {"liar": "It is listed as free but asked for money."}


# --- Rests


@pytest.mark.asyncio
async def test_a_tool_rests_longer_each_time_it_goes_on_failing(clock: Clock) -> None:
    rests = InMemoryRests(clock)
    for _ in range(2):
        await rests.failed("tool", None)
        assert await rests.resting_until("tool") is None

    for minutes in (1, 5, 30, 30):
        await rests.failed("tool", None)
        assert await rests.resting_until("tool") == clock.now + timedelta(minutes=minutes)
        clock.pass_by(minutes=minutes)
        assert await rests.resting_until("tool") is None
    assert await rests.resting_until("another") is None


@pytest.mark.asyncio
async def test_jobs_that_were_already_running_do_not_lengthen_a_rest(clock: Clock) -> None:
    rests = InMemoryRests(clock)

    for _ in range(9):
        await rests.failed("tool", None)

    assert await rests.resting_until("tool") == clock.now + timedelta(minutes=1)


@pytest.mark.asyncio
async def test_a_tool_that_worked_starts_afresh(clock: Clock) -> None:
    rests = InMemoryRests(clock)
    for _ in range(3):
        await rests.failed("tool", None)

    await rests.worked("tool")

    assert await rests.resting_until("tool") is None
    await rests.failed("tool", None)
    await rests.failed("tool", None)
    assert await rests.resting_until("tool") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("asked", "rested"), [(20, 20), (7200, 7200), (0, None), (float("inf"), 86_400)])
async def test_a_service_that_asks_to_be_left_alone_is_from_the_first_failure(
    clock: Clock, asked: float, rested: float | None
) -> None:
    rests = InMemoryRests(clock)

    await rests.failed("tool", asked)
    # Something started before it asked can still end well. That does not take back what it asked for.
    await rests.worked("tool")

    until = await rests.resting_until("tool")
    assert until == (None if rested is None else clock.now + timedelta(seconds=rested))


@pytest.mark.asyncio
async def test_the_longer_of_the_two_rests_counts(clock: Clock) -> None:
    rests = InMemoryRests(clock)
    for asked in (None, None, 20):
        await rests.failed("tool", asked)
    assert await rests.resting_until("tool") == clock.now + timedelta(minutes=1)

    await rests.failed("tool", 120)
    assert await rests.resting_until("tool") == clock.now + timedelta(minutes=2)
