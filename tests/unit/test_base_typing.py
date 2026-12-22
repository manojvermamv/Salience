from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_base_package_is_strictly_typed() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "src/salience/base",
            "src/salience/api/routes/base.py",
            "src/salience/sdk/base.py",
            "src/salience/base_cli.py",
            "src/salience/intelligence/checked_brief.py",
            "src/salience/research/relevance.py",
            "src/salience/research/claim_judge.py",
            "src/salience/research/naming.py",
            "src/salience/research/reserve.py",
            "src/salience/research/reserve_marks.py",
            "src/salience/programs.py",
            "src/salience/studio",
            "src/salience/posting",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
