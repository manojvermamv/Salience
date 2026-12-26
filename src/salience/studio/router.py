"""Picks the tool for one order, within what the owner allowed.

It asks the allowed tools one after another and takes the first that can do the order at an allowed price. It never
goes outside that list, never starts anything, and says why each tool before the chosen one was passed over.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from salience.shared.wording import dollars
from salience.studio.contracts import Ability, Option, Order, Plan, Tool, ToolBroken
from salience.studio.program import ToolTooSlow
from salience.studio.toolbox import Toolbox

_FAILURES_BEFORE_A_REST = 3
_RESTS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30))
# However long a service asks for, it is tried again after a day.
_LONGEST_WAIT_SECONDS = 86_400.0
_CUT_OFFS_BEFORE_THEY_COUNT = 3
_PAID_NOT_NAMED = "It costs money, so it is used only when the goal names it."

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolRules:
    """What the owner allows. An ability that is not in `allowed` allows every free tool and no paid one."""

    allowed: Mapping[Ability, tuple[str, ...]] = field(default_factory=dict)  # tool ids, best first
    item_limit_micros: int = 0
    first: Mapping[Ability, str] = field(default_factory=dict)  # asked before the free tools where none are listed


@dataclass(frozen=True)
class PassedOver:
    tool_id: str
    name: str
    why: str  # a sentence for a person
    ask_again: bool  # whether it could go differently later with nothing changed
    # What it would cost, when only the money that is left for the video is not enough.
    lacks_micros: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Choice:
    """The tool and its plan, holding only the options that are allowed. Or neither, and every reason why."""

    tool: Tool | None
    plan: Plan | None
    passed_over: tuple[PassedOver, ...] = ()


class ToolRests(Protocol):
    """Remembers which tools are failing, so that they are left alone for a while."""

    async def resting_until(self, tool_id: str) -> datetime | None:
        """When it may be used again, or None when it may be used now."""
        ...

    async def worked(self, tool_id: str) -> None:
        """Something it started ended well."""
        ...

    async def failed(self, tool_id: str, wait_seconds: float | None) -> None:
        """It broke. `wait_seconds` is how long its service asked to be left alone, if it did."""
        ...


def rest_after(failures: int) -> timedelta | None:
    """How long a tool rests after so many failures in a row; None when it goes on."""
    if failures < _FAILURES_BEFORE_A_REST:
        return None
    return _RESTS[min(failures - _FAILURES_BEFORE_A_REST, len(_RESTS) - 1)]


@dataclass
class _Record:
    failures: int = 0
    resting: datetime | None = None
    # What its service asked for is kept apart, since a job that ends well does not take it back.
    asked: datetime | None = None


class InMemoryRests:
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._records: dict[str, _Record] = {}

    async def resting_until(self, tool_id: str) -> datetime | None:
        record = self._records.get(tool_id, _Record())
        now = self._clock()
        return max((until for until in (record.resting, record.asked) if until and until > now), default=None)

    async def worked(self, tool_id: str) -> None:
        record = self._records.setdefault(tool_id, _Record())
        record.failures, record.resting = 0, None

    async def failed(self, tool_id: str, wait_seconds: float | None) -> None:
        already_resting = await self.resting_until(tool_id) is not None
        record, now = self._records.setdefault(tool_id, _Record()), self._clock()
        if wait_seconds and not math.isnan(wait_seconds):
            until = now + timedelta(seconds=min(wait_seconds, _LONGEST_WAIT_SECONDS))
            record.asked = max(record.asked or until, until)
        if already_resting:
            # It was started before the rest, so it says nothing new.
            return
        record.failures += 1
        rest = rest_after(record.failures)
        record.resting = now + rest if rest else None


@dataclass(frozen=True)
class _Question:
    order: Order
    rules: ToolRules
    left_micros: int
    out_dir: Path
    seconds: float


class Router:
    """Keep one for as long as the worker runs, since it remembers which tools were too slow the last times."""

    def __init__(self, toolbox: Toolbox, rests: ToolRests, clock: Callable[[], datetime]) -> None:
        self._toolbox = toolbox
        self._rests = rests
        self._clock = clock
        self._cut_offs: dict[str, int] = {}  # in a row, by tool id

    async def choose(
        self,
        order: Order,
        rules: ToolRules,
        *,
        left_micros: int,
        out_dir: Path,
        only: str | None = None,
        plan_seconds: float = 200,
    ) -> Choice:
        """The first allowed tool that can do the order. `only` keeps to one tool, as for a voice chosen before.

        `plan_seconds` is how long a tool may take for its check, and again for its plan. The slowest built-in tools,
        those for footage, allow themselves 195.
        """
        listed = rules.allowed.get(order.ability)
        tools = self._toolbox.with_ability(order.ability)
        first = rules.first.get(order.ability) if listed is None else None
        free = [tool.card.tool_id for tool in tools if tool.card.free]
        wanted = [*([first] if first else []), *free] if listed is None else list(listed)
        if only is not None:
            wanted = [only]
        question = _Question(order, rules, left_micros, out_dir, plan_seconds)
        passed_over: list[PassedOver] = []
        for tool_id in dict.fromkeys(wanted):
            answer = await self._consider(tool_id, question)
            if isinstance(answer, Choice):
                return Choice(answer.tool, answer.plan, tuple(passed_over))
            passed_over.append(answer)
        if listed is None and only is None:
            passed_over += [_passed(tool, _PAID_NOT_NAMED) for tool in tools if not tool.card.free and tool.card.tool_id != first]
        return Choice(None, None, tuple(passed_over))

    async def _consider(self, tool_id: str, question: _Question) -> Choice | PassedOver:
        """What speaks against a tool before it is asked, then what it answers."""
        listed = question.rules.allowed.get(question.order.ability)
        try:
            tool = self._toolbox.get(tool_id)
        except KeyError:
            return PassedOver(tool_id, tool_id, "It is not installed here.", False)
        if tool.card.ability != question.order.ability:
            return _passed(tool, "It does not make this kind of thing.")
        if listed is None and not tool.card.free and tool_id != question.rules.first.get(question.order.ability):
            return _passed(tool, _PAID_NOT_NAMED)
        if listed is not None and tool_id not in listed:
            return _passed(tool, "The goal does not allow it.")
        resting = await self._rests.resting_until(tool_id)
        if resting is not None:
            minutes = max(1, math.ceil((resting - self._clock()) / timedelta(minutes=1)))
            more = f"{minutes} more minute{'' if minutes == 1 else 's'}"
            return _passed(tool, f"It has been failing, so it is left alone for {more}.", ask_again=True)
        return await self._ask(tool, question)

    async def _ask(self, tool: Tool, question: _Question) -> Choice | PassedOver:
        """Asks the tool. One that broke is counted at once; one that we cut off may only be slow, so it is counted
        from the third time in a row."""
        tool_id = tool.card.tool_id
        answer: object = None
        may_pass = False
        why = "It gave an answer that could not be understood."
        try:
            answer = await _within(question.seconds, tool.check())
            if answer is None or tool.card.hosts:
                # Asked of a service that cannot be used now too: only a plan can say whether that may pass.
                plan = await _within(question.seconds, tool.plan(question.order, question.out_dir))
                if answer is None:
                    answer = plan
                else:
                    may_pass = plan.ask_again or plan.why_not is None
        except ToolTooSlow as error:
            self._cut_offs[tool_id] = self._cut_offs.get(tool_id, 0) + 1
            if self._cut_offs[tool_id] >= _CUT_OFFS_BEFORE_THEY_COUNT:
                await self._rests.failed(tool_id, None)
            return _passed(tool, str(error), ask_again=True)
        except ToolBroken as error:
            why = str(error)
        except Exception as error:
            # Only its kind goes to the log: the message can hold an address or a key.
            logger.warning("tool %s broke while it was asked: %s", tool_id, type(error).__name__)
            why = "It stopped with an error."
        self._cut_offs.pop(tool_id, None)
        if isinstance(answer, str):
            return _passed(tool, answer, ask_again=may_pass)
        if isinstance(answer, Plan):
            return _priced(tool, answer, question.rules.item_limit_micros, question.left_micros)
        await self._rests.failed(tool_id, None)
        return _passed(tool, why, ask_again=True)


async def _within[Answer](seconds: float, asked: Awaitable[Answer]) -> Answer:
    limit = asyncio.timeout(seconds)
    try:
        async with limit:
            return await asked
    except TimeoutError:
        if limit.expired():
            raise ToolTooSlow("It took too long to answer.") from None
        raise


def _passed(tool: Tool, why: str, *, ask_again: bool = False, lacks_micros: int | None = None) -> PassedOver:
    return PassedOver(tool.card.tool_id, tool.card.name, why, ask_again, lacks_micros)


def _priced(tool: Tool, plan: Plan, item_limit_micros: int, left_micros: int) -> Choice | PassedOver:
    """The plan with only the options that may be paid for."""
    if plan.why_not is not None:
        return _passed(tool, plan.why_not, ask_again=plan.ask_again)
    limit = 0 if tool.card.free else max(0, min(item_limit_micros, left_micros))
    kept = tuple(option for option in plan.options if _costs_at_most(option, limit))
    if not kept:
        prices = [option.price_micros for option in plan.options if _costs_at_most(option, item_limit_micros)]
        lacks = None if tool.card.free else min((price for price in prices if price is not None), default=None)
        return _passed(tool, _too_dear(tool, plan, item_limit_micros, left_micros), lacks_micros=lacks)
    return Choice(tool, plan.model_copy(update={"options": kept}))


def _costs_at_most(option: Option, limit_micros: int) -> bool:
    return option.price_micros is not None and option.price_micros <= limit_micros


def _too_dear(tool: Tool, plan: Plan, item_limit_micros: int, left_micros: int) -> str:
    prices = [option.price_micros for option in plan.options if option.price_micros is not None]
    if not prices:
        return "It could not say what this would cost."
    if tool.card.free:
        return "It is listed as free but asked for money."
    cost = f"It would cost {dollars(min(prices))}"
    if item_limit_micros <= 0:
        return f"{cost}, and the goal allows no money for one item."
    if left_micros <= 0:
        return f"{cost}, and there is no money left."
    if item_limit_micros <= left_micros:
        return f"{cost}, which is more than the {dollars(item_limit_micros)} allowed for one item."
    return f"{cost}, which is more than the {dollars(left_micros)} that is left."
