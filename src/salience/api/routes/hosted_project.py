"""Opt-in program-scoped fixture control, independent of publication and legacy runs."""
import asyncio
from hmac import compare_digest
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from salience.creative.project_queue import CANCELLED_INTERRUPTION, ProjectQueue
from salience.workflows.project import ProjectJobWorkflow


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    dry_run: StrictBool
    approved: StrictBool
    revision_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    attempts: int = Field(ge=0)
    reconcile: StrictBool = False


def hosted_router(binding, *, temporal_target, task_queue, owner_token=None):
    if owner_token is not None and not owner_token.strip():
        raise ValueError("a separate project owner token is required")
    router = APIRouter(prefix="/v1/creative/programs/{program}/jobs", tags=["project execution"])

    connection = None
    lock = asyncio.Lock()

    def owner(request: Request, program: UUID):
        if owner_token is None:
            principal = request.state.principal
            host = binding.programs.get(program)
            if host is None or principal.workspace_id != host.workspace:
                raise HTTPException(404)
            host = binding.for_actor(program, principal.workspace_id, principal.subject_id)
            try:
                host.authorize("control:read" if request.method == "GET" else "control:write")
            except PermissionError:
                raise HTTPException(403) from None
            return host
        host = binding
        if not compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {owner_token}".encode()):
            raise HTTPException(403)
        scope = "control:read" if request.method == "GET" else "control:write"
        if scope not in {s.strip() for s in request.headers.get("X-Salience-Scopes", "").split(",")}:
            raise HTTPException(403)
        if program != host.program:
            raise HTTPException(404)

        return host

    def inspect(job_id: UUID, host=Depends(owner)):
        try:
            return host.inspect(job_id)
        except (ValueError, OSError):
            raise HTTPException(404) from None

    @router.get("/{job_id}")
    def status(job=Depends(inspect)):
        return job

    @router.get("/{job_id}/media/{name}")
    def media(name: str, job=Depends(inspect), host=Depends(owner)):
        from salience.creative.project_review import load_export, verified_export_asset
        from salience.creative.project_audio import load_audio_export

        action = job["payload"]["action"]
        assets = {"master.mp4": ("asset_sha256", "video/mp4"), "captions.vtt": ("captions_sha256", "text/vtt")}
        if job["status"] != "succeeded":
            raise HTTPException(404)
        try:
            if action == "export-audio" and name == "narration.wav":
                path, receipt = load_audio_export(host.project, host.project.load(job["revision"]), purpose="deliver")
                mime = "audio/wav"
                fields = ("revision_sha256", "asset_sha256")
            elif action == "assemble" and name in assets:
                output, receipt = load_export(host.project, job["revision"], purpose="deliver")
                field, mime = assets[name]
                path = verified_export_asset(output, name, receipt[field])
                fields = ("revision_sha256", "asset_sha256", "captions_sha256")
            else:
                raise HTTPException(404)
            if any(receipt[key] != job["result"][key] for key in fields):
                raise ValueError("receipt drift")
        except (OSError, ValueError, KeyError):
            raise HTTPException(409, "review artifact unavailable") from None
        try:
            host.authorize("control:read")
        except PermissionError:
            raise HTTPException(403) from None
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, no-store",
                                                           "X-Content-Type-Options": "nosniff"})

    @router.post("/{job_id}/cancel")
    def cancel(job=Depends(inspect), host=Depends(owner)):
        try:
            return ProjectQueue(host.project).cancel(job["job_id"])
        except (ValueError, OSError):
            raise HTTPException(409, "operation cannot be cancelled") from None

    async def start(host, job, body, resume):
        nonlocal connection
        if job["reason"] == CANCELLED_INTERRUPTION:
            raise HTTPException(409, CANCELLED_INTERRUPTION)
        if job["payload"]["action"] == "generate" and not job["route_pin"]:
            raise HTTPException(409, "enqueue a new operator-pinned job after configuring the provider")
        if not body.dry_run or not body.approved:
            raise HTTPException(422, "only explicitly approved dry runs are supported")
        if job["revision_sha256"] != body.revision_sha256 or resume != (body.attempts > 0):
            raise HTTPException(409, "check pinned revision and attempt")
        command = host.command(job, body.attempts, body.reconcile)
        path, raw = host.approval(command)
        try:
            duplicate = path.exists() and not path.is_symlink() and path.read_bytes() == raw
            if not duplicate and (
                job["attempts"] != body.attempts or body.reconcile != (job["status"] == "interrupted")
                or job["status"] not in ({"failed", "unavailable", "interrupted"} if resume else {"queued"})
            ):
                raise HTTPException(409, "check job status and reconcile interrupted work")
            workflow_id = host.approve(command)
            async with asyncio.timeout(3 if owner_token is None else 10):
                async with lock:
                    if connection is None:
                        connection = await Client.connect(temporal_target)
                await connection.start_workflow(
                    ProjectJobWorkflow.run, command, id=workflow_id, task_queue=task_queue,
                    id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
                )
        except WorkflowAlreadyStartedError:
            pass
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "workflow submission unconfirmed; retry the same request") from None
        return {"job_id": job["job_id"], "workflow_id": workflow_id, "dry_run": True}

    @router.post("/{job_id}/submit", status_code=202)
    async def submit(body: Approval, job=Depends(inspect), host=Depends(owner)):
        return await start(host, job, body, False)

    @router.post("/{job_id}/resume", status_code=202)
    async def resume(body: Approval, job=Depends(inspect), host=Depends(owner)):
        return await start(host, job, body, True)

    return router
