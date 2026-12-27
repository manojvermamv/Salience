"""Only what was written for a person reaches one. Every other error is one plain sentence, and no secret is logged."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
from pydantic import BaseModel, ValidationError
from temporalio.api.failure.v1 import Failure
from temporalio.converter import DataConverter
from temporalio.exceptions import ActivityError, ApplicationError, RetryState

from salience.research.contracts import FeedsUnreachable, NetworkScopeDenied
from salience.told import ForAPerson, NotAllowed, Refused, stopped, words_of
from salience.workflows import intelligence
from salience.workflows.intelligence import PlainFailures
from salience.workflows.intelligence_outcome import _failure_code, _failure_reason

SECRET = "sk-ABCDEF123456"
STOPPED = re.compile(r"The research step stopped with an error\. It is in the log at \d\d:\d\d\.")


class _Model(BaseModel):
    quote: str


def _raised(make: Any) -> Exception:
    try:
        make()
    except Exception as error:
        return error
    raise AssertionError


def _wrapped() -> None:
    try:
        raise OSError(13, "Permission denied", "/Users/anna/x")
    except OSError as error:
        raise RuntimeError(f"The program /Users/anna/judge said: key {SECRET} is wrong") from error


FOREIGN = [
    _raised(lambda: _Model.model_validate({"a": SECRET})),
    _raised(lambda: json.loads("x")),
    _raised(lambda: int(f"x{SECRET}")),
    _raised(lambda: None.get),  # type: ignore[attr-defined]
    _raised(lambda: b"\xff".decode()),
    _raised(_wrapped),
    KeyError(SECRET),
    PermissionError(13, "Permission denied", "/Users/anna/x"),
    NetworkScopeDenied(f"research URL is outside: https://x.example/{SECRET}"),
    AssertionError(),
]


async def _handed_over(error: Exception, monkeypatch: pytest.MonkeyPatch, name: str = "fetch") -> ActivityError:
    """What a workflow gets of an error that one of its activities raised."""

    class Raises:
        async def execute_activity(self, _: Any) -> object:
            raise error

    info = SimpleNamespace(activity_type=f"salience.intelligence.{name}")
    monkeypatch.setattr(intelligence.activity, "info", lambda: info)
    around = PlainFailures().intercept_activity(Raises())  # type: ignore[arg-type]
    converter, failure = DataConverter.default, Failure()
    with pytest.raises(ApplicationError) as told:
        await around.execute_activity(None)  # type: ignore[arg-type]
    converter.failure_converter.to_failure(told.value, converter.payload_converter, failure)
    given = ActivityError(
        "Activity task failed", scheduled_event_id=1, started_event_id=2, identity="w", activity_type="a",
        activity_id="1", retry_state=RetryState.MAXIMUM_ATTEMPTS_REACHED,
    )
    given.__cause__ = converter.failure_converter.from_failure(failure, converter.payload_converter)
    return given


@pytest.mark.asyncio
@pytest.mark.parametrize("error", FOREIGN, ids=lambda error: type(error).__name__)
async def test_an_error_that_is_not_ours_is_one_plain_sentence(
    error: Exception, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    given = await _handed_over(error, monkeypatch)
    assert STOPPED.fullmatch(_failure_reason(given))
    # The log has the kind and the place, and none of the words.
    assert type(error).__name__ in caplog.text and "fetch" in caplog.text
    assert SECRET not in caplog.text and "/Users/anna" not in caplog.text
    # Which failures are not tried again goes by the kind.
    assert isinstance(given.__cause__, ApplicationError) and given.__cause__.type == type(error).__name__


def test_the_log_names_the_place(caplog: pytest.LogCaptureFixture) -> None:
    stopped("research", FOREIGN[5], logging.getLogger("salience.x"))
    assert "RuntimeError at test_told.py:" in caplog.text and "PermissionError at test_told.py:" in caplog.text


@pytest.mark.asyncio
async def test_our_own_words_go_through_with_their_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    ours = FeedsUnreachable("The news source feeds.example could not be reached.")
    around = RuntimeError(SECRET)
    around.__cause__ = ours
    for error in (ours, around):
        given = await _handed_over(error, monkeypatch)
        assert _failure_reason(given) == "The news source feeds.example could not be reached."
        assert _failure_code(given) == "feeds_unreachable"


@pytest.mark.asyncio
async def test_a_time_that_ran_out_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    late = RuntimeError(SECRET)
    late.__cause__ = TimeoutError()
    for error in (TimeoutError(), late):
        assert _failure_reason(await _handed_over(error, monkeypatch)) == "it took too long"


def test_an_error_that_came_past_the_worker_says_nothing_of_its_own() -> None:
    given = ActivityError(
        "Activity task failed", scheduled_event_id=1, started_event_id=2, identity="w", activity_type="a",
        activity_id="1", retry_state=RetryState.MAXIMUM_ATTEMPTS_REACHED,
    )
    given.__cause__ = ApplicationError(SECRET, type="UniqueViolation")
    assert _failure_reason(given) == "The research step stopped with an error. It is in the worker's log."


@pytest.mark.asyncio
async def test_other_activities_fail_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    class Raises:
        async def execute_activity(self, _: Any) -> object:
            raise ValueError("as before")

    monkeypatch.setattr(intelligence.activity, "info", lambda: SimpleNamespace(activity_type="salience.creative.x"))
    with pytest.raises(ValueError, match="as before"):
        await PlainFailures().intercept_activity(Raises()).execute_activity(None)  # type: ignore[arg-type]


def test_what_is_ours_is_marked() -> None:
    assert words_of(Refused("Say why.")) == "Say why." and isinstance(Refused(""), ValueError)
    assert words_of(NotAllowed("Only the owner can do this.")) and isinstance(NotAllowed(""), PermissionError)
    assert words_of(ValueError("x")) is None and issubclass(FeedsUnreachable, ForAPerson)
    assert isinstance(FOREIGN[0], ValidationError) and words_of(FOREIGN[0]) is None
    assert asyncio.iscoroutinefunction(PlainFailures) is False


def _while_handling() -> None:
    try:
        raise Refused("This was refused.")
    except Refused:
        raise RuntimeError(SECRET)  # noqa: B904 - what this is about


def _because_of() -> None:
    try:
        raise Refused("This was refused.")
    except Refused as error:
        raise RuntimeError(SECRET) from error


def test_only_what_an_error_came_from_speaks_for_it() -> None:
    assert words_of(_raised(_while_handling)) is None and words_of(_raised(_because_of)) == "This was refused."


def _to(url: str) -> httpx.ConnectError:
    return httpx.ConnectError(f"[Errno 8] {SECRET}", request=httpx.Request("GET", url))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "what"),
    [
        (_to(f"https://name:{SECRET}@feeds.example/{SECRET}?key={SECRET}"), "feeds.example"),
        (httpx.ConnectError(SECRET), "something that it needs"),
        (psycopg.OperationalError(f"connection to 10.0.0.5 failed: {SECRET}"), "the database"),
        (ConnectionRefusedError(61, SECRET), "something that it needs"),
        (socket.gaierror(8, SECRET), "something that it needs"),
    ],
)
async def test_a_step_that_could_not_reach_something_says_so(
    error: Exception, what: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    said = _failure_reason(await _handed_over(error, monkeypatch))
    assert re.fullmatch(rf"The research step could not reach {what}\. The log has more at \d\d:\d\d\.", said)
    assert SECRET not in caplog.text + said


def test_a_full_disk_of_the_database_is_no_lost_connection() -> None:
    assert "could not reach" not in stopped("step", psycopg.errors.DiskFull(SECRET), logging.getLogger("salience.x"))
