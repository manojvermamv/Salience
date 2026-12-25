"""The control plane without a database or workers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from secrets import token_hex
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from salience.base.control import (
    FINISHED,
    ControlContentBrief,
    ControlContentProgram,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlJob,
    ControlPublicationRun,
    ControlWorkspace,
    VideoOrder,
    research_brief_and_claims,
)
from salience.intelligence.checked_brief import BRIEF_NOT_FOUND, CheckedBriefUnavailable


@dataclass
class InMemoryControlPlane:
    """Deterministic API harness; production implementations own persistence."""

    _jobs: dict[str, ControlJob] = field(default_factory=dict)
    _workspaces: dict[str, ControlWorkspace] = field(default_factory=dict)
    _content_programs: dict[tuple[str, str], ControlContentProgram] = field(
        default_factory=dict
    )
    _intelligence_runs: dict[str, ControlIntelligenceRun] = field(default_factory=dict)
    _creative_runs: dict[str, ControlCreativeRun] = field(default_factory=dict)
    _publication_runs: dict[str, ControlPublicationRun] = field(default_factory=dict)
    _ready_package_lineages: dict[str, dict[str, object]] = field(default_factory=dict)
    _briefs: dict[str, ControlContentBrief] = field(default_factory=dict)

    async def start_dummy(self, *, dry_run: bool, idempotency_key: str) -> ControlJob:
        job_id = str(uuid4())
        trace_id = token_hex(16)
        job = ControlJob(
            job_id=job_id,
            state="succeeded" if dry_run else "queued",
            dry_run=dry_run,
            trace_id=trace_id,
            audit_events=[
                {
                    "action": "job.started",
                    "outcome": "allowed",
                    "idempotency_key": idempotency_key,
                }
            ],
            provenance_records=[
                {"origin_type": "control_plane", "trace_id": trace_id}
            ],
            cost_entries=[
                {"kind": "estimated", "micros": 0},
                {"kind": "actual", "micros": 0},
            ],
        )
        self._jobs[job_id] = job
        return job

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
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._intelligence_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlIntelligenceRun(
            job_id=str(uuid4()),
            # A video run lists no claims here, as a run whose research found no source does; like the workflow,
            # such a run is refused.
            state="denied" if video_intent is not None else "succeeded",
            dry_run=dry_run,
            trace_id=token_hex(16),
            output={
                "contract_version": "IntelligenceRunResult@v1",
                "niche": niche,
                "idempotency_key": idempotency_key,
                "selected_opportunity_id": selected_opportunity_id,
                "claim_ids": [],
                **(
                    {
                        "video_intent": video_intent,
                        "denial_reason": "video_research_no_findings",
                        "research_plan_status": "no_findings",
                    }
                    if video_intent is not None
                    else {}
                ),
            },
        )
        self._intelligence_runs[run.job_id] = run
        return run

    async def start_content_brief(
        self,
        *,
        opportunity_id: str,
        content_program_id: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        program = next(
            (
                candidate
                for candidate in self._content_programs.values()
                if candidate.content_program_id == content_program_id
            ),
            None,
        )
        if program is None:
            raise KeyError(content_program_id)
        return await self.start_intelligence(
            workspace_id=program.workspace_id,
            content_program_id=content_program_id,
            niche=program.niche,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            selected_opportunity_id=opportunity_id,
            video_intent=video_intent,
        )

    async def start_creative(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        brief_id: str,
        idempotency_key: str,
        target_profile_key: str,
        target_profile_version: int,
        dry_run: bool,
        budget_id: str | None,
        max_variants: int = 1,
    ) -> ControlCreativeRun:
        if not dry_run and budget_id is None:
            raise ValueError("non-dry creative runs require a budget identity")
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._creative_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlCreativeRun(
            job_id=str(uuid4()),
            state="succeeded",
            dry_run=dry_run,
            trace_id=token_hex(16),
            output={
                "contract_version": "CreativeProductionRequest@v1",
                "brief_id": brief_id,
                "idempotency_key": idempotency_key,
                "target_profile_key": target_profile_key,
                "target_profile_version": target_profile_version,
                "budget_id": budget_id,
                "max_variants": max_variants,
            },
        )
        self._creative_runs[run.job_id] = run
        return run

    async def start_video(self, order: VideoOrder, phase: Literal["plan", "make"]) -> ControlCreativeRun:
        """Nothing here makes videos, so the run only stands in the queue."""
        existing = await self.find_video(order.idempotency_key)
        if existing is not None:
            return existing
        run = ControlCreativeRun(
            job_id=str(uuid4()),
            state="queued",
            dry_run=order.dry_run,
            trace_id=token_hex(16),
            output={"idempotency_key": order.idempotency_key, "phase": phase, "production_id": order.production_id},
        )
        self._creative_runs[run.job_id] = run
        return run

    async def find_video(self, idempotency_key: str) -> ControlCreativeRun | None:
        runs = self._creative_runs.values()
        return next((run for run in runs if run.output.get("idempotency_key") == idempotency_key), None)

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        # No claim statuses here, so the research brief's claims are kept and the research brief itself comes back.
        research, _ = self._research_records(research_job_id)
        return self._store_checked_brief(research, research.claim_ids)

    def _research_records(self, research_job_id: str) -> tuple[ControlContentBrief, list[str]]:
        brief_id, claim_ids = research_brief_and_claims(
            self._intelligence_runs.get(research_job_id), research_job_id
        )
        research = self._briefs.get(brief_id)
        if research is None:
            raise CheckedBriefUnavailable(BRIEF_NOT_FOUND)
        return research, claim_ids

    def _store_checked_brief(
        self, research: ControlContentBrief, claim_ids: list[str]
    ) -> ControlContentBrief:
        """The research brief when its claims are `claim_ids` (the real plane returns the research run's own brief
        when the verified claims are unchanged); otherwise a brief keyed by them, so a re-run gives the same one."""
        if sorted(claim_ids) == sorted(research.claim_ids):
            return research
        brief_id = str(uuid5(NAMESPACE_URL, json.dumps([research.brief_id, sorted(claim_ids)])))
        existing = self._briefs.get(brief_id)
        if existing is not None:
            return existing
        brief = replace(research, brief_id=brief_id, claim_ids=list(claim_ids))
        self._briefs[brief_id] = brief
        return brief

    async def get_content_brief(self, brief_id: str) -> ControlContentBrief | None:
        return self._briefs.get(brief_id)

    async def get_content_brief_lineage(self, brief_id: str) -> dict[str, object] | None:
        brief = await self.get_content_brief(brief_id)
        if brief is None:
            return None
        return {
            "opportunity_id": brief.opportunity_id,
            "package_id": brief.package_id,
            "claim_ids": brief.claim_ids,
            "source_ids": [],
            "fetch_ids": [],
            "signal_ids": [],
        }

    async def get_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        return self._intelligence_runs.get(job_id)

    async def get_creative(self, job_id: str) -> ControlCreativeRun | None:
        return self._creative_runs.get(job_id)

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        run = self._intelligence_runs.get(job_id)
        if run is None or run.state in FINISHED:
            return run
        cancelled = replace(run, state="cancelled")
        self._intelligence_runs[job_id] = cancelled
        return cancelled

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        run = self._creative_runs.get(job_id)
        if run is None or run.state in FINISHED:
            return run
        cancelled = replace(run, state="cancelled")
        self._creative_runs[job_id] = cancelled
        return cancelled

    async def start_publication(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        ready_package_id: str,
        publisher_account_id: str,
        publication_approval_request_id: str,
        budget_id: str,
        idempotency_key: str,
        platform: str = "fixture",
        destination: str = "fixture://account",
        locale: str = "en",
        territory: str = "global",
        visibility: str = "private",
        capability_profile_version: int = 1,
    ) -> ControlPublicationRun:
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._publication_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlPublicationRun(
            job_id=str(uuid4()),
            state="running",
            dry_run=False,
            trace_id=token_hex(16),
            output={
                "contract_version": "PublicationWorkflowRequest@v1",
                "ready_package_id": ready_package_id,
                "publisher_account_id": publisher_account_id,
                "publication_approval_request_id": publication_approval_request_id,
                "budget_id": budget_id,
                "idempotency_key": idempotency_key,
                "platform": platform,
                "destination": destination,
                "locale": locale,
                "territory": territory,
                "visibility": visibility,
                "capability_profile_version": capability_profile_version,
            },
        )
        self._publication_runs[run.job_id] = run
        return run

    async def get_publication(self, job_id: str) -> ControlPublicationRun | None:
        return self._publication_runs.get(job_id)

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None:
        run = await self.get_publication(job_id)
        if run is None:
            return None
        cancelled = replace(run, state="cancelled")
        self._publication_runs[job_id] = cancelled
        return cancelled

    async def get_ready_package_lineage(
        self, ready_package_id: str
    ) -> dict[str, object] | None:
        return self._ready_package_lineages.get(ready_package_id)

    async def get_job(self, job_id: str) -> ControlJob | None:
        return self._jobs.get(job_id)

    async def create_workspace(self, *, slug: str, display_name: str) -> ControlWorkspace:
        existing = next(
            (workspace for workspace in self._workspaces.values() if workspace.slug == slug),
            None,
        )
        workspace = ControlWorkspace(
            workspace_id=existing.workspace_id if existing is not None else str(uuid4()),
            slug=slug,
            display_name=display_name,
        )
        self._workspaces[workspace.workspace_id] = workspace
        return workspace

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> ControlContentProgram:
        if workspace_id not in self._workspaces:
            raise KeyError(workspace_id)
        existing = self._content_programs.get((workspace_id, slug))
        program = ControlContentProgram(
            content_program_id=existing.content_program_id if existing is not None else str(uuid4()),
            workspace_id=workspace_id,
            slug=slug,
            name=name,
            niche=niche,
        )
        self._content_programs[(workspace_id, slug)] = program
        return program
