"""The one command that checks a change: quiet when all is well, short when not."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "scripts/check.sh"


def python_that(tmp_path: Path, does: str) -> Path:
    """A stand-in for Python that writes down how it was called."""
    path = tmp_path / "python"
    path.write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/calls"\n{does}\n')
    path.chmod(0o755)
    return path


def check(tmp_path: Path, does: str, *files: str) -> subprocess.CompletedProcess[str]:
    environment = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "PYTHON_BIN": str(python_that(tmp_path, does))}
    return subprocess.run(["/bin/bash", str(CHECK), *files], cwd=ROOT, text=True, capture_output=True, env=environment)


def test_it_runs_the_named_files_with_the_import_rule_and_says_one_line(tmp_path: Path) -> None:
    result = check(tmp_path, "exit 0", "tests/unit/test_check_script.py")
    assert result.returncode == 0 and result.stdout.startswith("ok: 2 test files") and result.stdout.count("\n") == 1
    tests = (tmp_path / "calls").read_text().splitlines()[0]
    assert tests.endswith("tests/unit/test_import_directions.py tests/unit/test_check_script.py") and "pytest" in tests


def test_what_fails_is_shown_and_it_ends_badly(tmp_path: Path) -> None:
    result = check(tmp_path, 'echo "one test failed"; exit 1', "tests/unit/test_check_script.py")
    assert result.returncode == 1 and "FAILED: tests" in result.stdout and "one test failed" in result.stdout
    assert "ok:" not in result.stdout


def test_a_file_that_is_not_there_is_said_before_anything_runs(tmp_path: Path) -> None:
    result = check(tmp_path, "exit 0", "tests/unit/test_no_such.py")
    assert result.returncode == 2 and "no such test file" in result.stderr and not (tmp_path / "calls").exists()
