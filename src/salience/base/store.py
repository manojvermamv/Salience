from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol, TypedDict

from salience.base.contracts import (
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
    read_spec,
    stored_spec,
    timetable_of,
)
from salience.base.payloads import ClaimRecord, CycleData, Subject
from salience.shared.record import Note, of_order, of_timetable
from salience.shared.types import Detail
from salience.shared.wording import dollars
from salience.told import ForAPerson, NotAllowed, Refused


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
