import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

from salience.base import going_out, policy, spending
from salience.base.contracts import Actor, Approval, ApproverKind, Gate, Goal, GoalSpec, subject_digest
from salience.base.payloads import Subject, is_about_posts, subject_claims
from salience.base.store import BaseStore, EvidencePort
from salience.shared.clock import utcnow
from salience.shared.wording import dollars
from salience.told import Conflict, NotAllowed, Refused

logger = logging.getLogger("salience.base.approvals")

# Why a request about claims is withdrawn. Its cycle then asks anew, without the claims that were decided.
CLAIMS_WERE_DECIDED = "A claim in this request was decided in another one."
VIDEO_SAYS_TOO_MUCH = "The video says what may not be said any more."
TEXT_SAYS_TOO_MUCH = "The text says what may not be said any more."
# Withdrawn by the program, so that the gate looks at everything anew. The cycle goes on.
ASKED_ANEW = {
    CLAIMS_WERE_DECIDED: f"{CLAIMS_WERE_DECIDED} Only what is still open is asked again.",
    VIDEO_SAYS_TOO_MUCH: f"{VIDEO_SAYS_TOO_MUCH} So the question was withdrawn.",
    TEXT_SAYS_TOO_MUCH: f"{TEXT_SAYS_TOO_MUCH} So the question was withdrawn.",
}
_NO_ALLOWANCE = "This has no spending allowance."


@dataclass(frozen=True)
class AIVerdict:
    verdict: Literal["approve", "reject", "escalate"]
    reason: str


class AIReviewer(Protocol):
    reviewer_id: str

    async def review(self, gate: Gate, subject: Subject, summary: str) -> AIVerdict: ...


class NoChecksReviewer:
    """Always says yes. Only for the offline fixture, whose sources, claims and packages nothing has judged."""

    reviewer_id = "no-checks"

    async def review(self, gate: Gate, subject: Subject, summary: str) -> AIVerdict:
        return AIVerdict("approve", "This is a fixture without judges, so nothing was checked.")


@dataclass(frozen=True)
class Answer:
    """A yes that is given with the request: who or what gives it, and what it rests on."""

    by: str
    reason: str


Rule = Callable[[GoalSpec, Subject], str | None]


def evidence_rule(spec: GoalSpec, subject: Subject) -> str | None:
    claims = subject_claims(subject)
    if not claims or any(
        c.get("supporting", 0) < 1 or c.get("contradicting", 0) != 0 or c.get("label") == "disputed" for c in claims
    ):
        return "A claim has no supporting source, or a source contradicts it."
    return None


def spend_rule(spec: GoalSpec, subject: Subject) -> str | None:
    """A real creative run needs its own cycle budget with a positive limit.

    A planned video says what it costs, so one take of everything has to fit into what is left. For other work no
    estimate exists before the workflow picks a provider, so the rule does not guess one; the cycle budget in the
    ledger is the real guard.
    """
    if "dry_run" not in subject:
        return None
    limit = subject.get("cycle_limit_micros")
    if subject["dry_run"] is False and (
        not subject.get("cycle_budget_id") or not isinstance(limit, int) or limit <= 0
    ):
        return _NO_ALLOWANCE
    price = subject.get("price_micros", 0)
    if subject["dry_run"] and price > 0:
        return _NO_ALLOWANCE
    left = max(0, (limit or 0) - subject.get("spent_micros", 0))
    if price > left:
        return f"One take of everything would cost {dollars(price)}, but only {dollars(left)} is left for this video."
    return None


def publish_rule(spec: GoalSpec, subject: Subject) -> str | None:
    if is_about_posts(subject) and (why_not := going_out.not_in_this_mode(spec, subject)) is not None:
        return why_not
    return policy.publish_block_reason(spec)


DEFAULT_RULES: dict[Gate, tuple[Rule, ...]] = {
    "evidence": (evidence_rule,),
    "create": (spend_rule,),
    "publish": (publish_rule,),
}


def _require_the_right(reviewer: Actor, approval: Approval) -> None:
    """A reviewer's yes counts for money and for posts outside only when they were invited for that. Their no always
    counts."""
    subject = approval.subject
    if approval.gate == "create" and spending.can_cost(subject) and not reviewer.may_spend:
        raise NotAllowed("You were not invited to allow what costs money. The owner can allow it. You can still say no.")
    # A post that does not say where it goes counts as outside, and so does the older kind of publishing.
    goes_outside = approval.gate == "publish" and (not is_about_posts(subject) or going_out.outside(subject))
    if goes_outside and not reviewer.may_publish:
        raise NotAllowed(
            "You were not invited to allow what goes outside this computer. The owner can allow it. You can still say no."
        )


