"""The automated yes: what it rests on, and when it is none."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from salience.base.checks import AskPerson, Failed, Passed, Results, look
from salience.base.contracts import Goal, GoalSpec
from salience.base.payloads import CreateSubject, EvidenceSubject, PostSubject
from salience.intelligence.claims import checked_by_person
from salience.studio.production import Render
from support.studio_productions import intent
from support.video_pipeline import PROG, WS, VideoPipeline, build

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def goal(**fields: Any) -> Goal:
    return Goal("g", GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode="autonomous", **fields), False, 1)


def claim(**changes: Any) -> dict[str, Any]:
    return {
        "claim_id": "c", "text": "Birch opened a shop.", "supporting": 2, "contradicting": 0, "label": "confirmed",
        "quote": "Birch opened a shop.", "said_by": "Herald", "published": None, "address": "https://h.example", **changes,
    }


def evidence(*claims: dict[str, Any], compared: bool = True) -> Any:
    return look("evidence", goal(), EvidenceSubject(claims=list(claims)), Results(were_compared=compared))  # type: ignore[arg-type]


def test_claims_with_their_proof_pass_and_the_yes_says_what_it_rests_on() -> None:
    passed = evidence(claim(), claim(label="one_source", supporting=1))
    assert isinstance(passed, Passed)
    assert passed.basis == (
        "Each claim has the exact words of an article that is about the topic.",
        "One claim is reported by more than one source that did not copy the other.",
        "1 from one source only, which the video names.",
    )


@pytest.mark.parametrize(
    ("claims", "compared"),
    [([claim(label="not_checked")], True), ([claim()], False), ([{**claim(), "label": "not_checked"}, claim()], True), ([], True)],
)
def test_without_a_claim_judge_a_person_is_asked(claims: list[dict[str, Any]], compared: bool) -> None:
    assert isinstance(evidence(*claims, compared=compared), AskPerson)


@pytest.mark.parametrize("wrong", [{"supporting": 0}, {"contradicting": 1}, {"label": "disputed"}, {"quote": ""}])
def test_one_claim_without_its_proof_is_a_no(wrong: dict[str, Any]) -> None:
    failed = evidence(claim(), claim(**wrong))
    assert isinstance(failed, Failed) and failed.hold.cause == "needs_owner"


async def planned(**changes: Any) -> tuple[VideoPipeline, dict[str, Any]]:
    env = await build("draft")
    cycle = await env.start()
    video = await env.video(cycle)
    return env.pipeline, {**env.pipeline._plan(video), **changes}


def create(plan: dict[str, Any], *, ahead: bool = False, limit: int = 0) -> Any:
    fields = {"max_cycle_spend_micros": limit, "creative_budget_id": WS} if limit else {}
    subject = CreateSubject(brief_id="b", dry_run=not limit, max_cycle_spend_micros=limit)
    return look("create", goal(video_intent=intent(), **fields), subject, Results(plan=plan), may_go_ahead=ahead)


@pytest.mark.asyncio
async def test_a_free_plan_passes_and_one_that_costs_is_never_paid_on_its_word() -> None:
    _, plan = await planned()
    passed = create(plan)
    assert isinstance(passed, Passed) and "Every tool in it is free." in passed.basis
    paid = plan | {"price_micros": 200, "most_micros": 600}
    assert isinstance(create(paid, limit=600), AskPerson)
    # Where the owner allowed it ahead of time, the checks still have to pass.
    assert isinstance(create(paid, ahead=True, limit=600), Passed)
    assert isinstance(create(paid, ahead=True, limit=100), Failed)


@pytest.mark.asyncio
async def test_a_plan_with_a_part_that_nobody_makes_or_that_hides_a_price_is_a_no() -> None:
    _, plan = await planned()
    first, *rest = plan["shots"]
    assert isinstance(create(plan | {"shots": [{**first, "tool": None}, *rest]}), Failed)
    assert isinstance(create(plan | {"shots": [{**first, "price_micros": 5}, *rest]}), Failed)
    assert isinstance(create(plan | {"shots": [], "lines": []}), Failed)


def test_the_older_step_passes_only_when_it_costs_nothing() -> None:
    subject = CreateSubject(brief_id="b", dry_run=True, max_cycle_spend_micros=0)
    assert isinstance(look("create", goal(), subject, Results()), Passed)
    spends = goal(max_cycle_spend_micros=5, creative_budget_id=WS)
    assert isinstance(look("create", spends, subject, Results()), AskPerson)
    assert isinstance(look("create", spends, subject, Results(), may_go_ahead=True), AskPerson)


async def publish(*, outside: bool = False, ahead: bool = False, sha: str | None = None, **failed: str) -> Any:
    env = await build("draft")
    cycle = await env.start()
    video = await env.video(cycle)
    env.pipeline.failed = failed
    render = Render(
        render_id="r", production_id=video.production_id, revision=1, file_sha256="a" * 64, seconds=12, takes={},
        checks=env.pipeline.findings(video), made_at=NOW,
    )
    post = {"place_id": "p", "name": "Paper", "outside": outside}
    subject = PostSubject(
        production_id=video.production_id, video_sha256=sha or "a" * 64, title="t", captions_sha256=None,
        made_with_ai=True, posts=[post], already_there=[], notes=[],  # type: ignore[list-item]
    )
    return look("publish", goal(), subject, Results(video=video, render=render), may_go_ahead=ahead)


@pytest.mark.asyncio
async def test_a_file_that_passed_goes_to_this_computer_and_nowhere_else() -> None:
    passed = await publish()
    assert isinstance(passed, Passed) and "checks of this very file passed" in passed.reason
    assert isinstance(await publish(outside=True), AskPerson)
    assert isinstance(await publish(outside=True, ahead=True), Passed)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["plays", "rights_known", "nobody_is_harmed"])
async def test_one_failed_check_is_a_no_with_its_reason_also_when_it_was_allowed_ahead(name: str) -> None:
    failed = await publish(ahead=True, **{name: "The picture stops after 3 seconds."})
    assert isinstance(failed, Failed) and "The picture stops after 3 seconds." in failed.hold.sentence


@pytest.mark.asyncio
async def test_another_file_than_the_checked_one_is_a_no() -> None:
    assert isinstance(await publish(sha="b" * 64), Failed)


def test_the_checks_are_no_person() -> None:
    assert not checked_by_person("checks")
    assert not checked_by_person("allowed ahead by owner")
