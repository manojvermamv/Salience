"""Panic control: stop everything in a workspace at once, and say in plain words what is still going on.

Real-world panic is "something is running or spending and I don't know what, or how to stop it".
`stop_all` is the one owner action for that; `status` is the one plain answer, read the same way by
the owner and by reviewers.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from salience.base import tries
from salience.base.budgets import BudgetPort
from salience.base.channel import for_cycle
from salience.base.contracts import TERMINAL_STATES, Actor, Approval, Cycle, CycleState, Goal, GoalSpec, Stage
from salience.base.control import (
    FINISHED,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlPlane,
    ControlPublicationRun,
)
from salience.base.cycle_words import REPLIES_NOT_DROPPED, plain_sentence, replies_being_sent, waiting_sentence
from salience.base.open_work import OpenRun, OpenWork, StoresOpenWork
from salience.base.orchestrator import Orchestrator
from salience.base.post_words import verdict
from salience.base.permissions import ended_sentence
from salience.base.posting_port import LivePost, PostingPort
from salience.base.steps.core import stage_job_id
from salience.base.steps.runs import ASK_AGAIN_AFTER
from salience.base.store import BaseStore, Notification
from salience.base.videos import about
from salience.shared.clock import utcnow
from salience.shared.wording import dollars
from salience.studio.production import Take
from salience.studio.store import StudioStore
from salience.told import NotAllowed, NotFound, Refused, kind_and_place, words_of

logger = logging.getLogger("salience.base.panic")

NO_GOALS_SENTENCE = "This workspace has no goals. Check the workspace id."
STOPPED_ALL_KIND = "stopped_all"
# How long the status tells of a stopped cycle what it has cost. What still goes on is told for as long as it does.
TOLD_FOR = timedelta(hours=24)
_ROUNDS = 5  # in which everything is stopped, when more is ordered meanwhile
BUDGETS_NOT_CLOSED = "The budgets of what was stopped could not be closed yet; the runner will close them."
NOT_DELIVERED_FOR = timedelta(days=30)
NOTIFICATION_NOT_SAVED = "The notification about this stop could not be saved."
AUTOMATED_WAIT = "Waiting for the automated reviewer."
ANSWER_IN = "An answer came in; it moves on at its next step."

MOST_LIVE_POSTS = 10  # that a status lists. All of what is on its way or not known is always listed
OPEN_WORK_NOT_READ = "What still goes on could not be read, so some of it may."
POSTS_NOT_READ = "The posts could not be read, so some of them may still be on their way."

_UNFINISHED: frozenset[CycleState] = frozenset({"running", "waiting", "held"})
_DOING: dict[Stage, str] = {
    "research": "Researching.",
    "evidence_gate": "Asking for the research claims to be checked.",
    "brief": "Writing the brief.",
    "create_gate": "Asking for the go-ahead to make the video.",
    "creative": "Making the video.",
    "publish_gate": "Asking for the go-ahead to publish.",
    "publication": "Publishing.",
}
_PLANNING = "Planning the video."


class UnknownWorkspace(NotFound):
    """No goal of the base belongs to this workspace id. Its `message` is safe to show to a person.

    A mistyped id (a program or goal id pasted instead) must never read as "all quiet".
    """

    def __init__(self) -> None:
        super().__init__(NO_GOALS_SENTENCE)
        self.message = NO_GOALS_SENTENCE


@dataclass(frozen=True)
class Work:
    """One piece of work and what a stop did to it.

    `stopped`: whoever did it has confirmed that nothing of it goes on. `asked`: it was only just asked to stop, and has
    not answered yet. `cannot_stop`: it goes on, or nobody knows. Both may still cost this much. `already_out`: it can be
    seen by others, and no stop takes it down.
    """

    what: str
    state: Literal["stopped", "asked", "cannot_stop", "already_out"]
    may_cost_micros: int
    address: str | None
    says: str


@dataclass(frozen=True)
class StopAllResult:
    goals_stopped: int
    cycles_stopped: int
    failures: list[str]  # plain sentences, never ids
    work: list[Work] = field(default_factory=list)
    permissions_ended: str = ""  # what was allowed ahead of time and is no longer, as a sentence


@dataclass(frozen=True)
class WorkingCycle:
    cycle_id: str
    goal_niche: str
    stage: Stage
    state: CycleState
    sentence: str
    spent_micros: int | None


@dataclass(frozen=True)
class WorkspaceStatus:
    counts: dict[str, int]
    working: list[WorkingCycle]
    spent_today_micros: int
    waiting_on_person: int
    all_quiet: bool
    posts: list[LivePost] = field(default_factory=list)  # on their way, there or not known; no stop takes one down
    posts_note: str | None = None  # what of them is not listed
    held_by_cause: dict[str, int] = field(default_factory=dict)  # `needs_owner` is what waits for you
    work: list[Work] = field(default_factory=list)  # of stopped cycles: what goes on, is out, or has cost something
    undelivered: int = 0  # notifications of the last 30 days that have not reached the owner, though it was tried
    undelivered_says: str = ""


def _not_delivered(notifications: list[Notification]) -> str:
    """What the owner has to know of notifications that did not arrive."""
    count = len(notifications)
    if not count:
        return ""
    has = "1 notification has" if count == 1 else f"{count} notifications have"
    waits = sum(one.next_try_at is not None for one in notifications)
    if waits == count:
        next_ = "It is tried again by itself." if count == 1 else "They are tried again by themselves."
    elif waits:
        next_ = f"{waits} of them {'is' if waits == 1 else 'are'} tried again; the others were given up after five days."
    else:
        next_ = "It was tried for five days and given up." if count == 1 else "They were tried for five days and given up."
    return f"{has} not reached you. {next_} Read {'it' if count == 1 else 'them'} with `content base notifications`."


def _step_sentence(spec: GoalSpec, stage: Stage, cycle: Cycle) -> str:
    """What a cycle does at a stage. The brief stage writes in a moment, and then a run plans the video."""
    is_planning = stage == "brief" and (cycle.data.get("plan_job_id") or cycle.data.get("run_key"))
    return about(spec, _PLANNING if is_planning else _DOING[stage])


def _ago(age: timedelta) -> str:
    """How long ago, in whole minutes; "just now" under a minute."""
    minutes = int(age.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes >= 24 * 60:
        days = minutes // (24 * 60)
        return f"{days} {'day' if days == 1 else 'days'} ago"
    return f"{minutes} {'minute' if minutes == 1 else 'minutes'} ago"


def _tried_again(at: datetime, now: datetime) -> str:
    minutes = max(0, int((at - now).total_seconds() + 59) // 60)
    if minutes < 1:
        return "It is tried again now."
    return f"It is tried again by itself in {minutes} {'minute' if minutes == 1 else 'minutes'}."


_PARTS = {"shot": "a shot", "line": "a line", "music": "the music"}


def _open_take(whose: str, take: Take) -> Work:
    knows = (
        "Nobody knows whether it was done."
        if take.state == "unknown"
        else f"{take.tool_name} has it, and it cannot be stopped from here."
    )
    what = f"{whose}: {_PARTS.get(take.part.split(':')[0], 'a part')} by {take.tool_name}"
    most = f"It may still cost up to {dollars(take.price_micros)}."
    return Work(what, "cannot_stop", take.price_micros, None, f"{what}. {knows} {most}")


def _of_post(post: LivePost) -> Work:
    command = f" `{post.what_to_do}`" if post.what_to_do else ""
    if post.state == "live":
        return Work(
            f"“{post.title}” on {post.place}", "already_out", 0, post.address,
            f"{post.sentence} To take it down:{command}",
        )
    says = f"{post.sentence} For that:{command}" if command else post.sentence
    return Work(f"“{post.title}” for {post.place}", "cannot_stop", 0, post.address, says)


def error_text(error: Exception) -> str:
    """Why something failed, for a person. The error's own words are in the log."""
    if isinstance(error, KeyError):
        return "a record it needs was not found"
    if tries.is_outage(error):
        return "the database or the program that runs the steps could not be reached"
    return words_of(error) or "there was an error inside this system"


