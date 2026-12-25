from copy import deepcopy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal, Protocol, TypedDict
from uuid import uuid4

from salience.base.contracts import (
    TERMINAL_STATES,
    Approval,
    ApprovalStatus,
    ApproverKind,
    Cycle,
    Event,
    Gate,
    Goal,
    GoalSpec,
    Mode,
    Reviewer,
    Stage,
    called,
    is_agent,
    only_when_held,
    read_spec,
    stored_spec,
    subject_digest,
    timetable_of,
)
from salience.base.holds import is_due
from salience.base.payloads import ClaimRecord, CycleData, Subject, proof_of
from salience.shared.clock import utcnow
from salience.shared.record import (
    InMemoryRecord,
    Note,
    of_decision,
    of_goal_start,
    of_goal_stop,
    of_invitation,
    of_order,
    of_removal,
    of_timetable,
)
from salience.shared.types import Detail
from salience.shared.wording import dollars
from salience.told import Conflict, ForAPerson, NotAllowed, NotFound, Refused


def _copy_approval(approval: Approval) -> Approval:
    return replace(approval, subject=deepcopy(approval.subject))


MOVED_ON = "This has moved on meanwhile. Look at it again, then try once more."


class CycleLimitReached(ForAPerson, ValueError):
    def __init__(self) -> None:
        super().__init__("This goal has made all that it was to make.")


@dataclass(frozen=True)
class NewEvent:
    kind: str
    summary: str
    detail: Detail = field(default_factory=dict[str, Any])
    notify: bool = False
    recorded: tuple[Note, ...] = ()  # what the record says of it, written in the same step


@dataclass(frozen=True)
class Notification:
    notification_id: str
    workspace_id: str
    cycle_id: str | None
    kind: str
    summary: str
    detail: Detail
    created_at: datetime
    delivered_at: datetime | None
    attempts: int
    next_try_at: datetime | None  # None once it was delivered or given up


@dataclass(frozen=True)
class SeenCycle:
    """A cycle with its goal, when it began, and the last thing that its timeline tells."""

    cycle: Cycle
    goal: Goal
    started_at: datetime
    moved_at: datetime
    last_said: str


class TimetableChanges(TypedDict, total=False):
    """What is to be changed. A setting that is not here stays; one that is None is taken away."""

    every: str | None
    at: str | None
    time_zone: str | None
    month_limit_micros: int | None


def with_timetable(spec: GoalSpec, changes: TimetableChanges) -> GoalSpec:
    """The goal's settings with these changes. Raises ValueError when they make no sense."""
    wanted: dict[str, Any] = {**changes}
    every = wanted.get("every")
    if every is not None and not every.endswith("d") and "at" not in wanted:
        wanted["at"] = None  # A time of day goes only with days. The answer says how the timetable reads now.
    changed = read_spec(stored_spec(spec) | wanted)
    timetable_of(changed)
    return changed


ONLY_THEY_START = "It was stopped, and only the owner in person starts it again. Ask them to."
ONLY_THEY_LIFT = "Only the owner in person raises or removes a limit for money. Ask them to."
ONLY_THEY_GO_ON = "The owner paused it, and only they in person let it go on. Ask them to."
TIMETABLE_PAUSED, TIMETABLE_GOES_ON = "The timetable was paused.", "The timetable goes on."


def paused_by(who: str) -> str:
    """The reason of a timetable that somebody paused, and not the program."""
    return f"{called(who)} paused it."


def paused_by_somebody(reason: str) -> bool:
    return reason.endswith(" paused it.")


def look_at_who(goal: Goal, who: str, changes: TimetableChanges | None = None) -> None:
    """Raise NotAllowed when an agent would undo what the owner decided: let a timetable go on that they paused, or
    lift the limit for a month. Called in the step that makes the change. Without `changes` it is to go on."""
    if not is_agent(who):
        return
    if goal.timetable_paused_reason == paused_by("owner"):
        raise NotAllowed(ONLY_THEY_GO_ON)
    before = goal.spec.month_limit_micros
    if changes is not None and "month_limit_micros" in changes and before is not None:
        wanted = changes["month_limit_micros"]
        if wanted is None or wanted > before:
            raise NotAllowed(ONLY_THEY_LIFT)


