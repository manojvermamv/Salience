"""Step machine that carries one content cycle from research to publication."""

import asyncio
import copy
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal, TypeIs, cast, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from salience.api.dependencies import (
    PRE_UPDATE_RESEARCH,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlPlane,
    ControlPublicationRun,
    ResearchReading,
    ResearchRelevance,
    VideoOrder,
    research_claim_ids,
    research_plan_status,
    research_reading,
    research_relevance,
)
from salience.base import checks, choices, going_out, policy, post_words, spending, texts, tries, videos
from salience.base.approvals import ASKED_ANEW, TEXT_SAYS_TOO_MUCH, VIDEO_SAYS_TOO_MUCH, Answer, ApprovalService, apply_claim_decision
from salience.base.budgets import (
    BudgetPort,
    CycleBudget,
    GoalBudgetSetAside,
    GoalBudgetUnavailable,
    GoalBudgetUsedUp,
)
from salience.base.claim_sentences import (
    LEFT_OUT_AS_BLAMING,
    LEFT_OUT_AS_PARTLY_COMPARED,
    LEFT_OUT_AS_UNDATED,
    NEVER_COMPARED,
    blaming_left_out_sentence,
    is_undated,
    left_out_sentence,
    no_claims_sentence,
    partly_compared_left_out_sentence,
    reading_lines,
    sources_say,
    undated_left_out_sentence,
)
from salience.base.contracts import (
    STAGES,
    TERMINAL_STATES,
    Actor,
    Approval,
    ApproverKind,
    Cycle,
    CycleState,
    Event,
    Gate,
    Goal,
    GoalSpec,
    PublishTarget,
    Stage,
    called,
    is_agent,
    subject_digest,
)
from salience.base.holds import Hold, cause_of, is_due
from salience.base.payloads import (
    ClaimRecord,
    ClaimView,
    CreateSubject,
    CycleData,
    Detail,
    DisputedClaim,
    EvidenceSubject,
    HaltableStage,
    JobKey,
    PostSubject,
    PublishSubject,
    Subject,
    WordsOrder,
    is_about_posts,
    is_about_words,
    subject_claims,
)
from salience.base.permissions import (
    BY_PERMISSION,
    Ahead,
    Permission,
    PermissionStore,
    PermittedGate,
    goal_digest,
    refusal,
)
from salience.base.posting import CannotPost, NotAsAllowed, PostingPort, Problems
from salience.base.record import Note
from salience.base.said import StillSaid, a_person_decides
from salience.base.setup import SetupCheck
from salience.base.store import BaseStore, Conflict, EvidencePort, NewEvent, NotFound, utcnow
from salience.base.videos import Progress
from salience.intelligence.claims import checked_by_person, is_disputed
from salience.posting.ledger import Row
from salience.studio.accepting import is_as_it_was, why_not_acceptable
from salience.studio.production import (
    AcceptVideo,
    Change,
    ChangeRefused,
    ConfirmWords,
    SHORTEST_POST,
    Opening,
    Production,
    SettleUnknown,
    TextOrder,
    TextSettings,
    apply,
)
from salience.studio.store import CHANGED_MEANWHILE, StudioStore
from salience.told import NotAllowed, Refused, kind_and_place, stopped, words_of

logger = logging.getLogger("salience.base.orchestrator")

MAX_RESUMES = 3
MAX_TICK_FAILURES = 3
_SAVES = 3  # how often a cycle is sent back when others save it at the same moment
STAGE_DEADLINE_SECONDS = 900
MODE_GONE_SENTENCE = "This goal's mode no longer includes this step."
EVERY_RESEARCH_CLAIM_TURNED_DOWN = "Every claim the research found was turned down."
EVERY_RESEARCH_CLAIM_CONTRADICTED = "Every claim the research found was contradicted by its sources."
EVERY_RESEARCH_CLAIM_TURNED_DOWN_OR_CONTRADICTED = (
    "Every claim the research found was turned down or contradicted by its sources."
)
RESEARCH_CLAIMS_MISSING = "The claims the research found are missing."
SOME_RESEARCH_CLAIMS_MISSING = "Some claims the research found are missing."
NO_NEW_CLAIMS_SENTENCE = "Research produced no new claims to check."
RESEARCH_SOURCE_CANNOT_SEARCH_TOPIC = (
    "The research source cannot search for a video's topic, so there was no text to draft claims from."
)
RESEARCH_FOUND_NOTHING = "Research found nothing for this topic, so there were no claims to check."
RESEARCH_FOUND_NO_EXCERPT = (
    "Research found sources, but the one chosen for the video had no short excerpt to draft claims from."
)
# How the workflow refuses video research that found no source.
NO_FINDINGS_REASON = "video_research_no_findings"
# Why research proposed no claims, by the research plan status a video run records. Other runs, which record
# none (None), get NO_NEW_CLAIMS_SENTENCE.
_NO_CLAIMS_SENTENCES: dict[str | None, str] = {
    "topic_only": RESEARCH_SOURCE_CANNOT_SEARCH_TOPIC,
    "no_findings": RESEARCH_FOUND_NOTHING,
    "findings_unreviewed": RESEARCH_FOUND_NO_EXCERPT,
}
# How the workflow refuses research that could use none of its sources, and what to say when the run's record of
# why is missing or cannot be read.
_NO_SOURCE_USED_REASONS = frozenset({"research_none_about_topic", "research_relevance_not_checked"})
NO_SOURCE_USED_UNEXPLAINED = "Research could not use any of its sources, and the record of why could not be read."
RESEARCH_RUN_NOT_FOUND = "The research step could not be found."
NOTHING_MARKED_SENTENCE = "Nothing was marked; these claims are asked again only if later research finds them again."
PARKED_SENTENCE = "There was an error inside this system, so this was put aside."
SETUP_LOOKED_AT = "It is tried again by itself, to see whether what was missing is there now."
DOES_NOT_STOP = (
    "The earlier run of this step was asked to stop and still goes on after an hour, so no new one was begun. "
    "Look whether the worker is running, then let it go on. Or end it and start a new one."
)
RUN_LOST = "The run of the {} step was lost: the program that runs the steps does not know it any more, so it has stopped."
ASK_AGAIN_AFTER = timedelta(minutes=10)  # a run that was asked to stop and is still there after this may have been lost
CANNOT_BE_STOPPED = (
    "The earlier run of this step could not be asked to stop for an hour, so no new one was begun. "
    "Look whether Temporal and the worker are running, then let it go on. Or end it and start a new one."
)
GOAL_STOPPED_SENTENCE = "The goal was stopped, so this stopped too."
GOAL_BUDGET_USED_UP = "The goal's budget is used up."
GOAL_BUDGET_SET_ASIDE = (
    "The goal's budget is set aside for others that draw on it and are not finished; "
    "see `content base status` and end one to free it."
)
GOAL_BUDGET_UNAVAILABLE = "This goal's budget is missing or closed."
NO_ALLOWANCE_REASON = "this has no spending allowance"
RECORD_NOT_FOUND_REASON = "a record it needs was not found"
BRIEF_WRITTEN_SENTENCE = "The brief is written from the checked claims."
NO_VERIFIED_CLAIMS_SENTENCE = "The brief has no verified claims, so nothing can be written."

ZERO_SPEND_SENTENCE = (
    "The script passed its checks. Nothing was produced because this goal's spending limit is zero."
)
# The creative workflow refuses to make a video for a video intent, after writing its production plan.
VIDEO_INTENT_PRODUCTION_UNAVAILABLE = "video_intent_production_unavailable"
VIDEO_PLAN_READY_SENTENCE = (
    "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, "
    "so it made no video."
)

NO_PLACES = (
    "No place to post is set up on this installation. Set POSTING_PLACES and start it again."
)
TEXT_WAS_WRITTEN = "This goal posts nothing."
WAS_CHANGED = "The video was changed."
NOTHING_NEW = "Everything that research found was told in an earlier text of this goal, so there is nothing new to write."
_TEXTS_LOOKED_AT = 60  # the newest of a goal, for what they told
NO_PLACE_ON_THE_GOAL = "No place to post is set on this goal."
ONLY_A_VIDEO = "Only a video can be posted to this goal's places, and this installation has no tools to make one."
IS_BEING_POSTED = (
    "This video is on its way to one more place, so it cannot be changed. Stop that first, and post it again when it is "
    "changed."
)
REPLIES_NOT_DROPPED = "Replies to comments could not be dropped, so one that had a yes may still be sent."
IS_POSTED = (
    "This video is posted, or may be, so it cannot be changed. Take it down first, or start a new one instead."
)
# What has to be set up before a step can go on, by the code that a run gives.
_PART_OF = {"feeds_not_usable": "feeds", "no_judge": "relevance_judge"}
_NO_STUDIO = Hold("needs_setup", videos.NO_TOOLS_ANY_MORE, part="studio")
_NOWHERE_TO_POST = Problems((NO_PLACES,), part="places")
_NOWHERE = _NOWHERE_TO_POST.hold()
NOT_USED_AHEAD = "What was allowed ahead of time was not used, because a person has to look at this one."
NOT_ALLOWED_YET = "This goal's posts still need a yes for the way it is set now, so nothing more is sent until then."
NOTHING_LEFT_TO_ASK = "No post is left that needs a yes."
NOT_AHEAD_ANY_MORE = "What was allowed ahead of time does not cover this any more, so a person is asked."
ALLOWED_OTHERWISE = (
    "The goal or its permissions were changed after this was allowed, so it is asked about again before anything is paid."
)
NOT_AS_ALLOWED = "What would be posted has changed since the yes, so it is asked about again."
KEEPS_CHANGING = (
    "What would be posted came out different each time it was looked at, so nothing more was sent. "
    "Let it go on to try again."
)
_ASKS_ANEW = 3  # in a row, before a cycle whose posts never come out as they were shown is held
# What the publish gate asks about a video that another cycle made.
_OF_A_FINISHED_VIDEO = frozenset(
    {"production_id", "plan_job_id", "creative_job_id", "video_sha256", "picture_sha256", "go_ahead_used", "words"}
)
_GATES: dict[Stage, Gate] = {"evidence_gate": "evidence", "create_gate": "create", "publish_gate": "publish"}
# The stages that start a run, and the cycle data key its job id is kept under. The brief stage writes the brief from
# the research run's checked claims in place, and then starts a run only to plan a video.
JOB_KEYS: dict[Stage, JobKey] = {
    "research": "research_job_id",
    "brief": "plan_job_id",
    "creative": "creative_job_id",
    "publication": "publication_job_id",
}
_STEP_WORDS: dict[Stage, str] = {
    "research": "research",
    "brief": "brief",
    "creative": "creative",
    "publication": "publishing",
}
_GATE_WORDS: dict[Gate, str] = {
    "evidence": "evidence check",
    "create": "go-ahead to create",
    "publish": "go-ahead to publish",
}
WAITING_SENTENCES: dict[Gate, str] = {
    "evidence": "Waiting for a person to check the research claims.",
    "create": "Waiting for a person to allow the video to be made.",
    "publish": "Waiting for a person to allow publishing.",
}
# What a cycle remembers only from the yes, or from being resumed, until its posts are planned.
_ONLY_UNTIL_PLANNED: tuple[Literal["post_from", "posts_again", "asked_anew"], ...] = (
    "post_from",
    "posts_again",
    "asked_anew",
)
# What it remembers of its posts while it is held for them.
_HELD_KEYS: tuple[Literal["held_reason", "posts_hold", "post_ids", "asked_anew"], ...] = (
    "held_reason",
    "posts_hold",
    "post_ids",
    "asked_anew",
)
_IN_FLIGHT = ("running", "queued")
_VIDEO_IN_FLIGHT = (*_IN_FLIGHT, "stopping")  # a video's run tells its end only when nothing of it works any more
# What a person may still change a video after: its cycle ended by itself, and not because somebody stopped it.
_ENDED_BY_ITSELF = ("completed", "ended_at_ceiling")
RUN_TERMINAL = frozenset({"succeeded", "denied", "failed", "cancelled"})
HALT_KEYS: tuple[Literal["halt_requested_at", "halted_stage", "halt_failed"], ...] = (
    "halt_requested_at",
    "halted_stage",
    "halt_failed",
)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)

Step = tuple[Cycle, list[NewEvent]]


def _no_studio(spec: GoalSpec) -> Hold:
    return replace(_NO_STUDIO, sentence=videos.about(spec, _NO_STUDIO.sentence))


def plain_sentence(prefix: str, reason: Any) -> str:
    """Build a summary from outside text; ids in that text are replaced so summaries never carry them."""
    text = _UUID.sub("a record", str(reason or "")).strip().rstrip(".").strip()
    return f"{prefix}: {text}." if text else f"{prefix}."


def _as_read(subject: PostSubject) -> set[tuple[str, str, str | None, str]]:
    """Where the posts of a request go, as whom and with which words. The words can differ for the same video: a place
    may take less text than before, and then fewer sources fit."""
    return {(post["place_id"], post["account"], post["title"], post["text"]) for post in subject["posts"]}


def _refusal_sentence(prefix: str, reason: str) -> str:
    """A refusal that is already a sentence (capitalised, ending in ".", "!" or "?") as it stands; a fragment
    after `prefix`.

    Ids are replaced either way, so summaries never carry them.
    """
    text = _UUID.sub("a record", reason).strip()
    if text[:1].isupper() and text.endswith((".", "!", "?")):
        return text
    return plain_sentence(prefix, text)


def _may_not_say(why: str) -> Hold:
    return Hold("needs_owner", f"{why} {checks.LOOK_AGAIN}")


def _without_ids(sentence: str) -> str:
    return _UUID.sub("a record", sentence)


def _has_a_run(stage: Stage) -> TypeIs[HaltableStage]:
    """Whether this stage starts a run, which can be asked to stop."""
    return stage in JOB_KEYS


def waiting_sentence(approval: Approval) -> str:
    """What a cycle waits for while a person has this request."""
    goes_out = going_out.waits_for_a_person(approval.subject)
    if goes_out is not None:
        return goes_out
    most = spending.most_micros(approval.subject) if approval.gate == "create" else 0
    return spending.waits_for_money(most) if most > 0 else WAITING_SENTENCES[approval.gate]


def stop_not_sent(cycle: Cycle) -> bool:
    """Whether this cycle has stopped but its run could not be asked to, or may be there without the cycle knowing its
    id. Ending the cycle again then asks again."""
    return cycle.state == "stopped" and (cycle.data.get("halt_failed", False) or "run_key" in cycle.data)


def replies_being_sent(count: int) -> str:
    """What a stop came too late for; empty when there is nothing."""
    if not count:
        return ""
    what = "One reply to a comment was" if count == 1 else f"{count} replies to comments were"
    return f"{what} being sent at that moment and may appear. It is not tried again."


def _goes_on(run: ControlCreativeRun | None, data: CycleData) -> bool:
    """Whether a held cycle's order of a video's run still stands: nobody asked the run to stop, and it has not ended.
    One that is not found may not be booked yet."""
    if "production_id" not in data or "halt_requested_at" in data:
        return False
    return "run_key" in data if run is None else run.state in _IN_FLIGHT


def stage_job_id(stage: Stage, data: CycleData) -> str | None:
    """The id of the run this stage started, if it starts one and has."""
    key = JOB_KEYS.get(stage)
    return data.get(key) if key else None


class _MovedOn(Exception):
    """Another process saved the cycle meanwhile."""