class PanicService:
    def __init__(
        self,
        *,
        store: BaseStore,
        orchestrator: Orchestrator,
        control: ControlPlane,
        budgets: BudgetPort,
        videos: StudioStore | None = None,
        posting: PostingPort | None = None,
        open_work: OpenWork | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._control = control
        self._budgets = budgets
        self._videos = videos
        self._posting = posting
        self._open_work = open_work or StoresOpenWork(store, control, videos)
        self._clock = clock

    def now(self) -> datetime:
        return self._clock()

    async def stop_all(self, workspace_id: str, actor: Actor, reason: str) -> StopAllResult:
        """Stop every goal in the workspace, then end every unfinished cycle. A second call stops nothing more; it
        only asks again the runs that could not be asked to stop.

        Every goal is stopped before any cycle is ended: ending waits for a cycle's in-flight step, and
        meanwhile no other goal may keep starting work. Each goal is handled on its own, so one failure
        never leaves the rest running. Raises UnknownWorkspace when the workspace has no goals.
        """
        if actor.kind != "owner":
            raise NotAllowed("Only the owner can do this.")
        reason = reason.strip()
        if not reason:
            raise Refused("Say why everything is being stopped.")
        goals, pressed_at = await self._goals(workspace_id), self._clock()
        line = plain_sentence(f"{actor.called} stopped everything in this workspace", reason)
        errors: dict[str, Exception] = {}
        goals_stopped = 0
        ended_gates: set[str] = set()
        at_work = await self._at_work(goals)
        for goal in goals:
            if goal.stopped:
                continue
            try:
                stopped = await self._orchestrator.stop_goal(goal.goal_id, actor, line=line)
            except Exception as error:
                logger.error("Stopping goal %s failed: %s", goal.goal_id, kind_and_place(error))
                errors[goal.goal_id] = error
                continue
            goals_stopped += 1
            ended_gates.update(stopped.ended_permissions)
        cycles_stopped = 0
        for goal in goals:
            ended, end_error = await self._end_cycles(goal, actor, line, at_work, pressed_at)
            cycles_stopped += ended
            if end_error is not None:
                errors.setdefault(goal.goal_id, end_error)
        await self._stop_left_over_runs(workspace_id)
        replies_left = await self._drop_replies(workspace_id)
        failures = [
            plain_sentence("One goal could not be stopped", error_text(errors[g.goal_id]))
            for g in goals
            if g.goal_id in errors
        ]
        if replies_left:
            failures.append(replies_left)
        try:
            # Closed now rather than on the next tick, so a stopped cycle's budget refuses reservations at once.
            await self._budgets.close_finished()
        except Exception:
            logger.exception("Closing the stopped cycles' budgets in workspace %s failed", workspace_id)
            failures.append(BUDGETS_NOT_CLOSED)
        if goals_stopped or cycles_stopped:
            summary = plain_sentence(f"Everything in this workspace was stopped by {actor.label}", reason)
            try:
                await self._store.add_notification(workspace_id, STOPPED_ALL_KIND, summary)
            except Exception:
                logger.exception("Saving the stop-all notification for workspace %s failed", workspace_id)
                failures.append(NOTIFICATION_NOT_SAVED)
        work = await self._work(workspace_id, goals, self._clock(), stopped_now=at_work)
        return StopAllResult(
            goals_stopped=goals_stopped,
            cycles_stopped=cycles_stopped,
            failures=failures,
            work=work,
            permissions_ended=ended_sentence(sorted(ended_gates)),
        )

    async def _drop_replies(self, workspace_id: str) -> str:
        """What of them may still go out; empty when nothing. Also of goals that were stopped before, since the owner can
        answer comments under their posts."""
        if self._posting is None:
            return ""
        try:
            return replies_being_sent(await self._posting.drop_replies(workspace_id))
        except Exception as error:
            logger.error("Dropping the replies of workspace %s failed: %s", workspace_id, kind_and_place(error))
            return REPLIES_NOT_DROPPED

    async def stop_everything(self, actor: Actor, reason: str) -> StopAllResult:
        """Stop all workspaces of this installation. One that fails keeps none of the others going, and where there is
        nothing to stop that is no mistake."""
        if actor.kind != "owner":
            raise NotAllowed("Only the owner can do this.")
        if not reason.strip():
            raise Refused("Say why everything is being stopped.")
        done: list[StopAllResult] = []
        failures: dict[str, list[str]] = {}
        work: dict[str, list[Work]] = {}
        left = await self._store.workspaces_with_goals()
        # Somebody can order a video while this goes on. So it is looked again until nothing is left, but not for ever.
        for _ in range(_ROUNDS):
            for workspace_id in left:
                try:
                    one = await self.stop_all(workspace_id, actor, reason)
                except Exception as error:
                    logger.error("Stopping workspace %s failed: %s", workspace_id, kind_and_place(error))
                    failures[workspace_id] = [plain_sentence("One workspace could not be stopped", error_text(error))]
                    continue
                done.append(one)
                failures[workspace_id] = one.failures
                # What was stopped before stays told. All else is told as it is now.
                stopped = [told for told in work.get(workspace_id, []) if told.state == "stopped"]
                work[workspace_id] = [*stopped, *one.work]
            try:
                left = await self._store.workspaces_going_on()
            except Exception as error:
                # What was stopped is stopped, and is told all the same.
                logger.error("Looking what still goes on failed: %s", kind_and_place(error))
                failures[""] = [plain_sentence("It could not be looked whether anything new came meanwhile", error_text(error))]
                left = []
            if not left:
                break
        came = await self._came_meanwhile([one for one in left if not failures.get(one)])
        return StopAllResult(
            goals_stopped=sum(one.goals_stopped for one in done),
            cycles_stopped=sum(one.cycles_stopped for one in done),
            failures=[*(says for told in failures.values() for says in told), *([came] if came else [])],
            work=[told for some in work.values() for told in some],
            permissions_ended=" ".join(dict.fromkeys(one.permissions_ended for one in done if one.permissions_ended)),
        )

    async def _came_meanwhile(self, workspaces: list[str]) -> str:
        """What was ordered faster than it could be stopped, as a sentence; empty when there is nothing."""
        if not workspaces:
            return ""
        goals = [goal for one in workspaces for goal in await self._store.list_goals(one) if not goal.stopped]
        count, made = len(goals), {"either" if one.spec.channel else "text" if one.spec.text else "video" for one in goals}
        what = "video or text" if len(made) > 1 or made == {"either"} else (made or {"video"}).pop()
        some = f"1 {what} was" if count == 1 else f"{count or 'Some'} {what.replace(' or', 's or')}s were"
        goes = "goes" if count == 1 else "go"
        return f"{some} ordered while everything was being stopped, and still {goes} on. Stop everything once more."

    async def _stop_left_over_runs(self, workspace_id: str) -> None:
        """Ask runs to stop whose cycle was over before, and not by a stop. What does not hear is told as open work."""
        try:
            for run in await self._open_work.runs(workspace_id):
                await self._orchestrator.stop_left_over(run.cycle_id, run.stage, run.job_id)
        except Exception:
            logger.exception("Stopping the runs that are left over in workspace %s failed", workspace_id)

    async def _goals(self, workspace_id: str) -> list[Goal]:
        goals = await self._store.list_goals(workspace_id)
        if not goals:
            raise UnknownWorkspace()
        return goals

    async def _at_work(self, goals: list[Goal]) -> set[str]:
        """The unfinished cycles before anything is stopped. A tick may end one before this stop comes to it, and it
        counts all the same."""
        found: set[str] = set()
        for goal in goals:
            try:
                cycles = await self._store.list_cycles(goal.goal_id)
            except Exception:
                # Only the count suffers. The stop must go on.
                logger.exception("Listing the cycles of goal %s failed", goal.goal_id)
                continue
            found.update(cycle.cycle_id for cycle in cycles if cycle.state in _UNFINISHED)
        return found

    async def _end_cycles(
        self, goal: Goal, actor: Actor, line: str, at_work: set[str], pressed_at: datetime
    ) -> tuple[int, Exception | None]:
        """End the goal's unfinished cycles, even if stopping the goal failed, and ask again the runs of stopped
        cycles that could not be asked before.

        Returns (cycles moved to stopped, the first error or None).
        """
        first_error: Exception | None = None
        try:
            cycles = await self._store.list_cycles(goal.goal_id)
        except Exception as error:
            logger.error("Listing the cycles of goal %s failed: %s", goal.goal_id, kind_and_place(error))
            return 0, error
        ended = 0
        for cycle in cycles:
            unfinished = cycle.state in _UNFINISHED
            if not unfinished and not self._orchestrator.may_be_asked_again(cycle):
                ended += cycle.cycle_id in at_work and cycle.state == "stopped"
                continue
            try:
                after = await self._orchestrator.end(
                    cycle.cycle_id, actor, summary=line, notify=False, pressed_at=pressed_at
                )
            except Exception as error:
                logger.error("Ending cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
                first_error = first_error or error
                continue
            if (unfinished or cycle.cycle_id in at_work) and after.state == "stopped":
                ended += 1
        return ended, first_error

    async def status(self, workspace_id: str) -> WorkspaceStatus:
        """Counts by cycle state, what is still doing work (in plain words), spend today, and who is waited on.

        Raises UnknownWorkspace when the workspace has no goals, so a wrong id never reads as quiet.
        """
        goals = await self._goals(workspace_id)
        now = self._clock()
        pending = {a.approval_id: a for a in await self._store.list_approvals("pending")}
        counts: dict[str, int] = {}
        held_by_cause: dict[str, int] = {}
        working: list[WorkingCycle] = []
        cycle_ids: set[str] = set()
        for goal in goals:
            for cycle in await self._store.list_cycles(goal.goal_id):
                cycle_ids.add(cycle.cycle_id)
                counts[cycle.state] = counts.get(cycle.state, 0) + 1
                if cycle.state == "held":
                    cause = cycle.hold_cause or "needs_owner"  # one that older code held has none
                    held_by_cause[cause] = held_by_cause.get(cause, 0) + 1
                sentence = await self.doing(goal, cycle, pending, now)
                if sentence is None:
                    continue
                working.append(
                    WorkingCycle(
                        cycle_id=cycle.cycle_id,
                        goal_niche=for_cycle(goal, cycle).spec.niche,
                        stage=cycle.stage,
                        state=cycle.state,
                        sentence=sentence,
                        spent_micros=await self._spent(cycle.cycle_id),
                    )
                )
        waiting_on_person = sum(
            1 for a in pending.values() if a.approver_kind == "person" and a.cycle_id in cycle_ids
        )
        posts, note = await self._posts(workspace_id)
        work = await self._work(workspace_id, goals, now)
        undelivered = [
            one
            for one in await self._store.list_notifications(undelivered_only=True)
            if one.workspace_id == workspace_id and one.attempts and now - one.created_at <= NOT_DELIVERED_FOR
        ]
        start_of_today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return WorkspaceStatus(
            counts=counts,
            working=working,
            spent_today_micros=await self._budgets.workspace_spend(workspace_id, since=start_of_today),
            waiting_on_person=waiting_on_person,
            all_quiet=not working and note != POSTS_NOT_READ and all(one.state not in ("asked", "cannot_stop") for one in work),
            posts=posts,
            posts_note=note,
            held_by_cause=held_by_cause,
            work=work,
            undelivered=len(undelivered),
            undelivered_says=_not_delivered(undelivered),
        )

    async def _work(
        self, workspace_id: str, goals: list[Goal], now: datetime, stopped_now: set[str] | None = None
    ) -> list[Work]:
        """What still goes on or has got out, for each piece of work, of cycles that are over in whatever way. What goes
        on comes first. With `stopped_now`, the cycles that a stop has just ended are told too when nothing is left of
        them. Never raises."""
        found: list[Work] = []
        try:
            runs = {run.cycle_id: run for run in await self._open_work.runs(workspace_id)}
            takes = await self._open_work.takes(workspace_id)
        except Exception:
            logger.exception("Reading the open work of workspace %s failed", workspace_id)
            runs, takes = {}, []
            found.append(Work("open work", "cannot_stop", 0, None, OPEN_WORK_NOT_READ))
        told: set[str] = set()
        for goal in goals:
            try:
                cycles = await self._store.list_cycles(goal.goal_id)
            except Exception:
                logger.exception("Listing the cycles of goal %s failed", goal.goal_id)
                says = f"“{goal.spec.niche}”: What it does could not be read, so some of it may still go on."
                found.append(Work(f"“{goal.spec.niche}”", "cannot_stop", 0, None, says))
                continue
            for cycle in cycles:
                if cycle.state not in TERMINAL_STATES:
                    told.add(cycle.cycle_id)  # what it does is told as work of its own
                    continue
                mine, spec = [one.take for one in takes if one.cycle_id == cycle.cycle_id], for_cycle(goal, cycle).spec
                left = [
                    *await self._run_left(spec, cycle, now, runs.get(cycle.cycle_id)),
                    *(_open_take(f"“{spec.niche}”", take) for take in mine),
                ]
                told.add(cycle.cycle_id)
                found += left or await self._how_it_stopped(spec.niche, cycle, now, stopped_now)
        found += [_open_take("A video of no goal", one.take) for one in takes if one.cycle_id not in told]
        posts, note = await self._posts(workspace_id)
        if note == POSTS_NOT_READ:
            found.append(Work("posts", "cannot_stop", 0, None, POSTS_NOT_READ))
        found += [_of_post(post) for post in posts]
        order = ("cannot_stop", "asked", "already_out", "stopped")
        return sorted(found, key=lambda one: order.index(one.state))

    async def _run_left(self, spec: GoalSpec, cycle: Cycle, now: datetime, run: OpenRun | None) -> list[Work]:
        """The run of a cycle that is over, as long as it has not confirmed its end."""
        stopping = await self._stop_request(cycle, now) if cycle.state == "stopped" else None
        if stopping is None and run is None:
            return []
        state: Literal["asked", "cannot_stop"] = "cannot_stop"
        if stopping is not None:
            stage, asked = stopping
            asks = f"{asked}. It has not said yet that it stopped."
            asked_at = cycle.data.get("halt_requested_at")
            if asked_at is not None and now - datetime.fromisoformat(asked_at) > ASK_AGAIN_AFTER:
                asks = f"{asks} Stop it again to have it looked for."
            elif asked_at is not None and not cycle.data.get("halt_failed") and not cycle.data.get("run_key"):
                state = "asked"
        else:
            assert run is not None
            stage, asks = run.stage, "this goes on although it was to be over. Stop everything to have it stopped."
            left_asked = cycle.data.get("left_over_asked", {}).get(run.job_id)
            if left_asked is not None:
                age = now - datetime.fromisoformat(left_asked)
                asks = f"asked to stop {_ago(age)}. It has not said yet that it stopped."
                if age <= ASK_AGAIN_AFTER:
                    state = "asked"
                else:
                    asks = f"{asks} Stop it again to have it looked for."
        doing = _step_sentence(spec, stage, cycle).rstrip(".")
        may_cost = await self._older_run_may_cost(cycle, stage)
        costs = f" It may still cost up to {dollars(may_cost)}." if may_cost else ""
        what = f"“{spec.niche}”: {doing.lower()}"
        return [Work(what, state, may_cost, None, f"“{spec.niche}”: {doing}; {asks}{costs}")]

    async def _how_it_stopped(
        self, niche: str, cycle: Cycle, now: datetime, stopped_now: set[str] | None
    ) -> list[Work]:
        """That nothing is left of a stopped cycle, and what it has cost: right after the stop, and for a day after it
        when it has cost something."""
        if cycle.state != "stopped" or not (
            self._is_new(cycle, now) if stopped_now is None else cycle.cycle_id in stopped_now
        ):
            return []
        try:
            cost = sum(take.charged_micros or 0 for take in await self._paid_takes(cycle))
        except Exception:
            logger.exception("Reading the paid work of cycle %s failed", cycle.cycle_id)
            says = f"“{niche}”: What its paid work has cost could not be read."
            return [Work(f"“{niche}”", "cannot_stop", 0, None, says)]
        if not cost and stopped_now is None:
            return []
        has_cost = f" It has cost {dollars(cost)}." if cost else ""
        return [Work(f"“{niche}”", "stopped", 0, None, f"“{niche}” was stopped.{has_cost}")]

    @staticmethod
    def _is_new(cycle: Cycle, now: datetime) -> bool:
        stopped_at = cycle.data.get("stopped_at")
        return stopped_at is not None and now - datetime.fromisoformat(stopped_at) <= TOLD_FOR

    async def _paid_takes(self, cycle: Cycle) -> list[Take]:
        production_id = cycle.data.get("production_id")
        if self._videos is None or production_id is None or "cycle_budget_id" not in cycle.data:
            return []
        return [take for take in await self._videos.takes(production_id) if take.paid]

    async def _older_run_may_cost(self, cycle: Cycle, stage: Stage) -> int:
        """What the older creative step may still spend: all that is left of its cycle's budget. A video's run begins
        nothing more once it was asked to stop, and its paid jobs are told one by one."""
        if stage != "creative" or "production_id" in cycle.data:
            return 0
        try:
            spend = await self._budgets.cycle_spend(cycle.cycle_id)
        except Exception:
            logger.exception("Reading the spend of cycle %s failed", cycle.cycle_id)
            return 0
        return max(0, spend.limit_micros - spend.committed_micros) if spend is not None else 0

    async def _posts(self, workspace_id: str) -> tuple[list[LivePost], str | None]:
        if self._posting is None:
            return [], None
        try:
            posts = await self._posting.after_stop(workspace_id)
        except Exception:
            # The status is asked for when something is wrong, so it has to come all the same.
            logger.exception("Reading the posts of workspace %s failed", workspace_id)
            return [], POSTS_NOT_READ
        live = [post for post in posts if post.state == "live"]
        listed = [post for post in posts if post.state != "live"] + live[:MOST_LIVE_POSTS]
        more = len(posts) - len(listed)
        note = f"{more} more {'post is' if more == 1 else 'posts are'} live. `content base posts GOAL_ID` lists them."
        return listed, note if more else None

    async def doing(
        self, goal: Goal, cycle: Cycle, pending: dict[str, Approval], now: datetime
    ) -> str | None:
        """What the cycle is doing, as one sentence; None when it is finished and nothing of it still runs."""
        goal = for_cycle(goal, cycle)
        if cycle.state == "running" and "change" in cycle.data:
            return about(goal.spec, "Changing the video.")
        if cycle.state == "running":
            said = await self._said_of_the_video(cycle) or await self._said_of_the_posts(goal, cycle)
            return said or _step_sentence(goal.spec, cycle.stage, cycle)
        if cycle.state == "waiting":
            approval = pending.get(cycle.pending_approval_id or "")
            if approval is None:
                return ANSWER_IN
            return waiting_sentence(approval) if approval.approver_kind == "person" else AUTOMATED_WAIT
        if cycle.state == "held":
            held = plain_sentence("Held", cycle.data.get("held_reason"))
            stopping = await self._stop_request(cycle, now)
            if stopping is not None:
                return f"{held.rstrip('.')}; {stopping[1]}."
            if cycle.hold_cause == "passing" and cycle.retry_at is not None:
                return f"{held} {_tried_again(cycle.retry_at, now)}"
            return held
        if cycle.state == "stopped":
            stopping = await self._stop_request(cycle, now)
            return f"{_step_sentence(goal.spec, stopping[0], cycle).rstrip('.')}; {stopping[1]}." if stopping else None
        return None

    async def _said_of_the_video(self, cycle: Cycle) -> str | None:
        """What a video's run says that it is doing now, such as "Making shot 2 of 4: looking at clip 3."; None when
        it has said nothing since it was started."""
        production_id, started = cycle.data.get("production_id"), cycle.data.get("stage_started_at")
        if self._videos is None or not production_id or not started or stage_job_id(cycle.stage, cycle.data) is None:
            return None
        try:
            video = await self._videos.get(production_id)
        except Exception:
            # The status is asked for when something is wrong, so it has to come all the same.
            logger.exception("Reading what is done with the video of cycle %s failed", cycle.cycle_id)
            return None
        if video.progress_at is None or video.progress_at < datetime.fromisoformat(started):
            return None
        return video.doing or None

    async def _said_of_the_posts(self, goal: Goal, cycle: Cycle) -> str | None:
        """Which posts are waited for, and until when; None when none is planned yet."""
        if self._posting is None or cycle.stage != "publication" or "post_ids" not in cycle.data:
            return None
        try:
            return verdict(await self._posting.standing(goal, cycle.cycle_id)).sentence
        except Exception:
            logger.exception("Reading the posts of cycle %s failed", cycle.cycle_id)
            return None

    async def _stop_request(self, cycle: Cycle, now: datetime) -> tuple[Stage, str] | None:
        """The stage and a phrase such as "asked to stop 2 minutes ago", for a run asked to stop that has not ended yet,
        however long ago that was; None otherwise."""
        if cycle.data.get("run_key"):
            return await self._lost_run(cycle)
        asked_at = cycle.data.get("halt_requested_at")
        stage = cycle.data.get("halted_stage")
        if not asked_at or stage not in ("research", "brief", "creative", "publication"):
            return None
        age = now - datetime.fromisoformat(asked_at)
        if not await self._still_running(stage, stage_job_id(stage, cycle.data)):
            return None
        asked = "asking it to stop failed" if cycle.data.get("halt_failed") else "asked to stop"
        return stage, f"{asked} {_ago(age)}"

    async def _lost_run(self, cycle: Cycle) -> tuple[Stage, str] | None:
        """A run that was started when the cycle could not save its id. It is looked up by its key."""
        try:
            run = await self._control.find_video(cycle.data["run_key"])
        except Exception:
            logger.exception("Looking for a run of cycle %s failed", cycle.cycle_id)
            return cycle.stage, "it is not known whether its run still goes on"
        if run is None or run.state in FINISHED:
            return None
        if run.state == "stopping":
            return cycle.stage, "asked to stop"
        if cycle.state == "held":
            return cycle.stage, "resume it to go on with the run that it ordered"
        return cycle.stage, "it was not asked to stop yet, so stop it again"

    async def _still_running(self, stage: Stage, job_id: str | None) -> bool:
        if not job_id:
            return False
        run: ControlIntelligenceRun | ControlCreativeRun | ControlPublicationRun | None
        try:
            if stage == "research":
                run = await self._control.get_intelligence(job_id)
            elif stage in ("brief", "creative"):
                run = await self._control.get_creative(job_id)
            else:
                run = await self._control.get_publication(job_id)
        except Exception:
            # Never report quiet while unsure: a run whose state cannot be read counts as still running.
            logger.exception("Reading the %s run %s failed", stage, job_id)
            return True
        return run is not None and run.state not in FINISHED

    async def _spent(self, cycle_id: str) -> int | None:
        """What the cycle's own budget has committed, or None when it has none (or the read failed)."""
        try:
            spend = await self._budgets.cycle_spend(cycle_id)
        except Exception:
            logger.exception("Reading the spend of cycle %s failed", cycle_id)
            return None
        return spend.committed_micros if spend is not None else None