def keeps_its_pause(goal: Goal, who: str) -> bool:
    """Whether a timetable is paused already for a reason that an agent's pause must not take the place of."""
    return is_agent(who) and goal.timetable_paused_reason is not None


def ordered_says(goal: Goal, who: str) -> Note:
    return of_order(goal.goal_id, who, goal.spec.niche, timetable_says(goal.spec) if goal.spec.every else "")


def changed_says(goal: Goal, who: str) -> Note:
    return of_timetable(goal.goal_id, who, f"The timetable was changed. {timetable_says(goal.spec)}")


def timetable_says(spec: GoalSpec) -> str:
    """How a goal's timetable reads now, with the limit that stands."""
    limit = spec.month_limit_micros
    most = f"They may cost up to {dollars(limit)} in a month." if limit is not None else "It has no limit for a month."
    if spec.every is None:
        return f"Nothing starts by itself. {most}" if limit is not None else "Nothing starts by itself."
    count, unit = spec.every[:-1], "day" if spec.every.endswith("d") else "hour"
    often = f"every {unit}" if count == "1" else f"every {count} {unit}s"
    at = f" at {spec.at} in {spec.time_zone}" if spec.at is not None else ""
    return f"One starts {often}{at}. {most}"


def with_a_timetable(goal: Goal) -> Goal:
    if goal.spec.every is None:
        raise Refused("This goal has no timetable. Give it one with `content base goal every`.")
    return goal


