"""The gates between the steps: what is asked of whom, and what their answer does."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from salience.base import checks, going_out, policy, spending, videos
from salience.base.approvals import ASKED_ANEW, Answer, apply_claim_decision
from salience.base.claim_sentences import NEVER_COMPARED, left_out_sentence
from salience.base.contracts import (
    STAGES,
    Approval,
    ApproverKind,
    Cycle,
    Gate,
    Goal,
    GoalSpec,
    PublishTarget,
    subject_digest,
)
from salience.base.cycle_words import plain_sentence, waiting_sentence
from salience.base.holds import Hold, cause_of
from salience.base.payloads import (
    ClaimRecord,
    CreateSubject,
    CycleData,
    EvidenceSubject,
    PostSubject,
    PublishSubject,
    Subject,
    is_about_posts,
    is_about_words,
    subject_claims,
)
from salience.base.permissions import BY_PERMISSION, Permission, PermittedGate, goal_digest, refusal
from salience.base.research_words import (
    NoClaims,
    automated_views,
    claim_is_disputed,
    claim_view,
    disputed_view,
    left_out_detail,
    no_claims,
    none_usable,
    only_for_a_person,
    person_evidence_summary,
    short,
)
from salience.base.steps.core import GATES, Step
from salience.base.steps.making import NO_STUDIO
from salience.base.steps.paying import covers
from salience.base.steps.posts import Posts, as_read, ready_package
from salience.base.store import NewEvent
from salience.intelligence.claims import checked_by_person
from salience.intelligence.run_output import PRE_UPDATE_RESEARCH, research_claim_ids, research_reading
from salience.shared.types import Detail
from salience.shared.wording import listed

RESEARCH_CLAIMS_MISSING = "The claims the research found are missing."
SOME_RESEARCH_CLAIMS_MISSING = "Some claims the research found are missing."
RESEARCH_RUN_NOT_FOUND = "The research step could not be found."
NOTHING_MARKED_SENTENCE = "Nothing was marked; these claims are asked again only if later research finds them again."
WAS_CHANGED = "The video was changed."
NOT_USED_AHEAD = "What was allowed ahead of time was not used, because a person has to look at this one."
NOTHING_LEFT_TO_ASK = "No post is left that needs a yes."
_GATE_WORDS: dict[Gate, str] = {
    "evidence": "evidence check",
    "create": "go-ahead to create",
    "publish": "go-ahead to publish",
}


def may_not_say(why: str) -> Hold:
    return Hold("needs_owner", f"{why} {checks.LOOK_AGAIN}")


@dataclass(frozen=True)
class _ResearchClaims:
    """The claims this cycle's research proposed, as stored now."""

    claims: list[ClaimRecord]
    # False for live research from before claims were compared, or whose record of it cannot be read. The offline source
    # has nothing to compare, which is as good as compared.
    were_compared: bool


@dataclass(frozen=True)
class _ToCheck:
    """What the evidence gate asks and of whom, with the timeline's lines before it and the detail for the first one."""

    subject: EvidenceSubject
    summary: str
    approver: ApproverKind
    told: list[NewEvent]
    extra: Detail
    were_compared: bool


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


def _after(told: list[NewEvent], step: Step, extra: Detail) -> Step:
    """The step with these lines before its own, and more in the detail of its first line."""
    first, *rest = step[1]
    return step[0], [*told, replace(first, detail={**first.detail, **extra}), *rest]


