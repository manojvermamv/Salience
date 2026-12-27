"""What a reviewer's yes counts for, and a claim that is decided in one of two requests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.base.approvals import _require_the_right
from salience.base.contracts import Actor, Approval
from salience.base.store_memory import InMemoryBaseStore
from salience.shared.record import InMemoryRecord
from salience.told import Conflict, NotAllowed, NotFound
from support.places import ScriptedPlace
from support.posting_pipeline import OWNER, OwnPaper, PostingEnv
from support.steady import BUDGET, Env

POST = {"place_id": "p", "name": "Paper", "outside": True}


def request(gate: Any, subject: Any) -> Approval:
    return Approval("a", "w", "c", gate, "pending", "person", subject, "s", "Allow it.", None)  # type: ignore[arg-type]


def allowed(gate: Any, subject: Any, **may: bool) -> bool:
    try:
        _require_the_right(Actor("reviewer", "robin", **may), request(gate, subject))
    except NotAllowed:
        return False
    return True


@pytest.mark.parametrize(
    ("gate", "subject", "right"),
    [
        ("create", {"dry_run": False, "cycle_limit_micros": 5}, "may_spend"),
        ("create", {"dry_run": False, "most_micros": 5}, "may_spend"),
        ("create", {"most_micros": 0, "shots": [{"may_step_in": [{"tool": "Dear", "price_micros": 5}]}]}, "may_spend"),
        ("publish", {"posts": [POST]}, "may_publish"),
        ("publish", {"posts": [{"place_id": "p", "name": "Paper"}]}, "may_publish"),
        ("publish", {"publisher_account_id": "x"}, "may_publish"),
        ("create", {"dry_run": True, "max_cycle_spend_micros": 5}, None),
        ("create", {"most_micros": 0, "music": None, "lines": [{"may_step_in": []}]}, None),
        ("publish", {"posts": [{**POST, "outside": False}]}, None),
        ("evidence", {"claims": []}, None),
    ],
)
def test_a_yes_needs_the_right_that_goes_with_it(gate: str, subject: Any, right: str | None) -> None:
    assert allowed(gate, subject) is (right is None)
    assert allowed(gate, subject, may_spend=True) is (right in (None, "may_spend"))
    assert allowed(gate, subject, may_publish=True) is (right in (None, "may_publish"))


@pytest.mark.asyncio
async def test_a_reviewer_without_the_right_can_say_no_and_with_it_yes() -> None:
    for may_spend in (False, True):
        env = Env(goal_budgets={BUDGET: 1_000_000})
        cycle = await env.start("draft", may_pay=False, max_cycle_spend_micros=1000, creative_budget_id=BUDGET)
        asked = await env.request(cycle)
        assert asked.gate == "create"

        async def answer(action: Any, env: Any = env, asked: Approval = asked, may: bool = may_spend) -> Approval:
            return await env.approvals.decide(
                asked.approval_id, actor=Actor("reviewer", "robin", may), action=action, reason="Looked",
                subject_sha256=asked.subject_sha256,
            )

        if may_spend:
            assert (await answer("approve")).decided_by == "reviewer:robin"
            cycle = await env.orch.run_until_blocked(cycle.cycle_id)
            assert "start_creative" in [name for name, _ in env.pipeline.calls]
        else:
            with pytest.raises(NotAllowed, match="not invited to allow what costs money"):
                await answer("approve")
            assert (await env.store.get_approval(asked.approval_id)).status == "pending"
            assert (await answer("reject")).status == "rejected"


@pytest.mark.asyncio
async def test_a_removed_reviewer_is_unknown_at_once_and_the_record_tells_of_it() -> None:
    env = Env()
    await env.goal()
    store = env.store
    assert isinstance(store, InMemoryBaseStore)
    await store.add_member("robin", "h1", may_spend=True)
    with pytest.raises(Conflict):
        await store.add_member("robin", "h2")
    await store.remove_member("robin")
    assert await store.find_member("h1") is None and await store.list_members() == []
    with pytest.raises(NotFound):
        await store.remove_member("robin")
    await store.add_member("robin", "h2")  # a lost token is replaced this way
    record = env.runtime.record
    assert isinstance(record, InMemoryRecord)
    told = [entry.says for entry in await record.entries((await store.get_goal(env.goal_id)).spec.workspace_id)]
    assert told == [
        "robin was invited as a reviewer. They may also allow what costs money.", "robin is no longer a reviewer.",
        "robin was invited as a reviewer.",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["reject", "approve"])
async def test_a_claim_that_was_decided_is_asked_about_nowhere_else(tmp_path: Path, action: Any) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(), "paper": ScriptedPlace()})
    first, second = await env.start("approval"), await env.start("approval")
    old, asked = await env.request(first), await env.request(second)
    (claim,) = asked.subject["claims"]  # type: ignore[typeddict-item]
    assert claim["claim_id"] == old.subject["claims"][0]["claim_id"]  # type: ignore[typeddict-item]
    await env.runtime.approvals.decide(
        asked.approval_id, actor=OWNER, action=action, reason="Looked", subject_sha256=asked.subject_sha256,
        rejected_claim_ids=[claim["claim_id"]] if action == "reject" else [],
    )
    gone = await env.store.get_approval(old.approval_id)
    assert (gone.status, gone.decided_by) == ("cancelled", "system")
    with pytest.raises(Conflict):  # so nobody says yes for nothing
        await env.runtime.approvals.decide(
            old.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=old.subject_sha256
        )
    first = await env.go_on(first, seconds=5)
    assert "Only what is still open is asked again." in " ".join(await env.summaries(first))
    if action == "reject":
        assert first.state == "ended_empty"
    else:
        assert first.state != "stopped" and first.stage != "evidence_gate"


@pytest.mark.asyncio
async def test_a_claim_that_is_still_open_is_asked_again_without_the_decided_one() -> None:
    env = Env(claims=2)
    first, second = await env.start("approval"), await env.start("approval")
    asked = await env.request(second)
    kept, false = [one["claim_id"] for one in asked.subject["claims"]]  # type: ignore[typeddict-item]
    await env.approvals.decide(
        asked.approval_id, actor=OWNER, action="reject", reason="Wrong", subject_sha256=asked.subject_sha256,
        rejected_claim_ids=[false],
    )
    first = await env.tick(first, times=2)
    again = await env.request(first)
    assert (first.state, first.stage, again.status) == ("waiting", "evidence_gate", "pending")
    assert [one["claim_id"] for one in again.subject["claims"]] == [kept]  # type: ignore[typeddict-item]
