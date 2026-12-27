from __future__ import annotations

import argparse
import json
import unicodedata
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience import cli
from salience.base_cli import add_base_parser, run_base_command
from salience.sdk import views
from salience.sdk.base import BaseApiError


def _goal(goal_id: str = "g1", stopped: bool = False) -> views.GoalView:
    return views.GoalView(goal_id=goal_id, spec={"niche": "tea"}, stopped=stopped)


def _cycle(cycle_id: str = "c1", timeline: Sequence[views.TimelineEntry] = ()) -> views.CycleView:
    return views.CycleView(
        cycle_id=cycle_id, goal_id="g1", state="running", stage="research", timeline=list(timeline)
    )


def _approval(digest: str = "d1") -> views.ApprovalView:
    return views.ApprovalView(
        approval_id="a1", cycle_id="c1", gate="create", status="pending", approver_kind="person",
        summary="s", subject_sha256=digest,
    )


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.digest = "d1"
        self.error: BaseApiError | None = None
        self.timeline: list[views.TimelineEntry] = []

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    def create_goal(self, spec): self._record("create_goal", spec); return _goal()
    def list_goals(self, workspace_id): self._record("list_goals", workspace_id); return [_goal()]
    def get_goal(self, goal_id): self._record("get_goal", goal_id); return _goal(goal_id)
    def goal_cycles(self, goal_id): self._record("goal_cycles", goal_id); return [_cycle()]
    def set_mode(self, goal_id, mode, overrides=None): self._record("set_mode", goal_id, mode); return _goal(goal_id)
    def stop_goal(self, goal_id): self._record("stop_goal", goal_id); return _goal(goal_id, True)
    def start_goal(self, goal_id): self._record("start_goal", goal_id); return _goal(goal_id)
    def start_cycle(self, goal_id): self._record("start_cycle", goal_id); return _cycle(timeline=self.timeline)
    def get_cycle(self, cycle_id): self._record("get_cycle", cycle_id); return _cycle(cycle_id, self.timeline)
    def resume_cycle(self, cycle_id): self._record("resume_cycle", cycle_id); return _cycle(cycle_id, self.timeline)
    def end_cycle(self, cycle_id): self._record("end_cycle", cycle_id); return _cycle(cycle_id, self.timeline)
    def run(self, spec): self._record("run", spec); return views.RunView(goal=_goal(), cycle=_cycle(timeline=self.timeline))
    def list_approvals(self, status=None): self._record("list_approvals", status); return [_approval()]
    def get_approval(self, approval_id): self._record("get_approval", approval_id); return _approval(self.digest)

    def decide(self, approval_id, *, action, reason, subject_sha256, rejected_claim_ids=()):
        self._record(
            "decide", approval_id, action=action, reason=reason, subject_sha256=subject_sha256,
            rejected_claim_ids=list(rejected_claim_ids),
        )
        if self.error:
            raise self.error
        return _approval()

    def post_text(self, parts, places, **more):
        self._record("post_text", parts, places, **more)
        return views.StartedView(goal=_goal(), cycle=_cycle())

    def start_slides(self, about, **more):
        self._record("start_slides", about, **more)
        return views.StartedView(goal=_goal(), cycle=_cycle())

    def start_text(self, about, **more):
        self._record("start_text", about, **more)
        return views.StartedView(goal=_goal(), cycle=_cycle())

    def start_channel(self, about, places, **more):
        self._record("start_channel", about, places, **more)
        return views.StartedView(goal=_goal(), cycle=_cycle())

    def change_channel(self, goal_id, **more): self._record("change_channel", goal_id, **more); return _goal(goal_id)
    def report(self, **more): self._record("report", **more); return views.ReportView(says="Nothing needs you.", days=3)

    def make_idea(self, idea_id, **more):
        self._record("make_idea", idea_id, **more)
        return views.StartedView(goal=_goal(), cycle=_cycle())

    def stop_all(self, workspace_id, reason):
        self._record("stop_all", workspace_id, reason)
        return views.StopAllView(stopped=views.StopAllResult(goals_stopped=1, cycles_stopped=2), status=views.StatusView())

    def status(self, workspace_id): self._record("status", workspace_id); return views.StatusView(all_quiet=True)
    def notifications(self): self._record("notifications"); return []
    def add_reviewer(self, name, **may): self._record("add_reviewer", name, **may); return views.InvitedReviewerView(name=name, token="t")
    def reviewers(self): return []
    def remove_reviewer(self, name): self._record("remove_reviewer", name); return []


