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
        env={"PATH": str(tmp_path), "SALIENCE_EFFECTS_ENABLED": "true", "SALIENCE_DEPLOYMENT_MODE": "production"},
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
