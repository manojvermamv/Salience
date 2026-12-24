"""Panic control: stop everything in a workspace at once, and say in plain words what is still going on.

Real-world panic is "something is running or spending and I don't know what, or how to stop it".
`stop_all` is the one owner action for that; `status` is the one plain answer, read the same way by
the owner and by reviewers.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from salience.api.dependencies import (
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlPlane,
    ControlPublicationRun,
)
from salience.base.budgets import BudgetPort
from salience.base.contracts import Actor, Approval, Cycle, CycleState, Goal, Stage
from salience.base.orchestrator import (
    RUN_TERMINAL,
    Orchestrator,
    plain_sentence,
    stage_job_id,
    stop_not_sent,
    waiting_sentence,
)
from salience.base.post_words import verdict
from salience.base.posting import LivePost, PostingPort
from salience.base.store import BaseStore, NotFound, utcnow
from salience.studio.store import StudioStore

logger = logging.getLogger("salience.base.panic")

NO_GOALS_SENTENCE = "This workspace has no goals. Check the workspace id."
STOPPED_ALL_KIND = "stopped_all"
# A stop request older than this no longer shows in the status, even if its run never reported an end.
STOP_REQUEST_WINDOW = timedelta(hours=24)
BUDGETS_NOT_CLOSED = "The stopped cycles' budgets could not be closed yet; the runner will close them."
NOTIFICATION_NOT_SAVED = "The notification about this stop could not be saved."
AUTOMATED_WAIT = "Waiting for the automated reviewer."
ANSWER_IN = "An answer came in; this cycle moves on at its next step."

MOST_LIVE_POSTS = 10  # that a status lists. All of what is on its way or not known is always listed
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
class StopAllResult:
    goals_stopped: int
    cycles_stopped: int
    failures: list[str]  # plain sentences, never ids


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


def _step_sentence(stage: Stage, cycle: Cycle) -> str:
    """What a cycle does at a stage. The brief stage writes in a moment, and then a run plans the video."""
    is_planning = stage == "brief" and (cycle.data.get("plan_job_id") or cycle.data.get("run_key"))
    return _PLANNING if is_planning else _DOING[stage]


def _ago(age: timedelta) -> str:
    """How long ago, in whole minutes; "just now" under a minute."""
    minutes = int(age.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    return f"{minutes} {'minute' if minutes == 1 else 'minutes'} ago"


def _error_text(error: Exception) -> str:
    if isinstance(error, KeyError):
        # A KeyError's message is the missing key, usually an id.
        return "a record it needs was not found"
    return str(error) or type(error).__name__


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
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._control = control
        self._budgets = budgets
        self._videos = videos
        self._posting = posting
        self._clock = clock

    async def stop_all(self, workspace_id: str, actor: Actor, reason: str) -> StopAllResult:
        """Stop every goal in the workspace, then end every unfinished cycle. A second call stops nothing more; it
        only asks again the runs that could not be asked to stop.

        Every goal is stopped before any cycle is ended: ending waits for a cycle's in-flight step, and
        meanwhile no other goal may keep starting work. Each goal is handled on its own, so one failure
        never leaves the rest running. Raises UnknownWorkspace when the workspace has no goals.
        """
        if actor.kind != "owner":
            raise PermissionError("Only the owner can do this.")
        reason = reason.strip()
        if not reason:
            raise ValueError("Say why everything is being stopped.")
        goals = await self._goals(workspace_id)
        line = plain_sentence("The owner stopped everything in this workspace", reason)
        errors: dict[str, Exception] = {}
        goals_stopped = 0
        at_work = await self._at_work(goals)
        for goal in goals:
            if goal.stopped:
                continue
            try:
                await self._orchestrator.stop_goal(goal.goal_id, actor, line=line)
            except Exception as error:
                logger.exception("Stopping goal %s failed", goal.goal_id)
                errors[goal.goal_id] = error
                continue
            goals_stopped += 1
        cycles_stopped = 0
        for goal in goals:
            ended, end_error = await self._end_cycles(goal, actor, line, at_work)
            cycles_stopped += ended
            if end_error is not None:
                errors.setdefault(goal.goal_id, end_error)
        failures = [
            plain_sentence("One goal could not be stopped", _error_text(errors[g.goal_id]))
            for g in goals
            if g.goal_id in errors
        ]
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
        return StopAllResult(goals_stopped=goals_stopped, cycles_stopped=cycles_stopped, failures=failures)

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
        self, goal: Goal, actor: Actor, line: str, at_work: set[str]
    ) -> tuple[int, Exception | None]:
        """End the goal's unfinished cycles, even if stopping the goal failed, and ask again the runs of stopped
        cycles that could not be asked before.

        Returns (cycles moved to stopped, the first error or None).
        """
        first_error: Exception | None = None
        try:
            cycles = await self._store.list_cycles(goal.goal_id)
        except Exception as error:
            logger.exception("Listing the cycles of goal %s failed", goal.goal_id)
            return 0, error
        ended = 0
        for cycle in cycles:
            unfinished = cycle.state in _UNFINISHED
            if not unfinished and not stop_not_sent(cycle):
                ended += cycle.cycle_id in at_work and cycle.state == "stopped"
                continue
            try:
                after = await self._orchestrator.end(cycle.cycle_id, actor, summary=line, notify=False)
            except Exception as error:
                logger.exception("Ending cycle %s failed", cycle.cycle_id)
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
        working: list[WorkingCycle] = []
        cycle_ids: set[str] = set()
        for goal in goals:
            for cycle in await self._store.list_cycles(goal.goal_id):
                cycle_ids.add(cycle.cycle_id)
                counts[cycle.state] = counts.get(cycle.state, 0) + 1
                sentence = await self._doing(goal, cycle, pending, now)
                if sentence is None:
                    continue
                working.append(
                    WorkingCycle(
                        cycle_id=cycle.cycle_id,
                        goal_niche=goal.spec.niche,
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
        start_of_today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return WorkspaceStatus(
            counts=counts,
            working=working,
            spent_today_micros=await self._budgets.workspace_spend(workspace_id, since=start_of_today),
            waiting_on_person=waiting_on_person,
            all_quiet=not working and note != POSTS_NOT_READ and all(post.state == "live" for post in posts),
            posts=posts,
            posts_note=note,
        )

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

    async def _doing(
        self, goal: Goal, cycle: Cycle, pending: dict[str, Approval], now: datetime
    ) -> str | None:
        """What the cycle is doing, as one sentence; None when it is finished and nothing of it still runs."""
        if cycle.state == "running" and "change" in cycle.data:
            return "Changing the video."
        if cycle.state == "running":
            said = await self._said_of_the_video(cycle) or await self._said_of_the_posts(goal, cycle)
            return said or _step_sentence(cycle.stage, cycle)
        if cycle.state == "waiting":
            approval = pending.get(cycle.pending_approval_id or "")
            if approval is None:
                return ANSWER_IN
            return waiting_sentence(approval) if approval.approver_kind == "person" else AUTOMATED_WAIT
        if cycle.state == "held":
            held = plain_sentence("Held", cycle.data.get("held_reason"))
            stopping = await self._stop_request(cycle, now)
            return f"{held.rstrip('.')}; {stopping[1]}." if stopping else held
        if cycle.state == "stopped":
            stopping = await self._stop_request(cycle, now)
            return f"{_step_sentence(stopping[0], cycle).rstrip('.')}; {stopping[1]}." if stopping else None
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
        """The stage and a phrase such as "asked to stop 2 minutes ago", for a run asked to stop in the
        last day that has not ended yet; None otherwise."""
        if cycle.data.get("run_key"):
            return await self._lost_run(cycle)
        asked_at = cycle.data.get("halt_requested_at")
        stage = cycle.data.get("halted_stage")
        if not asked_at or stage not in ("research", "brief", "creative", "publication"):
            return None
        age = now - datetime.fromisoformat(asked_at)
        if age > STOP_REQUEST_WINDOW:
            return None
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
        if run is None or run.state in RUN_TERMINAL:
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
        return run is not None and run.state not in RUN_TERMINAL

    async def _spent(self, cycle_id: str) -> int | None:
        """What the cycle's own budget has committed, or None when it has none (or the read failed)."""
        try:
            spend = await self._budgets.cycle_spend(cycle_id)
        except Exception:
            logger.exception("Reading the spend of cycle %s failed", cycle_id)
            return None
        return spend.committed_micros if spend is not None else None