def _run(argv: list[str], client: FakeClient) -> Any:
    parser = argparse.ArgumentParser(prog="base")
    add_base_parser(parser)
    return run_base_command(parser.parse_args(argv), client)  # type: ignore[arg-type]


GOAL_FLAGS = ["--workspace-id", "w1", "--program-id", "p1", "--niche", "tea"]


def test_goal_create_builds_spec_and_omits_unset() -> None:
    client = FakeClient()
    out = _run(["goal", "create", *GOAL_FLAGS, "--mode", "approval", "--max-cycles", "3"], client)
    assert client.calls == [(
        "create_goal",
        ({"workspace_id": "w1", "content_program_id": "p1", "niche": "tea", "mode": "approval", "max_cycles": 3},),
        {},
    )]
    assert out["goal_id"] == "g1"
    json.dumps(out)


def test_goal_commands() -> None:
    client = FakeClient()
    assert _run(["goals", "--workspace-id", "w1"], client)[0]["goal_id"] == "g1"
    _run(["goal", "show", "g1"], client)
    assert _run(["goal", "cycles", "g1"], client)[0]["cycle_id"] == "c1"
    _run(["goal", "mode", "g1", "approval"], client)
    assert _run(["goal", "stop", "g1"], client)["stopped"] is True
    _run(["goal", "start", "g1"], client)
    assert [c[0] for c in client.calls] == [
        "list_goals", "get_goal", "goal_cycles", "set_mode", "stop_goal", "start_goal",
    ]
    assert client.calls[3][1] == ("g1", "approval")


def test_cycle_commands() -> None:
    client = FakeClient()
    for sub in ("start", "show", "resume", "end"):
        assert _run(["cycle", sub, "g1" if sub == "start" else "c1"], client)["state"] == "running"
    assert [c[0] for c in client.calls] == ["start_cycle", "get_cycle", "resume_cycle", "end_cycle"]


def test_run_builds_spec_without_max_cycles() -> None:
    client = FakeClient()
    out = _run(["run", *GOAL_FLAGS, "--max-cycle-spend-micros", "500", "--creative-budget-id", "b1"], client)
    assert client.calls[0][1][0] == {
        "workspace_id": "w1", "content_program_id": "p1", "niche": "tea",
        "max_cycle_spend_micros": 500, "creative_budget_id": "b1",
    }
    assert out["goal"]["goal_id"] == "g1"


def test_run_reads_video_intent_file(tmp_path: Path) -> None:
    client = FakeClient()
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(SystemExit) as exc:
        _run(["run", *GOAL_FLAGS, "--video-intent-json", str(bad)], client)
    assert exc.value.code == 2
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"nonsense": 1}')
    with pytest.raises(SystemExit):
        _run(["run", *GOAL_FLAGS, "--video-intent-json", str(invalid)], client)
    with pytest.raises(SystemExit):
        _run(["run", *GOAL_FLAGS, "--video-intent-json", str(tmp_path / "missing.json")], client)
    assert client.calls == []


def test_approval_listing_and_show() -> None:
    client = FakeClient()
    assert _run(["approvals", "--status", "pending"], client)[0]["approval_id"] == "a1"
    assert _run(["approval", "show", "a1"], client)["subject_sha256"] == "d1"
    assert client.calls[0] == ("list_approvals", ("pending",), {})


def test_decide_reads_digest_then_decides() -> None:
    client = FakeClient()
    client.digest = "fresh"
    _run(["approval", "decide", "a1", "--reject", "--reason", "bad", "--reject-claim", "x", "--reject-claim", "y"], client)
    assert [c[0] for c in client.calls] == ["get_approval", "decide"]
    assert client.calls[1][2] == {
        "action": "reject", "reason": "bad", "subject_sha256": "fresh", "rejected_claim_ids": ["x", "y"],
    }
    client.calls.clear()
    _run(["approval", "decide", "a1", "--approve", "--reason", "ok"], client)
    assert client.calls[1][2]["action"] == "approve"


def test_decide_requires_one_of_approve_reject() -> None:
    with pytest.raises(SystemExit):
        _run(["approval", "decide", "a1", "--reason", "x"], FakeClient())
    with pytest.raises(SystemExit):
        _run(["approval", "decide", "a1", "--approve", "--reject", "--reason", "x"], FakeClient())


