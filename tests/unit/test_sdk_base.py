from typing import Any

import httpx
import pytest

from salience.sdk.base import BaseApiError, BaseClient
from salience.sdk.client import SalienceClient

GOAL = {"goal_id": "g1", "spec": {"niche": "finance"}, "stopped": False, "extra": 1}
CYCLE = {"cycle_id": "c1", "goal_id": "g1", "state": "running", "stage": "research",
         "pending_approval_id": None, "outputs": {"research_job_id": "j1"},
         "timeline": [{"at": "t", "kind": "k", "summary": "s", "detail": {"a": "b"}}]}
APPROVAL = {"approval_id": "a1", "cycle_id": "c1", "gate": "evidence", "status": "pending",
            "approver_kind": "person", "summary": "s", "subject": {}, "subject_sha256": "x",
            "expires_at": None, "decided_by": None, "reason": None}
STATUS = {"counts": {"running": 1}, "working": [{"cycle_id": "c1", "goal_niche": "n", "stage": "research",
          "state": "running", "sentence": "Researching.", "spent_micros": None}],
          "spent_today_micros": 5, "waiting_on_person": 0, "all_quiet": False}


class Resp:
    def __init__(self, data: Any, code: int = 200, text: str = "") -> None:
        self.data, self.status_code, self.text = data, code, text

    def json(self) -> Any:
        return self.data


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    log: list[dict[str, Any]] = []
    responses: list[Resp] = []

    def fake(method: str, url: str, **kw: Any) -> Resp:
        log.append({"method": method, "url": url, **kw})
        return responses.pop(0)

    monkeypatch.setattr("salience.sdk.base.httpx.request", fake)
    log.append({"responses": responses})
    return log


def run(calls: list[dict[str, Any]], data: Any, fn: Any) -> Any:
    calls[0]["responses"].append(Resp(data))
    result = fn(BaseClient("https://api.example/", "tok"))
    call = calls[-1]
    assert call["headers"] == {"Authorization": "Bearer tok"}
    assert call["timeout"] == 30
    return result, call


def test_goal_methods(calls: list[dict[str, Any]]) -> None:
    g, c = run(calls, GOAL, lambda b: b.create_goal({"niche": "x"}))
    assert (c["method"], c["url"], c["json"], g.goal_id) == ("POST", "https://api.example/v1/base/goals", {"niche": "x"}, "g1")
    gs, c = run(calls, [GOAL], lambda b: b.list_goals("w1"))
    assert (c["method"], c["params"], gs[0].stopped) == ("GET", {"workspace_id": "w1"}, False)
    _, c = run(calls, GOAL, lambda b: b.get_goal("g1"))
    assert c["url"].endswith("/v1/base/goals/g1")
    cs, c = run(calls, [CYCLE], lambda b: b.goal_cycles("g1"))
    assert c["url"].endswith("/goals/g1/cycles") and cs[0].outputs == {"research_job_id": "j1"}
    _, c = run(calls, GOAL, lambda b: b.set_mode("g1", "auto"))
    assert (c["url"].endswith("/goals/g1/mode"), c["json"]) == (True, {"mode": "auto"})
    _, c = run(calls, GOAL, lambda b: b.set_mode("g1", "auto", {"publish": "person"}))
    assert c["json"] == {"mode": "auto", "overrides": {"publish": "person"}}
    _, c = run(calls, GOAL, lambda b: b.stop_goal("g1"))
    assert (c["method"], c["url"].endswith("/goals/g1/stop")) == ("POST", True)
    _, c = run(calls, GOAL, lambda b: b.start_goal("g1"))
    assert c["url"].endswith("/goals/g1/start")


