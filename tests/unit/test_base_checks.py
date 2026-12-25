"""The automated yes: what it rests on, and when it is none."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from salience.base.checks import AskPerson, Failed, Passed, Results, look
from salience.base.contracts import Goal, GoalSpec
from salience.base.payloads import CreateSubject, EvidenceSubject, PostSubject
from salience.intelligence.claims import checked_by_person
from salience.studio.accepting import as_taken
from salience.studio.contracts import Check, Source
from salience.studio.production import AcceptVideo, ChangeRecord, NOBODY_IS_HARMED, Render, Take, shot_part
from support.studio_productions import intent, take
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
        "Each claim has the exact words of an article that the topic check took to be about the topic.",
        "One claim is reported by more than one source that did not copy the other.",
        "1 from one source only, which is named with what it says.",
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
    assert isinstance(passed, Passed) and "It can cost nothing now." in passed.basis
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
    dear = CreateSubject(brief_id="b", dry_run=False, max_cycle_spend_micros=5, cycle_limit_micros=3)
    assert isinstance(look("create", spends, dear, Results()), AskPerson)
    # Its cost is only known by its money, which is what the owner allows ahead of time.
    passed = look("create", spends, dear, Results(), may_go_ahead=True)
    assert isinstance(passed, Passed) and "It cannot cost more than $0.000003." in passed.basis


@pytest.mark.asyncio
async def test_a_paid_tool_that_may_step_in_when_nothing_is_left_is_for_a_person() -> None:
    _, plan = await planned()
    first, *rest = plan["shots"]
    steps_in = plan | {"shots": [{**first, "may_step_in": [{"tool": "Paid maker", "price_micros": 5}]}, *rest]}
    assert isinstance(create(steps_in, limit=600), AskPerson)
    assert isinstance(create(steps_in), Passed)  # a dry run pays for nothing, whatever steps in


async def publish(
    *, outside: bool = False, ahead: bool = False, sha: str | None = None, taken: bool = False, **failed: str
) -> Any:
    env = await build("draft")
    cycle = await env.start()
    video = await env.video(cycle)
    env.pipeline.failed = failed
    render = Render(
        render_id="r", production_id=video.production_id, revision=1, file_sha256="a" * 64, seconds=12, takes={},
        checks=env.pipeline.findings(video), made_at=NOW,
    )
    if taken:
        accept = AcceptVideo(file_sha256="a" * 64, reason="I see it.")
        record = ChangeRecord(
            production_id=video.production_id, revision=2, change=accept, changed_by="owner", changed_at=NOW
        )
        render = render.model_copy(update={"checks": as_taken(render, record)})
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
@pytest.mark.parametrize("where", [{}, {"outside": True, "ahead": True}])
async def test_a_video_that_was_taken_as_it_is_is_for_a_person_with_what_was_found(where: dict[str, bool]) -> None:
    asks = await publish(taken=True, shots_show_it="This is not clearly seen in it: Shot 1.", **where)
    assert isinstance(asks, AskPerson)
    assert asks.says == (
        "This is not clearly seen in it: Shot 1. A person looked at this file and took it as it is: “I see it.”"
    )
    # That does not hide what nobody can take on themselves.
    worse = await publish(taken=True, shots_show_it="Not seen.", plays="The picture stops after 3 seconds.", **where)
    assert isinstance(worse, Failed) and "The picture stops" in worse.hold.sentence


@pytest.mark.asyncio
async def test_another_file_than_the_checked_one_is_a_no() -> None:
    assert isinstance(await publish(sha="b" * 64), Failed)


def test_the_checks_are_no_person() -> None:
    assert not checked_by_person("checks")
    assert not checked_by_person("allowed ahead by owner")


# --- Harm that a person has to look at


async def with_harm(kind: str, *, ahead: bool = False) -> Any:
    """A finished video whose first clip is well, but for what `kind` says."""
    env = await build("draft")
    video = await env.video(await env.start())
    part = shot_part("shot-1")

    def film(item: str) -> Source:
        return Source(
            title="Welding", item=item, page_url="https://c.example/1", author="Ada", licence="cc-by", read_at=NOW,
        )

    def clip(name: str, status: str, item: str = "film-1", sha: str = "c" * 64) -> Take:
        ready = status == "pass"
        return take(
            video, part, "d" * 64, "ready" if ready else "refused", take_id=name, source=film(item), file_sha256=sha,
            seconds=6, reason=None if ready else "No.",
            checks=(Check(name=NOBODY_IS_HARMED, status=status, says="Seen.", by="eye"),),  # type: ignore[arg-type]
        )

    used = clip("used", "not_checked" if kind == "a doubt in the clip" else "pass")
    others = {
        "harm elsewhere in the film": [clip("other", "fail", sha="e" * 64)],
        "harm in the same file": [clip("other", "fail", item="film-2")],
        "a doubt elsewhere in the film": [clip("other", "not_checked", sha="e" * 64)],
        "a doubt in the same file": [clip("other", "not_checked", item="film-2")],
        "a take that broke": [take(video, part, "d" * 64, "failed", source=film("film-1"), reason="It broke.")],
        "harm in another film": [clip("other", "fail", item="film-2", sha="e" * 64)],
    }.get(kind, [])
    findings = env.pipeline.findings(video)
    if kind == "a person took it":
        says = "It could not be ruled out that someone is hurt in shot 1. A person looked at that clip and took it."
        findings += (Check(name="a_persons_word", status="not_checked", says=says, by="owner"),)
    render = Render(
        render_id="r", production_id=video.production_id, revision=1, file_sha256="a" * 64, seconds=12,
        takes={part: "lost" if kind == "a clip that is not known" else "used"}, checks=findings, made_at=NOW,
    )
    post = {"place_id": "p", "name": "Your own page", "outside": False}
    subject = PostSubject(
        production_id=video.production_id, video_sha256="a" * 64, title="t", captions_sha256=None, made_with_ai=True,
        posts=[post], already_there=[], notes=[],  # type: ignore[list-item]
    )
    results = Results(video=video, render=render, takes=(used, *others))
    return look("publish", goal(), subject, results, may_go_ahead=ahead)


@pytest.mark.asyncio
@pytest.mark.parametrize("ahead", [False, True])
@pytest.mark.parametrize(
    ("kind", "says"),
    [
        ("harm elsewhere in the film", "Harm was seen in the film that shot 1 is from."),
        ("harm in the same file", "Harm was seen in the film that shot 1 is from."),
        ("a doubt elsewhere in the film", "It could not be ruled out that someone is hurt in shot 1."),
        ("a doubt in the same file", "It could not be ruled out that someone is hurt in shot 1."),
        ("a doubt in the clip", "It could not be ruled out that someone is hurt in shot 1."),
        ("a clip that is not known", "It could not be ruled out that someone is hurt in shot 1."),
        ("a person took it", "It could not be ruled out that someone is hurt in shot 1. A person looked"),
    ],
)
async def test_harm_that_was_seen_or_not_ruled_out_is_for_a_person_also_on_the_own_page(
    kind: str, says: str, ahead: bool
) -> None:
    asks = await with_harm(kind, ahead=ahead)
    assert isinstance(asks, AskPerson) and asks.says.startswith(says)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["nothing", "harm in another film", "a take that broke"])
async def test_a_video_without_harm_in_its_films_needs_nobody(kind: str) -> None:
    assert isinstance(await with_harm(kind), Passed)
