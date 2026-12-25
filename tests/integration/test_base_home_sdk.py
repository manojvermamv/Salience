"""The typed client against the routes that the page uses: a field that a route no longer sends fails here."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from integration.test_base_sdk_contract import assert_all_sent
from salience.sdk.base import BaseClient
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
