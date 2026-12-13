from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

from salience import cli
from salience.creative.project_planner import draft_project
from salience.creative.project_store import Project, revision_digest


FIXTURES = Path(__file__).parents[1] / "fixtures" / "editable_plans"
_CONTEXT_FIELDS = (
    "brief_id", "brief_version", "target_profile_key", "target_profile_version", "format", "video_intent",
)


def _inputs(tmp_path: Path, fixture: str = "seed-short.json"):
    plan = json.loads((FIXTURES / fixture).read_bytes())
    brief = {key: plan[key] for key in _CONTEXT_FIELDS}
    brief["brief_text"] = "Draft the production plan for this fixture."
    brief_path = tmp_path / "brief.json"
    brief_path.write_text(json.dumps(brief), encoding="utf-8")
    return brief_path, brief, plan


def _planner(tmp_path: Path, body: str):
    executable = tmp_path / "planner"
    executable.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    executable.chmod(0o700)
    return executable, sha256(executable.read_bytes()).hexdigest()


@pytest.mark.parametrize("fixture", ["seed-short.json", "library-audio.json"])
def test_draft_cli_initializes_a_revision_and_returns_input_digests(tmp_path, monkeypatch, capsys, fixture):
    brief_path, brief, draft = _inputs(tmp_path, fixture)
    context = {key: brief[key] for key in _CONTEXT_FIELDS}
    context["video_intent"] = context["video_intent"] | {"contract_version": "VideoIntent@v1"}
    monkeypatch.setenv("SALIENCE_TEST_PARENT_SECRET", "unrelated")
    executable, planner_digest = _planner(tmp_path, f"""
import json
import os
from pathlib import Path
import sys
request = json.loads(Path(sys.argv[1]).read_bytes())
prompt = json.loads(request["prompt"])
assert "SALIENCE_TEST_PARENT_SECRET" not in os.environ
assert request["capability"] == "creative.plan.editable"
assert request["output_schema"] == prompt["output_schema"]
assert prompt["pinned_context"] == {context!r}
assert request["output_schema"]["properties"]["video_intent"] == {{"const": {context["video_intent"]!r}}}
assert prompt["brief_text"] == {brief["brief_text"]!r}
Path(sys.argv[2]).write_text({json.dumps(draft)!r})
""")
    project = Project(tmp_path / "project")

    cli.main([
        "creative", "project", "--directory", str(project.root), "draft", "--brief", str(brief_path),
        "--planner-executable", str(executable), "--planner-sha256", planner_digest,
    ])
    receipt = json.loads(capsys.readouterr().out)

    manifest = project.show()
    assert receipt["status"] == "initialized"
    assert receipt["revision"] == manifest["revision"] == 1
    assert receipt["revision_sha256"] == revision_digest(manifest)
    assert receipt["brief_sha256"] == sha256(brief_path.read_bytes()).hexdigest()
    assert receipt["planner_sha256"] == planner_digest
    assert receipt["plan_sha256"] == sha256((project.root / "plan.json").read_bytes()).hexdigest()
    assert project.editable_plan(manifest).narrative == draft["narrative"]


@pytest.mark.parametrize("failure", ["invalid_json", "duplicate_key", "mismatch", "authority", "oversized", "symlink"])
def test_rejects_invalid_planner_response_before_initializing(tmp_path, failure):
    brief_path, _, draft = _inputs(tmp_path)
    match = "planner output"
    if failure == "invalid_json":
        payload = "{"
    elif failure == "duplicate_key":
        payload = '{"brief_id":"duplicate",' + json.dumps(draft)[1:]
    elif failure == "mismatch":
        draft["brief_version"] += 1
        payload = json.dumps(draft)
        match = "pinned brief context"
    elif failure == "authority":
        draft["approval"] = "self-approved"
        payload = json.dumps(draft)
    else:
        payload = json.dumps(draft)
    write_output = f"Path(sys.argv[2]).write_text({payload!r})"
    if failure == "oversized":
        write_output = 'Path(sys.argv[2]).write_text(" " * (1024 * 1024 + 1))'
    elif failure == "symlink":
        target = tmp_path / "response.json"
        target.write_text(payload, encoding="utf-8")
        write_output = f"Path(sys.argv[2]).symlink_to({str(target)!r})"
    executable, planner_digest = _planner(tmp_path, f"from pathlib import Path\nimport sys\n{write_output}\n")
    project = Project(tmp_path / "project")

    with pytest.raises(ValueError, match=match):
        draft_project(project, brief_path, executable=executable, executable_sha256=planner_digest)
    assert not project.root.exists()


def test_digest_mismatch_rejects_the_planner_before_executing(tmp_path):
    brief_path, _, _ = _inputs(tmp_path)
    marker = tmp_path / "invoked"
    executable, _ = _planner(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    project = Project(tmp_path / "project")

    with pytest.raises(ValueError, match="digest mismatch"):
        draft_project(project, brief_path, executable=executable, executable_sha256="0" * 64)
    assert not marker.exists()
    assert not project.root.exists()


def test_planner_timeout_leaves_project_uninitialized(tmp_path):
    brief_path, _, _ = _inputs(tmp_path)
    executable, planner_digest = _planner(tmp_path, "import time\ntime.sleep(10)\n")
    project = Project(tmp_path / "project")

    with pytest.raises(ValueError, match="timed out"):
        draft_project(project, brief_path, executable=executable, executable_sha256=planner_digest, timeout_seconds=1)
    assert not project.root.exists()


def test_draft_cli_refuses_to_run_planner_for_initialized_project(tmp_path, capsys):
    brief_path, _, _ = _inputs(tmp_path)
    project = Project(tmp_path / "project")
    manifest = project.init(FIXTURES / "seed-short.json")
    marker = tmp_path / "invoked"
    executable, planner_digest = _planner(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")

    with pytest.raises(SystemExit) as result:
        cli.main([
            "creative", "project", "--directory", str(project.root), "draft", "--brief", str(brief_path),
            "--planner-executable", str(executable), "--planner-sha256", planner_digest,
        ])
    assert result.value.code == 2
    assert "already initialized" in capsys.readouterr().err
    assert not marker.exists()
    assert project.show() == manifest
