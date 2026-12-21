"""Step machine that carries one content cycle from research to publication."""

import asyncio
import copy
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from salience.api.dependencies import ControlPlane
from salience.base import policy
from salience.base.approvals import ApprovalService
from salience.base.contracts import (
    STAGES,
    TERMINAL_STATES,
    Actor,
    Approval,
    Cycle,
    CycleState,
    Gate,
    Goal,
    GoalSpec,
    Stage,
    subject_digest,
)
from salience.base.store import BaseStore, Conflict, EvidencePort, NewEvent, utcnow

logger = logging.getLogger("salience.base.orchestrator")

MAX_RESUMES = 3
MAX_TICK_FAILURES = 3
STAGE_DEADLINE_SECONDS = 900
MODE_GONE_SENTENCE = "This goal's mode no longer includes this step."
PARKED_SENTENCE = "This cycle hit an internal error and was parked."

ZERO_SPEND_SENTENCE = (
    "The script passed its checks. Nothing was produced because this goal's spending limit is zero."
)

_GATES: dict[Stage, Gate] = {"evidence_gate": "evidence", "create_gate": "create", "publish_gate": "publish"}
_JOB_KEYS: dict[Stage, str] = {
    "research": "research_job_id",
    "brief": "brief_job_id",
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
_WAITING_SENTENCES: dict[Gate, str] = {
    "evidence": "Waiting for a person to check the research claims.",
    "create": "Waiting for a person to allow the video to be made.",
    "publish": "Waiting for a person to allow publishing.",
}
_IN_FLIGHT = ("running", "queued")
_RUN_TERMINAL = frozenset({"succeeded", "denied", "failed", "cancelled"})
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)

Step = tuple[Cycle, list[NewEvent]]


def _sentence(prefix: str, reason: Any) -> str:
    """Build a summary from outside text; ids in that text are replaced so summaries never carry them."""
    text = _UUID.sub("a record", str(reason or "")).strip().rstrip(".").strip()
    return f"{prefix}: {text}." if text else f"{prefix}."


