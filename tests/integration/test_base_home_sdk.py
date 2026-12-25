"""The typed client against the routes that the page uses: a field that a route no longer sends fails here."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest

from integration.test_base_sdk_contract import assert_all_sent
from salience.base.permissions import PermittedGate
from salience.sdk.base import BaseApiError, BaseClient
from support.home_page import HERE, TOKEN, House


def test_the_client_reads_all_that_the_page_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    house = House(tmp_path)

    def forward(method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout")
        return house.browser().request(method, url, **kwargs)

    monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
    client = BaseClient(HERE, TOKEN)
    started = client.start_video("Robots that weld", ask_first=True)
    assert_all_sent(started)
    home = client.home()
    assert_all_sent(home)
    agent = BaseClient(HERE, TOKEN, agent="scout")
    request = client.get_approval(home.needs_you[0]["approval_id"])
    assert_all_sent(request)
    advised = agent.decide(
        request.approval_id, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    assert_all_sent(advised)
    assert advised.status == "pending" and advised.advice[0]["by"] == "ai:scout"
    decided = client.decide(request.approval_id, action="reject", reason="No", subject_sha256=request.subject_sha256)
    assert decided.status == "rejected" and decided.decided_by == "owner"
    assert_all_sent(client.stop_everything("Enough"))
    assert client.page_code()


@pytest.mark.parametrize("name", ["", " ", "a/b", "x" * 41])
def test_a_client_for_an_agent_has_a_name_or_is_not_made(name: str) -> None:
    with pytest.raises(ValueError, match="An agent's name has 1 to 40 letters"):
        BaseClient(HERE, TOKEN, agent=name)


def test_an_empty_name_that_gets_through_is_refused_by_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The header goes along whenever the client was made for an agent, and never only when it has a name."""
    house, client = House(tmp_path), BaseClient(HERE, TOKEN, agent="scout")
    client.agent = ""
    monkeypatch.setattr("salience.sdk.base.httpx.request", lambda method, url, **more: house.browser().request(
        method, url, headers=more["headers"]
    ))
    with pytest.raises(BaseApiError) as refused:
        client.home()
    assert refused.value.status_code == 400


def test_the_client_reads_what_was_allowed_for_every_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    house = House(tmp_path)

    def forward(method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout")
        return house.browser().request(method, url, **kwargs)

    monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
    client = BaseClient(HERE, TOKEN)
    goal_id = client.start_video("Robots that weld", post_to="own-page").goal.goal_id
    until = datetime.now(UTC) + timedelta(days=1)
    given = [
        client.allow(goal_id, gate, uses=1, until=until, most_micros=0, places=[] if gate == "create" else ["own-page"])
        for gate in get_args(PermittedGate)
    ]
    assert [one.gate for one in given] == ["create", "publish", "reply"]
    assert {one.gate for one in client.allowed(goal_id)} == {"create", "publish", "reply"}