class BaseStore(Protocol):
    async def create_goal(self, spec: GoalSpec, *, who: str | None = None) -> Goal:
        """With `who`, the record says who ordered it."""
        ...
    async def get_goal(self, goal_id: str) -> Goal: ...
    async def list_goals(self, workspace_id: str) -> list[Goal]:
        """The workspace's goals, oldest first; an unknown or malformed workspace id has none."""
        ...
    async def set_mode(self, goal_id: str, mode: Mode, overrides: dict[Gate, Literal["person"]]) -> Goal: ...
    async def set_fields(self, goal_id: str, changes: Mapping[str, object], *, who: str = "owner") -> Goal:
        """Change these settings of the goal. What was allowed ahead of time ends, since it was for the goal as it was."""
        ...
    async def stop_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        """Stop the goal and end what was allowed ahead of time for it, in one step. Starting it again brings none of
        that back. The answer names what was ended."""
        ...
    async def reactivate_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        """Let a stopped goal start cycles again; a goal that is not stopped is returned unchanged. Never for an agent."""
        ...
    async def set_timetable(self, goal_id: str, changes: TimetableChanges, *, who: str = "owner") -> Goal:
        """Change what `changes` names of the goal's timetable, and nothing else. Counting its starts begins anew.
        See `look_at_who` for what an agent cannot change."""
        ...
    async def pause_timetable(self, goal_id: str, reason: str, *, who: str = "owner") -> Goal: ...
    async def unpause_timetable(self, goal_id: str, *, who: str = "owner") -> Goal:
        """Let the timetable go on from now. What became of the starts before the pause does not count any more."""
        ...
    async def create_cycle(
        self, goal_id: str, events: Sequence[NewEvent], *, begin: tuple[Stage, CycleData] | None = None
    ) -> Cycle:
        """`begin`: at which step it begins and with what, when that is not at the first with nothing."""
        ...
    async def get_cycle(self, cycle_id: str) -> Cycle: ...
    async def save_cycle(self, cycle: Cycle, events: Sequence[NewEvent]) -> Cycle: ...
    async def list_active_cycles(self) -> list[Cycle]: ...
    async def list_due_cycles(self, now: datetime) -> list[Cycle]:
        """Held cycles whose time to be looked at again has come. A time further ahead than any wait is from a clock
        that was wrong, and has come too."""
        ...
    async def list_cycles(self, goal_id: str) -> list[Cycle]: ...
    async def cycles_with_video(self, production_id: str) -> list[Cycle]:
        """The cycle that made a video, and those that post it to one more place."""
        ...
    async def list_events(self, cycle_id: str) -> list[Event]: ...
    async def see_cycles(self, finished: int) -> list[SeenCycle]:
        """Of the whole installation: every cycle that has not finished, and this many of those that have. Newest first."""
        ...
    async def goals_with_timetable(self) -> list[Goal]:
        """Of the whole installation, stopped and paused ones too. Oldest first."""
        ...
    async def workspaces_with_goals(self) -> list[str]: ...
    async def workspaces_going_on(self) -> list[str]:
        """Those with a goal that is not stopped, or a cycle that has not finished."""
        ...
    async def create_approval(
        self,
        *,
        workspace_id: str,
        cycle_id: str,
        gate: Gate,
        approver_kind: ApproverKind,
        subject: Subject,
        summary: str,
        expires_at: datetime,
    ) -> Approval: ...
    async def get_approval(self, approval_id: str) -> Approval: ...
    async def list_approvals(
        self, status: ApprovalStatus | None = None, *, cycle_id: str | None = None
    ) -> list[Approval]: ...
    async def resolve_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decided_by: str,
        reason: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> Approval:
        """Resolve a pending approval; claim rejections are recorded atomically with the status change."""
        ...
    async def rejected_claim_ids(self, approval_id: str) -> list[str]:
        """Claim ids a person rejected while resolving this approval, sorted."""
        ...

    async def who_turned_down(self, claim_ids: Sequence[str]) -> dict[str, str]:
        """Who said no to each of these claims, as far as it is known, such as `owner`."""
        ...

    async def escalate_approval(self, approval_id: str) -> Approval: ...
    async def list_due_approvals(self, now: datetime) -> list[Approval]:
        """The open requests whose time is over, and in a database also those whose cycle does not exist any more."""
        ...

    async def was_recorded(self, workspace_id: str) -> bool:
        """Whether a request of this workspace was answered since answers are written into the record."""
        ...
    async def add_member(
        self, name: str, token_sha256: str, *, may_spend: bool = False, may_publish: bool = False
    ) -> Reviewer: ...
    async def find_member(self, token_sha256: str) -> Reviewer | None: ...
    async def list_members(self) -> list[Reviewer]:
        """Who can review now, in the order in which they were invited."""
        ...

    async def remove_member(self, name: str) -> None:
        """End a reviewer's token now. What they have decided stays. Raises NotFound when there is nobody by that name."""
        ...

    async def add_notification(self, workspace_id: str, kind: str, summary: str) -> None:
        """Queue a notification about the whole workspace rather than one cycle."""
        ...
    async def list_notifications(self, undelivered_only: bool = False) -> list[Notification]: ...

    async def last_notification(self, kind: str) -> Notification | None:
        """The newest of this kind, in any workspace."""
        ...

    async def told_since(self) -> datetime | None:
        """Since when there is anything to tell: when the first notification of all was made."""
        ...

    async def tell_once(self, workspace_id: str, kind: str, summary: str, since: datetime) -> bool:
        """Queue a notification unless there was one of this kind after `since`, in one step, so that of two programs one
        tells it. Gives whether it was queued."""
        ...

    async def mark_notification(
        self, notification_id: str, *, delivered: bool, next_try_at: datetime | None = None
    ) -> None:
        """Note one try. Without `next_try_at` there is no other."""
        ...



class EvidencePort(Protocol):
    """The claims the base checks. It reads only claims named by id (a research run's own), never a whole
    program's."""

    async def claims_for(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> list[ClaimRecord]:
        """The named claims of the program as stored now, oldest first; unknown ids and other programs' drop."""
        ...

    async def stored_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """The same claims with all that is stored of each: `text`, `verification_status` and `provenance`."""
        ...

    async def verify_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str], reviewed_by: str
    ) -> int: ...
    async def reject_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        """Mark claims of the program rejected (final); returns how many changed."""
        ...
    async def unverify_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        """Return verified claims to unverified; never touches rejected or contradicted ones."""
        ...


