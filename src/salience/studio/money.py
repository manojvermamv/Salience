"""What a take may cost and what it did cost.

The highest price is held before a paid tool is started, and the real charge replaces it when the take ends. So money
that may be gone is never offered twice, whatever breaks in between. All amounts are millionths of a US dollar.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Protocol

from salience.studio.production import Take
from salience.studio.router import _dollars

NO_BUDGET = "This video has no money of its own, so only free tools can be used."
CLOSED = "This video's budget is closed, so nothing more can be paid for."
NOT_APPROVED = "No money was approved for this video, so only free tools can be used."
RUN_IS_OVER = "The run that wanted this has been stopped, so it begins nothing more."
PAYS_NO_MORE = "It costs money, and nothing more is paid for until the shots that could not be made are settled."
DRY_RUN = "This goal may spend nothing, so no tool that costs money is used."


class NotEnoughLeft(Exception):
    """A paid take cannot be started: there is no money for it, or its run may not spend any. `str()` is a sentence
    for a person."""


class OthersMissing(NotEnoughLeft):
    """Another shot of the run could not be made, so the video may never be finished, and nothing more is paid for."""


class TakeMoney(Protocol):
    """The cost ledger's side of one step of a paid take.

    The store calls it inside the step's own transaction, so a take and its money cannot disagree.
    """

    def left(self, budget_id: str) -> int | None:
        """What a budget can still hold, or None when it is closed or not there."""
        ...

    def hold(self, take: Take, micros: int) -> None:
        """Hold the most a take can cost, before it is started. Raises NotEnoughLeft, and then holds nothing: when too
        little is left, and when the run that wants it is over or a dry run."""
        ...

    def settle(self, take: Take, charged: int | None) -> Take:
        """The take with its charge, which replaces the hold. None: the service did not say, so the held price counts.

        A charge above the hold is an overage. The ledger then counts the hold as well as the charge.
        """
        ...

    def keep_unknown(self, take: Take) -> None:
        """Note that nobody knows whether the take ran. What is held stays held."""
        ...

    def give_back(self, take: Take) -> Take:
        """The take with no charge, and its hold let go: it certainly did not run."""
        ...


def with_charge(take: Take, micros: int | None) -> Take:
    """The take with what it cost: the held price, as an estimate, when the service did not say."""
    if micros is None:
        return take.model_copy(update={"charged_micros": take.price_micros, "charge_is_estimate": take.paid})
    return take.model_copy(update={"charged_micros": micros, "charge_is_estimate": False})


def require_left(micros: int, left: int | None) -> None:
    """Refuse to hold more than is left."""
    if left is None:
        raise NotEnoughLeft(CLOSED)
    if micros > left:
        raise NotEnoughLeft(
            f"This could cost up to {_dollars(micros)}, but only {_dollars(left)} of this video's money is left."
        )


def require_going(*, is_over: bool, is_dry: bool) -> None:
    """Refuse to pay for a run that has ended, or that was never to have any effect outside."""
    if is_over:
        raise NotEnoughLeft(RUN_IS_OVER)
    if is_dry:
        raise NotEnoughLeft(DRY_RUN)


def require_nobody_missing(part: str, given_up: Iterable[str]) -> None:
    """Refuse to pay for one part when another one could not be made. What it needs itself is another matter."""
    if any(other != part for other in given_up):
        raise OthersMissing(PAYS_NO_MORE)


def require_approved(micros: int, takes: Iterable[Take], most_micros: int) -> None:
    """Refuse what could bring all takes of a video above the most that somebody said yes to."""
    if most_micros <= 0:
        raise NotEnoughLeft(NOT_APPROVED)
    left = max(0, most_micros - spent_micros(takes))
    if micros > left:
        raise NotEnoughLeft(
            f"This could cost up to {_dollars(micros)}, but only {_dollars(left)} is left of the "
            f"{_dollars(most_micros)} that was approved for this video."
        )


def spent_micros(takes: Iterable[Take]) -> int:
    """What takes have cost. One that has not ended, or whose outcome is unknown, counts at its held price."""
    return sum(take.price_micros if take.charged_micros is None else take.charged_micros for take in takes)


class InMemoryTakeMoney:
    """Budgets by id, counted as the cost ledger counts them. A budget in `closed` holds nothing new."""

    def __init__(self, limits: Mapping[str, int] | None = None) -> None:
        self.limits = dict(limits or {})
        self.closed: set[str] = set()
        self.over_runs: set[str] = set()  # by the id of their job, as `Take.run_job_id`
        self.dry_runs: set[str] = set()
        self._held: dict[str, tuple[str, int]] = {}  # by take: its budget and what is held against it
        self._charged: dict[str, tuple[str, int]] = {}

    def committed(self, budget_id: str) -> int:
        amounts = (*self._held.values(), *self._charged.values())
        return sum(micros for budget, micros in amounts if budget == budget_id)

    def left(self, budget_id: str) -> int | None:
        if budget_id in self.closed or budget_id not in self.limits:
            return None
        return max(0, self.limits[budget_id] - self.committed(budget_id))

    def hold(self, take: Take, micros: int) -> None:
        if take.budget_id is None:
            raise NotEnoughLeft(NO_BUDGET)
        require_going(is_over=take.run_job_id in self.over_runs, is_dry=take.run_job_id in self.dry_runs)
        require_left(micros, self.left(take.budget_id))
        self._held[take.take_id] = (take.budget_id, micros)

    def settle(self, take: Take, charged: int | None) -> Take:
        settled = with_charge(take, charged)
        budget_id, held = self._held[take.take_id]
        self._charged[take.take_id] = (budget_id, settled.charged_micros or 0)
        if not settled.above_hold_micros:
            del self._held[take.take_id]
        return settled

    def keep_unknown(self, take: Take) -> None:
        pass

    def give_back(self, take: Take) -> Take:
        del self._held[take.take_id]
        return with_charge(take, 0)
