"""Typed client for the base contract (`/v1/base`). Every method maps to one route."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GoalView(_View):
    goal_id: str
    spec: dict[str, Any]
    stopped: bool


class TimelineEntry(_View):
    at: str
    kind: str
    summary: str
    detail: dict[str, Any] = Field(default_factory=dict)


class CycleView(_View):
    cycle_id: str
    goal_id: str
    state: str
    stage: str
    pending_approval_id: str | None = None
    outputs: dict[str, str] = Field(default_factory=dict)
    timeline: list[TimelineEntry] = Field(default_factory=list)


class RunView(_View):
    goal: GoalView
    cycle: CycleView


class ApprovalView(_View):
    approval_id: str
    cycle_id: str
    gate: str
    status: str
    approver_kind: str
    summary: str
    subject: dict[str, Any] = Field(default_factory=dict)
    subject_sha256: str
    expires_at: str | None = None
    decided_by: str | None = None
    reason: str | None = None


class StopAllResult(_View):
    goals_stopped: int
    cycles_stopped: int
    failures: list[str] = Field(default_factory=list)


class WorkingCycle(_View):
    cycle_id: str
    goal_niche: str
    stage: str
    state: str
    sentence: str
    spent_micros: int | None = None


class StatusView(_View):
    counts: dict[str, int] = Field(default_factory=dict)
    working: list[WorkingCycle] = Field(default_factory=list)
    spent_today_micros: int = 0
    waiting_on_person: int = 0
    all_quiet: bool = False


class StopAllView(_View):
    stopped: StopAllResult
    status: StatusView


class NotificationView(_View):
    notification_id: str
    cycle_id: str | None = None
    kind: str
    summary: str
    created_at: str | None = None
    delivered_at: str | None = None
    attempts: int = 0


class ReviewerView(_View):
    name: str
    token: str


class BaseApiError(Exception):
    """The base API refused or could not be reached. `message` is safe to show to a person."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _detail_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        messages = [str(item["msg"]) for item in detail if isinstance(item, dict) and "msg" in item]
        if messages:
            return "; ".join(messages)
    return response.text


@dataclass
class BaseClient:
    base_url: str
    token: str

    def _request(self, method: str, path: str, *, body: Any = None, params: dict[str, str] | None = None) -> Any:
        kwargs: dict[str, Any] = {"headers": {"Authorization": f"Bearer {self.token}"}, "timeout": 30}
        if body is not None:
            kwargs["json"] = body
        if params:
            kwargs["params"] = params
        try:
            response = httpx.request(method, f"{self.base_url.rstrip('/')}/v1/base{path}", **kwargs)
        except httpx.HTTPError as error:
            raise BaseApiError(0, f"Could not reach the Salience API at {self.base_url}.") from error
        if not 200 <= response.status_code < 300:
            raise BaseApiError(response.status_code, _detail_message(response))
        return response.json()

    def create_goal(self, spec: dict[str, Any]) -> GoalView:
        return GoalView.model_validate(self._request("POST", "/goals", body=spec))

    def list_goals(self, workspace_id: str) -> list[GoalView]:
        data = self._request("GET", "/goals", params={"workspace_id": workspace_id})
        return [GoalView.model_validate(item) for item in data]

    def get_goal(self, goal_id: str) -> GoalView:
        return GoalView.model_validate(self._request("GET", f"/goals/{goal_id}"))

    def goal_cycles(self, goal_id: str) -> list[CycleView]:
        return [CycleView.model_validate(i) for i in self._request("GET", f"/goals/{goal_id}/cycles")]

    def set_mode(self, goal_id: str, mode: str, overrides: dict[str, str] | None = None) -> GoalView:
        body: dict[str, Any] = {"mode": mode}
        if overrides is not None:
            body["overrides"] = overrides
        return GoalView.model_validate(self._request("POST", f"/goals/{goal_id}/mode", body=body))

    def stop_goal(self, goal_id: str) -> GoalView:
        return GoalView.model_validate(self._request("POST", f"/goals/{goal_id}/stop"))

    def start_goal(self, goal_id: str) -> GoalView:
        return GoalView.model_validate(self._request("POST", f"/goals/{goal_id}/start"))

    def start_cycle(self, goal_id: str) -> CycleView:
        return CycleView.model_validate(self._request("POST", f"/goals/{goal_id}/cycles"))

    def get_cycle(self, cycle_id: str) -> CycleView:
        return CycleView.model_validate(self._request("GET", f"/cycles/{cycle_id}"))

    def resume_cycle(self, cycle_id: str) -> CycleView:
        return CycleView.model_validate(self._request("POST", f"/cycles/{cycle_id}/resume"))

    def end_cycle(self, cycle_id: str) -> CycleView:
        return CycleView.model_validate(self._request("POST", f"/cycles/{cycle_id}/end"))

    def run(self, spec: dict[str, Any]) -> RunView:
        return RunView.model_validate(self._request("POST", "/runs", body=spec))

    def list_approvals(self, status: str | None = None) -> list[ApprovalView]:
        data = self._request("GET", "/approvals", params={"status": status} if status else None)
        return [ApprovalView.model_validate(item) for item in data]

    def get_approval(self, approval_id: str) -> ApprovalView:
        return ApprovalView.model_validate(self._request("GET", f"/approvals/{approval_id}"))

    def decide(
        self,
        approval_id: str,
        *,
        action: Literal["approve", "reject"],
        reason: str,
        subject_sha256: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> ApprovalView:
        body = {
            "action": action,
            "reason": reason,
            "subject_sha256": subject_sha256,
            "rejected_claim_ids": list(rejected_claim_ids),
        }
        return ApprovalView.model_validate(self._request("POST", f"/approvals/{approval_id}/decision", body=body))

    def stop_all(self, workspace_id: str, reason: str) -> StopAllView:
        body = {"workspace_id": workspace_id, "reason": reason}
        return StopAllView.model_validate(self._request("POST", "/stop-all", body=body))

    def status(self, workspace_id: str) -> StatusView:
        return StatusView.model_validate(self._request("GET", "/status", params={"workspace_id": workspace_id}))

    def notifications(self) -> list[NotificationView]:
        return [NotificationView.model_validate(i) for i in self._request("GET", "/notifications")]

    def add_reviewer(self, name: str) -> ReviewerView:
        return ReviewerView.model_validate(self._request("POST", "/reviewers", body={"name": name}))
