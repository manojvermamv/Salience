"""The control plane that keeps runs in PostgreSQL and has Temporal run them."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.errordetails.v1 import NotFoundFailure
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from salience.base.control import (
    FINISHED,
    ControlContentBrief,
    ControlContentProgram,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlJob,
    ControlPublicationRun,
    ControlSchedule,
    ControlWorkspace,
    VideoOrder,
    research_brief_and_claims,
)
from salience.intelligence.checked_brief import (
    BRIEF_NOT_FOUND,
    NO_PROGRAM,
    CheckedBriefUnavailable,
    issue_checked_brief as reissue_research_brief,
)
from salience.intelligence.repository import IntelligenceRepository
from salience.intelligence.video_intent import VideoIntent
from salience.studio.production_plan import build_video_production_plan
from salience.told import NotAllowed
from salience.workflows.jobs import DummyWorkflowRequest, DurableDummyWorkflow
from salience.workflows.intelligence import (
    INTELLIGENCE_WORKFLOW_TYPE,
    IntelligenceLoopRequest,
    IntelligenceLoopWorkflow,
)
from salience.workflows.video import VIDEO_WORKFLOW_TYPE, VideoRequest, VideoWorkflow
from salience.workflows.persistence import CanonicalJobStore

# How the workflow of a video's run is called, which tells it from the other creative runs.
_VIDEO_RUN = "control-video-"


NOTHING_TO_MAKE = "Nothing here can be paid for unless the goal orders a video, a text or slides."
# The base knows this word, and tells the owner that the plan is ready and no video was made.
VIDEO_INTENT_PRODUCTION_UNAVAILABLE = "video_intent_production_unavailable"
NO_PLACE_TO_POST = "This goal names no place to post to. `content base places` lists the places."


class TemporalControlPlane:
    """Production control-plane adapter backed by canonical data and Temporal."""

    def __init__(
        self,
        *,
        database_url: str,
        temporal_target: str,
        task_queue: str,
    ) -> None:
        self._store = CanonicalJobStore(database_url)
        self._intelligence = IntelligenceRepository(database_url)
        self._temporal_target = temporal_target
        self._task_queue = task_queue

    async def start_dummy(self, *, dry_run: bool, idempotency_key: str) -> ControlJob:
        if not dry_run:
            raise PermissionError("non-dry-run jobs require an explicit policy adapter")
        existing = await self._store.job_by_idempotency_key(idempotency_key)
        if existing is not None:
            return ControlJob(
                job_id=existing.job_id,
                state=existing.state,
                dry_run=existing.dry_run,
                trace_id=existing.trace_id,
                audit_events=existing.audit_events,
                provenance_records=existing.provenance_records,
                cost_entries=existing.cost_entries,
            )
        workflow_id = f"control-dummy-{uuid4()}"
        run = await self._store.create_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            idempotency_key=idempotency_key,
            dry_run=True,
        )
        client = await Client.connect(self._temporal_target)
        await client.start_workflow(
            DurableDummyWorkflow.run,
            DummyWorkflowRequest(idempotency_key=idempotency_key, dry_run=True),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        job = await self.get_job(str(run.job_id))
        if job is None:
            raise RuntimeError("started canonical job is not inspectable")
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
        if not dry_run:
            raise PermissionError("non-dry-run intelligence requires an explicit policy adapter")
        workflow_id = f"control-intelligence-{uuid4()}"
        run = await self._store.create_intelligence_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            niche=niche,
            idempotency_key=idempotency_key,
            dry_run=True,
            video_intent=video_intent,
            selected_opportunity_id=selected_opportunity_id,
        )
        client = await Client.connect(self._temporal_target)
        try:
            await client.start_workflow(
                INTELLIGENCE_WORKFLOW_TYPE,
                IntelligenceLoopRequest(
                    workspace_id=workspace_id,
                    content_program_id=content_program_id,
                    niche=niche,
                    idempotency_key=idempotency_key,
                    dry_run=True,
                    selected_opportunity_id=selected_opportunity_id,
                    video_intent=video_intent,
                ),
                id=run.workflow_run_id,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                task_queue=run.task_queue or self._task_queue,
            )
        except WorkflowAlreadyStartedError:
            existing = await self._store.job_snapshot(str(run.job_id))
            if existing is None:
                raise
            return _intelligence_from_job(existing)
        return ControlIntelligenceRun(
            job_id=str(run.job_id),
            state="running",
            dry_run=True,
            trace_id=run.trace_context.trace_id,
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
        details = await self._intelligence.opportunity_details(
            opportunity_id=opportunity_id, program_id=content_program_id
        )
        return await self.start_intelligence(
            workspace_id=details["workspace_id"],
            content_program_id=content_program_id,
            niche=details["niche"],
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
    ) -> ControlCreativeRun:
        """What a goal gets that orders no video, text or slides: its brief, and nothing made. The run is written down
        as ended, with no workflow. A goal that wants a video where there is no studio gets the plan of the video, and
        is told that none was made. Nothing here can be paid for."""
        if not dry_run:
            raise NotAllowed(NOTHING_TO_MAKE)
        workflow_id = f"control-creative-{uuid4()}"
        run = await self._store.create_creative_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            brief_id=brief_id,
            idempotency_key=idempotency_key,
            dry_run=True,
        )
        if run.workflow_run_id == workflow_id:
            brief = await self._intelligence.exact_content_brief(
                brief_id=brief_id, workspace_id=workspace_id, program_id=content_program_id
            )
            output: dict[str, object] = {"state": "dry_run_completed", "ready_package_id": None, "denial_reason": None}
            if "video_intent" in brief["content"]:
                plan = build_video_production_plan(
                    brief_id=brief["brief_id"],
                    brief_version=brief["version"],
                    target_profile_key=target_profile_key,
                    target_profile_version=target_profile_version,
                    intent=VideoIntent.model_validate(brief["content"]["video_intent"]),
                )
                output = {
                    **output,
                    "state": "denied",
                    "denial_reason": VIDEO_INTENT_PRODUCTION_UNAVAILABLE,
                    "production_plan": plan.model_dump(mode="json"),
                }
                await self._store.terminal(run, "denied", output=output)
            else:
                await self._store.complete_with_output(run, status="succeeded", output=output)
        ended = await self._store.job_snapshot(str(run.job_id))
        if ended is None:
            raise RuntimeError("the creative run that was written down cannot be read")
        return _creative_from_job(ended)

    async def start_publication(self, **_: object) -> ControlPublicationRun:
        """Posts go to the places that a goal names. Nothing else publishes."""
        raise NotAllowed(NO_PLACE_TO_POST)

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        run = await self.get_intelligence(research_job_id)
        brief_id, claim_ids = research_brief_and_claims(run, research_job_id)
        research_brief = await self.get_content_brief(brief_id)
        if research_brief is None:
            raise CheckedBriefUnavailable(BRIEF_NOT_FOUND)
        # The run's output names the brief; its job row says which program the run was for. An unknown job is a
        # KeyError; a job row that names no program cannot give a checked brief.
        program_id = await self._store.content_program_id_for_job(research_job_id)
        if program_id is None:
            raise CheckedBriefUnavailable(NO_PROGRAM)
        if research_brief.content_program_id != program_id:
            raise CheckedBriefUnavailable("The research run's brief belongs to another program.")
        checked_id = await reissue_research_brief(
            self._intelligence,
            research_brief_id=brief_id,
            claim_ids=claim_ids,
            sources_were_judged=run is not None and run.output.get("research_relevance") is not None,
        )
        checked = await self.get_content_brief(checked_id)
        if checked is None:
            raise RuntimeError("the checked brief is not inspectable")
        return checked

    async def get_content_brief(self, brief_id: str) -> ControlContentBrief | None:
        details = await self._intelligence.brief_details(brief_id)
        return _content_brief_from_details(details) if details is not None else None

    async def get_content_brief_lineage(self, brief_id: str) -> dict[str, object] | None:
        details = await self._intelligence.brief_details(brief_id)
        if details is None:
            return None
        return await self._intelligence.lineage_for_brief(brief_id)

    async def get_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _intelligence_from_job(snapshot) if snapshot is not None else None

    async def get_creative(self, job_id: str) -> ControlCreativeRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _creative_from_job(snapshot) if snapshot is not None else None

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        """Ask a running research workflow to stop; None when nothing was sent, as for `cancel_creative`."""
        research = await self.get_intelligence(job_id)
        if research is None or research.state in FINISHED:
            return research
        if not await self._signal_stop(job_id, IntelligenceLoopWorkflow.request_cancellation):
            is_lost = await self._end_if_lost(job_id)
            ended = await self.get_intelligence(job_id) if is_lost else None
            return replace(ended, output={**ended.output, "lost": True}) if ended is not None else None
        return await self.get_intelligence(job_id) or research

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        """Ask a running creative workflow to stop; None when nothing was sent.

        Nothing is sent for an unknown job, a job row with no workflow, or a workflow Temporal does
        not know (it never started). A finished run is returned as it is. Other errors raise.
        """
        creative = await self.get_creative(job_id)
        if creative is None or creative.state in FINISHED:
            return creative
        workflow_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_id is not None and workflow_id.startswith(_VIDEO_RUN):
            return await self._cancel_video(job_id, workflow_id)
        # Only a video runs as a creative run. Anything else that is unfinished can never have begun.
        is_lost = await self._end_if_lost(job_id)
        ended = await self.get_creative(job_id) if is_lost else None
        return replace(ended, output={**ended.output, "lost": True}) if ended is not None else None

    async def _signal_stop(self, job_id: str, signal: Callable[..., None]) -> bool:
        """Send a job's workflow its own signal to stop; False when it has no workflow, or Temporal knows none."""
        workflow_run_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_run_id is None:
            return False
        client = await Client.connect(self._temporal_target)
        try:
            await client.get_workflow_handle(workflow_run_id).signal(signal)
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                return False
            raise
        return True

    async def _end_if_lost(self, job_id: str) -> bool:
        """End the job of a run whose workflow the service that runs them does not know. One that was only just booked may
        still be on its way there, and stays. Raises when it is not known what became of the run."""
        workflow_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_id is None:
            return False
        client = await Client.connect(self._temporal_target)
        if await self._what_temporal_says(client, workflow_id) is not None:
            # It goes on after all, or was ended by force, and then the work of its last step may still go on.
            raise RuntimeError(f"what became of workflow {workflow_id} is not known")
        return await self._store.end_lost_run(workflow_id)

    async def _what_temporal_says(self, client: Client, workflow_id: str) -> WorkflowExecutionStatus | None:
        """The state of a workflow, or None when there is no such workflow. Only the service that runs our work can say
        that there is none, so a worker of ours has to be there. Every other answer raises: an unknown namespace, too, is
        told as "not found"."""
        try:
            return (await client.get_workflow_handle(workflow_id).describe()).status
        except RPCError as error:
            is_about_the_workflow = any(one.Is(NotFoundFailure.DESCRIPTOR) for one in error.grpc_status.details)
            if error.status != RPCStatusCode.NOT_FOUND or not is_about_the_workflow:
                raise
        if not await self._has_a_worker(client):
            raise RuntimeError(f"what became of workflow {workflow_id} is not known: no worker is at this Temporal")
        return None

    async def _has_a_worker(self, client: Client) -> bool:
        asked = DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=self._task_queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
        return bool((await client.workflow_service.describe_task_queue(asked)).pollers)

    async def get_publication(self, job_id: str) -> ControlPublicationRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _publication_from_job(snapshot) if snapshot is not None else None

    async def start_video(self, order: VideoOrder, phase: Literal["plan", "make"]) -> ControlCreativeRun:
        """The policy for effects does not come in here: money is only spent by a paid tool that this installation
        lists and the goal names, from the cycle's own budget, and never above what a person said yes to. The base sees
        to that yes before it orders "make" with a plan, and without a plan nothing is paid for."""
        run = await self._store.create_video_run(
            workflow_run_id=f"{_VIDEO_RUN}{uuid4()}",
            task_queue=self._task_queue,
            workspace_id=order.workspace_id,
            content_program_id=order.content_program_id,
            production_id=order.production_id,
            phase=phase,
            revision=order.revision,
            idempotency_key=order.idempotency_key,
            dry_run=order.dry_run,
            plan_job_id=order.plan_job_id,
        )
        booked = await self.get_creative(str(run.job_id))
        if booked is None:
            raise RuntimeError("the job of a video run is unavailable")
        if booked.state != "queued":
            return booked
        # Still queued: it is new, or the program ended between booking and starting it. Temporal knows which.
        client = await Client.connect(self._temporal_target)
        try:
            await client.start_workflow(
                VIDEO_WORKFLOW_TYPE,
                VideoRequest(
                    production_id=order.production_id,
                    phase=phase,
                    revision=order.revision,
                    plan_job_id=order.plan_job_id,
                    a_person_decides=order.a_person_decides,
                ),
                id=run.workflow_run_id,
                task_queue=run.task_queue or self._task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            pass
        return booked

    async def find_video(self, idempotency_key: str) -> ControlCreativeRun | None:
        snapshot = await self._store.job_by_idempotency_key(idempotency_key)
        return _creative_from_job(snapshot) if snapshot is not None else None

    async def _cancel_video(self, job_id: str, workflow_id: str) -> ControlCreativeRun | None:
        """The job is marked first: from then on the run pays for nothing more, however long the signal takes."""
        run = await self._store.run_for_workflow(workflow_id)
        try:
            client = await Client.connect(self._temporal_target)
            handle = client.get_workflow_handle(workflow_id)
            is_there = await self._what_temporal_says(client, workflow_id) == WorkflowExecutionStatus.RUNNING
        except Exception:
            await self._store.mark_video_run_ending(run)
            raise
        if is_there:
            await self._store.mark_video_run_ending(run)
            await handle.signal(VideoWorkflow.request_cancellation)
            return await self.get_creative(job_id)
        # It was never started, or ended without a word, as Temporal says itself. It cannot begin any more.
        is_lost = await self._store.end_lost_video_run(workflow_id)
        ended = await self.get_creative(job_id)
        return replace(ended, output={**ended.output, "lost": True}) if is_lost and ended is not None else ended

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None:
        """Nothing of this kind runs, so there is nothing to stop: the run as it stands."""
        return await self.get_publication(job_id)

    async def get_ready_package_lineage(self, ready_package_id: str) -> dict[str, object] | None:
        return None

    async def get_job(self, job_id: str) -> ControlJob | None:
        snapshot = await self._store.job_snapshot(job_id)
        if snapshot is None:
            return None
        return ControlJob(
            job_id=snapshot.job_id,
            state=snapshot.state,
            dry_run=snapshot.dry_run,
            trace_id=snapshot.trace_id,
            audit_events=snapshot.audit_events,
            provenance_records=snapshot.provenance_records,
            cost_entries=snapshot.cost_entries,
            output=snapshot.output_payload,
        )

    async def create_workspace(self, *, slug: str, display_name: str) -> ControlWorkspace:
        workspace = await self._store.create_workspace(
            slug=slug, display_name=display_name
        )
        return ControlWorkspace(
            workspace_id=workspace.workspace_id,
            slug=workspace.slug,
            display_name=workspace.display_name,
        )

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> ControlContentProgram:
        program = await self._store.create_content_program(
            workspace_id=workspace_id, slug=slug, name=name, niche=niche
        )
        return ControlContentProgram(
            content_program_id=program.content_program_id,
            workspace_id=program.workspace_id,
            slug=program.slug,
            name=program.name,
            niche=program.niche,
        )


def _intelligence_from_job(snapshot) -> ControlIntelligenceRun:
    return ControlIntelligenceRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _creative_from_job(snapshot) -> ControlCreativeRun:
    return ControlCreativeRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _publication_from_job(snapshot) -> ControlPublicationRun:
    return ControlPublicationRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _content_brief_from_details(details: dict[str, object]) -> ControlContentBrief:
    return ControlContentBrief(
        brief_id=str(details["brief_id"]),
        content_program_id=str(details["content_program_id"]),
        opportunity_id=str(details["opportunity_id"]),
        package_id=str(details["package_id"]),
        content=dict(details["content"]),
        claim_ids=list(details["claim_ids"]),
    )
