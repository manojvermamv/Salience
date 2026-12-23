"""The API keeps no log of visitors: its access log would hold their addresses and those of pages meant for few."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = "salience.api."


def _starting_the_api() -> list[Path]:
    """Every file here that starts the API, so that a new one cannot be forgotten."""
    files = [*ROOT.glob("compose*.yaml"), *(ROOT / "deployment").rglob("*.y*ml"), *(ROOT / "scripts").rglob("*.sh")]
    return sorted(file for file in files if "uvicorn" in (text := file.read_text()) and APP in text)


def test_the_files_that_start_the_api_are_found() -> None:
    assert {str(file.relative_to(ROOT)) for file in _starting_the_api()} >= {
        "compose.yaml", "compose.p0.yaml", "deployment/v4/compose.single-host.yaml", "scripts/dev-local-stack.sh",
    }


@pytest.mark.parametrize("file", _starting_the_api(), ids=lambda file: file.name)
def test_the_api_is_started_without_an_access_log(file: Path) -> None:
    text = file.read_text()
    starts = text.count(APP)
    assert starts == 1, "look at each start by itself"
    after = text[text.index(APP) :]
    # A command in these files is over before the next setting, program or comment begins.
    command = min((after.find(end) for end in ("environment:", "wait_for", "\n\n") if end in after), default=len(after))
    assert "--no-access-log" in after[:command]