class InMemoryBaseStore:
    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self.record = InMemoryRecord(clock)
        self._goals: dict[str, Goal] = {}
        self._cycles: dict[str, Cycle] = {}
        self._events: dict[str, list[Event]] = {}
        self._approvals: dict[str, Approval] = {}
        self._members: dict[str, Reviewer] = {}
        self._notifications: dict[str, Notification] = {}
        self._notification_order: list[str] = []
        self._claim_rejections: dict[str, set[str]] = {}
        # Ends what was allowed ahead of time for a goal, in the same step in which the goal is changed or stopped, and
        # gives the gates. It is told who did that. PostgreSQL does it in the same transaction.
        self.end_permissions: Callable[[str, str], tuple[str, ...]] = lambda goal_id, who: ()

    async def create_goal(self, spec: GoalSpec, *, who: str | None = None) -> Goal:
        goal = Goal(goal_id=str(uuid4()), spec=spec, stopped=False, revision=1)
        self._goals[goal.goal_id] = goal
        if who is not None:
            self.record.add(spec.workspace_id, ordered_says(goal, who))
        return goal

    async def get_goal(self, goal_id: str) -> Goal:
        try:
            return self._goals[goal_id]
        except KeyError:
            raise NotFound(goal_id) from None

    async def set_mode(self, goal_id: str, mode: Mode, overrides: dict[Gate, Literal["person"]]) -> Goal:
        return await self.set_fields(goal_id, {"mode": mode, "overrides": overrides})

    async def set_fields(self, goal_id: str, changes: Mapping[str, object], *, who: str = "owner") -> Goal:
        goal = await self.get_goal(goal_id)
        spec = goal.spec.model_copy(update=changes)
        # Re-validate so that nothing invalid can slip in through the update.
        spec = read_spec(stored_spec(spec))
        updated = replace(goal, spec=spec, revision=goal.revision + 1, terms=goal.terms + 1)
        self._goals[goal_id] = updated
        self.end_permissions(goal_id, who)
        return updated

    def note(self, goal_id: str, told: Note) -> None:
        self.record.add(self._goals[goal_id].spec.workspace_id, told)

    def terms_change(self, goal_id: str) -> None:
        goal = self._goals[goal_id]
        self._goals[goal_id] = replace(goal, terms=goal.terms + 1)

    async def list_goals(self, workspace_id: str) -> list[Goal]:
        return [g for g in self._goals.values() if g.spec.workspace_id == workspace_id]

    async def stop_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        return await self._set_stopped(goal_id, True, who)

    async def reactivate_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        return await self._set_stopped(goal_id, False, who)

    async def _set_stopped(self, goal_id: str, stopped: bool, who: str = "owner") -> Goal:
        goal = await self.get_goal(goal_id)
        if goal.stopped == stopped:
            return goal
        if not stopped and is_agent(who):
            raise NotAllowed(ONLY_THEY_START)
        terms = goal.terms + stopped
        updated = replace(goal, stopped=stopped, next_start_at=None, revision=goal.revision + 1, terms=terms)
        self._goals[goal_id] = updated
        if stopped:
            self.record.add(goal.spec.workspace_id, of_goal_stop(goal_id, who))
            return replace(updated, ended_permissions=self.end_permissions(goal_id, who))
        self.record.add(goal.spec.workspace_id, of_goal_start(goal_id, who))
        return updated

    async def set_timetable(self, goal_id: str, changes: TimetableChanges, *, who: str = "owner") -> Goal:
        goal = await self.get_goal(goal_id)
        look_at_who(goal, who, changes)
        spec = with_timetable(goal.spec, changes)
        told = changed_says(replace(goal, spec=spec), who)
        return self._timetable(goal, told, spec=spec, timetable_paused_reason=None, last_starts=())

    async def pause_timetable(self, goal_id: str, reason: str, *, who: str = "owner") -> Goal:
        goal = with_a_timetable(await self.get_goal(goal_id))
        if keeps_its_pause(goal, who):
            return goal
        return self._timetable(goal, of_timetable(goal_id, who, TIMETABLE_PAUSED), timetable_paused_reason=reason)

    async def unpause_timetable(self, goal_id: str, *, who: str = "owner") -> Goal:
        goal = with_a_timetable(await self.get_goal(goal_id))
        look_at_who(goal, who)
        told = of_timetable(goal_id, who, TIMETABLE_GOES_ON)
        return self._timetable(goal, told, timetable_paused_reason=None, last_starts=())

    def _timetable(self, goal: Goal, told: Note, **changes: Any) -> Goal:
        updated = replace(goal, next_start_at=None, revision=goal.revision + 1, **changes)
        self._goals[goal.goal_id] = updated
        self.record.add(goal.spec.workspace_id, told)
        return updated

    def goals_with_a_timetable(self) -> list[str]:
        return [goal.goal_id for goal in self._goals.values() if goal.spec.every is not None]

    def keep_timetable(self, goal: Goal) -> None:
        self._goals[goal.goal_id] = goal

    def _notify(self, workspace_id: str, cycle_id: str | None, kind: str, summary: str, detail: Detail) -> None:
        notification = Notification(
            notification_id=str(uuid4()),
            workspace_id=workspace_id,
            cycle_id=cycle_id,
            kind=kind,
            summary=summary,
            detail=dict(detail),
            created_at=self._clock(),
            delivered_at=None,
            attempts=0,
            next_try_at=self._clock(),
        )
        self._notifications[notification.notification_id] = notification
        self._notification_order.append(notification.notification_id)

    def _append_events(self, cycle: Cycle, events: Sequence[NewEvent]) -> None:
        goal = self._goals[cycle.goal_id]
        log = self._events.setdefault(cycle.cycle_id, [])
        now = self._clock()
        for new in events:
            log.append(
                Event(
                    cycle_id=cycle.cycle_id,
                    seq=len(log) + 1,
                    at=now,
                    kind=new.kind,
                    summary=new.summary,
                    detail=dict(new.detail),
                )
            )
            if new.notify:
                self._notify(goal.spec.workspace_id, cycle.cycle_id, new.kind, new.summary, new.detail)
            for told in new.recorded:
                self.record.add(goal.spec.workspace_id, told)

    async def create_cycle(
        self, goal_id: str, events: Sequence[NewEvent], *, begin: tuple[Stage, CycleData] | None = None
    ) -> Cycle:
        goal = await self.get_goal(goal_id)
        limit = goal.spec.max_cycles
        if limit is not None and sum(c.goal_id == goal_id for c in self._cycles.values()) >= limit:
            raise CycleLimitReached()
        cycle = Cycle(
            cycle_id=str(uuid4()),
            goal_id=goal_id,
            state="running",
            stage=begin[0] if begin else "research",
            data=deepcopy(begin[1]) if begin else {"attempts": {}},
            revision=1,
        )
        self._cycles[cycle.cycle_id] = cycle
        self._append_events(cycle, events)
        return cycle

    async def get_cycle(self, cycle_id: str) -> Cycle:
        try:
            return self._cycles[cycle_id]
        except KeyError:
            raise NotFound(cycle_id) from None

    async def save_cycle(self, cycle: Cycle, events: Sequence[NewEvent]) -> Cycle:
        stored = await self.get_cycle(cycle.cycle_id)
        if stored.revision != cycle.revision:
            raise Conflict(MOVED_ON)
        saved = replace(only_when_held(cycle), revision=cycle.revision + 1)
        self._cycles[cycle.cycle_id] = saved
        self._append_events(saved, events)
        return saved

    async def list_active_cycles(self) -> list[Cycle]:
        return [c for c in self._cycles.values() if c.state in ("running", "waiting")]

    async def list_due_cycles(self, now: datetime) -> list[Cycle]:
        return [
            c
            for c in self._cycles.values()
            if c.state == "held" and c.retry_at is not None and is_due(c.retry_at, now)
        ]

    async def list_cycles(self, goal_id: str) -> list[Cycle]:
        return [c for c in self._cycles.values() if c.goal_id == goal_id]

    async def cycles_with_video(self, production_id: str) -> list[Cycle]:
        return [one for one in self._cycles.values() if one.data.get("production_id") == production_id]

    async def list_events(self, cycle_id: str) -> list[Event]:
        return list(self._events.get(cycle_id, []))

    async def see_cycles(self, finished: int) -> list[SeenCycle]:
        newest = list(reversed(self._cycles.values()))
        over = [cycle.cycle_id for cycle in newest if cycle.state in TERMINAL_STATES][:finished]
        shown = [cycle for cycle in newest if cycle.state not in TERMINAL_STATES or cycle.cycle_id in over]
        found = []
        for cycle in shown:
            events = self._events.get(cycle.cycle_id) or [Event(cycle.cycle_id, 1, self._clock(), "", "", {})]
            goal = self._goals[cycle.goal_id]
            found.append(SeenCycle(cycle, goal, events[0].at, events[-1].at, events[-1].summary))
        return found

    async def goals_with_timetable(self) -> list[Goal]:
        return [goal for goal in self._goals.values() if goal.spec.every is not None]

    async def workspaces_with_goals(self) -> list[str]:
        return list(dict.fromkeys(goal.spec.workspace_id for goal in self._goals.values()))

    async def workspaces_going_on(self) -> list[str]:
        open_goals = {one.goal_id for one in self._goals.values() if not one.stopped}
        open_goals |= {one.goal_id for one in self._cycles.values() if one.state not in TERMINAL_STATES}
        return list(dict.fromkeys(goal.spec.workspace_id for goal in self._goals.values() if goal.goal_id in open_goals))

    async def create_approval(
        self,
        *,
        workspace_id: str,
        cycle_id: str,
        gate: Gate,
        approver_kind: ApproverKind,
        subject: Subject,
        summary: str,
        expires_at: datetime,
    ) -> Approval:
        approval = Approval(
            approval_id=str(uuid4()),
            workspace_id=workspace_id,
            cycle_id=cycle_id,
            gate=gate,
            status="pending",
            approver_kind=approver_kind,
            subject=deepcopy(subject),
            subject_sha256=subject_digest(subject),
            summary=summary,
            expires_at=expires_at,
        )
        self._approvals[approval.approval_id] = approval
        return _copy_approval(approval)

    async def get_approval(self, approval_id: str) -> Approval:
        try:
            return _copy_approval(self._approvals[approval_id])
        except KeyError:
            raise NotFound(approval_id) from None

    async def list_approvals(
        self, status: ApprovalStatus | None = None, *, cycle_id: str | None = None
    ) -> list[Approval]:
        return [
            _copy_approval(a)
            for a in self._approvals.values()
            if (status is None or a.status == status) and (cycle_id is None or a.cycle_id == cycle_id)
        ]

    async def resolve_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decided_by: str,
        reason: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> Approval:
        approval = await self.get_approval(approval_id)
        if approval.status != "pending":
            raise Conflict(f"This request is already {approval.status}.")
        cycle = self._cycles.get(approval.cycle_id)
        terms = self._goals[cycle.goal_id].terms if cycle is not None else None
        resolved = replace(
            approval, status=status, decided_by=decided_by, decided_at=self._clock(), reason=reason, terms=terms
        )
        self._approvals[approval_id] = resolved
        if rejected_claim_ids:
            self._claim_rejections[approval_id] = set(rejected_claim_ids)
        told = of_decision(
            approval_id=approval_id, cycle_id=approval.cycle_id, gate=approval.gate, status=status, by=decided_by,
            reason=reason, subject_sha256=approval.subject_sha256,
        )
        self.record.add(approval.workspace_id, told)
        return _copy_approval(resolved)

    async def rejected_claim_ids(self, approval_id: str) -> list[str]:
        return sorted(self._claim_rejections.get(approval_id, ()))

    async def who_turned_down(self, claim_ids: Sequence[str]) -> dict[str, str]:
        return {
            claim_id: self._approvals[approval_id].decided_by or ""
            for approval_id, down in self._claim_rejections.items()
            for claim_id in down
            if claim_id in claim_ids and self._approvals[approval_id].decided_by
        }

    async def escalate_approval(self, approval_id: str) -> Approval:
        approval = await self.get_approval(approval_id)
        if approval.status != "pending":
            raise Conflict(f"This request is already {approval.status}.")
        escalated = replace(approval, approver_kind="person")
        self._approvals[approval_id] = escalated
        return _copy_approval(escalated)

    async def list_due_approvals(self, now: datetime) -> list[Approval]:
        return [_copy_approval(a) for a in self._approvals.values() if a.status == "pending" and a.expires_at <= now]

    async def was_recorded(self, workspace_id: str) -> bool:
        return any(a.workspace_id == workspace_id and a.status != "pending" for a in self._approvals.values())

    async def add_member(
        self, name: str, token_sha256: str, *, may_spend: bool = False, may_publish: bool = False
    ) -> Reviewer:
        if name in [one.name for one in self._members.values()]:
            raise Conflict(f"There is somebody called {name} already.")
        invited = Reviewer(name, may_spend, may_publish, self._clock())
        self._members[token_sha256] = invited
        self._note_member(of_invitation(name, may_spend=may_spend, may_publish=may_publish))
        return invited

    async def find_member(self, token_sha256: str) -> Reviewer | None:
        return self._members.get(token_sha256)

    async def list_members(self) -> list[Reviewer]:
        return list(self._members.values())

    async def remove_member(self, name: str) -> None:
        kept = {token: one for token, one in self._members.items() if one.name != name}
        if len(kept) == len(self._members):
            raise NotFound(name)
        self._members = kept
        self._note_member(of_removal(name))

    def _note_member(self, told: Note) -> None:
        first = next(iter(self._goals.values()), None)
        if first is not None:
            self.record.add(first.spec.workspace_id, told)

    async def add_notification(self, workspace_id: str, kind: str, summary: str) -> None:
        self._notify(workspace_id, None, kind, summary, {})

    async def list_notifications(self, undelivered_only: bool = False) -> list[Notification]:
        items = [self._notifications[i] for i in self._notification_order]
        return [n for n in items if not undelivered_only or n.delivered_at is None]

    async def last_notification(self, kind: str) -> Notification | None:
        return next((one for one in reversed(await self.list_notifications()) if one.kind == kind), None)

    async def told_since(self) -> datetime | None:
        return min((one.created_at for one in self._notifications.values()), default=None)

    async def tell_once(self, workspace_id: str, kind: str, summary: str, since: datetime) -> bool:
        last = await self.last_notification(kind)
        if last is not None and last.created_at > since:
            return False
        await self.add_notification(workspace_id, kind, summary)
        return True

    async def mark_notification(
        self, notification_id: str, *, delivered: bool, next_try_at: datetime | None = None
    ) -> None:
        try:
            current = self._notifications[notification_id]
        except KeyError:
            raise NotFound(notification_id) from None
        self._notifications[notification_id] = replace(
            current,
            attempts=current.attempts + 1,
            delivered_at=self._clock() if delivered else current.delivered_at,
            next_try_at=None if delivered else next_try_at,
        )


