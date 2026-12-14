"""Opt-in, single-operator queue bridge. No request can specify a path or worker."""

from dataclasses import dataclass, field
from hmac import compare_digest
from functools import partial
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from salience.api.dependencies import require_scope
from salience.creative.project_dispatch import dispatch_project_job
from salience.creative.project_providers import discover, media_route
from salience.creative.project_queue import ProjectQueue
from salience.creative.project_store import Project, _check_private_directory


@dataclass(frozen=True)
class ProjectJobs:
    project: Project
    config: Path
    exchange: Path
    read_token: str | None = field(default=None, repr=False)

    def router(self):
        self.project.show()
        _check_private_directory(self.exchange)
        if self.exchange.resolve() != self.exchange or self.exchange.is_relative_to(self.project.root):
            raise ValueError("use a private exchange outside the project")
        queue = ProjectQueue(self.project)
        router = APIRouter(prefix="/v1/creative/project", tags=["private project"])
        async def read_access(request: Request):
            if self.read_token and compare_digest(
                request.headers.get("Authorization", "").encode(), f"Bearer {self.read_token}".encode(),
            ):
                return
            await require_scope("control:read")(request)

        read = [Depends(read_access)]
        write = [Depends(require_scope("control:write"))]

        @router.get("/providers", dependencies=read)
        def providers():
            try:
                return discover(self.config)
            except ValueError:
                raise HTTPException(503, "provider policy unavailable") from None

        @router.get("/jobs/{job_id}", dependencies=read)
        def inspect(job_id: UUID):
            try:
                job = queue.status(job_id)
            except (OSError, ValueError):
                raise HTTPException(404) from None
            if not job["route_pin"]:
                raise HTTPException(404)
            return job

        @router.post("/jobs/{job_id}/cancel", dependencies=write)
        def cancel(job_id: UUID):
            inspect(job_id)
            try:
                return queue.cancel(job_id)
            except (ValueError, OSError):
                raise HTTPException(409, "job unavailable") from None

        @router.post("/jobs/{job_id}/run", dependencies=write)
        def run(job_id: UUID, retry: bool = False):
            job = inspect(job_id)
            if job["status"] in {"succeeded", "cancelled"}:
                return job
            kind = job["payload"]["kind"]
            request = self.exchange / f"{job_id}.json"
            output = self.exchange / f"{job_id}.{'wav' if kind == 'speech' else 'mp4'}"
            try:
                _check_private_directory(self.exchange)
                route = media_route(self.config, kind, request, job["route_pin"]["provider"])
            except (ValueError, OSError):
                route = None
            dispatch = partial(
                dispatch_project_job, self.project, route=route, request=request, output=output,
                cancelled=partial(queue.cancelled, job_id),
            )
            try:
                return queue.run(job_id, dispatch, retry=retry, route_pin=route.pin if route else None)
            except (OSError, ValueError):
                raise HTTPException(409, "job unavailable or already running") from None

        return router
