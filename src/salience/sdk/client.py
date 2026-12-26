"""The Python client: `base` for everything that is ordered, and `intelligence` to read what research found."""

from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field

from salience.sdk.base import BaseClient


class IntelligenceRunView(BaseModel):
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, Any] = Field(default_factory=dict)


class ContentBriefView(BaseModel):
    brief_id: str
    content_program_id: str
    opportunity_id: str
    package_id: str
    content: dict[str, Any]
    claim_ids: list[str]


@dataclass
class _ControlClient:
    base_url: str
    token: str

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        response = httpx.request(
            method,
            f"{self.base_url.rstrip('/')}{path}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-Salience-Scopes": "control:read,control:write",
            },
            json=payload,
            timeout=10,
        )
        response.raise_for_status()
        answer: dict[str, Any] = response.json()
        return answer


@dataclass
class IntelligenceClient(_ControlClient):
    def inspect(self, job_id: str) -> IntelligenceRunView:
        return IntelligenceRunView.model_validate(self._request("GET", f"/v1/intelligence/runs/{job_id}"))

    def get_brief(self, brief_id: str) -> ContentBriefView:
        return ContentBriefView.model_validate(self._request("GET", f"/v1/intelligence/briefs/{brief_id}"))

    def brief_lineage(self, brief_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/intelligence/briefs/{brief_id}/lineage")


class SalienceClient:
    def __init__(self, base_url: str, token: str) -> None:
        self.base = BaseClient(base_url, token)
        self.intelligence = IntelligenceClient(base_url, token)