async def apply_claim_decision(
    evidence: EvidencePort, spec: GoalSpec, approval: Approval, rejected_ids: Collection[str]
) -> None:
    """Apply a decided evidence request to the claims it lists. Safe to repeat.

    `rejected_ids` are the claims a person turned down; only a person's decision carries any.
    Approved: those are rejected and the rest verified by whoever decided. Rejected with claims
    turned down: those are rejected, and nothing was said of the rest, so they stay as they are now. What was kept
    before stays kept, since another goal may have made a video of it; what was unchecked, or fell meanwhile, stays so.
    Any other rejection, and any other gate, marks nothing.
    """
    if approval.gate != "evidence":
        return
    workspace_id, program_id = spec.workspace_id, spec.content_program_id
    kept = [c["claim_id"] for c in subject_claims(approval.subject) if c["claim_id"] not in rejected_ids]
    if rejected_ids:
        await evidence.reject_claims(workspace_id, program_id, sorted(rejected_ids))
    if approval.status == "approved":
        await evidence.verify_claims(workspace_id, program_id, kept, approval.decided_by or "")


class ApprovalService:
    def __init__(
        self,
        store: BaseStore,
        *,
        ai: AIReviewer,
        evidence: EvidencePort,
        rules: Mapping[Gate, Sequence[Rule]] = DEFAULT_RULES,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._ai = ai
        self._evidence = evidence
        self._rules = rules
        self._clock = clock

    async def open(
        self,
        goal: Goal,
        cycle_id: str,
        gate: Gate,
        subject: Subject,
        summary: str,
        *,
        approver: ApproverKind | None = None,
        answer: Answer | None = None,
    ) -> Approval:
        """`approver` "person" asks a person whatever the goal's mode says. Nothing else about it can be changed.
        `answer` is given to an automated request instead of asking the reviewer. The rules come first all the same."""
        spec = goal.spec
        kind = policy.approver_for(spec.mode, gate, spec.overrides)
        if kind is None:
            raise ValueError(f"mode {spec.mode} has no {gate} gate")
        if approver == "person":
            kind = "person"
        approval = await self._store.create_approval(
            workspace_id=spec.workspace_id,
            cycle_id=cycle_id,
            gate=gate,
            approver_kind=kind,
            subject=subject,
            summary=summary,
            expires_at=self._clock() + timedelta(seconds=spec.approval_ttl_seconds),
        )
        return await self._decide_automatically(goal, approval, gate, answer)

    def refused_by_rule(self, goal: Goal, gate: Gate, subject: Subject) -> str | None:
        """What a safety rule has against this, before anybody is asked; None when they let it through."""
        found = self._broken_rule(goal.spec, gate, subject)
        return None if found is None else found[1]

    def _broken_rule(self, spec: GoalSpec, gate: Gate, subject: Subject) -> tuple[str, str] | None:
        for rule in self._rules.get(gate, ()):
            try:
                sentence = rule(spec, subject)
            except Exception:
                logger.exception("Rule %s failed; rejecting", rule.__name__)
                sentence = "A safety rule could not be checked."
            if sentence:
                return rule.__name__, sentence
        return None

    async def answer_ahead(self, approval: Approval, answer: Answer) -> Approval:
        """Answer an open request to a person with what the owner allowed ahead of time. A person who was quicker wins."""
        try:
            return await self._store.resolve_approval(
                approval.approval_id, status="approved", decided_by=answer.by, reason=answer.reason
            )
        except Conflict:
            return await self._store.get_approval(approval.approval_id)

    async def review_pending(self, approval: Approval, goal: Goal, answer: Answer | None = None) -> Approval:
        """Run rules and the AI on an automated approval a crash left pending; other approvals pass through."""
        if approval.status != "pending" or approval.approver_kind != "auto":
            return approval
        try:
            return await self._decide_automatically(goal, approval, approval.gate, answer)
        except Conflict:
            return await self._store.get_approval(approval.approval_id)

    async def _decide_automatically(
        self, goal: Goal, approval: Approval, gate: Gate, answer: Answer | None = None
    ) -> Approval:
        subject = approval.subject
        broken = self._broken_rule(goal.spec, gate, subject)
        if broken is not None:
            rule, sentence = broken
            return await self._store.resolve_approval(
                approval.approval_id, status="rejected", decided_by=f"rule:{rule}", reason=sentence
            )
        if approval.approver_kind == "person":
            return approval
        if answer is not None:
            return await self._store.resolve_approval(
                approval.approval_id, status="approved", decided_by=answer.by, reason=answer.reason
            )
        try:
            verdict = await self._ai.review(gate, subject, approval.summary)
        except Exception:
            logger.exception("AI reviewer failed; escalating to a person")
            return await self._store.escalate_approval(approval.approval_id)
        by = f"ai:{self._ai.reviewer_id}"
        if verdict.verdict == "approve":
            return await self._store.resolve_approval(
                approval.approval_id, status="approved", decided_by=by, reason=verdict.reason
            )
        if verdict.verdict == "reject":
            return await self._store.resolve_approval(
                approval.approval_id, status="rejected", decided_by=by, reason=verdict.reason
            )
        return await self._store.escalate_approval(approval.approval_id)

    async def can_be_answered(self, approval_id: str, action: str, reason: str, subject_sha256: str) -> Approval:
        """The request, when an answer like this can be given to it now by whoever may. Raises why not."""
        if not reason or not reason.strip():
            raise Refused("A reason is required.")
        if action not in ("approve", "reject"):
            raise Refused("Action must be approve or reject.")
        approval = await self._store.get_approval(approval_id)
        if approval.status != "pending":
            raise Conflict(f"This request is already {approval.status}.")
        if approval.expires_at <= self._clock():
            await self._store.resolve_approval(
                approval_id, status="expired", decided_by="clock", reason="The request expired before an answer."
            )
            raise Conflict("This request has expired.")
        if subject_sha256 != approval.subject_sha256 or approval.subject_sha256 != subject_digest(approval.subject):
            raise Conflict("The request changed since it was read.")
        return approval

    async def decide(
        self,
        approval_id: str,
        *,
        actor: Actor,
        action: Literal["approve", "reject"],
        reason: str,
        subject_sha256: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> Approval:
        if not actor.is_person:
            raise NotAllowed("Only a person can answer an approval request.")
        approval = await self.can_be_answered(approval_id, action, reason, subject_sha256)
        if action == "approve" and actor.kind == "reviewer":
            _require_the_right(actor, approval)
        rejected = list(dict.fromkeys(rejected_claim_ids))
        if rejected:
            if approval.gate != "evidence":
                raise Refused("Only an evidence request can reject single claims.")
            subject_ids = {c["claim_id"] for c in subject_claims(approval.subject)}
            if any(claim_id not in subject_ids for claim_id in rejected):
                raise Refused("A rejected claim is not part of this request.")
            if action == "approve" and subject_ids <= set(rejected):
                raise Refused("Approve at least one claim, or reject the request.")
        resolved = await self._store.resolve_approval(
            approval_id,
            status="approved" if action == "approve" else "rejected",
            decided_by=actor.label,
            reason=reason.strip(),
            rejected_claim_ids=rejected,
        )
        if resolved.gate == "evidence":
            # Marked now, not when the cycle next advances: an end, a stop or a parked cycle in
            # between must never lose what the person decided. The cycle step applies it again.
            cycle = await self._store.get_cycle(resolved.cycle_id)
            goal = await self._store.get_goal(cycle.goal_id)
            await apply_claim_decision(self._evidence, goal.spec, resolved, rejected)
            await self.withdraw_what_was_decided(resolved, rejected)
        return resolved

    async def withdraw_what_was_decided(self, decided: Approval, rejected_ids: Collection[str]) -> None:
        """Withdraw the open requests of other cycles that ask a person about claims which a person has just decided.
        Safe to repeat."""
        if decided.status not in ("approved", "rejected"):
            return
        settled = set(rejected_ids)
        if decided.status == "approved":
            settled |= {claim["claim_id"] for claim in subject_claims(decided.subject)}
        if not settled:
            return
        for other in await self._store.list_approvals("pending"):
            asks_a_person = other.gate == "evidence" and other.approver_kind == "person"
            if asks_a_person and other.workspace_id == decided.workspace_id and other.cycle_id != decided.cycle_id:
                if settled & {claim["claim_id"] for claim in subject_claims(other.subject)}:
                    await self.cancel(other.approval_id, CLAIMS_WERE_DECIDED)

    async def expire_due(self) -> list[Approval]:
        expired: list[Approval] = []
        for approval in await self._store.list_due_approvals(self._clock()):
            try:
                expired.append(
                    await self._store.resolve_approval(
                        approval.approval_id,
                        status="expired",
                        decided_by="clock",
                        reason="The request expired before an answer.",
                    )
                )
            except Conflict:
                continue
        return expired

    async def cancel(self, approval_id: str, reason: str) -> Approval:
        approval = await self._store.get_approval(approval_id)
        if approval.status != "pending":
            return approval
        try:
            return await self._store.resolve_approval(
                approval_id, status="cancelled", decided_by="system", reason=reason
            )
        except Conflict:
            return await self._store.get_approval(approval_id)