def test_cycle_methods(calls: list[dict[str, Any]]) -> None:
    cy, c = run(calls, CYCLE, lambda b: b.start_cycle("g1"))
    assert (c["method"], c["url"].endswith("/goals/g1/cycles"), cy.timeline[0].detail) == ("POST", True, {"a": "b"})
    _, c = run(calls, CYCLE, lambda b: b.get_cycle("c1"))
    assert (c["method"], c["url"].endswith("/cycles/c1")) == ("GET", True)
    _, c = run(calls, CYCLE, lambda b: b.resume_cycle("c1"))
    assert c["url"].endswith("/cycles/c1/resume")
    _, c = run(calls, CYCLE, lambda b: b.end_cycle("c1"))
    assert c["url"].endswith("/cycles/c1/end")


def test_run(calls: list[dict[str, Any]]) -> None:
    r, c = run(calls, {"goal": GOAL, "cycle": CYCLE}, lambda b: b.run({"niche": "x"}))
    assert (c["method"], c["url"], c["json"]) == ("POST", "https://api.example/v1/base/runs", {"niche": "x"})
    assert r.goal.goal_id == "g1" and r.cycle.cycle_id == "c1"


def test_approvals(calls: list[dict[str, Any]]) -> None:
    a, c = run(calls, [APPROVAL], lambda b: b.list_approvals("pending"))
    assert (c["params"], a[0].gate) == ({"status": "pending"}, "evidence")
    _, c = run(calls, [APPROVAL], lambda b: b.list_approvals())
    assert "params" not in c
    _, c = run(calls, APPROVAL, lambda b: b.get_approval("a1"))
    assert c["url"].endswith("/approvals/a1")
    a2, c = run(calls, APPROVAL, lambda b: b.decide("a1", action="reject", reason="no", subject_sha256="x", rejected_claim_ids=("k",)))
    assert c["url"].endswith("/approvals/a1/decision")
    assert c["json"] == {"action": "reject", "reason": "no", "subject_sha256": "x", "rejected_claim_ids": ["k"]}
    assert a2.approval_id == "a1"


def test_panic_and_admin(calls: list[dict[str, Any]]) -> None:
    s, c = run(calls, {"stopped": {"goals_stopped": 1, "cycles_stopped": 2, "failures": []}, "status": STATUS},
               lambda b: b.stop_all("w1", "panic"))
    assert c["json"] == {"workspace_id": "w1", "reason": "panic"}
    assert (s.stopped.cycles_stopped, s.status.working[0].sentence) == (2, "Researching.")
    st, c = run(calls, STATUS, lambda b: b.status("w1"))
    assert (c["params"], st.spent_today_micros) == ({"workspace_id": "w1"}, 5)
    n, c = run(calls, [{"notification_id": "n1", "cycle_id": "c1", "kind": "k", "summary": "s",
                        "created_at": "t", "delivered_at": None, "attempts": 0}], lambda b: b.notifications())
    assert n[0].notification_id == "n1" and c["url"].endswith("/notifications")
    r, c = run(calls, {"name": "ann", "token": "t"}, lambda b: b.add_reviewer("ann"))
    assert (c["json"], r.token) == ({"name": "ann", "may_spend": False, "may_publish": False}, "t")
    left, c = run(calls, [{"name": "bo", "may_spend": True}], lambda b: b.remove_reviewer("ann"))
    assert c["url"].endswith("/reviewers/remove") and c["json"] == {"name": "ann"} and left[0].may_spend


def test_non_2xx_raises_base_api_error_with_detail(calls: list[dict[str, Any]]) -> None:
    calls[0]["responses"].append(Resp({"detail": "Changed since read."}, 409))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").get_goal("g1")
    assert (info.value.status_code, info.value.message) == (409, "Changed since read.")


def test_validation_detail_list_is_joined(calls: list[dict[str, Any]]) -> None:
    calls[0]["responses"].append(Resp({"detail": [{"msg": "bad a"}, {"msg": "bad b"}]}, 422))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").create_goal({})
    assert info.value.message == "bad a; bad b"


def test_non_json_error_uses_text(calls: list[dict[str, Any]]) -> None:
    class Bad(Resp):
        def json(self) -> Any:
            raise ValueError

    calls[0]["responses"].append(Bad(None, 502, "Bad gateway"))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").get_goal("g1")
    assert (info.value.status_code, info.value.message) == (502, "Bad gateway")


