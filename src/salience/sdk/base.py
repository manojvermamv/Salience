"""Typed client for the base contract (`/v1/base`). Every method maps to one route."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from salience.base.contracts import (
    ApprovalStatus,
    ApproverKind,
    CycleState,
    Gate,
    GoalSpec,
    Mode,
    RunRequest,
    Stage,
)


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


class CycleSummaryView(_View):
    """A cycle as a goal's cycle list shows it: no timeline."""

    cycle_id: str
    goal_id: str
    state: CycleState
    stage: Stage
    pending_approval_id: str | None = None
    outputs: dict[str, str] = Field(default_factory=dict)


class CycleView(CycleSummaryView):
    timeline: list[TimelineEntry] = Field(default_factory=list)


class RunView(_View):
    goal: GoalView
    cycle: CycleView


class ApprovalView(_View):
    approval_id: str
    cycle_id: str
    gate: Gate
    status: ApprovalStatus
    approver_kind: ApproverKind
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
    stage: Stage
    state: CycleState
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
        messages = [_field_message(item) for item in detail if isinstance(item, dict) and "msg" in item]
        if messages:
            return "; ".join(messages)
    return response.text


def _field_message(item: dict[str, Any]) -> str:
    """One validation error as "field.path: message"; the leading "body" of a request-body field is left out."""
    loc = item.get("loc")
    parts = [str(part) for part in loc] if isinstance(loc, list) else []
    if parts[:1] == ["body"]:
        parts = parts[1:]
    message = str(item["msg"])
    return f"{'.'.join(parts)}: {message}" if parts else message


def _body(spec: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
    """A request body: a contract model as its JSON form, a mapping as given."""
    return spec.model_dump(mode="json") if isinstance(spec, BaseModel) else dict(spec)


def _segment(value: str) -> str:
    """A path id, quoted so it stays one path segment whatever it holds."""
    return quote(value, safe="")


UNREADABLE_REPLY = "The API answered but the reply could not be read; check content base status."

T = TypeVar("T")
_GOAL: TypeAdapter[GoalView] = TypeAdapter(GoalView)
_GOALS: TypeAdapter[list[GoalView]] = TypeAdapter(list[GoalView])
_CYCLE: TypeAdapter[CycleView] = TypeAdapter(CycleView)
_CYCLE_SUMMARIES: TypeAdapter[list[CycleSummaryView]] = TypeAdapter(list[CycleSummaryView])
_RUN: TypeAdapter[RunView] = TypeAdapter(RunView)
_APPROVAL: TypeAdapter[ApprovalView] = TypeAdapter(ApprovalView)
_APPROVALS: TypeAdapter[list[ApprovalView]] = TypeAdapter(list[ApprovalView])
_STOP_ALL: TypeAdapter[StopAllView] = TypeAdapter(StopAllView)
_STATUS: TypeAdapter[StatusView] = TypeAdapter(StatusView)
_NOTIFICATIONS: TypeAdapter[list[NotificationView]] = TypeAdapter(list[NotificationView])
_REVIEWER: TypeAdapter[ReviewerView] = TypeAdapter(ReviewerView)


def _parse(response: httpx.Response, shape: TypeAdapter[T]) -> T:
    """Read a success reply as `shape`; a reply that is not JSON or not that shape is a BaseApiError."""
    try:
        return shape.validate_python(response.json())
    except ValueError as error:  # json's decode error and pydantic's ValidationError are both ValueErrors
        raise BaseApiError(response.status_code, UNREADABLE_REPLY) from error


@dataclass
class BaseClient:
    base_url: str
    token: str

    def _request(
        self, method: str, path: str, *, body: Any = None, params: dict[str, str] | None = None
    ) -> httpx.Response:
        kwargs: dict[str, Any] = {"headers": {"Authorization": f"Bearer {self.token}"}, "timeout": 30}
        if body is not None:
            kwargs["json"] = body
        if params:
            kwargs["params"] = params
        try:
            response = httpx.request(method, f"{self.base_url.rstrip('/')}/v1/base{path}", **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol) as error:
            # Nothing was sent, so nothing was applied.
            raise BaseApiError(0, f"Could not reach the Salience API at {self.base_url}.") from error
        except httpx.HTTPError as error:
            # The request may have reached the API; only its answer was lost.
            raise BaseApiError(
                0,
                f"No answer from the Salience API at {self.base_url}; the request may have been applied. "
                "Check `content base goals` or `content base status` before retrying.",
            ) from error
        if not 200 <= response.status_code < 300:
            raise BaseApiError(response.status_code, _detail_message(response))
        return response

    def create_goal(self, spec: GoalSpec | Mapping[str, Any]) -> GoalView:
        return _parse(self._request("POST", "/goals", body=_body(spec)), _GOAL)

    def list_goals(self, workspace_id: str) -> list[GoalView]:
        return _parse(self._request("GET", "/goals", params={"workspace_id": workspace_id}), _GOALS)

    def get_goal(self, goal_id: str) -> GoalView:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}"), _GOAL)

    def goal_cycles(self, goal_id: str) -> list[CycleSummaryView]:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}/cycles"), _CYCLE_SUMMARIES)

    def set_mode(
        self, goal_id: str, mode: Mode, overrides: Mapping[Gate, Literal["person"]] | None = None
    ) -> GoalView:
        body: dict[str, Any] = {"mode": mode}
        if overrides is not None:
            body["overrides"] = dict(overrides)
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/mode", body=body), _GOAL)

    def stop_goal(self, goal_id: str) -> GoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/stop"), _GOAL)

    def start_goal(self, goal_id: str) -> GoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/start"), _GOAL)

    def start_cycle(self, goal_id: str) -> CycleView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/cycles"), _CYCLE)

    def get_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("GET", f"/cycles/{_segment(cycle_id)}"), _CYCLE)

    def resume_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("POST", f"/cycles/{_segment(cycle_id)}/resume"), _CYCLE)

    def end_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("POST", f"/cycles/{_segment(cycle_id)}/end"), _CYCLE)

    def run(self, spec: RunRequest | Mapping[str, Any]) -> RunView:
        return _parse(self._request("POST", "/runs", body=_body(spec)), _RUN)

    def list_approvals(self, status: ApprovalStatus | None = None) -> list[ApprovalView]:
        return _parse(self._request("GET", "/approvals", params={"status": status} if status else None), _APPROVALS)

    def get_approval(self, approval_id: str) -> ApprovalView:
        return _parse(self._request("GET", f"/approvals/{_segment(approval_id)}"), _APPROVAL)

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
        return _parse(self._request("POST", f"/approvals/{_segment(approval_id)}/decision", body=body), _APPROVAL)

    def stop_all(self, workspace_id: str, reason: str) -> StopAllView:
        body = {"workspace_id": workspace_id, "reason": reason}
        return _parse(self._request("POST", "/stop-all", body=body), _STOP_ALL)

    def status(self, workspace_id: str) -> StatusView:
        return _parse(self._request("GET", "/status", params={"workspace_id": workspace_id}), _STATUS)

    def notifications(self) -> list[NotificationView]:
        return _parse(self._request("GET", "/notifications"), _NOTIFICATIONS)

    def add_reviewer(self, name: str) -> ReviewerView:
        return _parse(self._request("POST", "/reviewers", body={"name": name}), _REVIEWER)