class _StartFailed(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class Orchestrator:
    def __init__(
        self,
        *,
        store: BaseStore,
        control: ControlPlane,
        approvals: ApprovalService,
        evidence: EvidencePort,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._clock = clock
        self._control = control
        self._approvals = approvals
        self._evidence = evidence
        self._locks: dict[str, asyncio.Lock] = {}
        self._failures: dict[str, int] = {}

    def _lock(self, cycle_id: str) -> asyncio.Lock:
        """Serialise steps on one cycle within this process (not re-entrant)."""
        return self._locks.setdefault(cycle_id, asyncio.Lock())

    # Public API

    async def start_cycle(self, goal_id: str, actor: Actor) -> Cycle:
        _require_owner(actor)
        goal = await self._store.get_goal(goal_id)
        if goal.stopped:
            raise ValueError("goal is stopped")
        return await self._store.create_cycle(goal_id, [NewEvent("cycle_started", "A new cycle started.")])

    async def advance(self, cycle_id: str) -> Cycle:
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            step = await self._step(cycle)
            if step is None:
                return cycle
            updated, events = step
            try:
                return await self._store.save_cycle(updated, events)
            except Conflict:
                # Side effects of the lost step are safe to repeat: control starts reuse the
                # same idempotency key and gates reuse their unconsumed approval.
                return await self._store.get_cycle(cycle_id)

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
        touched = 0
        for cycle in await self._store.list_active_cycles():
            try:
                after = await self.run_until_blocked(cycle.cycle_id)
            except Exception as error:
                logger.exception("Advancing cycle %s failed", cycle.cycle_id)
                touched += await self._count_failure(cycle.cycle_id, error)
                continue
            self._failures.pop(cycle.cycle_id, None)
            touched += after.revision != cycle.revision
        return touched

    async def _count_failure(self, cycle_id: str, error: Exception) -> int:
        """Park a cycle after its third consecutive failed tick. Returns 1 when it was parked."""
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
                updated, events = self._held(
                    cycle, copy.deepcopy(cycle.data), PARKED_SENTENCE, {"error": f"{type(error).__name__}: {error}"}
                )
                await self._store.save_cycle(updated, events)
        except Exception:
            logger.exception("Parking cycle %s failed", cycle_id)
            return 0
        return 1

    async def resume(self, cycle_id: str, actor: Actor) -> Cycle:
        _require_owner(actor)
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if cycle.state != "held":
                raise ValueError("only a held cycle can be resumed")
            data = copy.deepcopy(cycle.data)
            attempts = data.setdefault("attempts", {})
            used = attempts.get(cycle.stage, 0)
            if used >= MAX_RESUMES:
                raise ValueError("this step has been resumed too many times")
            attempts[cycle.stage] = used + 1
            job_key = _JOB_KEYS.get(cycle.stage)
            if job_key:
                data.pop(job_key, None)
            data.pop("stage_started_at", None)
            data.pop("held_reason", None)
            updated = replace(cycle, state="running", data=data, pending_approval_id=None)
            saved = await self._store.save_cycle(
                updated, [NewEvent("resumed", "The owner resumed this cycle.", {"stage": cycle.stage})]
            )
        # Outside the lock: advance takes it itself.
        if cycle.stage in _GATES:
            return await self.advance(cycle_id)
        return saved

    async def end(self, cycle_id: str, actor: Actor) -> Cycle:
        _require_owner(actor)
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if cycle.state in TERMINAL_STATES:
                return cycle
            await self._halt_in_flight(cycle, "The owner ended this cycle.")
            updated = replace(cycle, state="stopped", pending_approval_id=None)
            return await self._store.save_cycle(
                updated, [NewEvent("stopped", "The owner ended this cycle.", notify=True)]
            )

    async def stop_goal(self, goal_id: str, actor: Actor) -> Goal:
        _require_owner(actor)
        return await self._store.stop_goal(goal_id)

    # Step machine

    async def _step(self, cycle: Cycle) -> Step | None:
        if cycle.state in TERMINAL_STATES or cycle.state == "held":
            return None
        goal = await self._store.get_goal(cycle.goal_id)
        if goal.stopped:
            await self._halt_in_flight(cycle, "The goal was stopped.")
            return self._to(
                replace(cycle, pending_approval_id=None),
                copy.deepcopy(cycle.data),
                state="stopped",
                kind="stopped",
                summary="The goal was stopped, so this cycle stopped.",
                notify=True,
            )
        data = copy.deepcopy(cycle.data)
        data.setdefault("attempts", {})
        if cycle.state == "waiting":
            if not cycle.pending_approval_id:
                return self._held(cycle, data, "This cycle lost track of its approval request.")
            approval = await self._store.get_approval(cycle.pending_approval_id)
            return await self._on_decision(cycle, goal, data, approval)
        if self._beyond_mode(cycle, goal, data):
            return self._mode_gone(cycle, data)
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
            return self._held(
                cycle, data, _sentence(f"The {word} step could not start", failed.message), {"reason": failed.message}
            )

    async def _halt_in_flight(self, cycle: Cycle, reason: str) -> None:
        if cycle.pending_approval_id:
            await self._approvals.cancel(cycle.pending_approval_id, reason)
        job_id = cycle.data.get("publication_job_id")
        if not job_id:
            return
        run = await self._control.get_publication(job_id)
        if run is None or run.state in _RUN_TERMINAL:
            return
        try:
            await self._control.cancel_publication(job_id)
        except (KeyError, ValueError):
            pass

    @staticmethod
    def _beyond_mode(cycle: Cycle, goal: Goal, data: dict) -> bool:
        """True when this cycle is about to open a gate or start a stage its goal's mode no longer reaches.

        A gate counts as the stage it guards. A stage job already started is left to finish.
        """
        index = STAGES.index(cycle.stage)
        if cycle.stage in _GATES:
            index += 1
        elif data.get(_JOB_KEYS[cycle.stage]):
            return False
        return index > STAGES.index(policy.last_stage(goal.spec.mode))

    def _key(self, cycle: Cycle, data: dict) -> str:
        attempt = data["attempts"].get(cycle.stage, 0)
        return f"base:{cycle.cycle_id}:{cycle.stage}:{attempt}"

    async def _job(
        self,
        cycle: Cycle,
        data: dict,
        start: Callable[[str], Awaitable[Any]],
        get: Callable[[str], Awaitable[Any]],
    ) -> tuple[Any, bool]:
        job_key = _JOB_KEYS[cycle.stage]
        job_id = data.get(job_key)
        if job_id:
            return await get(job_id), False
        try:
            run = await start(self._key(cycle, data))
        except KeyError as exc:
            # A KeyError's message is the missing key, usually an id; summaries never carry ids.
            raise _StartFailed("a record it needs was not found") from exc
        except (PermissionError, ValueError) as exc:
            raise _StartFailed(str(exc)) from exc
        data[job_key] = run.job_id
        data["stage_started_at"] = self._clock().isoformat()
        return run, True

    def _past_deadline(self, data: dict) -> bool:
        started_at = data.get("stage_started_at")
        if not started_at:
            return False
        elapsed = self._clock() - datetime.fromisoformat(started_at)
        return elapsed > timedelta(seconds=STAGE_DEADLINE_SECONDS)

    def _pending_or_failed(self, cycle: Cycle, data: dict, run: Any, started: bool) -> Step | None:
        """Handle a run that has not succeeded. Returns None when nothing changed."""
        word = _STEP_WORDS[cycle.stage]
        if run is not None and run.state in _IN_FLIGHT:
            if started:
                return self._to(cycle, data, kind="stage_started", summary=f"The {word} step started.")
            if self._past_deadline(data):
                return self._held(cycle, data, f"The {word} step has not finished after 15 minutes.")
            return None
        if run is None:
            return self._held(cycle, data, f"The {word} step could not be found.")
        reason = run.output.get("denial_reason")
        prefix = f"The {word} step was refused" if run.state == "denied" else f"The {word} step did not finish"
        return self._held(cycle, data, _sentence(prefix, reason), {"reason": reason})

    async def _research(self, cycle: Cycle, goal: Goal, data: dict) -> Step | None:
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
            ),
            self._control.get_intelligence,
        )
        if run is None or run.state != "succeeded":
            return self._pending_or_failed(cycle, data, run, started)
        opportunities = run.output.get("opportunity_ids") or []
        if not opportunities:
            return self._held(cycle, data, "Research found nothing worth making.")
        data["opportunity_id"] = opportunities[0]
        data["first_brief_id"] = run.output.get("content_brief_id")
        if policy.last_stage(spec.mode) == "research":
            return self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="Research finished, and this goal's mode stops after research.",
                notify=True,
            )
        return self._to(cycle, data, stage="evidence_gate", kind="stage_finished", summary="Research finished.")

    async def _brief(self, cycle: Cycle, goal: Goal, data: dict) -> Step | None:
        spec = goal.spec
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_content_brief(
                opportunity_id=data["opportunity_id"],
                content_program_id=spec.content_program_id,
                idempotency_key=key,
                dry_run=True,
            ),
            self._control.get_intelligence,
        )
        if run is None or run.state != "succeeded":
            return self._pending_or_failed(cycle, data, run, started)
        brief_id = run.output.get("content_brief_id")
        brief = await self._control.get_content_brief(brief_id) if brief_id else None
        if brief is None or not brief.claim_ids:
            return self._held(cycle, data, "The brief has no verified claims, so nothing can be written.")
        data["brief_id"] = brief_id
        return self._to(cycle, data, stage="create_gate", kind="stage_finished", summary="The brief is written.")

    async def _creative(self, cycle: Cycle, goal: Goal, data: dict) -> Step | None:
        spec = goal.spec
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
                dry_run=spec.max_cycle_spend_micros == 0,
                budget_id=spec.creative_budget_id,
            ),
            self._control.get_creative,
        )
        if run is None or run.state != "succeeded":
            return self._pending_or_failed(cycle, data, run, started)
        data["ready_package_id"] = run.output.get("ready_package_id")
        if not data["ready_package_id"]:
            if spec.max_cycle_spend_micros == 0:
                return self._to(
                    cycle, data, state="completed", kind="completed", summary=ZERO_SPEND_SENTENCE, notify=True
                )
            return self._held(cycle, data, "The creative step finished without producing a package.")
        if policy.last_stage(spec.mode) != "publication":
            # The mode's ceiling is before publishing (draft, or a mode changed to research_only mid-cycle).
            return self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="The video was made, and this goal's mode stops before publishing.",
                notify=True,
            )
        blocked = policy.publish_block_reason(spec)
        if blocked:
            return self._to(cycle, data, state="completed", kind="completed", summary=blocked, notify=True)
        return self._to(cycle, data, stage="publish_gate", kind="stage_finished", summary="The video is ready.")

    async def _publication(self, cycle: Cycle, goal: Goal, data: dict) -> Step | None:
        spec = goal.spec
        target = spec.publish
        if target is None:
            return self._held(cycle, data, "No publishing account is set on this goal.")
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_publication(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                ready_package_id=data["ready_package_id"],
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
            return self._pending_or_failed(cycle, data, run, started)
        return self._to(cycle, data, state="completed", kind="completed", summary="Published.", notify=True)

    # Gates

    async def _open_gate(self, cycle: Cycle, goal: Goal, data: dict) -> Step | None:
        spec = goal.spec
        gate = _GATES[cycle.stage]
        if policy.approver_for(spec.mode, gate, spec.overrides) is None:
            return self._mode_gone(cycle, data)
        if gate == "evidence":
            claims = await self._evidence.pending_claims(spec.workspace_id, spec.content_program_id)
            if claims:
                subject: dict = {"claims": claims}
                summary = f"Check the {len(claims)} claims research found before a brief is written."
            else:
                verified = await self._evidence.verified_claims(spec.workspace_id, spec.content_program_id)
                recheck = _automated_recheck(spec, verified)
                if recheck is None:
                    return self._continue_to_brief(cycle, data, verified)
                subject, summary = recheck
        elif gate == "create":
            subject = {
                "brief_id": data["brief_id"],
                "dry_run": spec.max_cycle_spend_micros == 0,
                "max_cycle_spend_micros": spec.max_cycle_spend_micros,
            }
            summary = "Allow the video to be made from the brief."
        else:
            target = spec.publish
            if target is None:
                return self._held(cycle, data, "No publishing account is set on this goal.")
            subject = {
                "ready_package_id": data["ready_package_id"],
                "publisher_account_id": target.publisher_account_id,
                "platform": target.platform,
                "destination": target.destination,
                "locale": target.locale,
                "territory": target.territory,
                "visibility": target.visibility,
                "capability_profile_version": target.capability_profile_version,
            }
            summary = "Allow the finished video to be published."
        approval = await self._reusable_approval(cycle, data, gate, subject_digest(subject))
        if approval is None:
            try:
                approval = await self._approvals.open(goal, cycle.cycle_id, gate, subject, summary)
            except ValueError:
                # The mode changed between reading the goal and opening the request.
                return self._mode_gone(cycle, data)
        cycle = replace(cycle, pending_approval_id=approval.approval_id)
        if approval.status == "pending":
            return self._to(
                cycle,
                data,
                state="waiting",
                kind="approval_requested",
                summary=_WAITING_SENTENCES[gate],
                notify=True,
                detail={"gate": gate, "approval_id": approval.approval_id},
            )
        return await self._on_decision(cycle, goal, data, approval)

    def _continue_to_brief(self, cycle: Cycle, data: dict, verified: list[dict]) -> Step:
        """No claim needs a check here. The brief stage still holds when the brief carries no verified claim."""
        if not verified:
            return self._to(
                cycle, data, stage="brief", kind="stage_finished", summary="Research produced no new claims to check."
            )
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

    async def _reusable_approval(self, cycle: Cycle, data: dict, gate: Gate, digest: str) -> Approval | None:
        """An approval this cycle opened at this gate whose save was lost, if any.

        Matches on subject digest, status pending or approved, and not yet consumed by an applied
        gate decision.
        """
        used = set(data.get("used_approval_ids", []))
        for approval in await self._store.list_approvals(cycle_id=cycle.cycle_id):
            if (
                approval.gate == gate
                and approval.status in ("pending", "approved")
                and approval.approval_id not in used
                and approval.subject_sha256 == digest
            ):
                return approval
        return None

    async def _on_decision(self, cycle: Cycle, goal: Goal, data: dict, approval: Approval) -> Step | None:
        spec = goal.spec
        gate = approval.gate
        words = _GATE_WORDS[gate]
        detail = {"gate": gate, "approval_id": approval.approval_id, "decided_by": approval.decided_by}
        if approval.status == "pending":
            return None
        data.setdefault("used_approval_ids", []).append(approval.approval_id)
        if approval.status == "approved":
            if gate == "evidence":
                await self._evidence.verify_claims(
                    spec.workspace_id,
                    spec.content_program_id,
                    [c["claim_id"] for c in approval.subject.get("claims", [])],
                    approval.decided_by or "",
                )
            elif gate == "publish":
                data["publish_approval_id"] = approval.approval_id
            next_stage = STAGES[STAGES.index(cycle.stage) + 1]
            return self._to(
                replace(cycle, pending_approval_id=None),
                data,
                state="running",
                stage=next_stage,
                kind="approval_approved",
                summary=f"The {words} was approved.",
                detail=detail,
            )
        if approval.status == "rejected":
            return self._to(
                cycle,
                data,
                state="rejected",
                kind="rejected",
                summary=_sentence(f"The {words} was turned down", approval.reason),
                notify=True,
                detail={**detail, "reason": approval.reason},
            )
        if approval.status == "expired":
            return self._held(cycle, data, f"The request for the {words} expired before anyone answered.", detail)
        return self._to(
            cycle,
            data,
            state="stopped",
            kind="stopped",
            summary=f"The request for the {words} was cancelled, so this cycle stopped.",
            notify=True,
            detail=detail,
        )

    # Transitions

    def _mode_gone(self, cycle: Cycle, data: dict) -> Step:
        return self._to(
            cycle, data, state="ended_at_ceiling", kind="ended_at_ceiling", summary=MODE_GONE_SENTENCE, notify=True
        )

    def _held(self, cycle: Cycle, data: dict, reason: str, detail: dict | None = None) -> Step:
        data["held_reason"] = reason
        return self._to(cycle, data, state="held", kind="held", summary=reason, notify=True, detail=detail)

    def _to(
        self,
        cycle: Cycle,
        data: dict,
        *,
        kind: str,
        summary: str,
        state: CycleState | None = None,
        stage: Stage | None = None,
        notify: bool = False,
        detail: dict | None = None,
    ) -> Step:
        updated = replace(cycle, data=data, state=state or cycle.state, stage=stage or cycle.stage)
        event_detail = {"stage": updated.stage, "state": updated.state, **(detail or {})}
        return updated, [NewEvent(kind, summary, event_detail, notify=notify)]


def _checked_by_person(reviewed_by: str | None) -> bool:
    return bool(reviewed_by) and (reviewed_by.startswith("owner") or reviewed_by.startswith("reviewer:"))


def _automated_recheck(spec: GoalSpec, verified: list[dict]) -> tuple[dict, str] | None:
    """Subject and summary of a person request over claims only an automated reviewer approved, if one is due."""
    if policy.approver_for(spec.mode, "evidence", spec.overrides) != "person":
        return None
    automated = [c for c in verified if not _checked_by_person(c["reviewed_by"])]
    if not automated:
        return None
    subject = {
        "claims": [
            {
                "claim_id": c["claim_id"],
                "text": c["text"],
                "supporting": 1,
                "contradicting": 0,
                "previously_reviewed_by": c["reviewed_by"],
            }
            for c in automated
        ]
    }
    return subject, f"Check the {len(automated)} claims an automated reviewer approved earlier."


def _require_owner(actor: Actor) -> None:
    if actor.kind != "owner":
        raise PermissionError("Only the owner can do this.")
