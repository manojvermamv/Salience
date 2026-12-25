"""What a cycle may pay: the budget of its own, and whose yes covers it."""

from dataclasses import replace

from salience.base import spending, videos
from salience.base.budgets import CycleBudget, GoalBudgetSetAside, GoalBudgetUnavailable, GoalBudgetUsedUp
from salience.base.contracts import Approval, Cycle, Goal, subject_digest
from salience.base.holds import Hold
from salience.base.payloads import CreateSubject, CycleData
from salience.base.permissions import BY_PERMISSION, Ahead, goal_digest
from salience.base.steps.core import Step, logger
from salience.base.steps.runs import Runs
from salience.intelligence.claims import checked_by_person
from salience.shared.types import Detail

GOAL_BUDGET_USED_UP = "The goal's budget is used up."
GOAL_BUDGET_SET_ASIDE = (
    "The goal's budget is set aside for others that draw on it and are not finished; "
    "see `content base status` and end one to free it."
)
GOAL_BUDGET_UNAVAILABLE = "This goal's budget is missing or closed."
NOT_AHEAD_ANY_MORE = "What was allowed ahead of time does not cover this any more, so a person is asked."
ALLOWED_OTHERWISE = (
    "The goal or its permissions were changed after this was allowed, so it is asked about again before anything is paid."
)


def covers(yes: Approval, subject: CreateSubject, data: CycleData) -> bool:
    """Whether what a yes was given to is what is asked about now."""
    if "production_id" in subject:
        return videos.was_allowed_before(yes.subject, subject, data)
    return yes.subject_sha256 == subject_digest(subject)


def create_subject(goal: Goal, data: CycleData) -> CreateSubject:
    most = goal.spec.max_cycle_spend_micros
    return CreateSubject(brief_id=data["brief_id"], dry_run=most == 0, max_cycle_spend_micros=most)


class Paying(Runs):
    async def _older_request(self, goal: Goal, cycle: Cycle, data: CycleData) -> CreateSubject | str:
        """What is asked before the older creative step, with the budget that it draws on; or why it has none."""
        create = create_subject(goal, data)
        if goal.spec.max_cycle_spend_micros > 0:
            # Open the cycle's budget first so whoever approves sees the exact ceiling it will run under.
            budget = await self._budget_or_why_not(goal, cycle.cycle_id)
            if isinstance(budget, str):
                return budget
            data["cycle_budget_id"] = budget.budget_id
            create["cycle_budget_id"] = budget.budget_id
            create["cycle_limit_micros"] = budget.limit_micros
        return create

    async def _ask_before_paying(self, cycle: Cycle, data: CycleData, most: int) -> Step:
        """Back to the create gate, because no yes covers what is about to be paid. Where one did before, it is asked at
        once. However else the cycle came here, its owner is told first."""
        plans = [one for one in await self._store.list_approvals(cycle_id=cycle.cycle_id) if one.gate == "create"]
        last = plans[-1] if plans and plans[-1].status == "approved" else None
        if last is not None and last.decided_by == BY_PERMISSION:
            return self._to(cycle, data, stage="create_gate", kind="asked_anew", summary=NOT_AHEAD_ANY_MORE)
        if last is not None and checked_by_person(last.decided_by):
            return self._to(cycle, data, stage="create_gate", kind="asked_anew", summary=ALLOWED_OTHERWISE)
        hold = Hold("needs_owner", spending.nobody_allowed(most))
        return self._held(replace(cycle, stage="create_gate"), data, hold)

    async def _spend_line(self, cycle: Cycle, data: CycleData) -> tuple[str, Detail | None]:
        """The "Spent $X of $Y." line from the ledger for a cycle with its own budget; empty when there is none.

        The line only informs, so a failed read leaves it out rather than holding the cycle.
        """
        if not data.get("cycle_budget_id"):
            return "", None
        try:
            spend = await self._budgets.cycle_spend(cycle.cycle_id)
        except Exception:
            logger.exception("Reading the spend of cycle %s failed; leaving it out of the timeline", cycle.cycle_id)
            return "", None
        if spend is None:
            return "", None
        line = f" Spent ${spend.committed_micros / 1e6:.2f} of ${spend.limit_micros / 1e6:.2f}."
        return line, {"spent_micros": spend.committed_micros, "limit_micros": spend.limit_micros}

    async def _ahead(self, goal: Goal, approval: Approval | None) -> Ahead | None:
        """The permission behind a yes that was given ahead of time, as it is at this moment."""
        if approval is None or approval.decided_by != BY_PERMISSION or self._permissions is None:
            return None
        permission = await self._permissions.behind(approval.approval_id)
        return None if permission is None else Ahead(permission, goal_digest(goal.own_spec), self._clock())

    async def _may_pay(self, goal: Goal, cycle: Cycle, subject: CreateSubject, data: CycleData) -> bool:
        """Whether a yes covers this now: one that a person gave to it, or what the owner allowed ahead of time, as long
        as that permission still stands."""
        requests = await self._store.list_approvals(cycle_id=cycle.cycle_id)
        newest = next((one for one in reversed(requests) if one.gate == "create"), None)
        yes = spending.yes_that_counts(requests, goal.terms, await self._ahead(goal, newest))
        return yes is not None and covers(yes, subject, data)

    async def _budget_or_why_not(self, goal: Goal, cycle_id: str) -> CycleBudget | str:
        """The cycle's budget, opened, or the sentence that the cycle is held with."""
        try:
            return await self._open_cycle_budget(goal, cycle_id)
        except GoalBudgetUnavailable:
            return GOAL_BUDGET_UNAVAILABLE
        except GoalBudgetSetAside:
            return GOAL_BUDGET_SET_ASIDE
        except GoalBudgetUsedUp:
            return GOAL_BUDGET_USED_UP

    async def _open_cycle_budget(self, goal: Goal, cycle_id: str) -> CycleBudget:
        """Open the cycle's budget; when nothing looks left, close finished cycles' budgets and retry once.

        Budgets otherwise close only on the next tick, so a sibling cycle that just finished (or was
        just ended) would still hold its whole limit. A missing or closed goal budget is not retried:
        closing cannot fix it.
        """
        try:
            return await self._budgets.open_cycle_budget(goal=goal, cycle_id=cycle_id)
        except GoalBudgetUnavailable:
            raise
        except GoalBudgetUsedUp:
            await self._budgets.close_finished()
            return await self._budgets.open_cycle_budget(goal=goal, cycle_id=cycle_id)
