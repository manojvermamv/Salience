"""A plain `pytest` starts nothing by itself: Docker comes only when it is asked for."""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"


def session_start() -> Any:
    spec = importlib.util.spec_from_file_location("the_conftest", CONFTEST)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.pytest_sessionstart


def test_without_being_asked_no_docker_is_started(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*args: Any, **more: Any) -> None:
        raise AssertionError(f"started {args[0]}")

    monkeypatch.setattr(subprocess, "run", never)
    for name in ("TEST_DATABASE_URL", "TEST_TEMPORAL_TARGET", "TEST_WITH_DOCKER"):
        monkeypatch.delenv(name, raising=False)
    session_start()()
    assert (os.environ["TEST_DATABASE_URL"], os.environ["TEST_TEMPORAL_TARGET"]) == ("none", "none")


def test_docker_is_started_when_it_is_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []

    def stop_here(command: list[str], **more: Any) -> None:
        started.append(command)
        raise RuntimeError("far enough")

    monkeypatch.setattr(subprocess, "run", stop_here)
    for name in ("TEST_DATABASE_URL", "TEST_TEMPORAL_TARGET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TEST_WITH_DOCKER", "1")
    with pytest.raises(RuntimeError, match="far enough"):
        session_start()()
    assert started == [["docker", "compose", "up", "-d", "postgres", "temporal"]]


def test_given_addresses_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://somewhere")
    monkeypatch.setenv("TEST_TEMPORAL_TARGET", "somewhere:7233")
    session_start()()
    assert os.environ["TEST_DATABASE_URL"] == "postgresql://somewhere"
