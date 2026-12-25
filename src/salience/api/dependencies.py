"""Who may call the fixture routes. What stands here beside that lives elsewhere, and is only named here for whoever
imports it from this place."""

from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from salience.base.control import (
    ControlContentBrief,
    ControlContentProgram,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlJob,
    ControlPlane,
    ControlPublicationRun,
    ControlSchedule,
    ControlWorkspace,
    VideoOrder,
)
from salience.base.control_memory import InMemoryControlPlane
from salience.intelligence.run_output import (
    PRE_UPDATE_RESEARCH,
    ResearchReading,
    ResearchRelevance,
    research_claim_ids,
    research_plan_status,
    research_reading,
    research_relevance,
)
from salience.workflows.control_plane import TemporalControlPlane

__all__ = [
    "PRE_UPDATE_RESEARCH",
    "ControlContentBrief",
    "ControlContentProgram",
    "ControlCreativeRun",
    "ControlIntelligenceRun",
    "ControlJob",
    "ControlPlane",
    "ControlPublicationRun",
    "ControlSchedule",
    "ControlWorkspace",
    "InMemoryControlPlane",
    "RequestContext",
    "ResearchReading",
    "ResearchRelevance",
    "TemporalControlPlane",
    "VideoOrder",
    "require_scope",
    "research_claim_ids",
    "research_plan_status",
    "research_reading",
    "research_relevance",
]


@dataclass(frozen=True)
class RequestContext:
    scopes: frozenset[str]


def require_scope(required_scope: str):
    async def dependency(request: Request) -> RequestContext:
        if hasattr(request.app.state, "identity_boundary"):
            principal = getattr(request.state, "principal", None)
            if principal is None or required_scope not in principal.scopes:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
            return RequestContext(scopes=principal.scopes)
        authorization = request.headers.get("Authorization", "")
        expected = request.app.state.control_token
        if authorization != f"Bearer {expected}":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        scopes = frozenset(
            scope.strip()
            for scope in request.headers.get("X-Salience-Scopes", "").split(",")
            if scope.strip()
        )
        if required_scope not in scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
        return RequestContext(scopes=scopes)

    return dependency
