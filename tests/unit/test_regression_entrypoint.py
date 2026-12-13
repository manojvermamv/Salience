from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/verify-non-live.sh"


@pytest.mark.parametrize("missing", ["ffmpeg", "ffprobe", None])
def test_non_live_command_preflights_tools_and_excludes_live(tmp_path, missing):
    for tool in ("ffmpeg", "ffprobe", "python"):
        if tool == missing:
            continue
        executable = tmp_path / tool
        executable.write_text('#!/bin/sh\necho "' + tool + ' $* $SALIENCE_DEPLOYMENT_MODE $SALIENCE_EFFECTS_ENABLED"\n')
        executable.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", str(RUNNER)], cwd=ROOT, text=True, capture_output=True,
        env={"PATH": str(tmp_path), "TEST_DATABASE_URL": "test", "TEST_TEMPORAL_TARGET": "test", "SALIENCE_EFFECTS_ENABLED": "true", "SALIENCE_DEPLOYMENT_MODE": "production"},
    )
    if missing:
        assert result.returncode != 0
        assert missing in result.stderr
        assert "pytest" not in result.stdout
    else:
        assert result.returncode == 0, result.stderr
        assert "--ignore=tests/live" in result.stdout
        assert "-m not live" in result.stdout
        assert result.stdout.strip().endswith("fixture false")
        assert "tests/unit" not in result.stdout


def test_runner_owns_unique_project_and_cleans_even_on_failure(tmp_path):
    for tool, body in {
        "ffmpeg": "exit 0", "ffprobe": "exit 0",
        "python": 'if [ "$1" = -c ]; then printf "%032d\\n" 1; else echo "$COMPOSE_PROJECT_NAME"; exit 7; fi',
        "docker": 'echo "$*"',
    }.items():
        path = tmp_path / tool
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", str(RUNNER)], text=True, capture_output=True,
        env={"PATH": str(tmp_path), "COMPOSE_PROJECT_NAME": "shared"},
    )
    assert result.returncode == 7
    project, cleanup = result.stdout.splitlines()
    assert project.startswith("salience-tests-")
    assert cleanup == f"compose --project-name {project} down --volumes"