def test_stop_all_status_notifications_reviewer() -> None:
    client = FakeClient()
    assert _run(["stop-all", "--workspace-id", "w1", "--reason", "panic"], client)["stopped"]["goals_stopped"] == 1
    assert _run(["status", "--workspace-id", "w1"], client)["all_quiet"] is True
    assert _run(["notifications"], client) == []
    assert _run(["reviewer", "add", "Sam"], client)["name"] == "Sam"
    assert client.calls[0][1] == ("w1", "panic")
    assert client.calls[-1][-1] == {"may_spend": False, "may_publish": False}
    _run(["reviewer", "add", "Sam", "--may-spend", "--may-publish"], client)
    assert client.calls[-1][-1] == {"may_spend": True, "may_publish": True}
    assert _run(["reviewer", "list"], client) == [] == _run(["reviewer", "remove", "Sam"], client)
    assert client.calls[-1][:2] == ("remove_reviewer", ("Sam",))


def test_decide_conflict_is_a_plain_error(monkeypatch, capsys) -> None:
    fake = FakeClient()
    fake.error = BaseApiError(409, "The request changed since it was read.")
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.base_cli.BaseClient", lambda url, token: fake)
    with pytest.raises(SystemExit) as exc:
        cli.main(["base", "approval", "decide", "a1", "--approve", "--reason", "ok"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "409: The request changed since it was read." in err
    assert "Traceback" not in err


def test_unreachable_api_error_has_no_status_prefix(monkeypatch, capsys) -> None:
    fake = FakeClient()
    fake.error = BaseApiError(0, "Could not reach the Salience API at http://x.")
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.base_cli.BaseClient", lambda url, token: fake)
    with pytest.raises(SystemExit):
        cli.main(["base", "approval", "decide", "a1", "--approve", "--reason", "ok"])
    err = capsys.readouterr().err
    assert "0:" not in err and "Could not reach the Salience API" in err


def test_missing_token_is_a_plain_error(monkeypatch, capsys) -> None:
    monkeypatch.delenv("CONTROL_PLANE_TOKEN", raising=False)
    with pytest.raises(SystemExit) as exc:
        cli.main(["base", "status", "--workspace-id", "w1"])
    assert exc.value.code == 2
    assert "Set CONTROL_PLANE_TOKEN to the owner or reviewer token." in capsys.readouterr().err


def test_main_prints_json_and_uses_env_url(monkeypatch, capsys) -> None:
    seen: dict[str, str] = {}

    def make(url: str, token: str) -> FakeClient:
        seen.update(url=url, token=token)
        return FakeClient()

    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setenv("SALIENCE_CONTROL_URL", "http://example:9")
    monkeypatch.setattr("salience.base_cli.BaseClient", make)
    cli.main(["base", "status", "--workspace-id", "w1"])
    assert json.loads(capsys.readouterr().out)["all_quiet"] is True
    assert seen == {"url": "http://example:9", "token": "tok"}


def test_unreadable_reply_on_stop_all_is_a_plain_error(monkeypatch, capsys) -> None:
    class Html:
        status_code = 200
        text = "<html>proxy</html>"

        def json(self) -> Any:
            raise ValueError("Expecting value")

    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.sdk.base.httpx.request", lambda *a, **k: Html())
    with pytest.raises(SystemExit) as exc:
        cli.main(["base", "stop-all", "--workspace-id", "w1", "--reason", "panic"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "The API answered but the reply could not be read; check content base status." in err
    assert "200:" not in err


def test_lost_answer_on_run_is_a_plain_error(monkeypatch, capsys) -> None:
    import httpx

    def timeout(*a: Any, **k: Any) -> None:
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.sdk.base.httpx.request", timeout)
    with pytest.raises(SystemExit):
        cli.main(["base", "run", *GOAL_FLAGS])
    err = capsys.readouterr().err
    assert "Traceback" not in err and "the request may have been applied" in err and "0:" not in err


def test_goal_cycles_prints_no_timeline(monkeypatch, capsys) -> None:
    class Reply:
        status_code = 200

        def json(self) -> Any:
            return [{"cycle_id": "c1", "goal_id": "g1", "state": "completed", "stage": "creative",
                     "pending_approval_id": None, "outputs": {"research_job_id": "j1"}}]

    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.sdk.base.httpx.request", lambda *a, **k: Reply())
    cli.main(["base", "goal", "cycles", "g1"])
    (item,) = json.loads(capsys.readouterr().out)
    assert "timeline" not in item and item["outputs"] == {"research_job_id": "j1"}


# Titles and subjects are outside text: an escape sequence in one could rewrite the terminal it is shown in, and a
# direction override could make it read as something else.
COUNTS = {
    "outcome": "kept", "found": 7, "about": 5, "not_about": 1, "unchecked": 1, "not_considered": 0,
}
HOSTILE_DETAIL = {
    "stage": "evidence_gate",
    "state": "running",
    **COUNTS,
    "topic_meaning": "Running AI models\non devices.\x00",
    "judge_id": "test-judge\x07",
    "left_out": [
        {
            "title": "\x1b[2J\x1b[31mThe new\r\nhiring edge\x9b1m",
            "source_uri": "https://news.example/hiring",
            "verdict": "not_about",
            "subject": "job\tskills \u202eslliks\u2069\u2028",
        },
        {"title": "Caf\u00e9 \u2014 na\u00efve \u65e5\u672c \U0001f469\u200d\U0001f33e", "source_uri": "https://b.example/",
         "verdict": "unchecked", "subject": ""},
    ],
}
SHOWN_DETAIL = {
    "stage": "evidence_gate",
    "state": "running",
    **COUNTS,
    "topic_meaning": "Running AI models on devices.",
    "judge_id": "test-judge",
    "left_out": [
        {
            "title": "[2J[31mThe new hiring edge1m",
            "source_uri": "https://news.example/hiring",
            "verdict": "not_about",
            "subject": "job skills slliks",
        },
        {"title": "Caf\u00e9 \u2014 na\u00efve \u65e5\u672c \U0001f469\u200d\U0001f33e", "source_uri": "https://b.example/",
         "verdict": "unchecked", "subject": ""},
    ],
}
LEFT_OUT_LINE = (
    "Research finished. It used 5 of the 7 sources it found: 1 was about something else and 1 could not be checked."
)


def _client_with_left_out_sources() -> FakeClient:
    client = FakeClient()
    client.timeline = [
        views.TimelineEntry(at="t0", kind="cycle_started", summary="It was started."),
        views.TimelineEntry(at="t1", kind="stage_finished", summary=LEFT_OUT_LINE, detail=HOSTILE_DETAIL),
    ]
    return client


@pytest.mark.parametrize("sub", ["start", "show", "resume", "end"])
def test_cycle_shows_what_was_left_out_under_its_line(sub: str) -> None:
    out = _run(["cycle", sub, "g1" if sub == "start" else "c1"], _client_with_left_out_sources())
    first, second = out["timeline"]
    assert first["detail"] == {}
    assert second["summary"] == LEFT_OUT_LINE
    assert second["detail"] == SHOWN_DETAIL


def test_one_off_run_shows_what_was_left_out_under_its_line() -> None:
    out = _run(["run", *GOAL_FLAGS], _client_with_left_out_sources())
    assert out["cycle"]["timeline"][1]["detail"] == SHOWN_DETAIL


def test_printed_timeline_has_no_control_characters_even_once_decoded(monkeypatch, capsys) -> None:
    # A reader such as `jq -r` decodes the JSON escapes before the terminal sees them.
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    monkeypatch.setattr("salience.base_cli.BaseClient", lambda url, token: _client_with_left_out_sources())
    cli.main(["base", "cycle", "show", "c1"])
    detail = json.loads(capsys.readouterr().out)["timeline"][1]["detail"]
    shown = [detail["topic_meaning"], detail["judge_id"], *(v for source in detail["left_out"] for v in source.values())]
    assert "job skills slliks" in shown
    assert [c for text in shown for c in text if unicodedata.category(c) in ("Cc", "Zl", "Zp")] == []


@pytest.mark.parametrize(
    "detail",
    [
        {"decided_by": "owner", "kept": ["claim 1"], "spent_micros": 5},
        {"left_out": None, "topic_meaning": 3},
        {"left_out": ["odd", 1, None], "judge_id": None},
    ],
    ids=["another-line", "not-a-list", "odd-entries"],
)
def test_other_timeline_detail_is_shown_as_it_is(detail: dict[str, Any]) -> None:
    client = FakeClient()
    client.timeline = [views.TimelineEntry(at="t", kind="held", summary="Held.", detail=detail)]
    assert _run(["cycle", "show", "c1"], client)["timeline"][0]["detail"] == detail


PUBLISH = {
    "publisher_account_id": "00000000-0000-4000-8000-000000000004",
    "budget_id": "00000000-0000-4000-8000-000000000005",
}


@pytest.mark.parametrize("command", [["goal", "create"], ["run"]])
def test_publish_person_gates_and_ttl_reach_the_spec(tmp_path: Path, command: list[str]) -> None:
    from salience.base.contracts import PublishTarget

    target = tmp_path / "publish.json"
    target.write_text(json.dumps({**PUBLISH, "sandbox": False}))
    client = FakeClient()
    _run([
        *command, *GOAL_FLAGS, "--mode", "sandbox_publish", "--publish-json", str(target),
        "--person-gate", "publish", "--person-gate", "evidence", "--approval-ttl-seconds", "3600",
    ], client)
    spec = client.calls[0][1][0]
    assert spec["publish"] == PublishTarget(**PUBLISH, sandbox=False).model_dump(mode="json")
    assert spec["overrides"] == {"publish": "person", "evidence": "person"}
    assert spec["approval_ttl_seconds"] == 3600
    json.dumps(spec)


@pytest.mark.parametrize("command", [["goal", "create"], ["run"]])
def test_bad_publish_file_or_gate_is_refused_before_any_call(tmp_path: Path, command: list[str]) -> None:
    client = FakeClient()
    unknown = tmp_path / "unknown.json"
    unknown.write_text(json.dumps({**PUBLISH, "bogus": 1}))
    not_uuid = tmp_path / "not-uuid.json"
    not_uuid.write_text(json.dumps({**PUBLISH, "budget_id": "b1"}))
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    for path in (unknown, not_uuid, broken, tmp_path / "missing.json"):
        with pytest.raises(SystemExit) as exc:
            _run([*command, *GOAL_FLAGS, "--publish-json", str(path)], client)
        assert exc.value.code == 2
    with pytest.raises(SystemExit):
        _run([*command, *GOAL_FLAGS, "--person-gate", "everything"], client)
    with pytest.raises(SystemExit):
        _run([*command, *GOAL_FLAGS, "--approval-ttl-seconds", "soon"], client)
    assert client.calls == []


def test_bad_publish_file_says_what_is_wrong(tmp_path: Path, monkeypatch, capsys) -> None:
    unknown = tmp_path / "unknown.json"
    unknown.write_text(json.dumps({**PUBLISH, "bogus": 1}))
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    with pytest.raises(SystemExit):
        cli.main(["base", "run", *GOAL_FLAGS, "--publish-json", str(unknown)])
    err = capsys.readouterr().err
    assert "cannot use publish JSON" in err and "bogus" in err and "Traceback" not in err


def test_the_words_of_a_line_are_confirmed_after_they_and_all_against_them_were_shown(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient()
    objects = (
        "Line 2 cannot be said as it was changed. It has the number 9. If you answer for these very words, confirm "
        "them: “content base video confirm-words VIDEO 2”."
    )
    lines = [{"number": 1, "line_id": "line-1", "text": "One."}, {"number": 2, "line_id": "x", "text": "Nine."}]
    video = SimpleNamespace(production_id="v1", revision=4, lines=lines, doing=objects)
    sent: list[Any] = []
    client.get_video = lambda production_id: video  # type: ignore[attr-defined]
    client.change_video = lambda production_id, **what: sent.append((production_id, what))  # type: ignore[attr-defined]

    def refused(*more: str, answer: str = "") -> str:
        monkeypatch.setattr("sys.stdin", StringIO(answer))
        with pytest.raises(SystemExit):
            _run(["video", "confirm-words", "v1", *more], client)
        return capsys.readouterr().err

    for answer in ("", "n\n"):
        shown = refused("2", answer=answer)
        assert "“Nine.”" in shown and objects in shown and "nothing was confirmed" in shown
    assert "nothing is said against line 1 just now" in refused("1", "--yes")
    assert "nothing is said against line 1 just now" in refused("2", "1", "--yes")
    assert "this video has no line 3" in refused("3", "--yes")
    assert sent == []
    monkeypatch.setattr("sys.stdin", StringIO("y\n"))
    _run(["video", "confirm-words", "v1", "2"], client)
    _run(["video", "confirm-words", "v1", "2", "--yes"], client)
    assert "“Nine.”" in capsys.readouterr().err
    (production_id, what), again = sent
    (change,) = what["changes"]
    assert again == (production_id, what) and (production_id, what["expected_revision"]) == ("v1", 4)
    assert (change.line_id, change.text, change.objection) == ("x", "Nine.", objects)


def test_without_a_number_all_lines_are_confirmed_together_after_one_yes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient()
    held = {
        number: f"Line {number} cannot be said as it was changed. It has the number {number}. If you answer for these "
        f"very words, confirm them: “content base video confirm-words VIDEO {number}”."
        for number in (1, 3)
    }
    lines = [{"number": number, "line_id": f"line-{number}", "text": f"Text {number}."} for number in (1, 2, 3)]
    video = SimpleNamespace(production_id="v1", revision=4, lines=lines, doing=" ".join(held.values()))
    sent: list[Any] = []
    client.get_video = lambda production_id: video  # type: ignore[attr-defined]
    client.change_video = lambda production_id, **what: sent.append(what["changes"])  # type: ignore[attr-defined]
    monkeypatch.setattr("sys.stdin", StringIO("y\n"))
    _run(["video", "confirm-words", "v1"], client)
    shown = capsys.readouterr().err
    assert all(says in shown for says in held.values()) and shown.count("[y/N]") == 1 and "Text 2." not in shown
    _run(["video", "confirm-words", "v1", "3", "3", "--yes"], client)
    assert [[(one.line_id, one.objection) for one in changes] for changes in sent] == [
        [("line-1", held[1]), ("line-3", held[3])],
        [("line-3", held[3])],
    ]
    video.doing = "The plan of the video is ready."
    with pytest.raises(SystemExit):
        _run(["video", "confirm-words", "v1", "--yes"], client)
    assert "nothing is said against any line just now" in capsys.readouterr().err


def test_a_finished_video_is_taken_as_it_is_with_a_reason(capsys: pytest.CaptureFixture[str]) -> None:
    client = FakeClient()
    file = SimpleNamespace(file_sha256="a" * 64, is_current=True, is_ready=False, why_not="Shot 1 is not seen.")
    video = SimpleNamespace(production_id="v1", revision=4, file=file)
    sent: list[Any] = []
    client.get_video = lambda production_id: video  # type: ignore[attr-defined]
    client.change_video = lambda production_id, **what: sent.append(what)  # type: ignore[attr-defined]
    _run(["video", "accept", "v1", "--reason", "I see it."], client)
    (what,) = sent
    (change,) = what["changes"]
    assert (what["expected_revision"], change.file_sha256, change.reason) == (4, "a" * 64, "I see it.")
    assert "Shot 1 is not seen." in capsys.readouterr().err  # what is taken on oneself is shown
    for changes, says in (
        ({"is_ready": True}, "passed its checks"),
        ({"is_current": False}, "was changed after this file was made"),
    ):
        video.file = SimpleNamespace(**vars(file) | changes)
        with pytest.raises(SystemExit):
            _run(["video", "accept", "v1", "--reason", "I see it."], client)
        assert says in capsys.readouterr().err
    video.file = None
    with pytest.raises(SystemExit):
        _run(["video", "accept", "v1", "--reason", "I see it."], client)
    assert "no finished file yet" in capsys.readouterr().err and len(sent) == 1


def test_a_file_that_is_not_there_is_named(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "tok")
    gone = tmp_path / "gone.json"
    with pytest.raises(SystemExit):
        cli.main(["base", "run", *GOAL_FLAGS, "--publish-json", str(gone)])
    err = capsys.readouterr().err
    assert f"cannot use publish JSON: {gone}: No such file or directory" in err and "Errno" not in err


def test_a_text_is_typed_or_read_from_a_file(tmp_path: Path) -> None:
    client = FakeClient()
    _run(["post-text", "One.", "Two.", "--to", "mastodon", "--to", "bluesky", "--who-can-see", "everyone"], client)
    more = {"at": None, "time_zone": None, "who_can_see": "everyone", "language": "en", "made_with_ai": False}
    assert client.calls == [("post_text", (["One.", "Two."], ["mastodon", "bluesky"]), more)]
    file = tmp_path / "thread.txt"
    file.write_text("One.\nStill one -- and --- here.\n---\n\nTwo.\n--- \nThree.\n")
    _run(["post-text", "--file", str(file), "--to", "own-page", "--made-with-ai"], client)
    name, (parts, places), given = client.calls[1]
    assert parts == ["One.\nStill one -- and --- here.", "Two.", "Three."] and places == ["own-page"]
    assert given["made_with_ai"] is True


@pytest.mark.parametrize("words", [[], ["One.", "--file", "nowhere.txt"], ["--file", "nowhere.txt"]])
def test_a_text_without_words_is_not_ordered(words: list[str]) -> None:
    client = FakeClient()
    with pytest.raises(SystemExit):
        _run(["post-text", *words, "--to", "own-page"], client)
    assert client.calls == []


def test_a_text_is_written_from_checked_facts() -> None:
    client = FakeClient()
    _run(["write", "Why bees dance", "--posts", "4", "--to", "bluesky", "--to", "own-page", "--post-at", "18:00", "--time-zone", "Europe/Berlin"], client)
    ((name, args, more),) = client.calls
    assert (name, args) == ("start_text", ("Why bees dance",))
    assert (more["posts"], more["places"], more["post_at"], more["characters"], more["every"]) == (4, ["bluesky", "own-page"], "18:00", 500, None)
    _run(["idea", "make", "one", "--as-text", "--posts", "3"], client)
    assert (client.calls[1][0], client.calls[1][2]["as_text"], client.calls[1][2]["posts"]) == ("make_idea", True, 3)


def test_slides_are_ordered_in_a_few_words() -> None:
    client = FakeClient()
    _run(["slides", "Why bees dance", "--to", "own-page"], client)
    ((name, args, more),) = client.calls
    assert (name, args, more["slides"], more["places"], more["every"]) == ("start_slides", ("Why bees dance",), 7, ["own-page"], None)
    with pytest.raises(SystemExit):
        _run(["slides", "Why bees dance", "--post-at", "18:00"], client)
    assert len(client.calls) == 1


def test_the_slides_are_saved_in_a_folder_to_look_at_them(tmp_path: Path) -> None:
    class Drawn(FakeClient):
        slides = [{"sha256": "a" * 64, "says": "Cover"}, {"sha256": "b" * 64, "says": "Sources"}]

        def get_video(self, production_id):
            return views.VideoView(production_id=production_id, revision=1, topic="Bees", headline="Bees", seconds=30, slides=self.slides)

        def fetch_video_file(self, production_id, sha256, into):
            into.write_text(sha256)

    out = _run(["video", "slides", "p1", "--to", str(tmp_path / "deck")], Drawn())
    assert [(tmp_path / "deck" / f"slide-{n}.jpg").read_text() for n in (1, 2)] == ["a" * 64, "b" * 64]
    assert "Cover" in str(out)
    with pytest.raises(SystemExit):  # nothing that is there is replaced
        _run(["video", "slides", "p1", "--to", str(tmp_path / "deck")], Drawn())
    client = Drawn()
    client.slides = []
    with pytest.raises(SystemExit):
        _run(["video", "slides", "p1", "--to", str(tmp_path / "none")], client)
    assert not (tmp_path / "none").exists()


def test_when_and_for_whom_need_a_place() -> None:
    client = FakeClient()
    with pytest.raises(SystemExit):
        _run(["write", "Why bees dance", "--post-at", "18:00"], client)
    assert client.calls == []


def test_a_channel_is_begun_and_changed_with_what_was_said_only() -> None:
    client = FakeClient()
    _run(["channel", "start", "Beekeeping", "--to", "bluesky", "--form", "post", "--post-at", "08:00", "--post-at", "18:00", "--time-zone", "Europe/Berlin"], client)
    _run(["channel", "start", "Beekeeping", "--to", "own-page"], client)
    _run(["channel", "change", "g", "--no-times", "--about", "Bees"], client)
    (first, second, third) = client.calls
    assert (first[0], first[1]) == ("start_channel", ("Beekeeping", ["bluesky"]))
    assert (first[2]["forms"], first[2]["times"], first[2]["every"]) == (["post"], ["08:00", "18:00"], "1d")
    assert "forms" not in second[2] and "posts" not in second[2]
    assert third == ("change_channel", ("g",), {"times": [], "about": "Bees"})
    for wrong in (["channel", "change", "g"], ["channel", "change", "g", "--no-times", "--post-at", "08:00"]):
        with pytest.raises(SystemExit):
            _run(wrong, client)
    _run(["report", "--days", "3"], client)
    assert client.calls[3][0] == "report" and client.calls[3][2]["days"] == 3
