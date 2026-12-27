"""What every step needs: the ports, the lock on a cycle, and how a cycle goes from one stage or state to another.

Each file in this folder adds one group of steps to the one before, in this order: core, runs, paying, making, posts,
gates, changes. None of them calls what comes after it. The orchestrator puts the steps in motion.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import Literal

from salience.base import policy, tries, videos
from salience.base.approvals import ApprovalService
from salience.base.budgets import BudgetPort
from salience.base.channel import Channel, for_cycle
from salience.base.contracts import STAGES, TERMINAL_STATES, Actor, Cycle, CycleState, Gate, Goal, Stage
from salience.base.control import ControlPlane
from salience.base.cycle_words import STEP_WORDS, without_ids
from salience.base.holds import Hold
from salience.base.payloads import CycleData, JobKey
from salience.base.permissions import PermissionStore
from salience.base.posting_port import PostingPort
from salience.base.setup import SetupCheck
from salience.base.store import BaseStore, EvidencePort, NewEvent
from salience.base.videos import Progress
from salience.shared.clock import utcnow
from salience.shared.record import Note
from salience.shared.types import Detail
from salience.studio.store import StudioStore
from salience.told import NotAllowed, stopped, words_of

logger = logging.getLogger("salience.base.orchestrator")
MODE_GONE_SENTENCE = "This goal's mode no longer includes this step."
GATES: dict[Stage, Gate] = {"evidence_gate": "evidence", "create_gate": "create", "publish_gate": "publish"}
# The stages that start a run, and the cycle data key its job id is kept under. The brief stage writes the brief from
# the research run's checked claims in place, and then starts a run only to plan a video.
JOB_KEYS: dict[Stage, JobKey] = {
    "research": "research_job_id",
    "brief": "plan_job_id",
    "creative": "creative_job_id",
    "publication": "publication_job_id",
}

MOST_TOPICS = 3  # that one cycle of a channel looks into
# What a cycle remembers of the topic that it looks into.
_OF_A_TOPIC: tuple[
    Literal["plan", "research_job_id", "stage_started_at", "opportunity_id", "first_brief_id", "brief_id"], ...
] = ("plan", "research_job_id", "stage_started_at", "opportunity_id", "first_brief_id", "brief_id")

Step = tuple[Cycle, list[NewEvent]]


def may_take_another_topic(stage: Stage, data: CycleData) -> bool:
    """Whether a channel's cycle that has nothing to tell of its topic may look into another. Not once it has written
    something, since a cycle writes one thing."""
    is_early = stage in ("research", "evidence_gate", "brief") and "production_id" not in data
    return is_early and "plan" in data and len(data.get("topics_tried", ())) + 1 < MOST_TOPICS


def stage_job_id(stage: Stage, data: CycleData) -> str | None:
    """The id of the run this stage started, if it starts one and has."""
    key = JOB_KEYS.get(stage)
    return data.get(key) if key else None


def require_owner(actor: Actor) -> None:
    if actor.kind != "owner":
        raise NotAllowed("Only the owner can do this.")


class Core:
    def __init__(
        self,
        *,
        store: BaseStore,
        control: ControlPlane,
        approvals: ApprovalService,
        evidence: EvidencePort,
        budgets: BudgetPort,
        videos: StudioStore | None = None,
        posting: PostingPort | None = None,
        setup: Mapping[str, SetupCheck] | None = None,
        permissions: PermissionStore | None = None,
        channel: Channel | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """`videos` is None on a stack without tools that make videos. Then no goal gets one. Without `posting` no video
        is put anywhere. `setup` can tell of parts outside this program whether they are set up now. `channel` chooses
        the topics of goals that are channels."""
        self._store = store
        self._clock = clock
        self._control = control
        self._approvals = approvals
        self._evidence = evidence
        self._budgets = budgets
        self._videos = videos
        self._posting = posting
        self._setup = dict(setup or {})
        self._permissions = permissions
        self._channel = channel
        self._zones: dict[str, str] = {}  # each goal's time zone, for the times that its timeline tells
        self._progress = Progress()
        self._locks: dict[str, asyncio.Lock] = {}
        self._failures: dict[str, int] = {}
        self._stop_lines: dict[str, str] = {}

    def _lock(self, cycle_id: str) -> asyncio.Lock:
        """Serialise steps on one cycle within this process (not re-entrant)."""
        return self._locks.setdefault(cycle_id, asyncio.Lock())

    async def _goal_of(self, cycle: Cycle) -> Goal:
        """The cycle's goal, and for a channel with what was chosen for this cycle."""
        return for_cycle(await self._store.get_goal(cycle.goal_id), cycle)

    def _as_it_was(self, cycle: Cycle, data: CycleData) -> Cycle:
        """The cycle as it was before it was put aside, as when the database or Temporal was away: the same stage, run, key and open request. So an
        answer that was given meanwhile counts, and a run that was ordered is only looked at."""
        before = data["parked"]
        before["tries"], before["looked_at"] = before["tries"] + 1, self._clock().isoformat()
        data.pop("held_reason", None)
        return replace(cycle, state=before["state"], data=data)

    def _can_look(self, part: str | None) -> bool:
        return part is not None and (part in self._setup or part in ("studio", "places") or part.startswith("place:"))

    @staticmethod
    def _beyond_mode(cycle: Cycle, goal: Goal, data: CycleData) -> bool:
        """True when this cycle is about to open a gate or start a stage its goal's mode no longer reaches.

        A gate counts as the stage it guards. A stage job already started is left to finish.
        """
        index = STAGES.index(cycle.stage)
        if cycle.stage in GATES:
            index += 1
        elif stage_job_id(cycle.stage, data):  # `run_key` alone may be an order that was never started
            return False
        return index > STAGES.index(policy.last_stage(goal.spec.mode))

    def _key(self, cycle: Cycle, data: CycleData) -> str:
        topics = len(data.get("topics_tried", ()))  # each has runs of its own
        key = f"base:{cycle.cycle_id}:{cycle.stage}:{tries.tries_so_far(data, cycle.stage)}"
        return f"{key}:t{topics}" if topics else key

    @staticmethod
    def _why(cycle: Cycle, error: Exception) -> str:
        """Why a step could not start: in the error's own words only when they are ours."""
        return words_of(error) or stopped(f"{STEP_WORDS[cycle.stage]} step", error, logger)

    def _mode_gone(self, cycle: Cycle, data: CycleData, left: str = "") -> Step:
        summary = f"{MODE_GONE_SENTENCE} {without_ids(left)}".rstrip()
        return self._to(
            cycle, data, state="ended_at_ceiling", kind="ended_at_ceiling", summary=summary, notify=True
        )

    def _held(
        self, cycle: Cycle, data: CycleData, hold: Hold, detail: Detail | None = None, *, notify: bool = True
    ) -> Step:
        """A step that cannot go on. The hold's cause says what happens next: another try by itself, a word to the
        owner, or the end of the cycle because there is nothing to work with."""
        hold = replace(hold, sentence=without_ids(hold.sentence))
        data.pop("parked", None)  # the step was reached, and it has another reason
        if hold.cause == "nothing_to_do" and may_take_another_topic(cycle.stage, data):
            return self._another_topic(cycle, data, hold.sentence, detail)
        if hold.cause == "nothing_to_do":
            return self._to(
                cycle, data, state="ended_empty", kind="ended_empty", summary=hold.sentence, notify=notify,
                detail=detail,
            )
        can_look = self._can_look(hold.part)
        zone = self._zones.get(cycle.goal_id, "UTC")
        comes = tries.after(data, cycle.stage, hold, self._clock(), zone, can_look=can_look)
        if comes.hold.cause == "needs_setup":
            # Told once, however often it is looked at.
            notify = notify and data.get("told_setup") != comes.hold.sentence
            data["told_setup"] = comes.hold.sentence
        return self._hold_as(cycle, data, comes, hold.part, detail, notify=notify)

    def _another_topic(self, cycle: Cycle, data: CycleData, why: str, detail: Detail | None) -> Step:
        """Back to the start of a channel's cycle, for a topic that gives something to tell."""
        plan = data["plan"]
        data["topics_tried"] = [*data.get("topics_tried", []), plan["topic"]]
        for key in _OF_A_TOPIC:
            data.pop(key, None)
        tries.stage_is_left(data)
        # Whoever asked for it hears that nothing came of it.
        was_asked_for = plan["is_owners"] and plan["topic"] != plan["about"]
        return self._to(
            cycle, data, state="running", stage="research", kind="another_topic", notify=was_asked_for, detail=detail,
            summary=f"{f'“{plan['topic']}”: ' if was_asked_for else ''}{why} So another topic is taken.",
        )

    def _hold_as(
        self,
        cycle: Cycle,
        data: CycleData,
        comes: tries.Next,
        part: str | None = None,
        detail: Detail | None = None,
        *,
        notify: bool = True,
    ) -> Step:
        hold = comes.hold
        data["held_reason"] = hold.sentence
        if part is not None:
            data["held_part"] = part
        else:
            data.pop("held_part", None)
        # What passes by itself asks nobody.
        held, events = self._to(
            replace(cycle, hold_cause=hold.cause, retry_at=comes.retry_at),
            data,
            state="held",
            kind="held",
            summary=hold.sentence,
            notify=notify and hold.cause != "passing",
            detail=detail,
        )
        if comes.line is not None:
            events.append(NewEvent("trying_again", comes.line, {"stage": cycle.stage}))
        return held, events

    def _to(
        self,
        cycle: Cycle,
        data: CycleData,
        *,
        kind: str,
        summary: str,
        state: CycleState | None = None,
        stage: Stage | None = None,
        notify: bool = False,
        detail: Detail | None = None,
    ) -> Step:
        updated = replace(cycle, data=data, state=state or cycle.state, stage=stage or cycle.stage)
        if updated.stage != cycle.stage or updated.state in TERMINAL_STATES:
            tries.stage_is_left(data)
        elif updated.state != "held":
            data.pop("parked", None)  # the step went through
        event_detail = {"stage": updated.stage, "state": updated.state, **(detail or {})}
        recorded: tuple[Note, ...] = ()
        if updated.state == "stopped":
            data["stopped_at"] = self._clock().isoformat()
            recorded = (Note("stop", "base", summary, {"cycle_id": cycle.cycle_id, "stage": updated.stage}),)
        return updated, [NewEvent(kind, summary, event_detail, notify=notify, recorded=recorded)]