class InMemoryEvidence:
    def __init__(self) -> None:
        self._claims: dict[str, dict[str, Any]] = {}
        self.verified: set[str] = set()
        self.reviewed_by: dict[str, str] = {}
        self.rejected: set[str] = set()
        # Claims research found its sources contradict (mark them with `contradict_claims`). Like a rejection it
        # sticks: nothing verifies them.
        self.contradicted: set[str] = set()

    def add(
        self,
        workspace_id: str,
        program_id: str,
        text: str,
        supporting: int = 1,
        contradicting: int = 0,
        proof: dict[str, Any] | None = None,
    ) -> str:
        claim_id = str(uuid4())
        self._claims[claim_id] = {
            "workspace_id": workspace_id,
            "program_id": program_id,
            "claim_id": claim_id,
            "text": text,
            "supporting": supporting,
            "contradicting": contradicting,
            "proof": proof,
        }
        return claim_id

    def claim_ids_for(self, workspace_id: str, content_program_id: str) -> list[str]:
        """Every claim of the program, whatever its status, in the order added."""
        return [
            claim_id
            for claim_id, c in self._claims.items()
            if c["workspace_id"] == workspace_id and c["program_id"] == content_program_id
        ]

    async def claims_for(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> list[ClaimRecord]:
        named = set(claim_ids)
        return [
            ClaimRecord(
                claim_id=claim_id,
                text=c["text"],
                verification_status=self._status(claim_id),
                reviewed_by=self.reviewed_by.get(claim_id) if claim_id in self.verified else None,
                supporting=c["supporting"],
                contradicting=c["contradicting"],
                **proof_of(c["proof"]),
            )
            for claim_id, c in self._claims.items()
            if claim_id in named and self._owned(workspace_id, content_program_id, claim_id)
        ]

    async def stored_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        return {
            claim_id: {
                "text": self._claims[claim_id]["text"],
                "verification_status": self._status(claim_id),
                "provenance": {
                    "reviewed_by": self.reviewed_by.get(claim_id),
                    **({"proof": self._claims[claim_id]["proof"]} if self._claims[claim_id]["proof"] else {}),
                },
            }
            for claim_id in claim_ids
            if self._owned(workspace_id, content_program_id, claim_id)
        }

    def _status(self, claim_id: str) -> str:
        if claim_id in self.rejected:
            return "rejected"
        if claim_id in self.contradicted:
            return "contradicted"
        return "verified" if claim_id in self.verified else "unverified"

    async def verify_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str], reviewed_by: str
    ) -> int:
        count = 0
        for claim_id in claim_ids:
            claim = self._claims.get(claim_id)
            if (
                claim
                and claim["workspace_id"] == workspace_id
                and claim["program_id"] == content_program_id
                and claim_id not in self.rejected
                and claim_id not in self.contradicted
            ):
                # Re-verifying an already verified claim records the newer reviewer.
                self.verified.add(claim_id)
                self.reviewed_by[claim_id] = reviewed_by
                count += 1
        return count

    def _owned(self, workspace_id: str, content_program_id: str, claim_id: str) -> bool:
        claim = self._claims.get(claim_id)
        return bool(claim and claim["workspace_id"] == workspace_id and claim["program_id"] == content_program_id)

    async def reject_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        changed = {
            i for i in claim_ids if self._owned(workspace_id, content_program_id, i) and i not in self.rejected
        }
        self.rejected |= changed
        self.verified -= changed
        return len(changed)

    async def contradict_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        """Mark claims of the program contradicted, as research does when their sources contradict them.

        As in Postgres, where a claim has one status: a verified claim stops being verified and loses its reviewer,
        and a rejected one stays rejected. Returns how many changed.
        """
        changed = {
            i
            for i in claim_ids
            if self._owned(workspace_id, content_program_id, i) and i not in self.rejected | self.contradicted
        }
        self.contradicted |= changed
        self.verified -= changed
        for claim_id in changed:
            self.reviewed_by.pop(claim_id, None)
        return len(changed)

    async def unverify_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        changed = {
            i
            for i in claim_ids
            if self._owned(workspace_id, content_program_id, i) and i in self.verified and i not in self.rejected
        }
        self.verified -= changed
        for claim_id in changed:
            self.reviewed_by.pop(claim_id, None)
        return len(changed)
