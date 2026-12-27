"""Read routes for intelligence runs and content briefs.

Research is started only by the base, and briefs are written only by the base's brief step; these routes only read.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status

from salience.api.dependencies import RequestContext, require_scope
from salience.api.schemas import ContentBriefResponse, IntelligenceRunResponse


router = APIRouter(prefix="/v1/intelligence", tags=["intelligence"])


@router.get("/runs/{job_id}", response_model=IntelligenceRunResponse)
async def get_run(
    job_id: str,
    request: Request,
    _: RequestContext = Depends(require_scope("control:read")),
) -> IntelligenceRunResponse:
    run = await request.app.state.control_plane.get_intelligence(job_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return IntelligenceRunResponse(
        job_id=run.job_id,
        state=run.state,
        dry_run=run.dry_run,
        trace_id=run.trace_id,
        output=run.output,
    )


@router.get("/briefs/{brief_id}", response_model=ContentBriefResponse)
async def get_content_brief(
    brief_id: str,
    request: Request,
    _: RequestContext = Depends(require_scope("control:read")),
) -> ContentBriefResponse:
    brief = await request.app.state.control_plane.get_content_brief(brief_id)
    if brief is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return ContentBriefResponse(**brief.__dict__)


@router.get("/briefs/{brief_id}/lineage")
async def get_content_brief_lineage(
    brief_id: str,
    request: Request,
    _: RequestContext = Depends(require_scope("control:read")),
) -> dict[str, object]:
    lineage: dict[str, object] | None = await request.app.state.control_plane.get_content_brief_lineage(brief_id)
    if lineage is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return lineage