class Gates(Posts):
    async def _open_gate(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        spec = goal.spec
        gate = GATES[cycle.stage]
        approver = policy.approver_for(spec.mode, gate, spec.overrides)
        if approver is None:
            return self._mode_gone(cycle, data)
        if gate != "evidence" and await self._was_changed(data):
            # Nobody is asked about what the video no longer is.
            return self._plan_again(cycle, goal, data)
        gone = await self._not_said_any_more(goal, data) if gate != "evidence" else None
        if gone is not None:
            await self._withdraw_left_over(cycle, goal, "")
            return self._held(cycle, data, may_not_say(gone))
        extra: Detail = {}
        told: list[NewEvent] = []
        answer: Answer | None = None
        were_compared = False
        if gate == "evidence":
            check = await self._claims_to_check(cycle, goal, data, approver)
            if not isinstance(check, _ToCheck):
                return check
            subject: Subject = check.subject
            summary, approver, told, extra = check.summary, check.approver, check.told, check.extra
            were_compared = check.were_compared
        elif gate == "create":
            older = await self._older_request(goal, cycle, data)
            if isinstance(older, str):
                return self._held(cycle, data, Hold("needs_owner", older))
            subject = create = older
            summary = "Allow the video to be made from the brief."
            if "production_id" in data:
                video, plan = await self._planned(data)
                if video is None:
                    return self._held(cycle, data, NO_STUDIO)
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
                publish["ready_package_id"] = ready_package(data)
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

    async def _claims_to_check(
        self, cycle: Cycle, goal: Goal, data: CycleData, approver: ApproverKind
    ) -> Step | _ToCheck:
        """What of this cycle's research claims is put to somebody, or the step that is due when nothing is. Only they are
        checked here, since they are the claims its brief is written from."""
        spec = goal.spec
        extra: Detail = {}
        told: list[NewEvent] = []
        research = await self._research_claims(spec, data)
        if isinstance(research, str):
            return self._held(cycle, data, Hold("needs_owner", research))
        if isinstance(research, NoClaims):
            # Nothing to check or write from: held here with why, like the other holds above and below.
            return self._held(cycle, data, Hold(cause_of("evidence_gate", research.code), research.sentence))
        found, were_compared = research.claims, research.were_compared
        disputed = [disputed_view(c) for c in found if claim_is_disputed(c)]
        if disputed:
            extra = {"disputed": disputed}
        now = self._clock()
        unchecked = [c for c in found if c["verification_status"] == "unverified" and not claim_is_disputed(c)]
        verified = [c for c in found if c["verification_status"] == "verified" and not claim_is_disputed(c)]
        unseen = [c for c in unchecked + verified if not checked_by_person(c["reviewed_by"])]
        if approver != "person" and unseen and not research.were_compared:
            told.append(NewEvent("claims_not_compared", NEVER_COMPARED, {"stage": cycle.stage}))
            approver = "person"
        if any(c.get("label") == "not_checked" for c in unseen):
            # An automated reviewer sees no more than the words of a claim that nothing compared.
            approver = "person"
        if approver != "person":
            reasons = only_for_a_person(unseen)
            for claims_left, sentence, why in reasons:
                told.append(
                    NewEvent("claims_left_out", sentence, {"stage": cycle.stage, **left_out_detail(claims_left, why)})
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
        claims = [claim_view(c, now) for c in unchecked]
        if found and not claims and not verified:
            # Research found claims, but none can be checked or used: nothing to ask, nothing to write.
            code, sentence = none_usable(found)
            return self._held(cycle, data, Hold(cause_of("evidence_gate", code), sentence), extra)
        if approver == "person":
            automated = automated_views(verified, now)
            if not claims and not automated:
                return _after(told, self._continue_to_brief(cycle, data, verified), extra)
            subject = EvidenceSubject(claims=claims + automated)
            if disputed:
                subject["disputed"] = disputed
            summary = person_evidence_summary(len(claims), len(automated))
            if disputed:
                summary = f"{summary} {left_out_sentence(len(disputed))}"
        elif claims:
            subject = EvidenceSubject(claims=claims)
            summary = f"Check the {len(claims)} claims research found before a brief is written."
        else:
            return _after(told, self._continue_to_brief(cycle, data, verified), extra)
        return _ToCheck(subject, summary, approver, told, extra, were_compared)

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
        digest = goal_digest(goal.own_spec)
        why_not = refusal(
            standing, gate=gate, price_micros=price, places=places, goal_sha256=digest, now=self._clock()
        )
        return why_not or f"{NOT_USED_AHEAD} {says}"

    async def _allowed_before(self, goal: Goal, cycle: Cycle, subject: CreateSubject, data: CycleData) -> bool:
        """Whether a yes that a person gave covers this video too, so that they are not asked the same twice. What was
        allowed ahead of time answers each request by itself."""
        if "production_id" not in data:
            return False
        yes = spending.yes_that_counts(await self._store.list_approvals(cycle_id=cycle.cycle_id), goal.terms)
        return yes is not None and covers(yes, subject, data)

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
            if any("has_picture" in post for post in older["posts"]) or as_read(older) != as_read(subject):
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

    async def _research_claims(self, spec: GoalSpec, data: CycleData) -> _ResearchClaims | NoClaims | str:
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
            return no_claims(run.output)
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
                    detail = {**detail, "kept": [short(c["text"]) for c in kept],
                              "turned_down": [short(c["text"]) for c in turned_down]}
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
                rejected_detail["kept"] = [short(c["text"]) for c in kept]
                rejected_detail["turned_down"] = [short(c["text"]) for c in turned_down]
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
