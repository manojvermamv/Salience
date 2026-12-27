"""Who may call the routes beside the base. What stands here beside that lives elsewhere, and is only named here for whoever
imports it from this place."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status

from salience.base.control import (
    ControlContentBrief,
    ControlContentProgram,
    ControlCreativeRun,
    ControlIntelligenceRun,
    ControlPlane,
    ControlPublicationRun,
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
    "ControlPlane",
    "ControlPublicationRun",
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


def require_scope(required_scope: str) -> Callable[[Request], Coroutine[Any, Any, RequestContext]]:
    async def dependency(request: Request) -> RequestContext:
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
