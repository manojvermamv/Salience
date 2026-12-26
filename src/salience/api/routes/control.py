from fastapi import APIRouter, Depends, HTTPException, Request, status

from salience.api.dependencies import RequestContext, require_scope
from salience.api.schemas import (
    ContentProgramRequest,
    ContentProgramResponse,
    WorkspaceRequest,
    WorkspaceResponse,
)


router = APIRouter(prefix="/v1", tags=["control"])


@router.post("/workspaces", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceRequest,
    request: Request,
    _: RequestContext = Depends(require_scope("control:write")),
) -> WorkspaceResponse:
    workspace = await request.app.state.control_plane.create_workspace(
        slug=payload.slug, display_name=payload.display_name
    )
    return WorkspaceResponse(**workspace.__dict__)


@router.post(
    "/workspaces/{workspace_id}/programs",
    response_model=ContentProgramResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_content_program(
    workspace_id: str,
    payload: ContentProgramRequest,
    request: Request,
    _: RequestContext = Depends(require_scope("control:write")),
) -> ContentProgramResponse:
    try:
        program = await request.app.state.control_plane.create_content_program(
            workspace_id=workspace_id,
            slug=payload.slug,
            name=payload.name,
            niche=payload.niche,
        )
    except KeyError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND) from error
    return ContentProgramResponse(**program.__dict__)
