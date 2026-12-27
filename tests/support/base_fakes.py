import asyncio
from dataclasses import replace
from uuid import uuid4

from salience.api.dependencies import (
    ControlContentBrief,
    ControlContentProgram,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlPublicationRun,
    ControlWorkspace,
    InMemoryControlPlane,
)
from salience.base.store_memory import InMemoryEvidence
from salience.intelligence.checked_brief import CLAIM_NOT_FOUND, CheckedBriefUnavailable
from salience.workflows.intelligence_outcome import relevance_refusal


class FakePipeline(InMemoryControlPlane):
    """In-memory control plane whose runs carry what the base orchestrator reads."""

    def __init__(self, evidence: InMemoryEvidence) -> None:
        super().__init__()
        self.evidence = evidence
        self.creative_state: str = "succeeded"
        self.creative_denial: str | None = None
        self.stall: set[str] = set()
        self.start_errors: dict[str, Exception] = {}
        self.calls: list[tuple[str, str]] = []
        self.video_intents: list[dict[str, object] | None] = []
        self.brief_video_intents: list[dict[str, object] | None] = []
        # A start call of a method named here is recorded, then waits for the event (holding the cycle lock).
        self.hold_starts: dict[str, asyncio.Event] = {}
        self.holding = asyncio.Event()
        # Like a Temporal workflow, a run asked to stop keeps running until its work in progress has ended.
        self.slow_cancel = False
        # What a research run proposes (its `claim_ids`): the claims added to its program since the program's
        # previous research run, plus the program's `stable_claims`, in the order added. A stable claim stands
        # for an ordinary topic, whose claim has a stable fingerprint, so every run proposes the same row again
        # whatever its status. A list queued with `propose_next` replaces this for one run.
        self.stable_claims: set[str] = set()
        self.research_claims: list[list[str]] = []
        self._seen_claims: set[str] = set()
        # How many brief rows the brief step recorded for each research run. Like the real insert, a checked brief
        # with the same claims as one already recorded (or as the research brief) records none.
        self.checked_brief_rows: dict[str, int] = {}
        # What a research run records about which of its sources were about the topic (`research_relevance`); None
        # for the offline source, which has no text to judge.
        self.research_relevance: dict[str, object] | None = None
        # What a research run records about the articles it read (`research_reading`); None for the offline source.
        self.research_reading: dict[str, object] | None = None

    def propose_next(self, *claim_ids: str) -> None:
        """The next research run proposes exactly these claims."""
        self.research_claims.append(list(claim_ids))

    def _research_claims(self, workspace_id: str, content_program_id: str) -> list[str]:
        program = self.evidence.claim_ids_for(workspace_id, content_program_id)
        proposed = [i for i in program if i not in self._seen_claims or i in self.stable_claims]
        self._seen_claims.update(program)
        return self.research_claims.pop(0) if self.research_claims else proposed

    def register(self, workspace_id: str, content_program_id: str, niche: str = "fixture niche") -> None:
        self._workspaces[workspace_id] = ControlWorkspace(
            workspace_id=workspace_id, slug=workspace_id, display_name=workspace_id
        )
        self._content_programs[(workspace_id, content_program_id)] = ControlContentProgram(
            content_program_id=content_program_id,
            workspace_id=workspace_id,
            slug=content_program_id,
            name=content_program_id,
            niche=niche,
        )

    async def _record(self, method: str, idempotency_key: str) -> None:
        self.calls.append((method, idempotency_key))
        error = self.start_errors.get(method)
        if error is not None:
            raise error
        release = self.hold_starts.get(method)
        if release is not None:
            self.holding.set()
            await release.wait()

    def _state(self, stage: str, done: str = "succeeded") -> str:
        return "running" if stage in self.stall else done

    async def _intelligence(self, stage: str, **kwargs) -> ControlIntelligenceRun:
        key = kwargs["idempotency_key"]
        existing = next(
            (r for r in self._intelligence_runs.values() if r.output.get("idempotency_key") == key), None
        )
        if existing is not None:
            return existing
        run = await InMemoryControlPlane.start_intelligence(self, **kwargs)
        claim_ids = self._research_claims(kwargs["workspace_id"], kwargs["content_program_id"])
        brief_id = str(uuid4())
        video_intent = kwargs.get("video_intent")
        self._briefs[brief_id] = ControlContentBrief(
            brief_id=brief_id,
            content_program_id=kwargs["content_program_id"],
            opportunity_id="opp-1",
            package_id=f"package-{brief_id}",
            # Like a real research brief, it carries the intent the run researched for.
            content={"niche": kwargs["niche"], **({"video_intent": video_intent} if video_intent is not None else {})},
            # Like a real research brief, it requires only this run's claims that were already verified.
            claim_ids=sorted(i for i in claim_ids if i in self.evidence.verified),
        )
        output = {
            **run.output,
            "opportunity_ids": ["opp-1"],
            "content_brief_id": brief_id,
            "claim_ids": claim_ids,
        }
        if video_intent is not None and claim_ids:
            # Like the real plane, a video run that proposes claims found sources to draft them from.
            output["research_plan_status"] = "findings_unreviewed"
            output.pop("denial_reason", None)
            done = "succeeded"
        elif video_intent is not None:
            # One that proposes none found no source, and the workflow refuses it before writing a brief.
            output.update(opportunity_ids=[], content_brief_id=None)
            del self._briefs[brief_id]
            done = "denied"
        else:
            done = "succeeded"
        if self.research_relevance is not None:
            output["research_relevance"] = self.research_relevance
            if not self.research_relevance["about"]:
                # Like the workflow: a run that used none of its sources is refused before it drafts a claim.
                refusal = relevance_refusal(self.research_relevance["outcome"])
                output.update(claim_ids=[], opportunity_ids=[], content_brief_id=None, denial_reason=refusal)
                if video_intent is not None:
                    output["research_plan_status"] = "no_findings"
                self._briefs.pop(brief_id, None)
                done = "denied"
        if self.research_reading is not None:
            output["research_reading"] = self.research_reading
        run = replace(run, state=self._state(stage, done), output=output)
        self._intelligence_runs[run.job_id] = run
        return run

    async def start_intelligence(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        dry_run: bool,
        idempotency_key: str,
        selected_opportunity_id: str | None = None,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        await self._record("start_intelligence", idempotency_key)
        self.video_intents.append(video_intent)
        return await self._intelligence(
            "research",
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            niche=niche,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            selected_opportunity_id=selected_opportunity_id,
            video_intent=video_intent,
        )

    async def start_content_brief(
        self,
        *,
        opportunity_id: str,
        content_program_id: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        await self._record("start_content_brief", idempotency_key)
        self.brief_video_intents.append(video_intent)
        program = next(
            (p for p in self._content_programs.values() if p.content_program_id == content_program_id), None
        )
        if program is None:
            raise KeyError(content_program_id)
        return await self._intelligence(
            "brief",
            workspace_id=program.workspace_id,
            content_program_id=content_program_id,
            niche=program.niche,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            selected_opportunity_id=opportunity_id,
            video_intent=video_intent,
        )

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        await self._record("issue_checked_brief", research_job_id)
        research, claim_ids = self._research_records(research_job_id)
        program = next(
            p for p in self._content_programs.values() if p.content_program_id == research.content_program_id
        )
        claims = await self.evidence.claims_for(program.workspace_id, program.content_program_id, claim_ids)
        if {c["claim_id"] for c in claims} != set(claim_ids):
            # Like the real checked brief: a claim id of another program (or none at all) is refused, never dropped.
            raise CheckedBriefUnavailable(CLAIM_NOT_FOUND)
        verified = {c["claim_id"] for c in claims if c["verification_status"] == "verified"}
        recorded = set(self._briefs)
        brief = self._store_checked_brief(research, [i for i in claim_ids if i in verified])
        if brief.brief_id not in recorded:
            self.checked_brief_rows[research_job_id] = self.checked_brief_rows.get(research_job_id, 0) + 1
        return brief

    async def start_creative(self, **kwargs) -> ControlCreativeRun:
        key = kwargs["idempotency_key"]
        await self._record("start_creative", key)
        existing = next((r for r in self._creative_runs.values() if r.output.get("idempotency_key") == key), None)
        if existing is not None:
            return existing
        run = await super().start_creative(**kwargs)
        output = {
            **run.output,
            "ready_package_id": None if kwargs["dry_run"] else f"ready-{uuid4()}",
        }
        if self.creative_denial is not None:
            output["denial_reason"] = self.creative_denial
        run = replace(run, state=self._state("creative", self.creative_state), output=output)
        self._creative_runs[run.job_id] = run
        return run

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        self.calls.append(("cancel_intelligence", job_id))
        if self.slow_cancel:
            return self._intelligence_runs.get(job_id)
        return await super().cancel_intelligence(job_id)

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        self.calls.append(("cancel_creative", job_id))
        if self.slow_cancel:
            return self._creative_runs.get(job_id)
        return await super().cancel_creative(job_id)

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None:
        self.calls.append(("cancel_publication", job_id))
        if self.slow_cancel:
            return self._publication_runs.get(job_id)
        return await super().cancel_publication(job_id)

    async def start_publication(self, **kwargs) -> ControlPublicationRun:
        key = kwargs["idempotency_key"]
        await self._record("start_publication", key)
        existing = next(
            (r for r in self._publication_runs.values() if r.output.get("idempotency_key") == key), None
        )
        if existing is not None:
            return existing
        run = await super().start_publication(**kwargs)
        run = replace(run, state=self._state("publication"))
        self._publication_runs[run.job_id] = run
        return run
