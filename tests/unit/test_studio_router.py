from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from salience.studio.contracts import Ability, Option, Order, Plan, ShotOrder, ToolBroken
from salience.studio.program import ProgramTool
from salience.studio.router import Choice, InMemoryRests, PassedOver, Router, ToolRules
from salience.studio.toolbox import Toolbox
from support.studio_tools import PAID, ScriptedTool, write_program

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
    first: str | None = None,
) -> Choice:
    clock = clock or Clock()
    router = Router(Toolbox(tools), rests or InMemoryRests(clock), clock)
    rules = ToolRules(allowed=allowed or {}, item_limit_micros=item_limit, first={"shot": first} if first else {})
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
async def test_the_one_that_is_wanted_first_comes_before_the_free_ones_and_they_step_in() -> None:
    free, paid, other = ScriptedTool("free"), ScriptedTool("paid", charge=PAID, plan=costing(DOLLAR)), ScriptedTool("other", charge=PAID)

    assert (await choose(free, paid, other, first="paid", item_limit=DOLLAR, left=DOLLAR)).tool is paid
    choice = await choose(free, paid, other, first="paid", item_limit=DOLLAR, left=1)
    assert choice.tool is free and list(whys(choice)) == ["paid"]
    assert other.calls == []
    named = await choose(free, paid, first="paid", allowed={"shot": ("free",)}, item_limit=DOLLAR, left=DOLLAR)
    assert named.tool is free  # what a goal names itself counts more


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
        PassedOver("not-ready", "Not ready", "Its model is not installed.", False),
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
        # Its own time-out, not ours.
        (TimeoutError(), "It stopped with an error."),
    ],
    ids=["broken", "any other error", "its own time-out"],
)
async def test_a_tool_that_breaks_is_passed_over_and_counted(
    call: str, trouble: Exception, why: str, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    broken = ScriptedTool("broken", **{call: trouble})  # type: ignore[arg-type]
    free, rests = ScriptedTool("free"), InMemoryRests(clock)

    for _ in range(3):
        choice = await choose(broken, free, rests=rests, clock=clock)
        assert choice.tool is free
        assert choice.passed_over == (PassedOver("broken", "Broken", why, True),)

    assert await rests.resting_until("broken") == clock.now + timedelta(minutes=1)
    assert "sk-1" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["check", "plan"])
async def test_an_answer_that_is_not_the_contracts_counts_as_broken(call: str, clock: Clock) -> None:
    class Odd(ScriptedTool):
        async def check(self) -> str | None:
            return False if call == "check" else None  # type: ignore[return-value]

        async def plan(self, order: Order, out_dir: Path) -> Plan:
            plan = await super().plan(order, out_dir)
            return plan if call == "check" else plan.model_dump()  # type: ignore[return-value]

    rests = InMemoryRests(clock)
    for _ in range(3):
        choice = await choose(Odd("odd"), rests=rests, clock=clock)
        assert choice.passed_over == (
            PassedOver("odd", "Odd", "It gave an answer that could not be understood.", True),
        )

    assert await rests.resting_until("odd") is not None


def test_a_plan_has_longer_than_the_slowest_built_in_tool_allows_itself() -> None:
    # The footage tools search for up to 75 s, ask for details for 75 s and fetch pictures for 45 s.
    assert inspect.signature(Router.choose).parameters["plan_seconds"].default == 200


class Patience:
    """One router over many choices, for a tool that is slow whenever it is told to be."""

    def __init__(self, clock: Clock, call: str = "plan") -> None:
        self.tool = ScriptedTool("slow")
        self.rests = InMemoryRests(clock)
        self._router = Router(Toolbox([self.tool]), self.rests, clock)
        self._call = f"_{call}"

    async def choose(self, answer: Plan | Exception | str | float | None) -> Choice:
        setattr(self.tool, self._call, answer)
        return await self._router.choose(
            ORDER, ToolRules(), left_micros=0, out_dir=Path("/studio/job"), plan_seconds=0.05
        )

    async def failures(self) -> int:
        record = self.rests._records.get("slow")
        return record.failures if record else 0


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["check", "plan"])
async def test_a_tool_cut_off_by_our_limit_counts_only_from_the_third_time_in_a_row(call: str, clock: Clock) -> None:
    slow = Patience(clock, call)
    counted = []

    for _ in range(5):
        choice = await slow.choose(30.0)
        assert choice.passed_over == (PassedOver("slow", "Slow", "It took too long to answer.", True),)
        counted.append(await slow.failures())

    assert counted == [0, 0, 1, 2, 3]
    assert await slow.rests.resting_until("slow") == clock.now + timedelta(minutes=1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("call", "answer"),
    [
        ("plan", None),
        ("plan", Plan(why_not="It has nothing like it.")),
        ("plan", ToolBroken("It broke.")),
        ("check", "It is busy."),
    ],
)
async def test_any_answer_in_time_ends_the_row(call: str, answer: Plan | Exception | str | None, clock: Clock) -> None:
    slow = Patience(clock, call)

    for next_answer in (30.0, 30.0, answer, 30.0, 30.0):
        await slow.choose(next_answer)

    assert await slow.failures() == (1 if isinstance(answer, ToolBroken) else 0)


@pytest.mark.asyncio
async def test_a_program_ended_for_taking_too_long_is_slow_and_not_broken(clock: Clock, tmp_path: Path) -> None:
    card = ScriptedTool("slow-program").card.model_dump_json()
    command = write_program(tmp_path, f"print({card!r}) if sys.argv[1] == 'card' else time.sleep(30)")
    tool = await ProgramTool.open(command, environment={})
    tool._plan_seconds = 0.5  # only now, since a busy machine can take longer to start it and read its card
    rests = InMemoryRests(clock)

    choice = await Router(Toolbox([tool]), rests, clock).choose(ORDER, ToolRules(), left_micros=0, out_dir=tmp_path)

    assert choice.passed_over == (
        PassedOver("slow-program", "Slow program", "Slow program took too long to answer.", True),
    )
    assert rests._records == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plan", "ask_again"),
    [
        (Plan(why_not="Its service is busy.", ask_again=True), True),
        (Plan(why_not="The key was refused."), False),
        (costing(None), True),
    ],
    ids=["busy", "a refused key", "back again by now"],
)
@pytest.mark.asyncio
async def test_a_service_that_cannot_be_used_now_says_in_its_plan_whether_that_may_pass(
    plan: Plan, ask_again: bool
) -> None:
    tool = ScriptedTool(
        "tool", check="It cannot be used now.", plan=plan, secrets=("MAKER_KEY",), hosts=("maker.example",)
    )

    choice = await choose(tool)

    assert choice.passed_over == (PassedOver("tool", "Tool", "It cannot be used now.", ask_again),)


@pytest.mark.asyncio
async def test_a_tool_on_this_machine_that_cannot_be_used_is_not_worth_asking_again() -> None:
    choice = await choose(ScriptedTool("tool", check="It is not installed."))

    assert choice.passed_over == (PassedOver("tool", "Tool", "It is not installed.", False),)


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
    choice = await choose(ScriptedTool("free", plan=costing(0)), item_limit=0, left=-5)

    assert choice.plan == costing(0)


@pytest.mark.asyncio
async def test_an_option_without_a_price_is_left_out_of_a_free_tools_plan_too() -> None:
    plan = costing(None, 0)

    some = await choose(ScriptedTool("free", plan=plan))
    none = await choose(ScriptedTool("free", plan=costing(None)))

    assert some.plan is not None
    assert some.plan.options == plan.options[1:]
    assert none.passed_over == (PassedOver("free", "Free", "It could not say what this would cost.", False),)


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