class _StartFailed(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class _NoClaims:
    """This cycle's research proposed no claims; `sentence` says why, as far as its run recorded, and `code` as `holds`
    knows it."""

    sentence: str
    code: str | None


@dataclass(frozen=True)
class _ResearchClaims:
    """The claims this cycle's research proposed, as stored now."""

    claims: list[ClaimRecord]
    # False for live research from before claims were compared, or whose record of it cannot be read. The offline source
    # has nothing to compare, which is as good as compared.
    were_compared: bool


class Orchestrator:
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
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """`videos` is None on a stack without tools that make videos. Then no goal gets one. Without `posting` no video
        is put anywhere. `setup` can tell of parts outside this program whether they are set up now."""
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
        self._zones: dict[str, str] = {}  # each goal's time zone, for the times that its timeline tells
        self._progress = Progress()
        self._locks: dict[str, asyncio.Lock] = {}
        self._failures: dict[str, int] = {}
        self._stop_lines: dict[str, str] = {}

    def _lock(self, cycle_id: str) -> asyncio.Lock:
        """Serialise steps on one cycle within this process (not re-entrant)."""
        return self._locks.setdefault(cycle_id, asyncio.Lock())

    # Public API

    async def start_cycle(self, goal_id: str, actor: Actor) -> Cycle:
        _require_owner(actor)
        goal = await self._store.get_goal(goal_id)
        if goal.stopped:
            raise Refused("goal is stopped")
        if actor.is_person:
            return await self._store.create_cycle(goal_id, [NewEvent("cycle_started", "It was started.")])
        says = f"{actor.called} started it."
        told = (Note("start", actor.label, says, {"goal_id": goal_id}),)
        return await self._store.create_cycle(goal_id, [NewEvent("cycle_started", says, recorded=told)])

    async def post_finished(self, cycle: Cycle, goal_id: str, actor: Actor) -> Cycle:
        """Begin at the publish gate of a goal of its own with the video or the text that `cycle` made. All that is asked
        and checked there is what any post has to pass."""
        _require_owner(actor)
        async with self._lock(cycle.cycle_id):
            # Under the lock that a change of the video takes too, so neither begins in the middle of the other.
            now = await self._store.get_cycle(cycle.cycle_id)
            is_the_same = all(now.data.get(name) == cycle.data.get(name) for name in ("video_sha256", "words"))
            what = "text" if "words" in cycle.data else "video"
            if now.state not in _ENDED_BY_ITSELF or not is_the_same:
                raise Conflict(f"This {what} is being changed. Post it when it is finished again.")
            kept = {name: value for name, value in now.data.items() if name in _OF_A_FINISHED_VIDEO}
            data = cast(CycleData, {"attempts": {}, **copy.deepcopy(kept)})
            says = f"{actor.called} wants to post a {what} that is finished."
            told = Note("start", actor.label, says, {"goal_id": goal_id, "made_in": cycle.cycle_id})
            event = NewEvent("cycle_started", says, {"made_in": cycle.cycle_id}, recorded=(told,))
            return await self._store.create_cycle(goal_id, [event], begin=("publish_gate", data))

    async def post_text(self, goal_id: str, order: WordsOrder, actor: Actor) -> Cycle:
        """Begin at the publish gate of a goal of its own with words that have no video. A person is always asked."""
        _require_owner(actor)
        says = f"{actor.called} wants to post {'a thread' if len(order['parts']) > 1 else 'a text'}."
        event = NewEvent("cycle_started", says, recorded=(Note("start", actor.label, says, {"goal_id": goal_id}),))
        data = cast(CycleData, {"attempts": {}, "words": order})
        return await self._store.create_cycle(goal_id, [event], begin=("publish_gate", data))

    async def advance(self, cycle_id: str) -> Cycle:
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if await self._was_answered(cycle):
                # Whoever answered has shown that everything can be reached, so nothing is waited for.
                cycle = self._as_it_was(cycle, copy.deepcopy(cycle.data))
            step = await self._step(cycle)
            if step is None:
                return cycle
            updated, events = step
            try:
                return await self._store.save_cycle(updated, _with_runs_recorded(cycle, updated, events))
            except Conflict:
                # Side effects of the lost step are safe to repeat: control starts reuse the
                # same idempotency key and gates reuse their unconsumed approval.
                now = await self._store.get_cycle(cycle_id)
                await self._stop_what_was_lost(updated, now, cycle.data.get("run_key"))
                return now

    async def _stop_what_was_lost(self, lost: Cycle, now: Cycle, run_key: str | None) -> None:
        """A step lost its save to a stop or to a change of the video, which cannot have seen the run that the step had
        just started. When asking it to stop fails too, a stopped cycle still has the run's key, so the status tells it
        and the next stop asks again. Another process that did the step as well has the same run, and that goes on."""
        is_over = now.state in TERMINAL_STATES
        if not _has_a_run(lost.stage) or (run_key is None and not is_over):
            return
        is_wanted = not is_over and now.data.get("run_key") == run_key
        job_id = stage_job_id(lost.stage, lost.data)
        if job_id is not None and not is_wanted and job_id != stage_job_id(lost.stage, now.data):
            await self._cancel_run(lost.stage, job_id)

    async def run_until_blocked(self, cycle_id: str, max_steps: int = 40) -> Cycle:
        cycle = await self._store.get_cycle(cycle_id)
        for _ in range(max_steps):
            after = await self.advance(cycle_id)
            changed = after.revision != cycle.revision
            cycle = after
            if not changed or cycle.state != "running":
                break
        return cycle

    async def tick(self) -> int:
        try:
            await self._approvals.expire_due()
        except Exception:
            logger.exception("Expiring approval requests failed; advancing cycles anyway")
        try:
            # Finished cycles' budgets refuse further reservations, and their unspent limit returns to the goal.
            await self._budgets.close_finished()
        except Exception:
            logger.exception("Closing finished cycle budgets failed; advancing cycles anyway")
        touched = 0
        for cycle in await self._store.list_due_cycles(self._clock()):
            try:
                touched += await self._try_again(cycle.cycle_id)
            except Exception:
                logger.exception("Trying cycle %s again failed; it is tried in the next round", cycle.cycle_id)
        for cycle in await self._store.list_active_cycles():
            try:
                after = await self.run_until_blocked(cycle.cycle_id)
            except Exception as error:
                logger.error("Advancing cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
                touched += await self._count_failure(cycle.cycle_id, error)
                continue
            self._failures.pop(cycle.cycle_id, None)
            touched += after.revision != cycle.revision
        return touched + await self._look_after_held_posts()

    async def _count_failure(self, cycle_id: str, error: Exception) -> int:
        """Park a cycle after its third consecutive failed tick. Returns 1 when it was parked.

        When the database or Temporal was away, it is looked at again by itself, with all that it had.
        """
        failures = self._failures.get(cycle_id, 0) + 1
        if failures < MAX_TICK_FAILURES:
            self._failures[cycle_id] = failures
            return 0
        self._failures.pop(cycle_id, None)
        try:
            async with self._lock(cycle_id):
                cycle = await self._store.get_cycle(cycle_id)
                if cycle.state not in ("running", "waiting"):
                    return 0
                data = copy.deepcopy(cycle.data)
                if tries.is_outage(error):
                    zone = self._zones.get(cycle.goal_id, "UTC")
                    comes = tries.out_of_reach(data, cycle.state, self._clock(), zone)
                    step = self._hold_as(cycle, data, comes, detail={"error": type(error).__name__})
                else:
                    hold = Hold("needs_owner", PARKED_SENTENCE)
                    step = self._held(cycle, data, hold, {"error": type(error).__name__})
                    if cycle.state == "waiting":
                        tries.park(data, cycle.state, self._clock())  # its request stays open, and an answer counts
                await self._store.save_cycle(*step)
        except Exception:
            logger.exception("Parking cycle %s failed", cycle_id)
            return 0
        return 1

    def _as_it_was(self, cycle: Cycle, data: CycleData) -> Cycle:
        """The cycle as it was before it was put aside, as when the database or Temporal was away: the same stage, run, key and open request. So an
        answer that was given meanwhile counts, and a run that was ordered is only looked at."""
        before = data["parked"]
        before["tries"], before["looked_at"] = before["tries"] + 1, self._clock().isoformat()
        data.pop("held_reason", None)
        return replace(cycle, state=before["state"], data=data)

    async def _was_answered(self, cycle: Cycle) -> bool:
        """Whether a cycle was put aside while it waited for a person, and they have answered since."""
        if cycle.state != "held" or cycle.data.get("parked", {}).get("state") != "waiting":
            return False
        if cycle.pending_approval_id is None:
            return False
        request = await self._store.get_approval(cycle.pending_approval_id)
        return request.status != "pending" and request.status != "expired"

    async def _try_again(self, cycle_id: str) -> int:
        """Go on by itself with a held cycle whose time has come. Returns 1 when it goes on.

        Saved with the cycle's revision, so of two processes one goes on with it. It never counts as one of the owner's
        resumes. Only research is begun anew; everywhere else the step is looked at again as it stands (see `tries`).
        """
        async with self._lock(cycle_id):
            cycle, now = await self._store.get_cycle(cycle_id), self._clock()
            if cycle.state != "held" or cycle.retry_at is None or not is_due(cycle.retry_at, now):
                return 0
            goal, data = await self._store.get_goal(cycle.goal_id), copy.deepcopy(cycle.data)
            events: list[NewEvent] = []
            if goal.stopped:
                goes_on = replace(cycle, state="running", data=data)  # and its next step stops it
            elif "parked" in data:
                goes_on = self._as_it_was(cycle, data)
            else:
                part = data.get("held_part")
                if cycle.hold_cause == "needs_setup" and await self._is_set_up(part, goal) is False:
                    return await self._look_later(replace(cycle, retry_at=now + tries.LOOK_AT_SETUP))
                if cycle.stage == "research":
                    not_yet, events = await self._begin_anew(cycle, data)
                    if not_yet is not None:
                        return await self._look_later(not_yet, events)
                tries.count_try(data, cycle.stage)
                data.pop("held_reason", None)
                goes_on = replace(cycle, state="running", data=data)
                if cycle.hold_cause == "needs_setup":
                    events = [*events, NewEvent("tried_again", SETUP_LOOKED_AT, {"stage": cycle.stage})]
            try:
                await self._store.save_cycle(goes_on, events)
            except Conflict:
                return 0  # another process goes on with it, or somebody has stopped it
            return 1

    async def _look_later(self, cycle: Cycle, events: Sequence[NewEvent] = ()) -> int:
        try:
            await self._store.save_cycle(cycle, events)
        except Conflict:
            pass
        return 0

    async def _begin_anew(self, cycle: Cycle, data: CycleData) -> tuple[Cycle | None, list[NewEvent]]:
        """Forget the run of a research step, so that the next one is begun. One that has succeeded meanwhile is kept.
        No cycle when it is done; otherwise the one to save, because the run was asked to stop and still goes on."""
        events: list[NewEvent] = []
        run = await self._earlier_run(cycle.stage, data.get("research_job_id"))
        if run is not None and run.state not in RUN_TERMINAL:
            events = await self._ask_to_stop("research", data, again=True)
            run = await self._earlier_run(cycle.stage, run.job_id)
            if run is not None and run.state not in RUN_TERMINAL:
                return self._look_at_the_stop_later(cycle, data, events)
        if run is None or run.state != "succeeded":
            data.pop("research_job_id", None)
            data.pop("stage_started_at", None)
        for key in HALT_KEYS:
            data.pop(key, None)
        data.pop("stop_looks", None)
        return None, events

    def _look_at_the_stop_later(self, cycle: Cycle, data: CycleData, events: list[NewEvent]) -> Step:
        """Wait a little longer each time for a run that goes on although it has to stop. In the end its owner is asked."""
        later = tries.next_look_at_a_stop(data, self._clock())
        if later is not None:
            return replace(cycle, data=data, retry_at=later), events
        sentence = CANNOT_BE_STOPPED if data.get("halt_failed") else DOES_NOT_STOP
        held, told = self._held(cycle, data, Hold("needs_owner", sentence))
        return held, [*events, *told]

    def _was_asked_long_ago(self, data: CycleData) -> bool:
        asked = data.get("halt_requested_at")
        return asked is not None and self._clock() - datetime.fromisoformat(asked) >= ASK_AGAIN_AFTER

    def may_be_asked_again(self, cycle: Cycle) -> bool:
        """Whether stopping a stopped cycle once more can do anything: its run was never asked, or has not ended since."""
        return stop_not_sent(cycle) or (cycle.state == "stopped" and self._was_asked_long_ago(cycle.data))

    async def stop_left_over(self, cycle_id: str, stage: Stage, job_id: str) -> None:
        """Ask a run to stop whose cycle is over already."""
        cycle = await self._store.get_cycle(cycle_id)
        if not _has_a_run(stage) or cycle.data.get("halted_stage") == stage:
            return
        if await self._cancel_run(stage, job_id) == "asked":
            # So that it is told as asked, and for how long: asking again does not make it younger.
            async with self._lock(cycle_id):
                cycle = await self._store.get_cycle(cycle_id)
                if job_id not in cycle.data.get("left_over_asked", {}):
                    data = copy.deepcopy(cycle.data)
                    data["left_over_asked"] = {job_id: self._clock().isoformat()}
                    await self._store.save_cycle(replace(cycle, data=data), [])

    def _can_look(self, part: str | None) -> bool:
        return part is not None and (part in self._setup or part in ("studio", "places") or part.startswith("place:"))

    async def _is_set_up(self, part: str | None, goal: Goal) -> bool | None:
        """Whether what was missing is there now. None when nobody here can tell, so that only trying the step shows it.
        Free, and nothing is started by asking."""
        if part is None or not self._can_look(part):
            return None
        if part == "studio":
            return self._videos is not None
        try:
            if part in self._setup:
                return await self._setup[part](goal)
            return self._posting is not None and await self._posting.is_set_up(goal, part)
        except Exception as error:
            # Only the type: the text of an error can hold an address or a key.
            logger.error("Asking whether %s is set up failed (%s).", part, type(error).__name__)
            return False

    async def resume(self, cycle_id: str, actor: Actor) -> Cycle:
        _require_owner(actor)
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if cycle.state != "held":
                raise Refused("This is not held, so there is nothing to let go on.")
            if "parked" in cycle.data:
                # Nothing failed but the look. So nothing is begun anew, and it is none of the owner's three tries.
                back = self._as_it_was(cycle, copy.deepcopy(cycle.data))
                return await self._store.save_cycle(back, [_resumed(cycle, actor)])
            has_places = bool((await self._store.get_goal(cycle.goal_id)).spec.places)
            if has_places and cycle.stage == "publication":
                return await self._resume_posts(cycle, actor)
            data = copy.deepcopy(cycle.data)
            attempts = data.setdefault("attempts", {})
            tries.owner_goes_on(data, cycle.stage)
            job_key = JOB_KEYS.get(cycle.stage)
            ordered = copy.deepcopy(data)
            await self._find_lost_run(cycle.stage, data)
            earlier = await self._ended_run(cycle.stage, data)
            if earlier is not None and earlier.state not in RUN_TERMINAL and data.get("halt_failed"):
                # It never heard that it should stop, so it is asked once more now.
                await self._cancel_run(cast(HaltableStage, cycle.stage), earlier.job_id)
                earlier = await self._earlier_run(cycle.stage, earlier.job_id)
            goes_on = _goes_on(earlier, data)
            if goes_on:
                # The cycle was only parked. It takes its run up again, or orders it once more by the same key, which
                # begins one that was booked and never began. A start that is only slow then is this very run.
                data = ordered
            elif earlier is not None and earlier.state not in RUN_TERMINAL:
                raise Refused("The earlier run of this step has not stopped yet.")
            elif earlier is None or earlier.state != "succeeded":
                # Retry under the next attempt. A run that succeeded meanwhile is kept for the next advance.
                used = attempts.get(cycle.stage, 0)
                # Asking whether a place can be used starts nothing, so it may be done as often as the owner likes.
                if used >= MAX_RESUMES and not (has_places and cycle.stage == "publish_gate"):
                    raise Refused("this step has been resumed too many times")
                attempts[cycle.stage] = used + 1
                if job_key:
                    data.pop(job_key, None)
                data.pop("run_key", None)
                if cycle.stage == "brief":
                    data.pop("video_revision", None)
            if not goes_on:
                data.pop("stage_started_at", None)
            data.pop("held_reason", None)
            # Any run asked to stop has ended (checked above), so its stop request is history.
            for key in HALT_KEYS:
                data.pop(key, None)
            updated = replace(cycle, state="running", data=data, pending_approval_id=None)
            saved = await self._store.save_cycle(
                updated, [_resumed(cycle, actor)]
            )
        # Outside the lock: advance takes it itself.
        if cycle.stage in _GATES:
            return await self.advance(cycle_id)
        return saved

    async def _earlier_run(self, stage: Stage, job_id: str | None) -> Any:
        """The run this stage started, read now; None when it started none."""
        getters = {
            "research": self._control.get_intelligence,
            "brief": self._control.get_creative,
            "creative": self._control.get_creative,
            "publication": self._control.get_publication,
        }
        get = getters.get(stage)
        if not job_id or get is None:
            return None
        return await get(job_id)

    async def _ended_run(self, stage: Stage, data: CycleData) -> Any:
        """The run of a step that is over, read now. A video's run that was asked to stop and still goes on is asked
        once more: its workflow can be gone without a word, and only asking finds that out."""
        job_id = stage_job_id(stage, data)
        run = await self._earlier_run(stage, job_id)
        if run is None or run.state in RUN_TERMINAL or "production_id" not in data:
            return run
        if "halt_requested_at" not in data and run.state != "stopping":
            return run
        if _has_a_run(stage):
            await self._cancel_run(stage, job_id)
        return await self._earlier_run(stage, job_id)

    async def _find_lost_run(self, stage: Stage, data: CycleData) -> None:
        """Take up a run that was started when the save after it failed, by the key that was saved before it."""
        if "run_key" not in data or stage_job_id(stage, data) is not None:
            return
        run = await self._control.find_video(data["run_key"])
        if run is not None:
            data[JOB_KEYS[stage]] = run.job_id
            del data["run_key"]

    async def advise(self, approval: Approval, actor: Actor, action: Literal["approve", "reject"], reason: str) -> None:
        """Write down what an agent says of a request that a person answers. It changes nothing: the request stays open,
        and the person reads this beside it. The same advice once more is not written again."""
        said: Detail = {"approval_id": approval.approval_id, "by": actor.label, "action": action, "reason": reason.strip()}
        async with self._lock(approval.cycle_id):
            for _ in range(_SAVES):
                cycle = await self._store.get_cycle(approval.cycle_id)
                before = advice_on(approval.approval_id, await self._store.list_events(cycle.cycle_id))
                if any(_shown_advice(one) == _shown_advice(said) for one in before):
                    return
                if cycle.pending_approval_id != approval.approval_id:
                    raise Conflict("This request is not open any more.")
                yes = "yes" if action == "approve" else "no"
                event = NewEvent("advised", f"{actor.called} advises {yes}. A person still decides.", said)
                try:
                    await self._store.save_cycle(cycle, [event])
                    return
                except Conflict:
                    continue
        raise Conflict("This video is moving on just now. Try again in a moment.")

    async def end(
        self,
        cycle_id: str,
        actor: Actor,
        *,
        summary: str | None = None,
        notify: bool = True,
        pressed_at: datetime | None = None,
    ) -> Cycle:
        """Stop a cycle that has not finished, cancelling its open request and any run of a step still going.

        A cycle that has stopped stays as it is, except that its run is asked again if it could not be asked before.
        `summary` is the timeline line and the reason recorded on a cancelled request; without one it says who ended it. A caller that
        ends many cycles at once passes `notify=False` and sends one notification itself. It gives `pressed_at`, when it
        began, since the runner may come to a cycle before it does.
        """
        _require_owner(actor)
        summary = summary or f"{actor.called} ended it."
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            again = self.may_be_asked_again(cycle)
            if cycle.state in TERMINAL_STATES and not again:
                return cycle
            data, events = await self._halt_in_flight(cycle, summary, pressed_at)
            if not again:
                data["stopped_at"] = self._clock().isoformat()
                told = Note("stop", actor.label, _without_ids(summary), {"cycle_id": cycle_id, "stage": cycle.stage})
                events = [NewEvent("stopped", summary, notify=notify, recorded=(told,)), *events]
            elif not events and data == cycle.data:
                return cycle
            left = await self.replies_left(cycle)
            events += [NewEvent("replies_left", left, notify=True)] if left else []
            updated = replace(cycle, state="stopped", pending_approval_id=None, data=data)
            return await self._store.save_cycle(updated, events)

    async def replies_left(self, cycle: Cycle) -> str:
        """Drop the replies under a cycle's posts that were not sent, and tell what may still go out. Never raises: a stop
        must always stop the cycle."""
        if self._posting is None:
            return ""
        try:
            workspace_id = (await self._store.get_goal(cycle.goal_id)).spec.workspace_id
            being_sent = await self._posting.drop_replies(workspace_id, cycle.goal_id, cycle.cycle_id)
        except Exception as error:
            logger.error("Dropping the replies of cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
            return REPLIES_NOT_DROPPED
        return replies_being_sent(being_sent)

    async def stop_goal(self, goal_id: str, actor: Actor, *, line: str | None = None) -> Goal:
        """`line` is for a caller that ends the cycles itself and sends one notification for all. A tick that comes
        to a cycle first then writes the same line, and no notification."""
        _require_owner(actor)
        if line is None:
            self._stop_lines.pop(goal_id, None)
        else:
            self._stop_lines[goal_id] = line
        return await self._store.stop_goal(goal_id, who=actor.label)

    # Step machine

    async def _step(self, cycle: Cycle) -> Step | None:
        if cycle.state in TERMINAL_STATES or cycle.state == "held":
            return None
        goal = await self._store.get_goal(cycle.goal_id)
        self._zones[goal.goal_id] = goal.spec.time_zone or "UTC"
        if goal.stopped:
            line = self._stop_lines.get(goal.goal_id)
            halted, asked = await self._halt_in_flight(cycle, line or "The goal was stopped.")
            step = self._to(
                replace(cycle, pending_approval_id=None),
                halted,
                state="stopped",
                kind="stopped",
                summary=line or GOAL_STOPPED_SENTENCE,
                notify=line is None,
            )
            return step[0], [*step[1], *asked]
        data = copy.deepcopy(cycle.data)
        data.setdefault("attempts", {})
        if cycle.state == "waiting":
            if not cycle.pending_approval_id:
                return self._held(cycle, data, Hold("needs_owner", "This lost track of its approval request."))
            approval = await self._store.get_approval(cycle.pending_approval_id)
            if approval.status in ("pending", "approved") and await self._was_changed(data):
                # The video was changed, and the program ended before its cycle went back.
                return self._plan_again(cycle, goal, data)
            if approval.status == "pending" and cycle.stage in ("create_gate", "publish_gate"):
                gone = await self._not_said_any_more(goal, data)
                if gone is not None:  # whoever answers has to know, so they are not left with the question as it was
                    says = VIDEO_SAYS_TOO_MUCH if goal.spec.text is None else TEXT_SAYS_TOO_MUCH
                    await self._approvals.cancel(approval.approval_id, says)
                    return self._held(replace(cycle, pending_approval_id=None), data, _may_not_say(gone))
            return await self._on_decision(cycle, goal, data, approval)
        if "change" in data:
            return (await self._finish_change(cycle, goal, data))[0]
        if self._beyond_mode(cycle, goal, data):
            await self._find_lost_run(cycle.stage, data)
            if self._beyond_mode(cycle, goal, data):
                return self._mode_gone(cycle, data, await self._left_by(cycle))
        if cycle.stage in _GATES:
            return await self._open_gate(cycle, goal, data)
        try:
            if cycle.stage == "research":
                return await self._research(cycle, goal, data)
            if cycle.stage == "brief":
                return await self._brief(cycle, goal, data)
            if cycle.stage == "creative":
                return await self._creative(cycle, goal, data)
            return await self._publication(cycle, goal, data)
        except _StartFailed as failed:
            word = _STEP_WORDS[cycle.stage]
            summary = _refusal_sentence(f"The {word} step could not start", failed.message)
            return self._held(cycle, data, Hold("needs_owner", summary), {"reason": failed.message})

    async def _halt_in_flight(
        self, cycle: Cycle, reason: str, pressed_at: datetime | None = None
    ) -> tuple[CycleData, list[NewEvent]]:
        """Cancel what is still running for this cycle.

        Returns the cycle data to save (with `halt_requested_at` and `halted_stage` when a
        cancellation was requested) and the "asked to stop" events. The runs may take a moment to
        stop, so the events only say they were asked.
        """
        if cycle.pending_approval_id:
            await self._approvals.cancel(cycle.pending_approval_id, reason)
        data = copy.deepcopy(cycle.data)
        events = await self._drop_change(data, reason)
        left = await self._left_by(cycle)
        if left:
            events.append(NewEvent("posts_stay", _without_ids(left)))
        if not _has_a_run(cycle.stage):
            return data, events
        # Only the step the cycle is at can still have a run going: a cycle moves on when that run has succeeded.
        try:
            await self._find_lost_run(cycle.stage, data)
        except Exception:
            # The cycle stops all the same. It keeps the key, so the status does not call it quiet.
            logger.exception("Looking for a run of cycle %s failed", cycle.cycle_id)
        return data, [*events, *await self._ask_to_stop(cycle.stage, data, pressed_at=pressed_at)]

    async def _drop_change(self, data: CycleData, reason: str) -> list[NewEvent]:
        """Give up a change that was let in and not finished, since its cycle stops."""
        pending = data.pop("change", None)
        if pending is None:
            return []
        if pending["approval_id"]:
            await self._approvals.cancel(pending["approval_id"], reason)
        by = pending["changed_by"]
        whose = f"The last change, by an{called(by)[2:]}," if is_agent(by) else "The owner's last change"
        return [NewEvent("change_dropped", f"{whose} was not carried out.", {"by": by})]

    async def _ask_to_stop(
        self, stage: HaltableStage, data: CycleData, *, again: bool = False, pressed_at: datetime | None = None
    ) -> list[NewEvent]:
        """Ask the stage's run to stop and record that in `data`; returns the timeline line, if any.

        The run may take a while to stop, so the line only says it was asked. When asking failed the
        halt is still recorded (with `halt_failed`), so the status keeps listing the run until a read
        shows it ended, and the next stop asks again. A request that went out is only repeated after a while,
        because its run may have been lost, and only asking finds that out.
        `again`: nobody asked for this, so a try that fails like the one before is not told once more.
        `pressed_at`: when somebody pressed stop. A try that failed since then was for the same press, which is told
        once however often it is tried.
        """
        asked = data.get("halt_requested_at")
        same_press = pressed_at is not None and asked is not None and datetime.fromisoformat(asked) >= pressed_at
        failed_before = (again or same_press) and data.get("halt_failed", False)
        went_out = "halt_requested_at" in data and not data.get("halt_failed")
        if went_out and not again and not self._was_asked_long_ago(data):
            return []
        outcome = await self._cancel_run(stage, stage_job_id(stage, data))
        if outcome is None:
            # There is nothing left to stop, so an earlier request that failed no longer matters.
            for key in HALT_KEYS:
                data.pop(key, None)
            return []
        word = _STEP_WORDS[stage]
        if outcome == "gone":
            for key in HALT_KEYS:
                data.pop(key, None)
            return [NewEvent("run_lost", RUN_LOST.format(word), {"stage": stage})]
        if went_out or (outcome == "failed" and failed_before):
            return []  # it says nothing new
        data["halt_requested_at"] = self._clock().isoformat()
        data["halted_stage"] = stage
        if outcome == "failed":
            data["halt_failed"] = True
            summary = f"The {word} step could not be asked to stop; it may still be running."
            return [NewEvent("stop_failed", summary, {"stage": stage})]
        data.pop("halt_failed", None)
        return [NewEvent("stop_requested", f"The {word} step was asked to stop.", {"stage": stage})]

    async def _cancel_run(self, stage: HaltableStage, job_id: str | None) -> Literal["asked", "failed", "gone"] | None:
        """Ask a step's run to stop. Never raises: a stop must always stop the cycle.

        None when there was nothing to ask (no run, a finished run, or the control plane sent
        nothing), "asked" when the request went out, "failed" when sending it failed, "gone" when the program that runs
        the steps surely has no such run any more, so that it counts as ended.
        """
        if not job_id:
            return None
        run: ControlIntelligenceRun | ControlCreativeRun | ControlPublicationRun | None
        try:
            if stage == "research":
                run = await self._control.get_intelligence(job_id)
            elif stage in ("brief", "creative"):
                run = await self._control.get_creative(job_id)
            else:
                run = await self._control.get_publication(job_id)
        except Exception:
            # Unsure whether it still runs, so it is asked to stop anyway.
            logger.exception("Reading the %s run %s failed; asking it to stop anyway", stage, job_id)
        else:
            if run is None or run.state in RUN_TERMINAL:
                return None
        sent: ControlIntelligenceRun | ControlCreativeRun | ControlPublicationRun | None
        try:
            if stage == "research":
                sent = await self._control.cancel_intelligence(job_id)
            elif stage in ("brief", "creative"):
                sent = await self._control.cancel_creative(job_id)
            else:
                sent = await self._control.cancel_publication(job_id)
        except Exception:
            logger.exception("Asking the %s run %s to stop failed; the cycle stops anyway", stage, job_id)
            return "failed"
        if sent is None:
            return None
        return "gone" if sent.output.get("lost") else "asked"

    @staticmethod
    def _beyond_mode(cycle: Cycle, goal: Goal, data: CycleData) -> bool:
        """True when this cycle is about to open a gate or start a stage its goal's mode no longer reaches.

        A gate counts as the stage it guards. A stage job already started is left to finish.
        """
        index = STAGES.index(cycle.stage)
        if cycle.stage in _GATES:
            index += 1
        elif stage_job_id(cycle.stage, data):  # `run_key` alone may be an order that was never started
            return False
        return index > STAGES.index(policy.last_stage(goal.spec.mode))

    def _key(self, cycle: Cycle, data: CycleData) -> str:
        return f"base:{cycle.cycle_id}:{cycle.stage}:{tries.tries_so_far(data, cycle.stage)}"

    async def _job(
        self,
        cycle: Cycle,
        data: CycleData,
        start: Callable[[str], Awaitable[Any]],
        get: Callable[[str], Awaitable[Any]],
    ) -> tuple[Any, bool]:
        """Start the stage's run once, or read the one it started. Only stages in JOB_KEYS start a run."""
        job_key = JOB_KEYS[cycle.stage]
        job_id = data.get(job_key)
        if job_id:
            return await get(job_id), False
        try:
            run = await start(self._key(cycle, data))
        except KeyError as exc:
            # A KeyError's message is the missing key, usually an id; summaries never carry ids.
            raise _StartFailed(RECORD_NOT_FOUND_REASON) from exc
        except (PermissionError, ValueError) as exc:
            raise _StartFailed(self._why(cycle, exc)) from exc
        data[job_key] = run.job_id
        data["stage_started_at"] = self._clock().isoformat()
        return run, True

    def _past_deadline(self, data: CycleData) -> bool:
        started_at = data.get("stage_started_at")
        if not started_at:
            return False
        elapsed = self._clock() - datetime.fromisoformat(started_at)
        return elapsed > timedelta(seconds=STAGE_DEADLINE_SECONDS)

    async def _pending_or_failed(
        self, cycle: Cycle, data: CycleData, run: Any, started: bool, detail: Detail | None = None
    ) -> Step | None:
        """Handle a run that has not succeeded. Returns None when nothing changed.

        `detail` is what else the event of a refused or failed run should carry.
        """
        word = _STEP_WORDS[cycle.stage]
        if run is not None and run.state in _IN_FLIGHT:
            if started:
                return self._to(cycle, data, kind="stage_started", summary=f"The {word} step started.")
            if self._past_deadline(data):
                asked = await self._ask_to_stop(cycle.stage, data) if _has_a_run(cycle.stage) else []
                late = f"The {word} step has not finished after 15 minutes."
                held, events = self._held(cycle, data, Hold(cause_of(cycle.stage, "run_overdue"), late))
                return held, [*events, *asked]
            return None
        if run is None:
            return self._held(cycle, data, Hold("needs_owner", f"The {word} step could not be found."))
        reason = run.output.get("denial_reason")
        code = run.output.get("failure_code") or reason
        prefix = f"The {word} step was refused" if run.state == "denied" else f"The {word} step did not finish"
        hold = Hold(cause_of(cycle.stage, code), _refusal_sentence(prefix, str(reason or "")), part=_PART_OF.get(str(code)))
        return self._held(cycle, data, hold, {"reason": reason, **(detail or {})})

    async def _research(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        spec = goal.spec
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_intelligence(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                niche=spec.niche,
                dry_run=True,
                idempotency_key=key,
                video_intent=spec.video_intent.model_dump(mode="json") if spec.video_intent else None,
            ),
            self._control.get_intelligence,
        )
        relevance = research_relevance(run.output) if run is not None else None
        # The whole record goes in the detail. What was left out is outside text, so no sentence quotes it.
        checked: Detail = relevance.model_dump(mode="json") if relevance is not None else {}
        if run is not None and run.state == "denied":
            sentence = _no_source_refusal_sentence(run.output, relevance)
            if sentence is not None:
                # Say what the refusal means, and keep the code in the detail.
                reason = run.output.get("denial_reason")
                explains = relevance is not None and relevance.outcome != "kept"
                code = relevance.outcome if relevance is not None and explains else str(reason)
                hold = Hold(cause_of("research", code), sentence, part=_PART_OF.get(code))
                return self._held(cycle, data, hold, {"reason": reason, **checked})
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started, checked)
        opportunities = run.output.get("opportunity_ids") or []
        if not opportunities:
            nothing = Hold(cause_of("research", "no_opportunities"), "Research found nothing worth making.")
            return self._held(cycle, data, nothing, checked)
        data["opportunity_id"] = opportunities[0]
        data["first_brief_id"] = run.output.get("content_brief_id")
        read = _reading_events(research_reading(run.output))
        if policy.last_stage(spec.mode) == "research":
            ended, events = self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="Research finished, and this goal's mode stops after research.",
                notify=True,
                detail=checked,
            )
            return ended, [*read, *events]
        finished, events = self._to(
            cycle,
            data,
            stage="evidence_gate",
            kind="stage_finished",
            summary=_research_finished_sentence(relevance),
            detail=checked,
        )
        return finished, [*events, *read]

    async def _brief(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Write the brief from the research run's own claims as they were checked; nothing is researched again.

        That is done in place, so there is no run to wait for or cancel, and doing it again (after a lost save or a
        resume) gives the same brief. On a stack with tools for it, a goal with a video intent then has its video
        planned from that brief, which is a run.
        """
        if self._videos is None and ("production_id" in data or goal.spec.text is not None):
            return self._held(cycle, data, _no_studio(goal.spec))
        if "video_revision" in data:
            return await self._plan_video(cycle, goal, data)
        try:
            brief = await self._control.issue_checked_brief(research_job_id=data["research_job_id"])
        except KeyError:
            # Only a missing record (such as an unknown research run) is a KeyError; an incomplete or unreadable
            # one is a CheckedBriefUnavailable with its own reason. Its message is the missing key, usually an id,
            # and summaries never carry ids.
            return self._brief_refused(cycle, data, RECORD_NOT_FOUND_REASON)
        except (PermissionError, ValueError) as exc:
            return self._brief_refused(cycle, data, self._why(cycle, exc))
        if brief.claim_ids:
            data["brief_id"] = brief.brief_id
        elif "production_id" not in data:
            hold = Hold(cause_of("brief", "no_verified_claims"), NO_VERIFIED_CLAIMS_SENTENCE)
            return self._held(cycle, data, hold)
        # A video that is there keeps its own brief. Whether its lines may still be said is asked line by line, so that a
        # person can change them, or answer for words about a claim that is only disputed.
        if self._videos is not None and goal.spec.video_intent is not None:
            return await self._order_video(cycle, goal, data, self._videos, brief.claim_ids)
        return self._to(cycle, data, stage="create_gate", kind="stage_finished", summary=BRIEF_WRITTEN_SENTENCE)

    @staticmethod
    def _why(cycle: Cycle, error: Exception) -> str:
        """Why a step could not start: in the error's own words only when they are ours."""
        return words_of(error) or stopped(f"{_STEP_WORDS[cycle.stage]} step", error, logger)

    def _brief_refused(self, cycle: Cycle, data: CycleData, reason: str) -> Step:
        summary = _refusal_sentence("The brief step could not start", reason)
        return self._held(cycle, data, Hold("needs_owner", summary), {"reason": reason})

    async def _creative(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        if "production_id" in data:
            return await self._make_video(cycle, goal, data)
        spec = goal.spec
        dry_run = spec.max_cycle_spend_micros == 0
        # A spending run reserves only against its cycle budget; the goal's budget is used for dry runs alone.
        budget_id = spec.creative_budget_id if dry_run else data.get("cycle_budget_id")
        if budget_id is None and not dry_run and not data.get(JOB_KEYS["creative"]):
            raise _StartFailed(NO_ALLOWANCE_REASON)
        if not dry_run and not data.get(JOB_KEYS["creative"]):
            older = await self._older_request(goal, cycle, data)
            if isinstance(older, str):
                return self._held(cycle, data, Hold("needs_owner", older))
            if not await self._may_pay(goal, cycle, older, data):
                return await self._ask_before_paying(cycle, data, spending.most_micros(older))
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_creative(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                brief_id=data["brief_id"],
                idempotency_key=key,
                target_profile_key=spec.target_profile_key,
                target_profile_version=spec.target_profile_version,
                dry_run=dry_run,
                budget_id=budget_id,
            ),
            self._control.get_creative,
        )
        if (
            run is not None
            and run.state == "denied"
            and run.output.get("denial_reason") == VIDEO_INTENT_PRODUCTION_UNAVAILABLE
        ):
            # Say what the refusal means, and keep the code in the detail.
            hold = Hold("needs_owner", VIDEO_PLAN_READY_SENTENCE)
            return self._held(cycle, data, hold, {"reason": VIDEO_INTENT_PRODUCTION_UNAVAILABLE})
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started)
        spent, spend_detail = await self._spend_line(cycle, data)
        data["ready_package_id"] = run.output.get("ready_package_id")
        if not data["ready_package_id"]:
            if dry_run:
                return self._to(
                    cycle, data, state="completed", kind="completed", summary=ZERO_SPEND_SENTENCE, notify=True
                )
            no_package = "The creative step finished without producing a package."
            return self._held(cycle, data, Hold("needs_owner", no_package + spent), spend_detail)
        return self._made(cycle, goal, data, spent, spend_detail)

    async def _older_request(self, goal: Goal, cycle: Cycle, data: CycleData) -> CreateSubject | str:
        """What is asked before the older creative step, with the budget that it draws on; or why it has none."""
        create = _create_subject(goal, data)
        if goal.spec.max_cycle_spend_micros > 0:
            # Open the cycle's budget first so whoever approves sees the exact ceiling it will run under.
            budget = await self._budget_or_why_not(goal, cycle.cycle_id)
            if isinstance(budget, str):
                return budget
            data["cycle_budget_id"] = budget.budget_id
            create["cycle_budget_id"] = budget.budget_id
            create["cycle_limit_micros"] = budget.limit_micros
        return create

    def _made(
        self, cycle: Cycle, goal: Goal, data: CycleData, spent: str, detail: Detail | None, about_block: str = ""
    ) -> Step:
        """What comes after a package or a video was made. `about_block` stands before why it cannot be published."""
        spec = goal.spec
        if policy.last_stage(spec.mode) != "publication":
            # The mode's ceiling is before publishing (draft, or a mode changed to research_only mid-cycle).
            return self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="The video was made. This goal posts nothing." + spent,
                notify=True,
                detail=detail,
            )
        blocked = policy.publish_block_reason(spec)
        if spec.places and "production_id" not in data:
            blocked = ONLY_A_VIDEO
        if blocked:
            return self._to(
                cycle,
                data,
                state="completed",
                kind="completed",
                summary=about_block + blocked + spent,
                notify=True,
                detail=detail,
            )
        return self._to(
            cycle,
            data,
            stage="publish_gate",
            kind="stage_finished",
            summary="The video is ready." + spent,
            detail=detail,
        )

    # A video

    async def _order_video(
        self, cycle: Cycle, goal: Goal, data: CycleData, store: StudioStore, claim_ids: Sequence[str]
    ) -> Step:
        """Order the cycle's video from its brief, or bring one that was ordered before up to date.

        The revision that planning starts from and the key of its run are saved before the run is started. So a step
        that is repeated asks for the same run although planning has changed the video since, and a stop finds it.
        """
        if goal.spec.places and policy.last_stage(goal.spec.mode) == "publication":
            # Told now, while nothing has been made yet that could not be posted.
            stands_in_the_way = self._posting.expected_problems(goal) if self._posting is not None else _NOWHERE_TO_POST
            if stands_in_the_way is not None:
                return self._held(cycle, data, stands_in_the_way.hold())
        if goal.spec.text is not None:
            return await self._order_text(cycle, goal, data, store, goal.spec.text, claim_ids)
        budget_id = None
        if goal.spec.max_cycle_spend_micros > 0:
            # The plan is held against what this cycle may spend, so its budget is there before the plan.
            budget = await self._budget_or_why_not(goal, cycle.cycle_id)
            if isinstance(budget, str):
                return self._held(cycle, data, Hold("needs_owner", budget))
            data["cycle_budget_id"] = budget_id = budget.budget_id
        is_new = "production_id" not in data
        # Kept before the video is ordered with it, so a step that is repeated orders the same one.
        choice = await self._posting.choice(goal, cycle.cycle_id) if self._posting is not None else None
        known = await self._posting.openings(goal) if self._posting is not None else None
        can_open = get_args(Opening) if known is None else known
        video = await store.create(
            videos.ordered(
                goal,
                cycle,
                brief_id=data["brief_id"],
                budget_id=budget_id,
                settings=choices.chosen_settings(goal.spec, choice, can_open),
            )
        )
        if (video.brief_id, video.budget_id) != (data["brief_id"], budget_id):
            video = await store.save(
                video.model_copy(update={"brief_id": data["brief_id"], "budget_id": budget_id})
            )
        data["production_id"], data["video_revision"] = video.production_id, video.revision
        data["run_key"] = self._video_key(cycle, data, video.revision)
        ordered, events = self._to(
            cycle, data, kind="video_ordered", summary=BRIEF_WRITTEN_SENTENCE if is_new else videos.PLANNED_AGAIN
        )
        wished = goal.spec.video.opening if goal.spec.video is not None else None
        if wished is not None and wished not in can_open and is_new:
            events.append(NewEvent("opening_not_asked_for", choices.NOT_ASKED_FOR))
        if choice is not None and is_new:
            events.append(NewEvent("choice_made", choice.why, {"opening": choice.opening, "pace": choice.pace}))
        return ordered, events

    async def _order_text(
        self, cycle: Cycle, goal: Goal, data: CycleData, store: StudioStore, text: TextSettings, claim_ids: Sequence[str]
    ) -> Step:
        """Order the cycle's text from its brief, as long as its strictest place takes it, or bring the one that was
        ordered before up to date."""
        is_new = "production_id" not in data
        room = self._posting.room_for_text(goal) if self._posting is not None else None
        characters = text.characters if room is None else max(min(room, text.characters), SHORTEST_POST)
        # Kept with the text, so that one that is changed later is still about the same.
        before = None if is_new else (await store.get(data["production_id"])).text
        told = before.leave_out if before is not None else await self._told_before(goal, cycle, store)
        if is_new and told and set(claim_ids) <= set(told):
            return self._held(cycle, data, Hold("nothing_to_do", NOTHING_NEW))
        text = TextOrder(posts=text.posts, characters=characters, leave_out=told)
        ordered = videos.ordered(goal, cycle, brief_id=data["brief_id"], budget_id=None, text=text)
        there = await store.create(ordered)
        if (there.brief_id, there.text) != (data["brief_id"], text):
            there = await store.save(there.model_copy(update={"brief_id": data["brief_id"], "text": text}))
        data["production_id"], data["video_revision"] = there.production_id, there.revision
        data["run_key"] = self._video_key(cycle, data, there.revision)
        summary = BRIEF_WRITTEN_SENTENCE if is_new else videos.about(goal.spec, videos.PLANNED_AGAIN)
        return self._to(cycle, data, kind="video_ordered", summary=summary)

    async def _told_before(self, goal: Goal, cycle: Cycle, store: StudioStore) -> tuple[str, ...]:
        """What earlier texts of this goal told, or were turned down with: a series says nothing twice."""
        told: dict[str, None] = {}
        for other in (await self._store.list_cycles(goal.goal_id))[-_TEXTS_LOOKED_AT:]:
            is_over = other.state in (*_ENDED_BY_ITSELF, "rejected")
            if other.cycle_id == cycle.cycle_id or not is_over or "words" not in other.data:
                continue
            if "production_id" in other.data:
                lines = (await store.get(other.data["production_id"])).lines
                told |= dict.fromkeys(claim_id for line in lines for claim_id in line.claim_ids)
        return tuple(told)

    async def _text_written(self, cycle: Cycle, goal: Goal, data: CycleData, plan: Mapping[str, Any]) -> Step:
        """The words as they are posted, from here on letter for letter. There is nothing to make, so whoever posts is
        asked next."""
        assert self._videos is not None
        spec, video = goal.spec, await self._videos.get(data["production_id"])
        if video.revision != plan["revision"]:
            return self._plan_again(cycle, goal, data)
        ids = list(dict.fromkeys(claim_id for line in video.lines for claim_id in line.claim_ids))
        claims = await self._evidence.claims_for(spec.workspace_id, spec.content_program_id, ids) if ids else []
        data["words"] = texts.order_of(video, claims)
        says = texts.written_sentence(data["words"])
        if policy.last_stage(spec.mode) != "publication":
            return self._to(
                cycle, data, state="ended_at_ceiling", kind="ended_at_ceiling", summary=f"{says} {TEXT_WAS_WRITTEN}",
                notify=True,
            )
        if not spec.places:
            return self._to(
                cycle, data, state="completed", kind="completed", summary=f"{says} {NO_PLACE_ON_THE_GOAL}", notify=True
            )
        there = await self._posting.has_words(goal, replace(cycle, data=data)) if self._posting is not None else []
        if len(there) == len(spec.places):
            nothing_new = f"These very words are on {going_out.listed(there)} already, so nothing is posted."
            return self._held(cycle, data, Hold("nothing_to_do", nothing_new))
        return self._to(cycle, data, stage="publish_gate", kind="stage_finished", summary=says)

    async def _plan_video(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        key = data.get("run_key") or self._video_key(cycle, data, data["video_revision"])
        order = self._video_order(goal, data, data["video_revision"], key)
        run, started = await self._job(
            cycle, data, lambda _: self._control.start_video(order, "plan"), self._control.get_creative
        )
        data.pop("run_key", None)  # its id is saved instead
        if run is None or run.state != "succeeded":
            return await self._video_not_done(cycle, goal, data, run, started, "plan")
        plan = videos.plan_of(run.output)
        if plan is None:
            return self._held(cycle, data, Hold("needs_owner", videos.about(goal.spec, videos.PLAN_LOST)))
        data.pop("video_revision")
        if goal.spec.text is not None:
            return await self._text_written(cycle, goal, data, plan)
        return self._to(
            cycle,
            data,
            stage="create_gate",
            kind="stage_finished",
            summary=videos.plan_sentence(plan, "The video is planned"),
        )

    async def _make_video(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Make exactly what was planned: the run is told that plan's job and revision, and refuses any other."""
        if self._videos is None:
            return self._held(cycle, data, _NO_STUDIO)
        video, plan = await self._planned(data)
        if video is None or plan is None:
            return self._held(cycle, data, Hold("needs_owner", videos.PLAN_LOST))
        if "creative_job_id" not in data and "run_key" not in data:
            if video.revision != plan["revision"]:
                return self._plan_again(cycle, goal, data)
            most = spending.most_micros(plan)
            subject = self._create_request(goal, data, video, plan)
            if most > 0 and not await self._may_pay(goal, cycle, subject, data):
                return await self._ask_before_paying(cycle, data, most)
            if goal.spec.max_cycle_spend_micros > 0:
                budget = await self._budget_or_why_not(goal, cycle.cycle_id)
                if isinstance(budget, str):
                    return self._held(cycle, data, Hold("needs_owner", budget))
            # Saved before the run is started, so that a stop finds it whatever happens to the save after it.
            data["run_key"] = self._video_key(cycle, data, plan["revision"])
            return replace(cycle, data=data), []
        if "creative_job_id" not in data and spending.most_micros(plan) > 0:
            # Asked once more in the very step that begins the paid run, since the yes can end at any moment. A run that
            # was booked by then has begun.
            subject = self._create_request(goal, data, video, plan)
            if await self._control.find_video(data["run_key"]) is None and not await self._may_pay(
                goal, cycle, subject, data
            ):
                del data["run_key"]
                return await self._ask_before_paying(cycle, data, spending.most_micros(plan))
        order = self._video_order(goal, data, plan["revision"], data.get("run_key", ""), data["plan_job_id"])
        run, started = await self._job(
            cycle, data, lambda _: self._control.start_video(order, "make"), self._control.get_creative
        )
        data.pop("run_key", None)
        if run is None or run.state != "succeeded":
            return await self._video_not_done(cycle, goal, data, run, started, "make")
        file = run.output.get("video_sha256")
        if not isinstance(file, str):
            no_video = "The creative step finished without a video. " + videos.RESUMING_HELPS
            return self._held(cycle, data, Hold("needs_owner", no_video))
        data["video_sha256"], data["go_ahead_used"] = file, True
        data.pop("picture_sha256", None)
        if isinstance(picture := run.output.get("picture_sha256"), str):
            data["picture_sha256"] = picture
        spent, spend_detail = await self._spend_line(cycle, data)
        detail: Detail = {**(spend_detail or {}), "notes": videos.notes_of(run.output)}
        return self._made(cycle, goal, data, spent, detail, "The video is made and checked. ")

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

    def _video_key(self, cycle: Cycle, data: CycleData, revision: int) -> str:
        """What tells one run of a video from every other. It holds the revision, so a change starts a new run."""
        return f"{self._key(cycle, data)}:r{revision}"

    def _video_order(
        self, goal: Goal, data: CycleData, revision: int, key: str, plan_job_id: str | None = None
    ) -> VideoOrder:
        spec = goal.spec
        return VideoOrder(
            workspace_id=spec.workspace_id,
            content_program_id=spec.content_program_id,
            production_id=data["production_id"],
            revision=revision,
            idempotency_key=key,
            dry_run=spec.max_cycle_spend_micros == 0,
            plan_job_id=plan_job_id,
            # A clip that no tool can judge is only kept for a person where one answers.
            a_person_decides=a_person_decides(spec),
        )

    async def _planned(self, data: CycleData) -> tuple[Production | None, Mapping[str, Any] | None]:
        """The cycle's video as it is now, and the last plan of it."""
        if self._videos is None or "production_id" not in data:
            return None, None
        job_id = data.get("plan_job_id")
        run = await self._control.get_creative(job_id) if job_id else None
        plan = videos.plan_of(run.output) if run is not None else None
        return await self._videos.get(data["production_id"]), plan

    @staticmethod
    def _create_request(goal: Goal, data: CycleData, video: Production, plan: Mapping[str, Any]) -> CreateSubject:
        return videos.with_plan(_create_subject(goal, data), plan, video)

    async def _was_changed(self, data: CycleData) -> bool:
        """Whether a person changed the cycle's video after it was planned."""
        video, plan = await self._planned(data)
        return video is not None and plan is not None and video.revision != plan["revision"]

    async def _video_not_done(
        self,
        cycle: Cycle,
        goal: Goal,
        data: CycleData,
        run: ControlCreativeRun | None,
        started: bool,
        phase: Literal["plan", "make"],
    ) -> Step | None:
        """Handle a video's run that has not succeeded. It may take hours, so only one that stands still is stopped."""
        doing = videos.about(goal.spec, "Planning the video" if phase == "plan" else "Making the video")
        if run is None:
            lost = f"The run that was {doing[0].lower()}{doing[1:]} could not be found. {videos.RESUMING_HELPS}"
            return self._held(cycle, data, Hold("needs_owner", lost))
        if run.state in _VIDEO_IN_FLIGHT:
            if started:
                return self._to(cycle, data, kind="stage_started", summary=f"{doing} started.")
            video = await self._videos.get(data["production_id"]) if self._videos is not None else None
            at = video.progress_at if video is not None else None
            if not self._progress.stands_still(run.job_id, at, self._clock()):
                return None
            self._progress.forget(run.job_id)
            asked = await self._ask_to_stop(cycle.stage, data) if _has_a_run(cycle.stage) else []
            held, events = self._held(cycle, data, Hold("needs_owner", videos.about(goal.spec, videos.STOOD_STILL)))
            return held, [*events, *asked]
        self._progress.forget(run.job_id)
        why = videos.why_not_done(run.output, run.state, goal.spec)
        summary = why or f"{doing} was stopped before it was done. {videos.RESUMING_HELPS}"
        detail: Detail = {"reason": run.output.get("denial_reason")}
        for key in ("video_sha256", "may_be_taken", "stopped", "notes"):
            if run.output.get(key):
                detail[key] = run.output[key]
        return self._held(cycle, data, Hold("needs_owner", summary), detail)

    def _plan_again(
        self, cycle: Cycle, goal: Goal, data: CycleData, summary: str | None = None, **detail: Any
    ) -> Step:
        """Go back to the brief step, which plans the video as it is now."""
        for key in HALT_KEYS:
            data.pop(key, None)
        if cycle.pending_approval_id:
            data.setdefault("used_approval_ids", []).append(cycle.pending_approval_id)
        before = videos.going_back(data)
        return self._to(
            replace(cycle, pending_approval_id=None),
            data,
            state="running",
            stage="brief",
            kind="video_changed",
            summary=summary or videos.about(goal.spec, "The video was changed, so it is planned again."),
            detail={**detail, "before": before},
        )

    async def change_video(
        self, production_id: str, actor: Actor, *, expected_revision: int, changes: Sequence[Change]
    ) -> Production:
        """Change a video and send its cycle back to plan it anew. Nothing that was made is lost.

        The change is tried first without writing anything. Then the cycle notes what is to be done, whatever state it
        had ended in. From there on every step can be repeated, so when the program ends in between, the next tick
        finishes it, and whoever sends the same change again hears that it is done. An answer to the open request that
        came first wins: after a no nothing is changed.

        Raises Conflict when the video cannot be changed now, saying why.
        """
        _require_owner(actor)
        if self._videos is None:
            raise NotFound(production_id)
        cycle_id = (await self._videos.get(production_id)).cycle_id
        if cycle_id is None:
            raise Conflict("This video belongs to no goal, so nothing would make it again.")
        async with self._lock(cycle_id):
            for _ in range(_SAVES):
                try:
                    return await self._change_now(cycle_id, production_id, actor, expected_revision, changes)
                except _MovedOn:
                    continue  # another process saved the cycle: look at it again from the start
        raise Conflict("This video is moving on just now. Try again in a moment.")

    async def _change_now(
        self, cycle_id: str, production_id: str, actor: Actor, expected_revision: int, changes: Sequence[Change]
    ) -> Production:
        assert self._videos is not None
        cycle = await self._store.get_cycle(cycle_id)
        goal = await self._store.get_goal(cycle.goal_id)
        wanted = videos.to_be_changed(
            expected_revision, changes, actor.label, approval_id=cycle.pending_approval_id, state_before=cycle.state
        )
        pending = cycle.data.get("change")
        if pending is None or not videos.is_the_same(pending, wanted):
            video = await self._videos.get(production_id)
            if videos.is_made(wanted, await self._videos.changes(production_id)):
                return video
            # What a lost request cost says nothing about the video. It has to be told also when the cycle is over, or
            # its price would be held for ever.
            is_only_told = cycle.state in TERMINAL_STATES and all(isinstance(one, SettleUnknown) for one in changes)
            why_not = None if is_only_told else await self._why_not_change(cycle, production_id)
            if why_not is not None:
                raise Conflict(videos.about(goal.spec, why_not))
            if is_only_told:
                return await self._videos.change(
                    production_id, expected_revision=expected_revision, changes=changes, changed_by=actor.label
                )
            if video.revision != expected_revision:
                raise Conflict(CHANGED_MEANWHILE)
            if any(isinstance(one, ConfirmWords) for one in changes) and not a_person_decides(goal.spec):
                raise Conflict(videos.about(goal.spec, videos.NOBODY_ANSWERS))
            await self._look_at_accepting(goal.spec, video, changes)
            await self._try_change(video, changes)
            data = copy.deepcopy(cycle.data)
            await self._find_lost_run(cycle.stage, data)
            wanted["stage_before"] = cycle.stage
            data["change"] = wanted
            # Posts are sent only from the last step. So from the moment the change is noted none is, and
            # `_finish_change` sees every one that was begun before.
            stage: Stage = "publish_gate" if cycle.stage == "publication" else cycle.stage
            noted = replace(cycle, state="running", stage=stage, pending_approval_id=None, data=data)
            cycle = await self._save_change(noted, [])
        step, video, refused = await self._finish_change(cycle, goal, copy.deepcopy(cycle.data))
        await self._save_change(*step)
        if refused is not None:
            raise refused
        return video

    async def _save_change(self, cycle: Cycle, events: list[NewEvent]) -> Cycle:
        try:
            return await self._store.save_cycle(cycle, events)
        except Conflict:
            raise _MovedOn from None

    async def _look_at_accepting(self, spec: GoalSpec, video: Production, changes: Sequence[Change]) -> None:
        """Raise Conflict when a person wants to take a finished video as it is, and cannot."""
        assert self._videos is not None
        accept = next((one for one in changes if isinstance(one, AcceptVideo)), None)
        if accept is None:
            return
        if not a_person_decides(spec):
            raise Conflict(videos.NOBODY_ACCEPTS)
        if len(changes) > 1:
            raise Conflict(videos.ACCEPTED_ALONE)
        renders = await self._videos.renders(video.production_id)
        there = await self._videos.changes(video.production_id)
        newest = renders[-1] if renders else None
        if newest is None or newest.file_sha256 != accept.file_sha256 or not is_as_it_was(newest.revision, there):
            raise Conflict(videos.NOT_THE_NEWEST)
        why_not = why_not_acceptable(video, newest.checks)
        if why_not is not None:
            raise Conflict(why_not)

    async def _try_change(self, video: Production, changes: Sequence[Change]) -> None:
        """Raise ChangeRefused when these changes make no sense for the video. Writes nothing."""
        assert self._videos is not None
        takes = await self._videos.takes(video.production_id)
        if not changes:
            raise ChangeRefused("There is nothing to change.")
        for change in changes:
            video = apply(video, change, takes)

    async def _finish_change(
        self, cycle: Cycle, goal: Goal, data: CycleData
    ) -> tuple[Step, Production, Exception | None]:
        """Carry out the change that the cycle has noted: the step to save, the video, and why it was refused after all.

        The open request is withdrawn first. From then on nobody can answer it, so an answer that is there now came
        before the change.
        """
        if self._videos is None:
            raise RuntimeError("a video cannot be changed without a studio")
        pending = data["change"]
        production_id = data["production_id"]
        if pending["approval_id"]:
            answered = await self._approvals.cancel(pending["approval_id"], videos.about(goal.spec, WAS_CHANGED))
            if answered.status == "rejected":
                del data["change"]
                waiting = replace(cycle, state="waiting", pending_approval_id=answered.approval_id)
                turned_down = await self._on_decision(waiting, goal, data, answered)
                assert turned_down is not None
                video = await self._videos.get(production_id)
                return turned_down, video, Conflict(videos.about(goal.spec, videos.TURNED_DOWN))
        if videos.is_made(pending, await self._videos.changes(production_id)):
            video = await self._videos.get(production_id)
        else:
            if self._posting is not None and (await self._posting.standing(goal, cycle.cycle_id)).there:
                posted = Conflict(videos.about(goal.spec, IS_POSTED))
                return self._take_back(cycle, data, posted), await self._videos.get(production_id), posted
            try:
                video = await self._videos.change(
                    production_id,
                    expected_revision=pending["expected_revision"],
                    changes=videos.changes_in(pending),
                    changed_by=pending["changed_by"],
                )
            except (Conflict, ChangeRefused) as error:
                return self._take_back(cycle, data, error), await self._videos.get(production_id), error
        told: Detail = {
            "revision": pending["expected_revision"] + len(pending["changes"]),
            "changes": [change["kind"] for change in pending["changes"]],
        }
        del data["change"]
        if pending["approval_id"]:
            data.setdefault("used_approval_ids", []).append(pending["approval_id"])
        by = pending["changed_by"]
        return self._plan_again(cycle, goal, data, videos.changed_by(by, goal.spec), **told, by=by), video, None

    def _take_back(self, cycle: Cycle, data: CycleData, error: Exception) -> Step:
        """The cycle as it was before a change that another process made impossible. Its request was withdrawn, so a
        gate asks again."""
        change = data.pop("change")
        before = cast(CycleState, change["state_before"])
        return self._to(
            replace(cycle, stage=cast(Stage, change.get("stage_before", cycle.stage)), hold_cause="needs_owner"),
            data,
            state="running" if before == "waiting" else before,
            kind="change_refused",
            summary=_without_ids(f"The change was not made: {error}"),
        )

    async def _why_not_change(self, cycle: Cycle, production_id: str) -> str | None:
        """Why this cycle's video cannot be changed now, or None."""
        if cycle.pending_approval_id:
            request = await self._store.get_approval(cycle.pending_approval_id)
            if request.status == "rejected":
                return videos.TURNED_DOWN
        goal = await self._store.get_goal(cycle.goal_id)
        if goal.stopped:
            return "This video's goal is stopped. Start it again before you change the video."
        if STAGES.index(policy.last_stage(goal.spec.mode)) < STAGES.index("creative"):
            return "This goal's mode no longer includes making a video. Change the mode before you change the video."
        if cycle.data.get("production_id") != production_id:
            return "This video is not the one that is worked on."
        if cycle.data.get("publication_job_id"):
            return "This video was published already, so it cannot be changed. Start a new one instead."
        for other in await self._store.cycles_with_video(production_id):
            if other.cycle_id == cycle.cycle_id:
                continue
            if other.state not in TERMINAL_STATES:
                return IS_BEING_POSTED
            # What goes out there is the file as it is now, and what it says is looked up in the video.
            if self._posting is not None and (
                await self._posting.standing(await self._store.get_goal(other.goal_id), cycle_id=other.cycle_id)
            ).there:
                return IS_POSTED
        if self._posting is not None and goal.spec.places:
            posts = await self._posting.standing(goal, cycle_id=cycle.cycle_id)
            if posts.there:
                return IS_POSTED
            if cycle.stage == "publication" and cycle.state == "running":
                return "This video is about to be posted. Cancel its posts before you change it."
        if cycle.state == "running":
            doing = "planned" if cycle.stage in ("brief", "create_gate") else "made"
            return f"The video is being {doing} now. Change it when that has ended."
        if cycle.state in TERMINAL_STATES and cycle.state not in _ENDED_BY_ITSELF:
            ended = {"stopped": "was stopped", "rejected": "was turned down"}.get(cycle.state, "has failed")
            return f"This {ended}, so its video cannot be changed any more. Start a new one instead."
        data = copy.deepcopy(cycle.data)
        await self._find_lost_run(cycle.stage, data)
        earlier = await self._ended_run(cycle.stage, data)
        if earlier is not None and earlier.state == "queued" and _has_a_run(cycle.stage):
            # It never began, or waits for a worker. Giving it up first means that it cannot begin beside the next one.
            await self._cancel_run(cycle.stage, earlier.job_id)
            earlier = await self._earlier_run(cycle.stage, earlier.job_id)
        if earlier is not None and _goes_on(earlier, data):
            return "This video has a run that still goes on. Let it go on to go on with it, and change it then."
        if earlier is not None and earlier.state not in RUN_TERMINAL:
            return "The earlier run of this step has not stopped yet. Change the video when it has."
        return None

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

    # Posts

    async def _post(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Plan the posts that the yes was for, and wait until each has its final state, however long that takes.

        The cycle was saved at this step before anything is planned, because posts are only sent from here. So a stop
        between the two finds nothing to send, and a step that is repeated plans the same posts again.
        """
        if self._posting is None:
            return self._held(cycle, data, _NOWHERE)
        allowed = await self._allowed_posts(goal, data)
        gone = await self._not_said_any_more(goal, data)
        if "post_ids" not in data:
            if gone is not None:
                return self._hold_for_posts(cycle, data, gone)
            if allowed is None:
                return self._ask_anew(cycle, data, NOT_ALLOWED_YET)
            return await self._plan_posts(cycle, goal, data, allowed, self._posting)
        posts = await self._posting.standing(goal, cycle.cycle_id)
        if gone is not None and posts.some_planned:
            return self._hold_for_posts(cycle, data, gone)
        why_ask = await self._why_not_allowed(goal, data, posts)
        if why_ask is not None:
            # The mode has become stricter since the yes, or a post that may have been there turned out not to be. The
            # ledger would refuse it in every round. What was sent by then is waited for all the same.
            return self._ask_anew(cycle, data, why_ask)
        return self._after_posts(cycle, data, posts)

    async def _not_said_any_more(self, goal: Goal, data: CycleData) -> str | None:
        """Why the finished video may not go out as it is, since a claim that it says was turned down or contradicted; and
        what its owner can do. None when it may. It is kept with the video as well, where `confirm-words` finds it."""
        production_id = data.get("production_id")
        if self._videos is None or production_id is None:
            return None
        doubts = await StillSaid(self._videos, self._evidence, self._store).doubts(goal.spec, production_id)
        if not doubts:
            return None
        says = " ".join(dict.fromkeys(one.says for one in doubts))
        if (await self._videos.get(production_id)).doing != says:
            await self._videos.progress(production_id, says)
        return says

    async def _allowed_posts(self, goal: Goal, data: CycleData) -> PostSubject | None:
        """What the yes was for, as long as it is one that the goal's mode asks for now."""
        request = await self._yes(data)
        return going_out.allowed(goal.spec, request, await self._ahead(goal, request))

    async def _why_not_allowed(self, goal: Goal, data: CycleData, posts: post_words.CyclePosts) -> str | None:
        """Why it has to be asked anew: a post is still to be sent that the ledger will not let out. It is asked by the
        ledger's own rule, so that none waits without anybody being asked. None when there is none."""
        request = await self._yes(data)
        ahead = await self._ahead(goal, request)
        planned = [row for row in posts.rows if row.state == "planned"]
        refused = [row for row in planned if not going_out.allows(goal.spec, request, row, ahead)]
        if not refused:
            return None
        if going_out.allowed(goal.spec, request, ahead) is None:
            return NOT_ALLOWED_YET
        return post_words.not_there(posts, refused)

    async def _yes(self, data: CycleData) -> Approval | None:
        approval_id = data.get("publish_approval_id")
        return await self._store.get_approval(approval_id) if approval_id else None

    async def _plan_posts(
        self, cycle: Cycle, goal: Goal, data: CycleData, subject: PostSubject, posting: PostingPort
    ) -> Step:
        again = data.get("posts_again", False)
        video, _ = await self._planned(data)
        if again and (video is not None or "words" in data):
            # The owner has changed something outside, such as the connection to a place. So all of it is looked at anew.
            ready = await posting.prepare(goal, replace(cycle, data=data), video)
            if isinstance(ready, Problems):
                if not ready.passing:  # What passes by itself is waited for by whoever sends.
                    where = post_words.and_what_goes_on(await posting.standing(goal, cycle.cycle_id))
                    return self._hold_for_posts(cycle, data, f"{ready} {where} {post_words.TRY_AGAIN}")
            elif not _as_read(ready) <= _as_read(subject):  # `plan` looks at the rest, and what is there is not asked about
                return self._ask_anew(cycle, data, NOT_AS_ALLOWED)
        try:
            data["post_ids"] = await posting.plan(goal, replace(cycle, data=data), subject, again=again)
        except NotAsAllowed:
            return self._ask_anew(cycle, data, NOT_AS_ALLOWED)
        except CannotPost as cannot:
            where = post_words.and_what_goes_on(await posting.standing(goal, cycle.cycle_id))
            return self._hold_for_posts(cycle, data, f"{cannot} {where} {post_words.TRY_AGAIN}")
        posts = await posting.standing(goal, cycle.cycle_id)
        asked = data.get("asked_anew")
        for key in _ONLY_UNTIL_PLANNED:
            data.pop(key, None)
        if asked is not None and await self._why_not_allowed(goal, data, posts) is not None:
            data["asked_anew"] = asked  # Planning did not settle it, so this still counts towards the limit.
        summary = _without_ids(post_words.planned(posts))
        step = self._to(cycle, data, kind="posts_planned", summary=summary, detail=post_words.told_of(posts))
        not_counted = await posting.why_not_counted(cycle.cycle_id, video) if video is not None else None
        if not_counted is not None:
            step[1].insert(0, NewEvent("choice_not_made", not_counted))
        return step

    def _after_posts(self, cycle: Cycle, data: CycleData, posts: post_words.CyclePosts) -> Step | None:
        """Where the cycle stands because of its posts. None while they go on and the cycle knows it."""
        verdict = post_words.verdict(posts)
        if verdict.now == "held":
            if cycle.state == "held" and data.get("posts_hold") == verdict.sentence:
                return None
            return self._hold_for_posts(
                cycle, data, verdict.sentence, post_words.told_of(posts), notify=not verdict.is_told
            )
        if verdict.now == "wait" and cycle.state == "running":
            return None
        data.pop("posts_hold", None)
        data.pop("held_reason", None)
        if verdict.now == "wait":
            return self._to(
                cycle, data, state="running", kind="posts_go_on", summary=_without_ids(verdict.sentence)
            )
        return self._to(
            cycle,
            data,
            state="completed",
            kind="completed",
            summary=_without_ids(verdict.sentence),
            notify=True,
            detail=post_words.told_of(posts),
        )

    def _hold_for_posts(
        self, cycle: Cycle, data: CycleData, sentence: str, detail: Detail | None = None, *, notify: bool = True
    ) -> Step:
        """Held until the posts are settled. Then it goes on by itself (see `posts_moved`)."""
        data["posts_hold"] = sentence
        return self._held(cycle, data, Hold("needs_owner", sentence), detail, notify=notify)

    def _ask_anew(self, cycle: Cycle, data: CycleData, summary: str) -> Step:
        """Back to the publish gate. Posts that were planned are not sent from there, and follow the new yes. It is asked
        about refused ones as well, so the new yes has them sent once more."""
        asked = data.get("asked_anew", 0) + 1
        data.pop("publish_approval_id", None)
        data.pop("post_ids", None)
        data.pop("post_from", None)
        gate = replace(cycle, stage="publish_gate", pending_approval_id=None)
        if asked > _ASKS_ANEW:
            return self._held(gate, data, Hold("needs_owner", KEEPS_CHANGING))
        data["asked_anew"], data["posts_again"] = asked, True
        return self._to(gate, data, state="running", kind="asked_anew", summary=summary)

    async def _posts_request(
        self, cycle: Cycle, goal: Goal, data: CycleData, approver: ApproverKind
    ) -> tuple[PostSubject, str, ApproverKind] | Hold:
        """What is asked before a video or words are posted, and of whom; or why nothing can be asked now."""
        if self._posting is None:
            return _NOWHERE
        video, plan = await self._planned(data)
        if video is None and ("words" not in data or "production_id" in data):
            return _no_studio(goal.spec)
        ready = await self._posting.prepare(goal, replace(cycle, data=data), video)
        if isinstance(ready, Problems):
            where = post_words.and_where_it_is(await self._posting.standing(goal, cycle.cycle_id))
            return ready.hold(where)
        if video is not None and video.text is not None:
            ready["notes"] += videos.notes_of(plan) if plan is not None else []
        elif video is not None:
            made = await self._control.get_creative(data["creative_job_id"])
            ready["notes"] = videos.notes_of(made.output) if made is not None else []
        summary = post_words.asks(ready)
        if going_out.outside(ready):
            summary = f"{summary} {going_out.ONLY_A_PERSON}"
        return ready, summary, going_out.who_is_asked(approver, ready)

    async def _resume_posts(self, cycle: Cycle, actor: Actor) -> Cycle:
        """The owner has mended what stood in the way: refused posts are sent once more, and a time of day counts from
        now. Called with the cycle's lock."""
        goal, data = await self._store.get_goal(cycle.goal_id), copy.deepcopy(cycle.data)
        if self._posting is not None:
            unknown = [
                row for row in (await self._posting.standing(goal, cycle.cycle_id)).rows if row.state == "unknown"
            ]
            if unknown:
                raise Refused(f"Say first whether the {unknown[0].post.called} is there. {unknown[0].reason or ''}".strip())
        for key in _HELD_KEYS:
            data.pop(key, None)
        data["posts_again"], data["post_from"] = True, self._clock().isoformat()
        event = _resumed(cycle, actor)
        return await self._store.save_cycle(replace(cycle, state="running", data=data), [event])

    async def _look_after_held_posts(self) -> int:
        """Go on with cycles whose posts were settled while they were held, by an answer or because a place could tell
        after all."""
        if self._posting is None:
            return 0
        try:
            held = await self._posting.held_cycles()
        except Exception:
            logger.exception("Listing the cycles that are held for their posts failed")
            return 0
        moved = 0
        for cycle_id in held:
            try:
                before = await self._store.get_cycle(cycle_id)
                moved += (await self.posts_moved(cycle_id)).revision != before.revision
            except Exception:
                logger.exception("Looking after the posts of cycle %s failed", cycle_id)
        return moved

    async def posts_moved(self, cycle_id: str) -> Cycle:
        """Look again at a cycle that is held at the step that posts. Any other cycle is left alone.

        Its other posts still go out at their times, so what the goal's mode allows now counts here too.
        """
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            data = copy.deepcopy(cycle.data)
            if self._posting is None or (cycle.state, cycle.stage) != ("held", "publication"):
                return cycle
            goal = await self._store.get_goal(cycle.goal_id)
            if goal.stopped or not goal.spec.places:
                return cycle
            # The ledger's rows say what still goes out. What the cycle remembers of them can be missing, as after a
            # resume that was held once more.
            posts = await self._posting.standing(goal, cycle_id)
            step: Step | None = None
            if posts.some_planned and self._beyond_mode(cycle, goal, data):
                step = self._mode_gone(cycle, data, await self._left_by(cycle))
            elif posts.some_planned and (gone := await self._not_said_any_more(goal, data)) is not None:
                if data.get("posts_hold") != gone:
                    step = self._hold_for_posts(cycle, data, gone)
            elif (why_ask := await self._why_not_allowed(goal, data, posts)) is not None:
                step = self._ask_anew(cycle, data, why_ask)
            elif "posts_hold" in data and "post_ids" in data:  # otherwise it was parked for another reason, and the owner resumes it
                step = self._after_posts(cycle, data, posts)
            if step is None:
                return cycle
            try:
                return await self._store.save_cycle(*step)
            except Conflict:
                return await self._store.get_cycle(cycle_id)

    async def send_again(
        self, row: Row, actor: Actor, send: Callable[[], Awaitable[None]], *, is_answer: bool = False
    ) -> None:
        """Carry out an owner's command that has a post sent anew, with its cycle open for it.

        First it is asked whether the yes still covers this post. If not, the cycle goes back to ask before the post is
        touched. A post is only sent while its cycle is at work, so one that had ended by itself is opened. Raises
        Conflict when the cycle was ended otherwise. `is_answer`: the owner says that an unknown post is not there. That
        is written down in any case, and nothing is sent when the cycle is over.
        """
        _require_owner(actor)
        async with self._lock(row.cycle_id):
            cycle = await self._store.get_cycle(row.cycle_id)
            goal = await self._store.get_goal(cycle.goal_id)
            is_over = cycle.state in TERMINAL_STATES and cycle.state != "completed"
            if is_answer and (goal.stopped or is_over or cycle.stage != "publication"):
                return await send()
            if goal.stopped:
                raise Conflict("This goal is stopped, so nothing of it is sent. Start it again first.")
            if is_over or cycle.stage != "publication":
                raise Conflict("This is not at the step that posts any more, so nothing of it is sent.")
            data = copy.deepcopy(cycle.data)
            again = NewEvent(
                "posts_go_on", f"{actor.called} had a post sent once more.", {"stage": cycle.stage, "by": actor.label}
            )
            request = await self._yes(data)
            if not going_out.allows(goal.spec, request, row, await self._ahead(goal, request)):
                if self._beyond_mode(cycle, goal, data):
                    if not is_answer:
                        raise Conflict("This goal's mode does not post any more, so nothing of it is sent.")
                    step = self._mode_gone(cycle, data, await self._left_by(cycle))
                else:
                    why_ask = NOT_ALLOWED_YET
                    if self._posting is not None and await self._allowed_posts(goal, data) is not None:
                        why_ask = post_words.not_there(await self._posting.standing(goal, cycle.cycle_id), [row])
                    step = self._ask_anew(cycle, data, why_ask)
                await self._store.save_cycle(step[0], [again, *step[1]])
            else:
                # One that had ended by itself is opened, since a post is only sent while its cycle is at work.
                state: CycleState = "running" if cycle.state == "completed" else cycle.state
                await self._store.save_cycle(replace(cycle, state=state), [again])
            await send()

    async def _and_what_stays(self, cycle: Cycle, step: Step) -> Step:
        """The end of a cycle, with where its video stays."""
        left = await self._left_by(cycle)
        return step[0], [*step[1], *([NewEvent("posts_stay", _without_ids(left))] if left else [])]

    async def _left_by(self, cycle: Cycle) -> str:
        """What a cycle that ends now leaves at the places. Never raises: a stop must always stop the cycle."""
        if self._posting is None or cycle.stage not in ("publish_gate", "publication"):
            return ""
        try:
            return await self._posting.left_by(await self._store.get_goal(cycle.goal_id), cycle.cycle_id)
        except Exception:
            logger.exception("Reading the posts of cycle %s failed", cycle.cycle_id)
            return ""

    async def _publication(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        if goal.spec.places:
            return await self._post(cycle, goal, data)
        if data.get("video_sha256"):
            return self._to(
                cycle, data, state="completed", kind="completed", summary=videos.POSTING_NOT_CONNECTED, notify=True
            )
        spec = goal.spec
        target = spec.publish
        if target is None:
            return self._held(cycle, data, Hold("needs_owner", "No publishing account is set on this goal."))
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_publication(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                ready_package_id=_ready_package(data),
                publisher_account_id=target.publisher_account_id,
                publication_approval_request_id=data["publish_approval_id"],
                budget_id=target.budget_id,
                idempotency_key=key,
                platform=target.platform,
                destination=target.destination,
                locale=target.locale,
                territory=target.territory,
                visibility=target.visibility,
                capability_profile_version=target.capability_profile_version,
            ),
            self._control.get_publication,
        )
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started)
        return self._to(cycle, data, state="completed", kind="completed", summary="Published.", notify=True)

    # Gates

    async def _open_gate(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        spec = goal.spec
        gate = _GATES[cycle.stage]
        approver = policy.approver_for(spec.mode, gate, spec.overrides)
        if approver is None:
            return self._mode_gone(cycle, data)
        if gate != "evidence" and await self._was_changed(data):
            # Nobody is asked about what the video no longer is.
            return self._plan_again(cycle, goal, data)
        gone = await self._not_said_any_more(goal, data) if gate != "evidence" else None
        if gone is not None:
            await self._withdraw_left_over(cycle, goal, "")
            return self._held(cycle, data, _may_not_say(gone))
        extra: Detail = {}
        told: list[NewEvent] = []
        answer: Answer | None = None
        were_compared = False
        if gate == "evidence":
            # Only this cycle's research claims are checked here: they are the claims its brief is written from.
            research = await self._research_claims(spec, data)
            if isinstance(research, str):
                return self._held(cycle, data, Hold("needs_owner", research))
            if isinstance(research, _NoClaims):
                # Nothing to check or write from: held here with why, like the other holds above and below.
                return self._held(cycle, data, Hold(cause_of("evidence_gate", research.code), research.sentence))
            found, were_compared = research.claims, research.were_compared
            disputed = [_disputed_view(c) for c in found if _is_disputed(c)]
            if disputed:
                extra = {"disputed": disputed}
            now = self._clock()
            unchecked = [c for c in found if c["verification_status"] == "unverified" and not _is_disputed(c)]
            verified = [c for c in found if c["verification_status"] == "verified" and not _is_disputed(c)]
            unseen = [c for c in unchecked + verified if not checked_by_person(c["reviewed_by"])]
            if approver != "person" and unseen and not research.were_compared:
                told.append(NewEvent("claims_not_compared", NEVER_COMPARED, {"stage": cycle.stage}))
                approver = "person"
            if any(c.get("label") == "not_checked" for c in unseen):
                # An automated reviewer sees no more than the words of a claim that nothing compared.
                approver = "person"
            if approver != "person":
                reasons = _only_for_a_person(unseen)
                for claims_left, sentence, why in reasons:
                    told.append(
                        NewEvent("claims_left_out", sentence, {"stage": cycle.stage, **_left_out(claims_left, why)})
                    )
                kept_from_ai = [c for claims_left, _, _ in reasons for c in claims_left]
                # What only the automated reviewer kept goes back to unchecked: the brief takes every verified claim.
                await self._evidence.unverify_claims(
                    spec.workspace_id, spec.content_program_id, [c["claim_id"] for c in kept_from_ai if c in verified]
                )
                unchecked = [c for c in unchecked if c not in kept_from_ai]
                verified = [c for c in verified if c not in kept_from_ai]
                if told and not unchecked and not verified:
                    held = " ".join([*(event.summary for event in told), "No other claim was left to use."])
                    all_left = [left for event in told for left in event.detail["left_out"]]
                    # A person may still keep them, once the goal's mode asks one.
                    return self._held(cycle, data, Hold("needs_owner", held), {"left_out": all_left, **extra})
            claims = [_view(c, now) for c in unchecked]
            if found and not claims and not verified:
                # Research found claims, but none can be checked or used: nothing to ask, nothing to write.
                code, sentence = _none_usable(found)
                return self._held(cycle, data, Hold(cause_of("evidence_gate", code), sentence), extra)
            if approver == "person":
                automated = _automated(verified, now)
                if not claims and not automated:
                    return _after(told, self._continue_to_brief(cycle, data, verified), extra)
                request = EvidenceSubject(claims=claims + automated)
                if disputed:
                    request["disputed"] = disputed
                subject: Subject = request
                summary = _person_evidence_summary(len(claims), len(automated))
                if disputed:
                    summary = f"{summary} {left_out_sentence(len(disputed))}"
            elif claims:
                subject = EvidenceSubject(claims=claims)
                summary = f"Check the {len(claims)} claims research found before a brief is written."
            else:
                return _after(told, self._continue_to_brief(cycle, data, verified), extra)
        elif gate == "create":
            older = await self._older_request(goal, cycle, data)
            if isinstance(older, str):
                return self._held(cycle, data, Hold("needs_owner", older))
            subject = create = older
            summary = "Allow the video to be made from the brief."
            if "production_id" in data:
                video, plan = await self._planned(data)
                if video is None:
                    return self._held(cycle, data, _NO_STUDIO)
                if plan is None:
                    return self._held(cycle, data, Hold("needs_owner", videos.PLAN_LOST))
                subject = self._create_request(goal, data, video, plan) | create
                await self._withdraw_left_over(cycle, goal, subject_digest(subject))
                summary = videos.plan_sentence(plan, "Allow this video to be made")
            most = spending.most_micros(subject)
            approver = spending.who_is_asked(approver, most)
            if most > 0:
                summary = f"{summary} {spending.ONLY_A_PERSON}"
            if approver == "person" and await self._allowed_before(goal, cycle, subject, data):
                return self._go_on_as_allowed(cycle, data)
        elif spec.places:
            asked = await self._posts_request(cycle, goal, data, approver)
            if isinstance(asked, Hold):
                await self._withdraw_left_over(cycle, goal, "")
                return self._held(cycle, data, asked)
            subject, summary, approver = asked
            if not subject["posts"]:
                # What was still to be asked about is there by now, or was cancelled.
                data["post_ids"] = []
                return self._to(cycle, data, stage="publication", kind="posts_go_on", summary=NOTHING_LEFT_TO_ASK)
            if subject["notes"]:
                summary += " Read its notes first: they say what nobody could check."
        else:
            target = spec.publish
            if target is None:
                return self._held(cycle, data, Hold("needs_owner", "No publishing account is set on this goal."))
            publish = PublishSubject(
                publisher_account_id=target.publisher_account_id,
                platform=target.platform,
                destination=target.destination,
                locale=target.locale,
                territory=target.territory,
                visibility=target.visibility,
                capability_profile_version=target.capability_profile_version,
            )
            if "production_id" in data:
                # The hash names the file, so a yes covers exactly the video that was looked at.
                publish["production_id"], publish["video_sha256"] = data["production_id"], data["video_sha256"]
                made = await self._control.get_creative(data["creative_job_id"])
                publish["notes"] = videos.notes_of(made.output) if made is not None else []
            else:
                publish["ready_package_id"] = _ready_package(data)
            subject = publish
            summary = "Allow the finished video to be published."
            if publish.get("notes"):
                summary += " Read its notes first: they say what nobody could check."
        broken = self._approvals.refused_by_rule(goal, gate, subject)
        if broken is not None:
            # Nobody is asked about what may not be done. Nothing finished is lost, since only a person's no ends it.
            return _after(told, self._held(cycle, data, Hold("needs_owner", f"{broken} {checks.LOOK_AGAIN}")), extra)
        if approver == "auto" and not await self._is_unjudged_fixture(goal, gate, data):
            seen = checks.look(gate, goal, subject, await self._results(gate, data, were_compared))
            if isinstance(seen, checks.Failed):
                return _after(told, self._held(cycle, data, seen.hold), extra)
            if isinstance(seen, checks.AskPerson):
                asked_for = cast(CreateSubject, subject)
                if gate == "create" and await self._allowed_before(goal, cycle, asked_for, data):
                    return self._go_on_as_allowed(cycle, data)
                approver = "person"
                told.append(NewEvent("a_person_is_asked", seen.says, {"stage": cycle.stage}))
            else:
                answer = Answer(checks.BY_CHECKS, seen.reason)
        digest = subject_digest(subject)
        if is_about_posts(subject):
            digest = await self._asked_by_older_code(goal, cycle, data, subject) or digest
        if "production_id" in data:
            await self._withdraw_left_over(cycle, goal, digest)
        approval = await self._reusable_approval(cycle, data, gate, digest, approver)
        if approval is None:
            approval = await self._approvals.open(
                goal, cycle.cycle_id, gate, subject, summary, approver=approver, answer=answer
            )
        else:
            approval = await self._approvals.review_pending(approval, goal, answer)
        if approval.status == "pending" and approval.approver_kind == "person":
            approval, why_not = await self._allowed_ahead(goal, approval, data)
            if why_not is not None:
                told.append(NewEvent("not_allowed_ahead", why_not, {"stage": cycle.stage}))
        cycle = replace(cycle, pending_approval_id=approval.approval_id)
        if approval.status == "pending":
            needs_person = approval.approver_kind == "person"
            waiting = self._to(
                cycle,
                data,
                state="waiting",
                kind="approval_requested",
                summary=waiting_sentence(approval) if needs_person else "Waiting for the automated reviewer.",
                notify=True,
                detail={"gate": gate, "approval_id": approval.approval_id},
            )
            return _after(told, waiting, extra)
        decided = await self._on_decision(cycle, goal, data, approval)
        return _after(told, decided, extra) if decided is not None else None

    def _go_on_as_allowed(self, cycle: Cycle, data: CycleData) -> Step:
        return self._to(cycle, data, stage="creative", kind="approval_reused", summary=videos.ALLOWED_BEFORE)

    async def _is_unjudged_fixture(self, goal: Goal, gate: Gate, data: CycleData) -> bool:
        """Whether this is the offline fixture, where there is nothing that a check could look at. Its sources have no
        text, its packages are stand-ins, and its account is one too. A planned or finished video is looked at always."""
        if gate != "evidence" and "production_id" in data:
            return False
        job_id = data.get("research_job_id")
        run = await self._control.get_intelligence(job_id) if job_id else None
        if run is None or run.output.get("research_relevance") is not None or research_reading(run.output) is not None:
            return False
        target = goal.spec.publish
        return gate == "evidence" or (
            goal.spec.target_profile_key.startswith("fixture") and (target is None or _is_a_stand_in(target))
        )

    async def _results(self, gate: Gate, data: CycleData, were_compared: bool) -> checks.Results:
        """What ran before this gate, read now."""
        if gate == "evidence":
            return checks.Results(were_compared=were_compared)
        video, plan = await self._planned(data)
        if gate == "create" or video is None or self._videos is None:
            return checks.Results(plan=plan, video=video)
        renders = await self._videos.renders(video.production_id)
        file = next((one for one in reversed(renders) if one.file_sha256 == data.get("video_sha256")), None)
        takes = await self._videos.takes(video.production_id)
        return checks.Results(plan=plan, video=video, render=file, takes=takes)

    async def _allowed_ahead(self, goal: Goal, approval: Approval, data: CycleData) -> tuple[Approval, str | None]:
        """Answer a request that waits for a person with what the owner allowed ahead of time, when the checks say yes too
        and the permission covers it. Otherwise it goes on waiting, and the sentence says why it was not used.

        The use is counted for this very request. If the answer after it is lost, the same request comes again and is
        answered without a second use.
        """
        gate, subject = approval.gate, approval.subject
        if gate == "evidence" or self._permissions is None:
            return approval, None
        price, places = 0, going_out.places_of(subject) if is_about_posts(subject) else []
        if gate == "create":
            price = spending.for_the_cycle(subject)
        elif not places:
            return approval, None
        seen = checks.look(gate, goal, subject, await self._results(gate, data, False), may_go_ahead=True)
        if isinstance(seen, checks.AskPerson):
            return approval, await self._why_not_ahead(goal, gate, seen.says, price, places)
        if not isinstance(seen, checks.Passed):
            return approval, None
        used = await self._permissions.use_on(goal, gate, approval.approval_id, price_micros=price, places=places)
        if not isinstance(used, Permission):
            return approval, used
        times = f"This is use {used.used} of {used.uses}, until {used.until:%Y-%m-%d}."
        reason = f"The owner allowed this ahead of time. {times} {seen.reason}"
        return await self._approvals.answer_ahead(approval, Answer(BY_PERMISSION, reason)), None

    async def _why_not_ahead(
        self, goal: Goal, gate: PermittedGate, says: str, price: int, places: list[str]
    ) -> str | None:
        """Why what the owner allowed ahead of time is no use where a person has to look; None when nothing was allowed."""
        assert self._permissions is not None
        given = [one for one in await self._permissions.of_goal(goal.goal_id) if one.gate == gate]
        standing = next((one for one in given if one.taken_back_at is None), None)
        if standing is None:
            return None
        digest = goal_digest(goal.spec)
        why_not = refusal(
            standing, gate=gate, price_micros=price, places=places, goal_sha256=digest, now=self._clock()
        )
        return why_not or f"{NOT_USED_AHEAD} {says}"

    async def _ahead(self, goal: Goal, approval: Approval | None) -> Ahead | None:
        """The permission behind a yes that was given ahead of time, as it is at this moment."""
        if approval is None or approval.decided_by != BY_PERMISSION or self._permissions is None:
            return None
        permission = await self._permissions.behind(approval.approval_id)
        return None if permission is None else Ahead(permission, goal_digest(goal.spec), self._clock())

    async def _may_pay(self, goal: Goal, cycle: Cycle, subject: CreateSubject, data: CycleData) -> bool:
        """Whether a yes covers this now: one that a person gave to it, or what the owner allowed ahead of time, as long
        as that permission still stands."""
        requests = await self._store.list_approvals(cycle_id=cycle.cycle_id)
        newest = next((one for one in reversed(requests) if one.gate == "create"), None)
        yes = spending.yes_that_counts(requests, goal.terms, await self._ahead(goal, newest))
        return yes is not None and _covers(yes, subject, data)

    async def _allowed_before(self, goal: Goal, cycle: Cycle, subject: CreateSubject, data: CycleData) -> bool:
        """Whether a yes that a person gave covers this video too, so that they are not asked the same twice. What was
        allowed ahead of time answers each request by itself."""
        if "production_id" not in data:
            return False
        yes = spending.yes_that_counts(await self._store.list_approvals(cycle_id=cycle.cycle_id), goal.terms)
        return yes is not None and _covers(yes, subject, data)

    async def _asked_by_older_code(
        self, goal: Goal, cycle: Cycle, data: CycleData, subject: PostSubject
    ) -> str | None:
        """The digest of an open request for the very same posts from before their pictures were told, if there is one."""
        if self._posting is None or is_about_words(subject):
            return None
        now, used = replace(cycle, data=data), data.get("used_approval_ids", [])
        for approval in await self._store.list_approvals(cycle_id=cycle.cycle_id):
            older = approval.subject
            if approval.status not in ("pending", "approved") or approval.approval_id in used or not is_about_posts(older):
                continue
            if any("has_picture" in post for post in older["posts"]) or _as_read(older) != _as_read(subject):
                continue
            is_the_same = all(older[key] == subject[key] for key in ("video_sha256", "already_there", "notes"))
            if is_the_same and await self._posting.fits(goal, now, older):
                return approval.subject_sha256
        return None

    async def _withdraw_left_over(self, cycle: Cycle, goal: Goal, digest: str) -> None:
        """Withdraw what still asks about an earlier version of the video, after a failure kept it from being done."""
        for approval in await self._store.list_approvals("pending", cycle_id=cycle.cycle_id):
            if approval.subject_sha256 != digest:
                await self._approvals.cancel(approval.approval_id, videos.about(goal.spec, WAS_CHANGED))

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

    async def _research_claims(self, spec: GoalSpec, data: CycleData) -> _ResearchClaims | _NoClaims | str:
        """The claims this cycle's research run proposed, as stored now, oldest first.

        A sentence to hold the cycle with instead when they cannot be known: the run is gone, it was recorded
        before runs listed their claims, or some or all of the claims it listed are not in the goal's program.
        The brief step would refuse such a run, so nobody is asked about the claims that are there. There is no
        fallback to the program's other claims. `_NoClaims` when the run proposed none, saying why.
        """
        job_id = data.get("research_job_id")
        run = await self._control.get_intelligence(job_id) if job_id else None
        if run is None:
            return RESEARCH_RUN_NOT_FOUND
        claim_ids = research_claim_ids(run.output)
        if claim_ids is None:
            return PRE_UPDATE_RESEARCH
        if not claim_ids:
            return _no_claims(run.output)
        found = await self._evidence.claims_for(spec.workspace_id, spec.content_program_id, claim_ids)
        if not found:
            return RESEARCH_CLAIMS_MISSING
        if len(found) < len(set(claim_ids)):
            return SOME_RESEARCH_CLAIMS_MISSING
        was_judged = run.output.get("research_relevance") is not None
        return _ResearchClaims(found, were_compared=not was_judged or research_reading(run.output) is not None)

    def _continue_to_brief(self, cycle: Cycle, data: CycleData, verified: list[ClaimRecord]) -> Step:
        """No claim needs a check here, and `verified` is never empty.

        The gate holds before this on research that proposed no claims, and on claims that are all turned down or
        contradicted.
        """
        reviewers = list(dict.fromkeys(c["reviewed_by"] for c in verified))
        names = ", ".join(r or "the research step" for r in reviewers)
        return self._to(
            cycle,
            data,
            stage="brief",
            kind="stage_finished",
            summary=f"The research claims were already checked by {names}.",
            detail={"verified_by": reviewers},
        )

    async def _reusable_approval(
        self, cycle: Cycle, data: CycleData, gate: Gate, digest: str, approver: str
    ) -> Approval | None:
        """An approval this cycle opened at this gate whose save was lost, if any.

        Matches on subject digest, status pending or approved, and not yet consumed by an applied
        gate decision. A person gate reuses only a person request; a pending automated leftover is
        cancelled instead, and one decided by a rule or the AI is never reused.
        """
        used = set(data.get("used_approval_ids", []))
        for approval in await self._store.list_approvals(cycle_id=cycle.cycle_id):
            if (
                approval.gate != gate
                or approval.status not in ("pending", "approved")
                or approval.approval_id in used
            ):
                continue
            if approver == "person" and approval.approver_kind != "person":
                if approval.status == "pending":
                    await self._approvals.cancel(approval.approval_id, "superseded by a person request")
                continue
            if approval.subject_sha256 == digest:
                return approval
        return None

    def _remind(self, cycle: Cycle, goal: Goal, data: CycleData, approval: Approval) -> Step | None:
        """One word more at half the time of a request, for a person who has not answered yet."""
        if approval.approver_kind != "person" or data.get("reminded") == approval.approval_id:
            return None
        if self._clock() < approval.expires_at - timedelta(seconds=goal.spec.approval_ttl_seconds) / 2:
            return None
        data["reminded"] = approval.approval_id
        waits = waiting_sentence(approval)
        says = f"Still {waits[:1].lower()}{waits[1:]} The time for it runs out at {_told(approval.expires_at, goal)}."
        return self._to(cycle, data, kind="approval_reminder", summary=says, notify=True)

    async def _on_decision(self, cycle: Cycle, goal: Goal, data: CycleData, approval: Approval) -> Step | None:
        spec = goal.spec
        gate = approval.gate
        words = _GATE_WORDS[gate]
        detail: Detail = {"gate": gate, "approval_id": approval.approval_id, "decided_by": approval.decided_by}
        if approval.status == "pending":
            return self._remind(cycle, goal, data, approval)
        data.setdefault("used_approval_ids", []).append(approval.approval_id)
        by_person = gate == "evidence" and checked_by_person(approval.decided_by)
        rejected_ids = set(await self._store.rejected_claim_ids(approval.approval_id)) if by_person else set()
        # A person's decision was already applied when it was made; applying it again is harmless.
        await apply_claim_decision(self._evidence, spec, approval, rejected_ids)
        if by_person:
            await self._approvals.withdraw_what_was_decided(approval, rejected_ids)
        if approval.status == "cancelled" and approval.reason in ASKED_ANEW:
            return self._to(
                replace(cycle, pending_approval_id=None), data, state="running", kind="asked_anew",
                summary=ASKED_ANEW[approval.reason], detail=detail,
            )
        listed = subject_claims(approval.subject)
        kept = [c for c in listed if c["claim_id"] not in rejected_ids]
        turned_down = [c for c in listed if c["claim_id"] in rejected_ids]
        if approval.status == "approved":
            summary = f"The {words} was approved."
            if approval.decided_by == BY_PERMISSION:
                summary = f"The {words} was allowed ahead of time by the owner."
            if approval.decided_by in (BY_PERMISSION, checks.BY_CHECKS):
                detail["rests_on"] = approval.reason
            if gate == "evidence":
                if turned_down:
                    summary = f"The {words} was approved; {len(kept)} claims kept, {len(turned_down)} turned down."
                    detail = {**detail, "kept": [_short(c["text"]) for c in kept],
                              "turned_down": [_short(c["text"]) for c in turned_down]}
            elif gate == "create":
                data.pop("go_ahead_used", None)
            elif gate == "publish":
                data["publish_approval_id"] = approval.approval_id
                if spec.places:
                    data["post_from"] = (approval.decided_at or self._clock()).isoformat()
            next_stage = STAGES[STAGES.index(cycle.stage) + 1]
            return self._to(
                replace(cycle, pending_approval_id=None),
                data,
                state="running",
                stage=next_stage,
                kind="approval_approved",
                summary=summary,
                detail=detail,
            )
        if approval.status == "rejected":
            rejected_detail: Detail = {**detail, "reason": approval.reason}
            if rejected_ids:
                rejected_detail["kept"] = [_short(c["text"]) for c in kept]
                rejected_detail["turned_down"] = [_short(c["text"]) for c in turned_down]
            step = self._to(
                cycle,
                data,
                state="rejected",
                kind="rejected",
                summary=plain_sentence(f"The {words} was turned down", approval.reason),
                notify=True,
                detail=rejected_detail,
            )
            if by_person and not rejected_ids:
                step[1].append(NewEvent("rejected", NOTHING_MARKED_SENTENCE, {"stage": cycle.stage, "state": "rejected"}))
            return await self._and_what_stays(cycle, step)
        if approval.status == "expired":
            where = await self._left_by(cycle)
            expired = f"The request for the {words} expired before anyone answered."
            return self._held(cycle, data, Hold("needs_owner", f"{expired} {where}".rstrip()), detail)
        step = self._to(
            cycle,
            data,
            state="stopped",
            kind="stopped",
            summary=f"The request for the {words} was cancelled, so this stopped.",
            notify=True,
            detail=detail,
        )
        return await self._and_what_stays(cycle, step)

    # Transitions

    def _mode_gone(self, cycle: Cycle, data: CycleData, left: str = "") -> Step:
        summary = f"{MODE_GONE_SENTENCE} {_without_ids(left)}".rstrip()
        return self._to(
            cycle, data, state="ended_at_ceiling", kind="ended_at_ceiling", summary=summary, notify=True
        )

    def _held(
        self, cycle: Cycle, data: CycleData, hold: Hold, detail: Detail | None = None, *, notify: bool = True
    ) -> Step:
        """A step that cannot go on. The hold's cause says what happens next: another try by itself, a word to the
        owner, or the end of the cycle because there is nothing to work with."""
        hold = replace(hold, sentence=_without_ids(hold.sentence))
        data.pop("parked", None)  # the step was reached, and it has another reason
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


def _with_runs_recorded(before: Cycle, after: Cycle, events: list[NewEvent]) -> list[NewEvent]:
    """The events with what the record says of the older steps that pay or publish. A video's takes and the posts are
    recorded where each is written down."""
    keys: dict[Stage, JobKey] = {"creative": "creative_job_id", "publication": "publication_job_id"}
    key = keys.get(before.stage)
    if key is None or "production_id" in after.data or not events:
        return events
    if key == "creative_job_id" and "cycle_budget_id" not in after.data:
        return events  # it can pay for nothing
    job_id = after.data.get(key) or before.data.get(key)
    if job_id is None:
        return events
    what = "Paid creative work" if key == "creative_job_id" else "Publishing"
    kind = "paid" if key == "creative_job_id" else "public"
    detail: Detail = {"cycle_id": before.cycle_id, "job_id": job_id}
    told = []
    if key not in before.data:
        told.append(Note(f"{kind}_start", "base", f"{what} was started.", detail))
    if after.stage != before.stage or after.state != before.state:
        told.append(Note(f"{kind}_outcome", "base", events[0].summary, detail | {"state": after.state}))
    first, *rest = events
    return [replace(first, recorded=(*first.recorded, *told)), *rest]


def _told(at: datetime, goal: Goal) -> str:
    """A moment as the goal's owner reads it, such as "14:30 on 25 December"."""
    try:
        local, zone = at.astimezone(ZoneInfo(goal.spec.time_zone or "UTC")), "" if goal.spec.time_zone else " UTC"
    except (ZoneInfoNotFoundError, ValueError):
        local, zone = at.astimezone(ZoneInfo("UTC")), " UTC"
    return f"{local:%H:%M}{zone} on {local.day} {local:%B}"


def _is_a_stand_in(target: PublishTarget) -> bool:
    """Whether an account is the fixture's own, where publishing costs nothing."""
    return target.platform == "fixture" and target.sandbox


def _covers(yes: Approval, subject: CreateSubject, data: CycleData) -> bool:
    """Whether what a yes was given to is what is asked about now."""
    if "production_id" in subject:
        return videos.was_allowed_before(yes.subject, subject, data)
    return yes.subject_sha256 == subject_digest(subject)


def _create_subject(goal: Goal, data: CycleData) -> CreateSubject:
    most = goal.spec.max_cycle_spend_micros
    return CreateSubject(brief_id=data["brief_id"], dry_run=most == 0, max_cycle_spend_micros=most)


def _ready_package(data: CycleData) -> str:
    """The package the creative step made. A cycle reaches the publish gate only with one."""
    package = data.get("ready_package_id")
    if not package:
        raise RuntimeError("this cycle reached publishing without a ready package")
    return package


def _short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _is_disputed(claim: ClaimRecord) -> bool:
    """Whether a source contradicts the claim. Such a claim is never put to anybody, and never used."""
    return is_disputed(claim["verification_status"], claim.get("label"))


def _disputed_view(claim: ClaimRecord) -> DisputedClaim:
    """What a person can read of a claim that sources disagree about."""
    return DisputedClaim(
        text=claim["text"],
        said_by=claim.get("said_by", ""),
        published=claim.get("published"),
        address=claim.get("address", ""),
        contradicted_by=claim.get("contradicted_by", []),
    )


def _only_for_a_person(claims: list[ClaimRecord]) -> list[tuple[list[ClaimRecord], str, str]]:
    """The claims that no automated reviewer may keep, by reason: which, the timeline's line, and why for each."""
    blaming = [c for c in claims if c.get("blames")]
    partly = [c for c in claims if c.get("partly_compared") and not c.get("blames")]
    undated = [c for c in claims if is_undated(c) and not c.get("blames") and not c.get("partly_compared")]
    reasons = [
        (blaming, blaming_left_out_sentence(len(blaming)), LEFT_OUT_AS_BLAMING),
        (partly, partly_compared_left_out_sentence(len(partly)), LEFT_OUT_AS_PARTLY_COMPARED),
        (undated, undated_left_out_sentence(len(undated)), LEFT_OUT_AS_UNDATED),
    ]
    return [reason for reason in reasons if reason[0]]


def _left_out(claims: list[ClaimRecord], why: str) -> Detail:
    """Which claims were left out and why, each with the articles it was not compared with, if that is known."""
    left_out: list[Detail] = [{"text": _short(claim["text"]), "why": why} for claim in claims]
    for one, claim in zip(left_out, claims, strict=True):
        if claim.get("not_compared_with"):
            one["not_compared_with"] = claim["not_compared_with"]
    return {"left_out": left_out}


def _after(told: list[NewEvent], step: Step, extra: Detail) -> Step:
    """The step with these lines before its own, and more in the detail of its first line."""
    first, *rest = step[1]
    return step[0], [*told, replace(first, detail={**first.detail, **extra}), *rest]


def _view(claim: ClaimRecord, now: datetime) -> ClaimView:
    """A claim as an evidence request lists it, with its real counts, and its proof when it has one."""
    view = ClaimView(
        claim_id=claim["claim_id"],
        text=claim["text"],
        supporting=claim["supporting"],
        contradicting=claim["contradicting"],
    )
    if "label" in claim:
        view.update({
            "label": claim["label"],
            "quote": claim["quote"],
            "said_by": claim["said_by"],
            "published": claim["published"],
            "address": claim["address"],
            "sources_say": sources_say(claim, now),
        })
    if claim.get("not_compared_with"):
        view["not_compared_with"] = claim["not_compared_with"]
    return view


def _automated(verified: list[ClaimRecord], now: datetime) -> list[ClaimView]:
    """Verified claims that no person checked, shaped as evidence-request claims with real counts."""
    return [
        {**_view(c, now), "previously_reviewed_by": c["reviewed_by"]}
        for c in verified
        if not checked_by_person(c["reviewed_by"])
    ]


def _reading_events(reading: ResearchReading | None) -> list[NewEvent]:
    """The timeline's lines about what research read and found. The whole record goes in the first one's detail."""
    if reading is None:
        return []
    read, *found = reading_lines(reading)
    detail = {"stage": "research", **reading.model_dump(mode="json")}
    return [NewEvent("articles_read", read, detail), *(NewEvent("claims_found", line) for line in found)]


def _research_finished_sentence(relevance: ResearchRelevance | None) -> str:
    """That research finished, with how many of the sources it found it used and why not the others."""
    if relevance is None or relevance.outcome != "kept":
        return "Research finished."
    if relevance.found == 1:
        return "Research finished. The one source it found was about the topic."
    if relevance.about == relevance.found:
        return f"Research finished. All {relevance.found} sources it found were about the topic."
    return (
        f"Research finished. It used {relevance.about} of the {relevance.found} sources it found: "
        f"{_why_not_used(relevance)}."
    )


def _no_source_used_sentence(relevance: ResearchRelevance | None) -> str | None:
    """Why research used none of the sources it found; None when it used one, or has no record of them."""
    if relevance is None or relevance.outcome == "kept":
        return None
    found, one = relevance.found, relevance.found == 1
    if relevance.outcome == "none_about_topic":
        if one:
            return "Research found one source but could not use it: it was about something else."
        return f"Research found {found} sources but could use none of them: {_why_not_used(relevance)}."
    if relevance.outcome == "undecided":
        if one:
            return "Research found one source but could not tell whether it was about the topic, so it was not used."
        unread = f" {_were(relevance.not_considered)} not looked at." if relevance.not_considered else ""
        return (
            f"Research found {found} sources but could not tell whether any was about the topic, "
            f"so it used none of them.{unread}"
        )
    if relevance.outcome == "no_judge":
        if one:
            return (
                "Research found one source, but no program is set to check that it is about the topic, "
                "so it was not used."
            )
        return (
            f"Research found {found} sources, but no program is set to check that they are about the topic, "
            "so it used none of them."
        )
    if relevance.outcome == "check_unavailable":
        if one:
            return "Research found one source, but the check that it is about the topic failed, so it was not used."
        return (
            f"Research found {found} sources, but the check that they are about the topic failed, "
            "so it used none of them."
        )
    if one:
        return "Research found one source, but it had no text to check, so it was not used."
    return f"Research found {found} sources, but none had text to check, so it used none of them."


def _why_not_used(relevance: ResearchRelevance) -> str:
    """The reasons sources were not used, with how many each: "13 were about something else and 2 could not ..."."""
    reasons = []
    if relevance.not_about:
        reasons.append(f"{_were(relevance.not_about)} about something else")
    if relevance.unchecked:
        reasons.append(f"{relevance.unchecked} could not be checked")
    if relevance.not_considered:
        reasons.append(f"{_were(relevance.not_considered)} not looked at")
    *others, last = reasons
    return f"{', '.join(others)} and {last}" if others else last


def _were(count: int) -> str:
    return f"{count} was" if count == 1 else f"{count} were"


def _no_source_refusal_sentence(output: Mapping[str, object], relevance: ResearchRelevance | None) -> str | None:
    """What a refused research run's lack of a source means; None when it was refused for another reason."""
    reason = output.get("denial_reason")
    unused = _no_source_used_sentence(relevance)
    if unused is not None:
        return unused
    if reason in _NO_SOURCE_USED_REASONS:
        return NO_SOURCE_USED_UNEXPLAINED
    if reason == NO_FINDINGS_REASON and research_plan_status(output) == "no_findings":
        return RESEARCH_FOUND_NOTHING
    return None


def _no_claims(output: Mapping[str, object]) -> _NoClaims:
    """Why the research run proposed no claims: it used no source it found, what it read gave none, or what its
    research plan status says."""
    relevance, reading = research_relevance(output), research_reading(output)
    unused = _no_source_used_sentence(relevance)
    if unused is not None and relevance is not None:
        return _NoClaims(unused, relevance.outcome)
    unread = no_claims_sentence(reading) if reading is not None else None
    if unread is not None and reading is not None:
        # Where the judge failed, nobody knows whether there was something.
        return _NoClaims(unread, "claims_not_searched" if reading.not_judged else "no_claims")
    status = research_plan_status(output)
    return _NoClaims(
        _NO_CLAIMS_SENTENCES.get(status, NO_NEW_CLAIMS_SENTENCE), status if status in _NO_CLAIMS_SENTENCES else "no_claims"
    )


def _none_usable(found: list[ClaimRecord]) -> tuple[str, str]:
    """Why none of the research run's claims (none unchecked or verified) can be checked or used: a code of `holds`, and
    a sentence."""
    statuses = {"contradicted" if _is_disputed(c) else c["verification_status"] for c in found}
    if "contradicted" not in statuses:
        return "claims_turned_down", EVERY_RESEARCH_CLAIM_TURNED_DOWN
    if "rejected" not in statuses:
        return "claims_contradicted", EVERY_RESEARCH_CLAIM_CONTRADICTED
    return "claims_turned_down_or_contradicted", EVERY_RESEARCH_CLAIM_TURNED_DOWN_OR_CONTRADICTED


def _person_evidence_summary(pending: int, automated: int) -> str:
    if not automated:
        return f"Check the {pending} claims research found before a brief is written."
    if not pending:
        return f"Check the {automated} claims an automated reviewer approved earlier."
    return (
        f"Check the {pending + automated} claims research found, including {automated} "
        "an automated reviewer approved earlier."
    )


def _resumed(cycle: Cycle, actor: Actor) -> NewEvent:
    says = f"{actor.called} let it go on."
    told = Note("resume", actor.label, says, {"cycle_id": cycle.cycle_id, "stage": cycle.stage})
    return NewEvent("resumed", says, {"stage": cycle.stage}, recorded=(told,))


def _shown_advice(said: Mapping[str, Any]) -> dict[str, Any]:
    return {name: said[name] for name in ("by", "action", "reason")}


def advice_on(approval_id: str, events: Sequence[Event]) -> list[dict[str, Any]]:
    """What agents said of a request, the last word of each, in the order in which they said it."""
    last: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.kind == "advised" and event.detail.get("approval_id") == approval_id:
            last.pop(event.detail["by"], None)
            last[event.detail["by"]] = {**_shown_advice(event.detail), "at": event.at.isoformat()}
    return list(last.values())


def _require_owner(actor: Actor) -> None:
    if actor.kind != "owner":
        raise NotAllowed("Only the owner can do this.")
