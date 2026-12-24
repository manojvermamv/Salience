"""What the base does with claims that carry a proof, and what it says about them and the articles that were read."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from salience.api.dependencies import ResearchReading, research_reading
from salience.base import claim_sentences
from salience.base.approvals import AIVerdict, ApprovalService, FixtureAIReviewer, evidence_rule
from salience.base.budgets import InMemoryBudgets
from salience.base.claim_sentences import no_claims_sentence, reading_lines, sources_say
from salience.base.contracts import Actor, Approval, Cycle, GoalSpec
from salience.base.orchestrator import Orchestrator
from salience.base.store import InMemoryBaseStore, InMemoryEvidence
from salience.intelligence.claims import joined_provenance
from salience.research import articles, page_notices, proving
from support.base_fakes import FakePipeline

OWNER = Actor("owner")
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
NOW = datetime(2026, 12, 23, tzinfo=UTC)
FORBIDDEN = "The page asks programs not to read it."
TURNED_DOWN_BEFORE = "The only claims research found were turned down before, so there is nothing new to check."


def proof(label: str = "one_source", *others: str, blames: bool = False, partly: bool = False) -> dict[str, Any]:
    verge = {"publisher": "The Verge", "address": "https://verge.example/a", "state": "read", "verdict": "supports"}
    return {
        "label": label,
        "quote": "Acme opened a plant.",
        "said_by": "The Verge",
        "published_at": "2026-12-21T09:00:00+00:00",
        "address": "https://verge.example/a",
        "sources": [
            verge,
            *(
                {**verge, "publisher": f"Paper {n}", "verdict": v}
                | ({"words": "Birch is open, its owner said."} if v == "contradicts" else {})
                for n, v in enumerate(others)
            ),
        ],
        "judge_id": "j",
        "blames": blames,
        "partly_compared": partly,
    }


DISPUTED = {
    "text": "Birch closed.", "said_by": "The Verge", "published": "2026-12-21T09:00:00+00:00",
    "address": "https://verge.example/a",
    "contradicted_by": [
        {"publisher": "Paper 0", "address": "https://verge.example/a", "words": "Birch is open, its owner said."}
    ],
}


def reading(**changes: Any) -> dict[str, Any]:
    """What a run records of 7 articles, 5 of them read."""
    record: dict[str, Any] = {
        "has_judge": True, "from_pages": True, "read": 5, "headline_only": 0, "not_read": 2,
        "reasons": {FORBIDDEN: 2}, "copies": 0, "not_considered": 0, "not_judged": 0, "already_turned_down": 0,
        "confirmed": 0, "one_source": 0, "disputed": 0, "not_checked": 0,
    } | changes
    states = [state for state in ("read", "headline_only", "not_read") for _ in range(record[state])]
    reasons = [reason for reason, count in record["reasons"].items() for _ in range(count)]
    record.setdefault("articles", [
        {"title": f"Title {n}", "publisher": f"Paper {n}", "address": f"https://paper{n}.example/", "state": state,
         "reason": "" if state == "read" else reasons.pop(0)}
        for n, state in enumerate(states)
    ])
    return record


@dataclass
class Env:
    store: InMemoryBaseStore
    evidence: InMemoryEvidence
    pipeline: FakePipeline
    approvals: ApprovalService
    orch: Orchestrator
    goal_id: str
    asked: list[list[str]]

    async def run(self) -> Cycle:
        cycle = await self.orch.start_cycle(self.goal_id, OWNER)
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def summaries(self, cycle: Cycle) -> list[str]:
        return [event.summary for event in await self.store.list_events(cycle.cycle_id)]

    async def request(self, cycle: Cycle) -> Approval:
        assert cycle.pending_approval_id is not None, (await self.summaries(cycle))[-1]
        return await self.store.get_approval(cycle.pending_approval_id)


class _Reviewer(FixtureAIReviewer):
    """Approves everything, and remembers which claims it was shown."""

    def __init__(self, asked: list[list[str]]) -> None:
        self._asked = asked

    async def review(self, gate: Any, subject: Any, summary: str) -> AIVerdict:
        if gate == "evidence":
            self._asked.append([claim["text"] for claim in subject["claims"]])
        return await super().review(gate, subject, summary)


async def build(mode: str, **spec: Any) -> Env:
    store, evidence = InMemoryBaseStore(clock=lambda: NOW), InMemoryEvidence()
    pipeline = FakePipeline(evidence)
    pipeline.register(WS, PROG)
    asked: list[list[str]] = []
    approvals = ApprovalService(store, ai=_Reviewer(asked), evidence=evidence, clock=lambda: NOW)
    orch = Orchestrator(
        store=store, control=pipeline, approvals=approvals, evidence=evidence,
        budgets=InMemoryBudgets({}, store=store, clock=lambda: NOW), clock=lambda: NOW,
    )
    goal = await store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode=mode, **spec))
    return Env(store, evidence, pipeline, approvals, orch, goal.goal_id, asked)


async def disputed(env: Env, text: str = "Birch closed.") -> str:
    """A claim that a source contradicts, as research stores it."""
    claim_id = env.evidence.add(WS, PROG, text, contradicting=1, proof=proof("disputed", "contradicts"))
    await env.evidence.contradict_claims(WS, PROG, [claim_id])
    return claim_id


# --- At the evidence gate ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_person_sees_the_exact_words_who_says_them_and_what_other_sources_do() -> None:
    env = await build("approval")
    claim_id = env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof())
    request = await env.request(await env.run())

    assert request.subject == {"claims": [{
        "claim_id": claim_id,
        "text": "Acme opened a plant.",
        "supporting": 1,
        "contradicting": 0,
        "label": "one_source",
        "quote": "Acme opened a plant.",
        "said_by": "The Verge",
        "published": "2026-12-21T09:00:00+00:00",
        "address": "https://verge.example/a",
        "sources_say": "One source says this: The Verge, 21 December.",
    }]}


@pytest.mark.asyncio
async def test_a_person_is_not_asked_about_a_disputed_claim_and_hears_that_it_was_left_out() -> None:
    env = await build("approval")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof())
    await disputed(env)
    cycle = await env.run()
    request = await env.request(cycle)

    assert [claim["text"] for claim in request.subject["claims"]] == ["Acme opened a plant."]  # type: ignore[typeddict-item]
    assert request.summary == (
        "Check the 1 claims research found before a brief is written. One more was left out, because sources disagree "
        "about it."
    )
    event = (await env.store.list_events(cycle.cycle_id))[-1]
    assert event.detail["disputed"] == request.subject["disputed"] == [DISPUTED]  # type: ignore[typeddict-item]
    # It can be read, and nothing more: a yes to the request does not keep it.
    await env.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    assert "Birch closed." not in [
        claim["text"] for claim in await env.evidence.claims_for(WS, PROG, sorted(env.evidence.verified))
    ]


@pytest.mark.asyncio
async def test_an_automated_goal_drops_disputed_claims_and_uses_the_others() -> None:
    env = await build("draft")
    one = env.evidence.add(WS, PROG, "One.", proof=proof())
    two = env.evidence.add(WS, PROG, "Two.", supporting=2, proof=proof("confirmed", "supports"))
    three = await disputed(env, "Three.")
    cycle = await env.run()

    assert cycle.state == "completed", (await env.summaries(cycle))[-1]
    assert env.asked == [["One.", "Two."]]
    (event,) = [e for e in await env.store.list_events(cycle.cycle_id) if e.kind == "approval_approved"][:1]
    assert event.detail["disputed"] == [{**DISPUTED, "text": "Three."}]
    assert env.evidence.verified == {one, two} and three not in env.evidence.verified


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "approval"])
async def test_a_cycle_whose_claims_are_all_disputed_is_held(mode: str) -> None:
    env = await build(mode)
    await disputed(env)
    cycle = await env.run()

    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert (await env.summaries(cycle))[-1] == (
        "Every claim this cycle's research found was contradicted by its sources."
    )
    assert (await env.store.list_events(cycle.cycle_id))[-1].detail["disputed"] == [DISPUTED]
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []


# --- Research from before claims were compared ---

JUDGED: dict[str, Any] = {
    "outcome": "kept", "judge_id": "j", "topic_meaning": "m", "found": 1, "about": 1, "not_about": 0, "unchecked": 0,
    "not_considered": 0, "left_out": [],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "autonomous", "sandbox_publish"])
@pytest.mark.parametrize("kept_by_ai", [False, True])
async def test_a_judged_run_that_never_compared_its_claims_goes_to_a_person(mode: str, kept_by_ai: bool) -> None:
    env = await build(mode)
    claim_id = env.evidence.add(WS, PROG, BRIBE)
    if kept_by_ai:
        await env.evidence.verify_claims(WS, PROG, [claim_id], "ai:fixture-approver")
    env.pipeline.research_relevance = JUDGED
    cycle = await env.run()

    assert (await env.request(cycle)).approver_kind == "person" and env.asked == []
    assert (await env.summaries(cycle))[-2:] == [
        "This research did not compare its claims with other sources, so a person has to check them.",
        "Waiting for a person to check the research claims.",
    ]


@pytest.mark.asyncio
async def test_a_judged_run_whose_claims_a_person_checked_goes_on() -> None:
    env = await build("draft")
    claim_id = env.evidence.add(WS, PROG, BRIBE)
    await env.evidence.verify_claims(WS, PROG, [claim_id], "owner")
    env.pipeline.research_relevance = JUDGED
    assert (await env.run()).state == "completed"


@pytest.mark.asyncio
async def test_a_disputed_label_is_enough_to_keep_a_claim_out() -> None:
    # Whatever its status says: the label is what the latest research found.
    env = await build("draft")
    claim_id = env.evidence.add(WS, PROG, "Birch closed.", proof=proof("disputed", "contradicts"))
    cycle = await env.run()
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert (await env.summaries(cycle))[-1].endswith("was contradicted by its sources.")
    assert claim_id not in env.evidence.verified


def test_the_safety_rule_refuses_a_request_with_a_disputed_claim() -> None:
    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n")
    claim: Any = {"claim_id": "c", "text": "t", "supporting": 2, "contradicting": 0, "label": "confirmed"}
    assert evidence_rule(spec, {"claims": [claim]}) is None
    assert evidence_rule(spec, {"claims": [{**claim, "label": "disputed"}]}) == (
        "A claim has no supporting source, or a source contradicts it."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("blames", [False, True])
@pytest.mark.parametrize("mode", ["draft", "autonomous", "sandbox_publish"])
async def test_an_automated_goal_asks_a_person_about_claims_that_were_not_compared(mode: str, blames: bool) -> None:
    env = await build(mode)
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof("not_checked", blames=blames))
    cycle = await env.run()

    request = await env.request(cycle)
    assert (cycle.state, cycle.stage, request.approver_kind) == ("waiting", "evidence_gate", "person")
    assert env.asked == []
    assert (await env.summaries(cycle))[-1] == "Waiting for a person to check the research claims."
    (claim,) = request.subject["claims"]  # type: ignore[typeddict-item]
    assert claim["sources_say"].startswith(
        "This was not compared with other sources. It is from The Verge, 21 December."
    )


@pytest.mark.asyncio
async def test_a_claim_that_was_not_compared_needs_one_answer_from_a_person_and_no_more() -> None:
    env = await build("draft")
    claim_id = env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof("not_checked"))
    # The automated reviewer's yes is not a person's.
    await env.evidence.verify_claims(WS, PROG, [claim_id], "ai:fixture-approver")
    assert (await env.request(await env.run())).approver_kind == "person"

    await env.evidence.verify_claims(WS, PROG, [claim_id], "owner")
    env.pipeline.propose_next(claim_id)
    cycle = await env.run()
    assert cycle.state == "completed"
    assert "The research claims were already checked by owner." in await env.summaries(cycle)


BRIBE = "Moxley bribed two officers."
CHECK_IT = "It may say that someone did something wrong, so check it before you keep it."


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "autonomous", "sandbox_publish"])
async def test_an_automated_goal_leaves_out_claims_that_blame_someone(mode: str) -> None:
    env = await build(mode)
    plain = env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof())
    for text in (BRIBE, "Birch stole a design."):
        env.evidence.add(WS, PROG, text, proof=proof(blames=True))
    cycle = await env.run()

    assert env.asked == [["Acme opened a plant."]] and env.evidence.verified == {plain}
    events = await env.store.list_events(cycle.cycle_id)
    (told,) = [event for event in events if event.kind == "claims_left_out"]
    assert told.summary == "Left out 2 claims that may say someone did something wrong; only a person may keep those."
    assert [left["text"] for left in told.detail["left_out"]] == [BRIBE, "Birch stole a design."]
    summaries = [event.summary for event in events]
    assert summaries.index(told.summary) == summaries.index("The evidence check was approved.") - 1


@pytest.mark.asyncio
async def test_an_automated_goal_left_with_claims_that_blame_someone_is_held_until_a_person_decides() -> None:
    env = await build("draft")
    claim_id = env.evidence.add(WS, PROG, BRIBE, proof=proof(blames=True))
    cycle = await env.run()

    assert (cycle.state, cycle.stage, env.asked) == ("held", "evidence_gate", [])
    assert (await env.summaries(cycle))[-1] == (
        "Left out one claim that may say someone did something wrong; only a person may keep it. No other claim was "
        "left to use."
    )
    # The owner takes the check on, and is asked.
    await env.store.set_mode(env.goal_id, "draft", {"evidence": "person"})
    request = await env.request(await env.orch.resume(cycle.cycle_id, OWNER))
    assert [claim["claim_id"] for claim in request.subject["claims"]] == [claim_id]  # type: ignore[typeddict-item]


@pytest.mark.asyncio
async def test_a_person_decides_about_a_claim_that_blames_someone() -> None:
    env = await build("approval")
    env.evidence.add(WS, PROG, BRIBE, proof=proof(blames=True))
    cycle = await env.run()
    (claim,) = (await env.request(cycle)).subject["claims"]  # type: ignore[typeddict-item]
    assert claim["sources_say"] == f"One source says this: The Verge, 21 December. {CHECK_IT}"
    assert not any("Left out" in summary for summary in await env.summaries(cycle))


@pytest.mark.asyncio
async def test_a_claim_that_only_the_automated_reviewer_kept_is_left_out_once_it_may_blame_someone() -> None:
    env = await build("draft")
    claim_id = env.evidence.add(WS, PROG, BRIBE, proof=proof(blames=True))
    await env.evidence.verify_claims(WS, PROG, [claim_id], "ai:fixture-approver")
    plain = env.evidence.add(WS, PROG, "Birch sold cameras.", proof=proof())
    cycle = await env.run()
    assert cycle.state == "completed"
    assert env.evidence.verified == {plain}, "the brief takes every verified claim"
    left_out = "Left out one claim that may say someone did something wrong; only a person may keep it."
    assert left_out in await env.summaries(cycle)

    env.pipeline.propose_next(claim_id)
    cycle = await env.run()
    assert (cycle.state, (await env.summaries(cycle))[-1]) == ("held", f"{left_out} No other claim was left to use.")

    await env.evidence.verify_claims(WS, PROG, [claim_id], "owner")
    env.pipeline.propose_next(claim_id)
    assert (await env.run()).state == "completed"


LEFT_PARTLY = "Left out one claim, because another article says something close and could not be compared with it."


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "autonomous", "sandbox_publish"])
@pytest.mark.parametrize("kept_by_ai", [False, True])
async def test_an_automated_goal_leaves_out_claims_that_were_not_fully_compared(mode: str, kept_by_ai: bool) -> None:
    env = await build(mode)
    partly = env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof(partly=True))
    if kept_by_ai:
        await env.evidence.verify_claims(WS, PROG, [partly], "ai:fixture-approver")
    plain = env.evidence.add(WS, PROG, "Birch sold cameras.", proof=proof())
    cycle = await env.run()
    assert env.evidence.verified == {plain} and env.asked == [["Birch sold cameras."]]
    assert LEFT_PARTLY in await env.summaries(cycle)


@pytest.mark.asyncio
@pytest.mark.parametrize("kept_by_ai", [False, True])
@pytest.mark.parametrize("label", ["one_source", "confirmed"])
async def test_an_automated_goal_leaves_out_a_claim_whose_date_is_not_known(label: str, kept_by_ai: bool) -> None:
    env = await build("draft")
    undated = {**proof(label), "published_at": None}
    claim_id = env.evidence.add(WS, PROG, "Acme opened a plant.", proof=undated)
    if kept_by_ai:
        await env.evidence.verify_claims(WS, PROG, [claim_id], "ai:fixture-approver")
    env.evidence.add(WS, PROG, "Birch sold cameras.", proof=proof())
    cycle = await env.run()
    assert env.asked == [["Birch sold cameras."]]
    said = "Left out one claim, because the date of its article is not known."
    assert said in await env.summaries(cycle)

    env = await build("approval")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=undated)
    (claim,) = (await env.request(await env.run())).subject["claims"]  # type: ignore[typeddict-item]
    assert claim["sources_say"].endswith("The Verge. The date of this article is not known.")


@pytest.mark.asyncio
async def test_an_accusing_source_that_was_put_back_is_left_to_a_person() -> None:
    before = {**proof(blames=True), "said_by": "voltway-steals.com"}
    joined = joined_provenance({"proof": before}, {"proof": {**proof(), "published_at": None}}, frozenset(), {})
    env = await build("draft")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=joined["proof"])
    cycle = await env.run()
    assert (cycle.state, env.asked) == ("held", [])


@pytest.mark.asyncio
async def test_a_person_sees_which_article_a_left_out_claim_was_not_compared_with() -> None:
    env = await build("draft")
    herald = [{"publisher": "Herald", "address": "https://herald.example/a"}]
    marked = {**proof(partly=True), "not_compared_with": herald}
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=marked)
    cycle = await env.run()
    details = [event.detail.get("left_out") for event in await env.store.list_events(cycle.cycle_id)]
    assert [one["not_compared_with"] for left_out in details if left_out for one in left_out] == [herald]


@pytest.mark.asyncio
async def test_a_cycle_left_with_nothing_says_every_reason() -> None:
    env = await build("draft")
    env.evidence.add(WS, PROG, BRIBE, proof=proof(blames=True, partly=True))
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof(partly=True))
    cycle = await env.run()
    assert (cycle.state, (await env.summaries(cycle))[-1]) == (
        "held",
        "Left out one claim that may say someone did something wrong; only a person may keep it. "
        f"{LEFT_PARTLY} No other claim was left to use.",
    )


@pytest.mark.asyncio
async def test_a_person_may_keep_a_claim_that_was_not_fully_compared() -> None:
    env = await build("approval")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof(partly=True))
    (claim,) = (await env.request(await env.run())).subject["claims"]  # type: ignore[typeddict-item]
    assert claim["sources_say"].endswith("Another article says something close to this, and they could not be compared.")


@pytest.mark.asyncio
async def test_claims_without_a_proof_are_asked_about_as_before() -> None:
    env = await build("draft")
    env.evidence.add(WS, PROG, "From the offline source.")
    cycle = await env.run()
    assert cycle.state == "completed" and env.asked == [["From the offline source."]]


# --- In the timeline --------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_timeline_says_what_was_read_and_found_after_research() -> None:
    env = await build("approval")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof())
    env.pipeline.research_reading = reading(one_source=1)
    cycle = await env.run()

    events = await env.store.list_events(cycle.cycle_id)
    assert [event.summary for event in events[1:]] == [
        "Research finished.",
        "Read 5 of the 7 articles about the topic. Two did not allow it.",
        "Found one claim in them, from one source only.",
        "Waiting for a person to check the research claims.",
    ]
    assert events[2].detail["reasons"] == {FORBIDDEN: 2} and len(events[2].detail["articles"]) == 7


@pytest.mark.asyncio
async def test_a_goal_that_ends_after_research_ends_with_its_own_sentence() -> None:
    env = await build("research_only")
    env.evidence.add(WS, PROG, "Acme opened a plant.", proof=proof())
    env.pipeline.research_reading = reading(one_source=1)
    summaries = await env.summaries(await env.run())
    assert summaries[-3:] == [
        "Read 5 of the 7 articles about the topic. Two did not allow it.",
        "Found one claim in them, from one source only.",
        "Research finished, and this goal's mode stops after research.",
    ]


@pytest.mark.asyncio
async def test_research_that_met_only_claims_a_person_turned_down_is_held_saying_so() -> None:
    env = await build("draft")
    env.pipeline.research_reading = reading(already_turned_down=2)
    cycle = await env.run()
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert (await env.summaries(cycle))[-2:] == [
        "Read 5 of the 7 articles about the topic. Two did not allow it. Two claims in them were left out, because a "
        "person turned them down before.",
        TURNED_DOWN_BEFORE,
    ]


SUBSCRIBERS = "The page shows the whole article only to subscribers."
PAID_FOR = "The page says that somebody paid for it, so nothing was taken from it."
HIDDEN = "The link does not say where the article is, so only its headline is known."
GONE = "The page is no longer there."


@pytest.mark.parametrize(
    ("record", "lines"),
    [
        (reading(read=7, not_read=0, reasons={}), ["Read all 7 articles about the topic."]),
        (reading(read=1, not_read=0, reasons={}), ["Read the one article about the topic."]),
        (
            reading(read=1, not_read=0, reasons={}, already_turned_down=1),
            [
                "Read the one article about the topic. One claim in it was left out, because a person turned it down "
                "before."
            ],
        ),
        (
            reading(one_source=2, partly_compared=1),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it.",
                "Found 2 claims in them, each from one source only. For one of them another article says something "
                "close that could not be compared.",
            ],
        ),
        (
            reading(one_source=12, not_compared=3),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it.",
                "Found 12 claims in them, each from one source only. 3 more were not looked at, because 12 is the most "
                "for one run.",
            ],
        ),
        (reading(reasons={PAID_FOR: 2}), ["Read 5 of the 7 articles about the topic. Two are paid promotion."]),
        (reading(read=0, not_read=1, reasons={PAID_FOR: 1}), ["The one article about the topic is paid promotion."]),
        (reading(read=0, not_read=1, reasons={GONE: 1}), ["The one article about the topic could not be read."]),
        (reading(read=0, not_read=1, reasons={FORBIDDEN: 1}), ["The one article about the topic did not allow it."]),
        (
            reading(read=0, not_read=1, reasons={SUBSCRIBERS: 1}),
            ["The one article about the topic is only for subscribers."],
        ),
        (
            reading(read=0, headline_only=1, not_read=0, reasons={HIDDEN: 1}),
            ["The one article about the topic gave only its headline."],
        ),
        (
            reading(read=0, not_read=3, reasons={FORBIDDEN: 1, GONE: 2}),
            ["Read none of the 3 articles about the topic. One did not allow it and two could not be read."],
        ),
        (
            reading(read=3, headline_only=1, not_read=3, reasons={HIDDEN: 1, FORBIDDEN: 1, SUBSCRIBERS: 1, GONE: 1}),
            [
                "Read 3 of the 7 articles about the topic. One did not allow it, one is only for subscribers, one gave "
                "only its headline and one could not be read."
            ],
        ),
        (
            reading(not_considered=4),
            ["Read 5 of the 7 articles about the topic. Two did not allow it. 4 more were not looked at."],
        ),
        (
            reading(copies=2),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it. The 5 count as 3 sources, because "
                "some copy another or go back to the same report."
            ],
        ),
        (
            reading(copies=4),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it. The 5 count as one source, because "
                "they copy each other or go back to the same report."
            ],
        ),
        (
            reading(not_judged=1, one_source=2),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it. One could not be searched for claims.",
                "Found 2 claims in them, each from one source only.",
            ],
        ),
        (
            reading(confirmed=1, one_source=4, disputed=1, already_turned_down=1),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it.",
                "Found 5 claims in them: 1 that independent sources confirm and 4 from one source only. One more was "
                "left out, because sources disagree about it. One was left out, because a person turned it down before.",
            ],
        ),
        (
            reading(confirmed=2),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it.",
                "Found 2 claims in them, all confirmed by independent sources.",
            ],
        ),
        (
            reading(disputed=2),
            [
                "Read 5 of the 7 articles about the topic. Two did not allow it.",
                "Found 2 claims in them, but sources disagree about each.",
            ],
        ),
        (
            reading(from_pages=False, read=1, headline_only=6, not_read=0, reasons={"The feed holds too little.": 6},
                    one_source=1),
            [
                "Reading articles is turned off, so only the feeds' own texts were used. 1 of the 7 was long enough.",
                "Found one claim in it, from one source only.",
            ],
        ),
        (
            reading(has_judge=False, from_pages=False, read=0, not_read=0, reasons={}, not_checked=1),
            ["No program is set to compare claims with other sources, so a person has to check them."],
        ),
        (
            reading(has_judge=False, from_pages=False, read=0, not_read=0, reasons={}, already_turned_down=1),
            [
                "No program is set to compare claims with other sources, so a person has to check them. One was left "
                "out, because a person turned it down before."
            ],
        ),
    ],
)
def test_reading_is_told_in_plain_sentences(record: dict[str, Any], lines: Sequence[str]) -> None:
    read = research_reading({"research_reading": record})
    assert read is not None
    assert reading_lines(read) == list(lines)


@pytest.mark.parametrize(
    ("record", "sentence"),
    [
        (
            reading(read=0, not_read=2),
            "None of the 2 articles about the topic could be read, so there were no claims to check.",
        ),
        (
            reading(read=0, not_read=1, reasons={GONE: 1}),
            "The one article about the topic could not be read, so there were no claims to check.",
        ),
        (
            reading(from_pages=False, read=0, headline_only=2, not_read=0, reasons={"The feed holds too little.": 2}),
            "Reading articles is turned off, and the feeds hold only headlines or short summaries, so there were no "
            "claims to check.",
        ),
        (
            reading(not_judged=5),
            "The articles were read, but the search for claims in them failed, so there were no claims to check.",
        ),
        (reading(already_turned_down=1), TURNED_DOWN_BEFORE),
        (
            reading(not_judged=5, already_turned_down=1),
            "The articles were read, but the search for claims in them failed, so there were no claims to check.",
        ),
        (
            reading(not_judged=4, already_turned_down=1),
            "The search for claims failed in some of the articles, and the others gave no new ones, so there were no "
            "claims to check.",
        ),
        (
            reading(not_judged=4),
            "The search for claims failed in some of the articles, and the others gave no new ones, so there were no "
            "claims to check.",
        ),
        (
            reading(),
            "No sentence in the articles that were read states a fact about the topic by itself, so there were no "
            "claims to check.",
        ),
        (reading(has_judge=False, from_pages=False, read=0, not_read=0, reasons={}), None),
        (
            reading(has_judge=False, from_pages=False, read=0, not_read=0, reasons={}, already_turned_down=1),
            TURNED_DOWN_BEFORE,
        ),
    ],
)
def test_why_the_articles_gave_no_claims(record: dict[str, Any], sentence: str | None) -> None:
    read = research_reading({"research_reading": record})
    assert read is not None
    assert no_claims_sentence(read) == sentence


def test_the_reasons_that_are_told_apart_are_the_readers_own() -> None:
    known = {value for module in (articles, page_notices) for value in vars(module).values() if isinstance(value, str)}
    assert claim_sentences._NOT_ALLOWED | claim_sentences._SUBSCRIBERS <= known
    assert claim_sentences.PAID_FOR == proving.PAID_FOR


def test_a_record_of_reading_that_does_not_add_up_is_not_believed() -> None:
    assert isinstance(research_reading({"research_reading": reading()}), ResearchReading)
    wrong: list[dict[str, Any]] = [
        {**reading(), "read": 6}, {**reading(), "read": "5"}, {**reading(), "reasons": {}}, {**reading(), "copies": -1},
        reading(copies=5), reading(not_judged=6), reading(articles=[]),
    ]
    assert [research_reading({"research_reading": record}) for record in [*wrong, None, []]] == [None] * 9
    assert research_reading({}) is None


@pytest.mark.parametrize(
    ("label", "changes", "sentence"),
    [
        (
            "confirmed",
            {"supporting": 2},
            "Two sources that do not copy each other say this. These words are from The Verge, 21 December.",
        ),
        (
            "confirmed",
            {"supporting": 3, "published": None},
            "Three sources that do not copy each other say this. These words are from The Verge. The date of "
            "this article is not known.",
        ),
        ("one_source", {"published": "2025-01-02T09:00:00+00:00"}, "One source says this: The Verge, 2 January 2025."),
        (
            "one_source",
            {"compared": False},
            "One source says this: The Verge, 21 December. It could not be compared with the others.",
        ),
        (
            "one_source",
            {"said_by": "Acme Inc.", "published": "soon"},
            "One source says this: Acme Inc. The date of this article is not known.",
        ),
        ("disputed", {}, "Sources disagree about this."),
        ("not_checked", {"said_by": ""}, "This was not compared with other sources."),
        (
            "one_source",
            {"partly_compared": True},
            "One source says this: The Verge, 21 December. Another article says something close to this, and they could "
            "not be compared.",
        ),
        (
            "one_source",
            {"partly_compared": True, "not_compared_with": [{"publisher": "Herald", "address": "h"}]},
            "One source says this: The Verge, 21 December. Another article, from Herald, says something close to this, "
            "and they could not be compared.",
        ),
        (
            "one_source",
            {
                "partly_compared": True,
                "not_compared_with": [{"publisher": name, "address": name} for name in ("Herald", "Bild", "Wired")],
            },
            "One source says this: The Verge, 21 December. Other articles, from Herald, Bild and Wired, say something "
            "close to this, and they could not be compared.",
        ),
        ("one_source", {"blames": True}, f"One source says this: The Verge, 21 December. {CHECK_IT}"),
        ("disputed", {"blames": True}, f"Sources disagree about this. {CHECK_IT}"),
    ],
)
def test_what_the_sources_do_is_one_plain_sentence(label: Any, changes: dict[str, Any], sentence: str) -> None:
    claim: Any = {
        "claim_id": "c", "text": "t", "verification_status": "unverified", "reviewed_by": None, "supporting": 1,
        "contradicting": 0, "label": label, "quote": "q", "said_by": "The Verge",
        "published": "2026-12-21T09:00:00+00:00", "address": "a", "compared": True, **changes,
    }
    assert sources_say(claim, NOW) == sentence
