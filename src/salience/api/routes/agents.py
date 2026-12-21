"""Read routes for the agent registry; agents run inside the base's stage work."""

from fastapi import APIRouter, Depends, HTTPException, Request, status

from salience.agents.registry import AgentNotFound
from salience.api.dependencies import RequestContext, require_scope
from salience.api.schemas import AgentResponse


router = APIRouter(prefix="/v1/agents", tags=["agents"])


def _agent_response(manifest) -> AgentResponse:
    return AgentResponse(
        agent_id=manifest.agent_id,
        version=manifest.version,
        status=manifest.status,
        supports_sync=manifest.supports_sync,
        supports_async=manifest.supports_async,
        runtime_id=manifest.runtime_id,
    )


@router.get("", response_model=list[AgentResponse])
async def list_agents(
    request: Request,
    _: RequestContext = Depends(require_scope("control:read")),
) -> list[AgentResponse]:
    return [_agent_response(manifest) for manifest in request.app.state.agent_service.list_agents()]


@router.get("/{agent_id}", response_model=AgentResponse)
async def describe_agent(
    agent_id: str,
    request: Request,
    _: RequestContext = Depends(require_scope("control:read")),
) -> AgentResponse:
    try:
        return _agent_response(request.app.state.agent_service.describe_agent(agent_id))
    except AgentNotFound as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND) from error