UNREACHABLE = "Could not reach the Salience API at https://api.example."
NO_ANSWER = (
    "No answer from the Salience API at https://api.example; the request may have been applied. "
    "Check `content base goals` or `content base status` before retrying."
)
UNREADABLE = "The API answered but the reply could not be read; check content base status."


def _raise(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def boom(*a: Any, **k: Any) -> None:
        raise error

    monkeypatch.setattr("salience.sdk.base.httpx.request", boom)


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("x"), httpx.ConnectTimeout("x"), httpx.UnsupportedProtocol("x")],
)
def test_nothing_sent_says_unreachable(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    _raise(monkeypatch, error)
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").get_goal("g1")
    assert (info.value.status_code, info.value.message) == (0, UNREACHABLE)


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout("x"), httpx.RemoteProtocolError("x"), httpx.WriteTimeout("x"), httpx.ReadError("x")]
)
def test_lost_answer_says_it_may_have_been_applied(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    _raise(monkeypatch, error)
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").run({"niche": "x"})
    assert (info.value.status_code, info.value.message) == (0, NO_ANSWER)


def test_non_json_success_reply_is_a_plain_error(calls: list[dict[str, Any]]) -> None:
    class Bad(Resp):
        def json(self) -> Any:
            raise ValueError("Expecting value")

    calls[0]["responses"].append(Bad(None, 200, "<html>proxy</html>"))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").stop_all("w1", "panic")
    assert (info.value.status_code, info.value.message) == (200, UNREADABLE)


@pytest.mark.parametrize(
    ("data", "call"),
    [
        ({"unexpected": True}, lambda b: b.stop_all("w1", "panic")),
        ({"goal_id": "g1"}, lambda b: b.list_goals("w1")),
        ([{"goal_id": "g1"}], lambda b: b.list_goals("w1")),
        ([1], lambda b: b.list_approvals()),
        ("text", lambda b: b.status("w1")),
    ],
)
def test_reply_of_the_wrong_shape_is_a_plain_error(calls: list[dict[str, Any]], data: Any, call: Any) -> None:
    calls[0]["responses"].append(Resp(data, 201))
    with pytest.raises(BaseApiError) as info:
        call(BaseClient("https://api.example", "t"))
    assert (info.value.status_code, info.value.message) == (201, UNREADABLE)


def test_salience_client_has_base() -> None:
    assert isinstance(SalienceClient("https://a", "t").base, BaseClient)


def test_validation_messages_name_their_field(calls: list[dict[str, Any]]) -> None:
    detail = [
        {"loc": ["body", "niche"], "msg": "String should have at most 500 characters"},
        {"loc": ["body", "video_intent", "required_actions", 0], "msg": "Field required"},
        {"loc": ["body"], "msg": "Value error, a creative budget is required when spending is allowed"},
        {"loc": ["query", "workspace_id"], "msg": "Input should be a valid UUID"},
    ]
    calls[0]["responses"].append(Resp({"detail": detail}, 422))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").create_goal({})
    assert info.value.message == (
        "niche: String should have at most 500 characters; "
        "video_intent.required_actions.0: Field required; "
        "a creative budget is required when spending is allowed; "
        "query.workspace_id: Input should be a valid UUID"
    )


@pytest.mark.parametrize(
    ("call", "path", "reply"),
    [
        (lambda b: b.get_goal("../approvals"), "goals/..%2Fapprovals", GOAL),
        (lambda b: b.goal_cycles("a b?c#d"), "goals/a%20b%3Fc%23d/cycles", [CYCLE]),
        (lambda b: b.set_mode("g/1", "draft"), "goals/g%2F1/mode", GOAL),
        (lambda b: b.stop_goal("g/1"), "goals/g%2F1/stop", GOAL),
        (lambda b: b.start_goal("g/1"), "goals/g%2F1/start", GOAL),
        (lambda b: b.start_cycle("g/1"), "goals/g%2F1/cycles", CYCLE),
        (lambda b: b.get_cycle("c/../x"), "cycles/c%2F..%2Fx", CYCLE),
        (lambda b: b.resume_cycle("c/1"), "cycles/c%2F1/resume", CYCLE),
        (lambda b: b.end_cycle("c/1"), "cycles/c%2F1/end", CYCLE),
        (lambda b: b.get_approval("a/1"), "approvals/a%2F1", APPROVAL),
        (
            lambda b: b.decide("a/1", action="approve", reason="ok", subject_sha256="x"),
            "approvals/a%2F1/decision",
            APPROVAL,
        ),
    ],
)
def test_path_ids_are_quoted(calls: list[dict[str, Any]], call: Any, path: str, reply: Any) -> None:
    calls[0]["responses"].append(Resp(reply))
    call(BaseClient("https://api.example", "t"))
    assert calls[-1]["url"] == f"https://api.example/v1/base/{path}"


WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
SUMMARY = {key: value for key, value in CYCLE.items() if key != "timeline"}


def test_goal_cycles_are_summaries_without_a_timeline(calls: list[dict[str, Any]]) -> None:
    from salience.sdk.views import CycleSummaryView, CycleView

    cycles, _ = run(calls, [SUMMARY], lambda b: b.goal_cycles("g1"))
    assert type(cycles[0]) is CycleSummaryView
    assert "timeline" not in cycles[0].model_dump()
    assert issubclass(CycleView, CycleSummaryView) and "timeline" in CycleView.model_fields


def test_create_goal_and_run_accept_contract_models(calls: list[dict[str, Any]]) -> None:
    from types import MappingProxyType

    from salience.base.contracts import GoalSpec, RunRequest
    from salience.intelligence.video_intent import VideoIntent

    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="tea", max_cycles=2)
    _, c = run(calls, GOAL, lambda b: b.create_goal(spec))
    assert c["json"] == spec.model_dump(mode="json") and c["json"]["max_cycles"] == 2
    intent = VideoIntent(
        objective="o", visual_style="documentary", audience="a", language="en", region="IE",
        duration_seconds=30, required_actions=("x",), requires_subject_motion=False, allow_still_fallback=True,
    )
    request = RunRequest(workspace_id=WS, content_program_id=PROG, niche="tea", video_intent=intent)
    _, c = run(calls, {"goal": GOAL, "cycle": CYCLE}, lambda b: b.run(request))
    assert c["json"] == request.model_dump(mode="json") and "max_cycles" not in c["json"]
    assert c["json"]["video_intent"]["required_actions"] == ["x"]
    _, c = run(calls, GOAL, lambda b: b.create_goal(MappingProxyType({"niche": "x"})))
    assert c["json"] == {"niche": "x"}


def test_view_fields_use_the_contract_literals() -> None:
    from salience.base import contracts
    from salience.sdk import views

    fields = {
        (views.CycleSummaryView, "state"): contracts.CycleState,
        (views.CycleSummaryView, "stage"): contracts.Stage,
        (views.ApprovalView, "gate"): contracts.Gate,
        (views.ApprovalView, "status"): contracts.ApprovalStatus,
        (views.ApprovalView, "approver_kind"): contracts.ApproverKind,
        (views.WorkingCycle, "state"): contracts.CycleState,
        (views.WorkingCycle, "stage"): contracts.Stage,
    }
    for (model, name), expected in fields.items():
        assert model.model_fields[name].annotation == expected, (model.__name__, name)
    assert views.CycleView.model_config["extra"] == "ignore"


def test_unknown_state_is_an_unreadable_reply(calls: list[dict[str, Any]]) -> None:
    calls[0]["responses"].append(Resp({**CYCLE, "state": "exploded"}))
    with pytest.raises(BaseApiError) as info:
        BaseClient("https://api.example", "t").get_cycle("c1")
    assert info.value.message == UNREADABLE
