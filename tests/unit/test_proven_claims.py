"""Claims are exact words from articles that were read, labelled by the independent sources that bear them out."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.claims import (
    ClaimVerification,
    claim_fingerprint,
    claim_source,
    joined_provenance,
    not_checked_claims,
    propose_excerpt_claims,
    proven_claims,
)
from salience.intelligence.contracts import ClaimInput, OpportunityInput, PackageInput
from salience.intelligence.video_intent import VideoIntent
from salience.research import proof, proving, relative_time
from salience.research.claim_judge import ClaimJudgeUnavailable, ClaimVerdict
from salience.research.claim_words import words_of
from salience.research.proving import FoundSource, KnownArticle, Proven, prove
from salience.research.relevance import RelevanceTopic
from support.claim_fixtures import FORBIDDEN, ScriptedClaimJudge, ScriptedReader, article, not_read

TOPIC = RelevanceTopic("Edge AI chips", "Explain chips for edge AI", "en")
PLANT = "Acme opened a chip plant in Ghent in 2026."
SAME = "The chip plant that Acme opened in Ghent in 2026 employs 300 people."
OTHER = "The mayor of Ghent told a crowd that Acme has no chip plant there and opened none in 2026."
CAMERAS = "Birch Optics sold 40,000 smart cameras to farms in Kenya last year."
DAY = datetime(2026, 2, 28, tzinfo=UTC)
SENSORS = "Dorval Systems shipped its first soil sensors to growers in Peru."


@pytest.fixture(autouse=True)
def today(monkeypatch: pytest.MonkeyPatch) -> None:
    """These articles are of this month, whenever the tests run."""
    monkeypatch.setattr(relative_time, "utcnow", lambda: datetime(2026, 12, 23, 12, tzinfo=UTC))


def found(*articles: Any, **changes: Any) -> list[FoundSource]:
    """The sources these articles are read from, the first the most recent."""
    # Months old, as much of what a search gives is.
    newest = datetime(2026, 3, 1, tzinfo=UTC)
    return [
        replace(FoundSource(a.address, a.title, "", newest - timedelta(days=place)), **changes)
        for place, a in enumerate(articles)
    ]


async def proved(*articles: Any, judge: ScriptedClaimJudge, dated: datetime | None = None, **options: Any) -> Proven:
    """`dated` is what the feed says of all of them."""
    sources = found(*articles, published_at=dated) if dated else found(*articles)
    return await prove(TOPIC, sources, judge=judge, reader=ScriptedReader(*articles), **options)


def says(**words: ClaimVerdict) -> Any:
    """What a passage does to any claim, by a word that is in it."""
    return lambda claim, passage: next((verdict for word, verdict in words.items() if word in passage), "neither")


@pytest.mark.asyncio
async def test_a_claim_is_the_articles_exact_words() -> None:
    typed = "Acme\u00a0opened a “smart” chip plant in Ghent in 2026."
    verge = article("The Verge", "Chips are small.", f"{typed} It is big.")
    result = await proved(verge, judge=ScriptedClaimJudge("Ghent"))

    (claim,) = result.claims
    assert claim.quote == typed and claim.quote in verge.text
    # Read by a person, so with plain spaces.
    assert claim.text == "Acme opened a “smart” chip plant in Ghent in 2026."
    assert (claim.label, claim.article, claim.judge_id) == ("one_source", 0, "scripted-claims")
    assert [(result.articles[s.article].publisher, s.verdict) for s in claim.sources] == [("The Verge", "supports")]


@pytest.mark.asyncio
async def test_a_second_independent_source_confirms_a_claim() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=says(employs="supports"))
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge)

    (claim,) = result.claims
    assert claim.label == "confirmed"
    assert [(s.article, s.verdict) for s in claim.sources] == [(0, "supports"), (1, "supports")]
    assert judge.compared == [(PLANT, (SAME,))]


@pytest.mark.asyncio
async def test_five_articles_from_one_release_count_as_one_source() -> None:
    release = [PLANT, "The plant makes chips for cameras and cars, and Acme wants to hire 300 people there by May."]
    papers = [article(name, *release) for name in ("The Verge", "Wired", "Heise", "Engadget", "Techmeme")]
    judge = ScriptedClaimJudge("Ghent", bears=lambda claim, passage: "supports")
    result = await proved(*papers, judge=judge)

    (claim,) = result.claims
    assert (claim.label, result.copies) == ("one_source", 4)
    assert judge.compared == [], "a copy says nothing about its original"


@pytest.mark.asyncio
async def test_one_contradiction_disputes_a_claim_however_many_support_it() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=says(employs="supports", mayor="contradicts"))
    papers = [article("The Verge", PLANT), article("Wired", SAME), article("Heise", OTHER)]
    result = await proved(*papers, judge=judge)

    (claim,) = result.claims
    assert claim.label == "disputed"
    assert [(s.article, s.verdict) for s in claim.sources] == [(0, "supports"), (1, "supports"), (2, "contradicts")]


BRIBE = "Alan Moxley bribed two planning officers of Ghent in 2026."
BRIBE_AGAIN = "Two officers in Ghent were bribed by Alan Moxley in 2026, and both of them lost their jobs."


@pytest.mark.asyncio
async def test_a_claim_that_blames_someone_is_never_confirmed_whatever_the_judge_says() -> None:
    judge = ScriptedClaimJudge("bribed two", bears=lambda claim, passage: "supports")
    papers = [article("The Verge", BRIBE), article("Wired", BRIBE_AGAIN)]
    result = await proved(*papers, judge=judge)

    (claim,) = result.claims
    assert (claim.label, claim.blames) == ("one_source", True)
    (stored,) = proven_claims(result, {0: "e0", 1: "e1"})
    # The judge's word is kept on record, but nobody is told that a second source says it.
    assert [s["verdict"] for s in stored.claim.provenance["proof"]["sources"]] == ["supports", "supports"]
    assert stored.links == (("e0", "supporting"),)
    assert stored.claim.provenance["proof"]["blames"] is True
    assert claim_source(stored.claim.provenance)["said_by"] == "The Verge"


@pytest.mark.asyncio
async def test_a_disputed_claim_is_not_asked_about_since_nobody_is_offered_it() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "contradicts", blame=lambda claim: "yes")
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge)
    assert [(claim.label, claim.blames) for claim in result.claims] == [("disputed", False)]
    assert judge.blamed == []


@pytest.mark.asyncio
async def test_the_judge_is_asked_once_for_each_claim_in_the_goals_language_whether_it_blames_someone() -> None:
    german = "Der Chiphersteller Acme aus Gent beliefert seit 2026 auch Autohersteller."
    paper = article("Heise", german)
    judge = ScriptedClaimJudge("Gent")
    reader = ScriptedReader(paper)
    result = await prove(replace(TOPIC, language="de"), found(paper), judge=judge, reader=reader)
    assert (judge.blamed, [claim.blames for claim in result.claims]) == ([(german, "de")], [False])


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["yes", "unsure"])
async def test_a_judge_that_is_not_sure_counts_as_blame(answer: Any) -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports", blame=lambda claim: answer)
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge)
    assert [(claim.label, claim.blames) for claim in result.claims] == [("one_source", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [ClaimJudgeUnavailable("it broke"), RuntimeError("PAGE TEXT")])
async def test_no_answer_counts_as_blame(fault: Exception, caplog: pytest.LogCaptureFixture) -> None:
    def fail(statement: str) -> Any:
        raise fault

    result = await proved(article("The Verge", PLANT), judge=ScriptedClaimJudge("Ghent", blame=fail))
    assert [claim.blames for claim in result.claims] == [True]
    assert "PAGE TEXT" not in caplog.text


@pytest.mark.asyncio
async def test_an_answer_that_never_comes_counts_as_blame() -> None:
    class Hanging(ScriptedClaimJudge):
        async def blame(self, statement: str, language: str) -> Any:
            await asyncio.sleep(60)

    result = await proved(article("The Verge", PLANT), judge=Hanging("Ghent"), seconds=0.5)
    assert [claim.blames for claim in result.claims] == [True]


@pytest.mark.asyncio
async def test_comparing_leaves_time_to_ask_whether_a_claim_blames_someone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proving, "_BLAME_SECONDS", 0.3)
    judge = _Slow("Ghent", slow="compare", bears=lambda claim, passage: "supports")
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge, seconds=1.2)
    # The second comparison never ends, and still both claims are asked about.
    assert (len(judge.blamed), [claim.blames for claim in result.claims]) == (2, [False, False])


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["neither", "unchecked"])
async def test_a_source_that_says_neither_or_was_not_checked_changes_nothing(verdict: ClaimVerdict) -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: verdict)
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge)

    (claim,) = result.claims
    assert claim.label == "one_source"
    assert claim.sources[1].verdict == verdict


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [ClaimJudgeUnavailable("the claim judge took too long"), RuntimeError("PAGE TEXT")])
async def test_a_claim_that_could_not_be_compared_stays_with_one_source(
    fault: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    judge = ScriptedClaimJudge("opened a chip", compare_fails=fault)
    with caplog.at_level(logging.WARNING):
        result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge)

    (claim,) = result.claims
    assert (claim.label, [s.verdict for s in claim.sources]) == ("one_source", ["supports", "unchecked"])
    assert "PAGE TEXT" not in caplog.text and "judge" in caplog.text


@pytest.mark.asyncio
async def test_an_article_that_could_not_be_judged_is_counted_and_the_others_go_on() -> None:
    judge = ScriptedClaimJudge(
        "Ghent",
        "Kenya",
        pick_fails=lambda sentences: ClaimJudgeUnavailable("it broke") if PLANT in sentences else None,
    )
    result = await proved(article("The Verge", PLANT), article("Wired", CAMERAS), judge=judge)

    assert result.not_judged == 1
    assert [claim.text for claim in result.claims] == [CAMERAS]


@pytest.mark.asyncio
async def test_an_article_without_a_good_sentence_is_no_fault() -> None:
    result = await proved(article("The Verge", PLANT), judge=ScriptedClaimJudge("nothing"))
    assert (result.claims, result.not_judged) == ((), 0)

    # With nothing to offer, the judge is not even asked.
    judge = ScriptedClaimJudge("They")
    result = await proved(article("The Verge", "They opened it for 300 people in May 2026."), judge=judge)
    assert (result.claims, result.not_judged, judge.shown) == ((), 0, [])


@pytest.mark.asyncio
async def test_a_page_that_was_not_read_supports_nothing_and_keeps_its_reason() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    verge, wired = article("The Verge", PLANT), article("Wired", SAME)
    only_headline = replace(not_read("Heise", "Only its headline is known."), state="headline_only")
    papers = [verge, not_read("Bild"), only_headline, wired]
    reader = ScriptedReader(verge, not_read("Bild"), only_headline)
    result = await prove(TOPIC, found(*papers), judge=judge, reader=reader)

    states = [(a.publisher, a.state, a.reason) for a in result.articles]
    assert states == [
        ("The Verge", "read", ""),
        ("Bild", "not_read", FORBIDDEN),
        ("Heise", "headline_only", "Only its headline is known."),
        # The reader broke on this one, which is no reason to give up the others.
        ("wired.example", "not_read", "The page could not be read."),
    ]
    (claim,) = result.claims
    assert (claim.label, len(claim.sources)) == ("one_source", 1)


@pytest.mark.asyncio
async def test_words_a_person_turned_down_are_not_offered_again_from_any_source() -> None:
    judge = ScriptedClaimJudge("Ghent", "Kenya")
    retold = "ACME opened a chip\u00a0plant in Ghent in 2026."
    papers = [article("The Verge", PLANT, CAMERAS), article("Wired", retold)]
    result = await proved(*papers, judge=judge, turned_down=frozenset({words_of(PLANT)}))

    assert [claim.text for claim in result.claims] == [CAMERAS]
    assert result.already_turned_down == 1, "the same words twice are one claim"
    assert all(PLANT not in shown and retold not in shown for _, shown in judge.shown)


def test_claims_are_the_same_by_their_words_alone() -> None:
    assert words_of("“Acme’s  plant,” she said") == words_of("\"Acme's plant,\" she said.")
    assert words_of("It is ‘smart’ today.") == words_of("It is “smart” today.") == words_of("It is 'smart' today.")
    assert words_of("Acme’s plant didn’t open") == words_of("Acme's plant didn't open") != words_of("Acmes plant")
    assert words_of("It cost $5 more") != words_of("It cost €5 more")
    assert words_of("It rose 1.5 million") != words_of("It rose 1-5 million")
    assert words_of("It fell by 10² units") != words_of("It fell by 102 units")
    assert words_of("Acme opened it") != words_of("Acme did not open it")


@pytest.mark.asyncio
async def test_the_most_recent_articles_are_read_and_the_rest_counted() -> None:
    papers = [article(f"Paper {n}", f"Acme opened chip plant number {n} in Ghent in 2026.") for n in range(11)]
    sources = found(*papers)
    # Without a date it comes after those that have one.
    sources[0] = replace(sources[0], published_at=None)
    reader = ScriptedReader(*papers)
    result = await prove(TOPIC, sources[::-1], judge=ScriptedClaimJudge("Ghent"), reader=reader)

    assert [a.publisher for a in result.articles] == [f"Paper {n}" for n in range(1, 9)]
    assert (len(reader.asked), result.not_considered) == (8, 3)


@pytest.mark.asyncio
async def test_a_date_that_cannot_be_true_counts_as_none() -> None:
    papers = [article(f"Paper {n}", f"Acme opened plant {n} in Ghent.", published_at=None) for n in range(3)]
    sources = found(*papers)
    sources[2] = replace(sources[2], published_at=datetime(2099, 1, 1, tzinfo=UTC))
    sources[1] = replace(sources[1], published_at=datetime(1901, 1, 1, tzinfo=UTC))
    result = await prove(TOPIC, sources[::-1], judge=ScriptedClaimJudge("x"), reader=ScriptedReader(*papers))
    assert [(a.publisher, a.published_at is None) for a in result.articles] == [
        ("Paper 0", False), ("Paper 2", True), ("Paper 1", True),
    ]


@pytest.mark.asyncio
async def test_two_papers_that_give_themselves_the_same_name_are_still_one_source() -> None:
    here = replace(article("times.example", PLANT), calls_itself="The Daily Times")
    there = replace(article("dt.example", SAME), calls_itself="The Daily Times")
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    result = await proved(here, there, judge=judge)
    assert (result.copies, [claim.label for claim in result.claims]) == (1, ["one_source"])


DENIAL = "The mayor of Ghent told a crowd that Acme has no chip plant there and opened none in 2026."


def _denied(claim: str, passage: str) -> ClaimVerdict:
    return "contradicts" if "opened none" in passage else "supports"


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["one name", "through a third", "through a third that cites both"])
async def test_no_grouping_can_hide_a_contradiction(how: str) -> None:
    claims, denies = article("Orbit", PLANT), article("Herald", DENIAL)
    third = article("Third", "Rain fell on the coast, Orbit reported on Friday, and Herald reported it on Sunday.")
    papers = [claims, denies]
    if how == "one name":
        papers[0] = replace(claims, calls_itself="Herald")
    elif how == "through a third":
        papers.append(replace(third, calls_itself="Herald"))
    else:
        papers.append(third)
    judge = ScriptedClaimJudge("opened a chip", bears=_denied)
    result = await proved(*papers, judge=judge)

    assert result.copies == len(papers) - 1, "they are taken for one source"
    (claim,) = result.claims
    assert claim.label == "disputed"
    assert (claim.sources[1].article, claim.sources[1].words) == (1, DENIAL)


@pytest.mark.asyncio
async def test_support_from_the_claims_own_group_still_counts_for_nothing() -> None:
    papers = [replace(article("Orbit", PLANT), calls_itself="Herald"), article("Herald", SAME)]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    (claim,) = (await proved(*papers, judge=judge)).claims
    assert (claim.label, len(claim.sources), len(judge.compared)) == ("one_source", 1, 1)


LINES = [f"Item number {n} in the report of the city council speaks about roads and schools." for n in range(8)]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["one sentence turned round", "two pages of one site"])
async def test_neither_a_copy_nor_a_page_of_the_same_site_can_hide_a_contradiction(how: str) -> None:
    if how == "one sentence turned round":
        papers = [article("Orbit", *LINES, PLANT), article("Herald", *LINES, DENIAL)]
    else:
        papers = [
            article("Orbit", PLANT, address="https://evil.blogspot.example/a"),
            article("Herald", DENIAL, address="https://herald.blogspot.example/a"),
        ]
    result = await proved(*papers, judge=ScriptedClaimJudge("opened a chip", bears=_denied))
    assert result.copies == 1
    assert [(claim.label, claim.sources[-1].words) for claim in result.claims] == [("disputed", DENIAL)]


@pytest.mark.asyncio
async def test_true_copies_cost_no_question() -> None:
    papers = [article(f"Paper {n}", *LINES, PLANT) for n in range(6)]
    judge = ScriptedClaimJudge("opened a chip")
    result = await proved(*papers, judge=judge)
    assert (judge.compared, [claim.partly_compared for claim in result.claims]) == ([], [False])


@pytest.mark.asyncio
async def test_the_closest_passage_of_every_article_comes_first_whatever_its_group() -> None:
    between = "People came to look at it. They had lunch there. It was a cold day."
    papers = [article("Orbit", PLANT)]
    for n in range(1, 7):
        lines = (f"{n}{n} people saw that Acme opened a plant.", between, f"Acme has chip plant {n}{n}.")
        papers.append(article(f"Paper {n}", *lines))
    # The closest of all, from an article that is taken for the claim's own source.
    papers.append(replace(article("Herald", DENIAL), calls_itself="Orbit"))
    judge = ScriptedClaimJudge("opened a chip")
    await proved(*papers, judge=judge)
    ((_, passages),) = judge.compared
    assert (len(passages), passages[0]) == (8, DENIAL)
    assert sorted(passage[:2] for passage in passages[1:7]) == ["11", "22", "33", "44", "55", "66"]


class _Reaches(ScriptedClaimJudge):
    """Answers only the first passages, as the Mac's program does when its time is up."""

    def __init__(self, reach: int, *words: str, **options: Any) -> None:
        super().__init__(*words, **options)
        self._reach = reach

    async def compare(self, claim: str, passages: Sequence[str]) -> Any:
        told = await super().compare(claim, passages)
        return replace(told, verdicts=tuple(v if n < self._reach else "unchecked" for n, v in enumerate(told.verdicts)))


@pytest.mark.asyncio
async def test_support_that_came_before_the_time_was_up_does_not_confirm_a_claim() -> None:
    papers = [article("Orbit", PLANT), article("Wired", SAME), article("Herald", DENIAL)]
    result = await proved(*papers, judge=_Reaches(1, "opened a chip", bears=_denied))
    (claim,) = result.claims
    assert (claim.label, claim.partly_compared) == ("one_source", True)
    (stored,) = proven_claims(result, {0: "e0", 1: "e1", 2: "e2"})
    assert (stored.links, stored.claim.provenance["proof"]["partly_compared"]) == ((("e0", "supporting"),), True)


@pytest.mark.asyncio
async def test_a_judge_that_failed_leaves_a_mark_also_inside_the_claims_own_group() -> None:
    papers = [replace(article("Orbit", PLANT), calls_itself="Herald"), article("Herald", DENIAL)]
    judge = ScriptedClaimJudge("opened a chip", compare_fails=RuntimeError("x"))
    assert [claim.partly_compared for claim in (await proved(*papers, judge=judge)).claims] == [True]


@pytest.mark.asyncio
async def test_only_a_close_passage_without_a_verdict_leaves_a_mark_and_never_on_a_disputed_claim() -> None:
    far = "Its owner Acme makes a chip for cars that no other firm in the whole country has ever tried to sell."
    unanswered = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "unchecked")
    result = await proved(article("Orbit", PLANT), article("Wired", far), judge=unanswered)
    assert len(unanswered.compared) == 1
    assert [(claim.label, claim.partly_compared) for claim in result.claims] == [("one_source", False)]

    papers = [article("Orbit", PLANT), article("Herald", DENIAL), article("Wired", SAME)]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda c, p: "contradicts" if p == DENIAL else "unchecked")
    result = await proved(*papers, judge=judge)
    assert [(claim.label, claim.partly_compared) for claim in result.claims] == [("disputed", False)]


@pytest.mark.asyncio
async def test_a_close_passage_beyond_the_limit_leaves_a_mark() -> None:
    between = "People came to look at it. They had lunch there. It was a cold day."
    papers = [article("Orbit", PLANT, *LINES)]
    for n in range(1, 8):
        again = f"Page {n} adds that in Ghent Acme has a chip plant."
        papers.append(article(f"Paper {n}", f"Page {n}: Acme opened a chip plant in Ghent.", between, again))
    result = await proved(*papers, judge=ScriptedClaimJudge("in 2026"))
    assert [claim.partly_compared for claim in result.claims] == [True]


def _herald(paper: Any) -> dict[str, list[KnownArticle]]:
    return {words_of(PLANT): [KnownArticle("Herald", paper.address)]}


@pytest.mark.asyncio
async def test_an_article_that_got_no_verdict_is_read_before_newer_ones() -> None:
    herald = article("Herald", DENIAL)
    newer = [article("Orbit", PLANT), *(article(f"Paper {n}", LINES[n % len(LINES)]) for n in range(9))]
    judge = ScriptedClaimJudge("opened a chip", bears=_denied)
    result = await proved(*newer, herald, judge=judge, to_compare=_herald(herald))
    assert len(result.articles) == 8 and result.not_considered == 3
    assert [claim.label for claim in result.claims] == ["disputed"]
    # Without the note it is too old to be read.
    assert [claim.label for claim in (await proved(*newer, herald, judge=judge)).claims] == ["one_source"]


@pytest.mark.asyncio
async def test_articles_to_compare_never_take_more_than_half_of_the_places() -> None:
    newer = [article("Orbit", PLANT), *(article(f"Paper {n}", LINES[n % len(LINES)]) for n in range(7))]
    old = [article(f"Old {n}", CAMERAS) for n in range(8)]
    known = {words_of(PLANT): [KnownArticle(a.publisher, a.address) for a in old]}
    reader = ScriptedReader(*newer, *old)
    await prove(TOPIC, found(*newer, *old), judge=ScriptedClaimJudge("x"), reader=reader, to_compare=known)
    asked = [address for address, *_ in reader.asked]
    assert (len(asked), len({a.address for a in old} & set(asked))) == (8, 4)


@pytest.mark.asyncio
async def test_an_article_is_read_by_its_address_only_when_its_claim_is_met_again() -> None:
    orbit, herald = article("Orbit", PLANT), article("Herald", DENIAL, CAMERAS)
    for word, asked in (("opened a chip", 2), ("nothing", 1)):
        reader = ScriptedReader(orbit, herald)
        judge = ScriptedClaimJudge(word, "Birch", bears=_denied)
        result = await prove(TOPIC, found(orbit), judge=judge, reader=reader, to_compare=_herald(herald))
        assert len(reader.asked) == asked
        # Nobody judged whether it is about this run's topic, so no new claim is taken from it.
        assert len(judge.shown) == 1
        assert result.found == (0, herald.address)[:asked]
        assert [claim.label for claim in result.claims] == ["disputed"][: asked - 1]
    judge = ScriptedClaimJudge("opened a chip")
    listed = found(orbit, feed_text=" ".join([PLANT, *LINES]), published_at=datetime(2026, 12, 22, tzinfo=UTC))
    result = await prove(TOPIC, listed, judge=judge, reader=None, to_compare=_herald(herald))
    # With reading off no page is asked for, and the mark stays.
    assert (len(result.articles), [claim.partly_compared for claim in result.claims]) == (1, [True])


@pytest.mark.asyncio
async def test_what_got_no_verdict_before_is_asked_about_first_and_the_untried_article_is_the_next_to_be_read() -> None:
    papers = [article("Orbit", PLANT), article("Wired", SAME), article("Herald", "Acme opened no plant in Ghent.")]
    judge = _Reaches(1, "opened a chip")
    (claim,) = (await proved(*papers, judge=judge, to_compare=_herald(papers[2]))).claims
    assert [known.publisher for known in claim.not_compared_with] == ["Wired"]

    gone = [KnownArticle(f"Old {n}", f"https://old{n}.example/a") for n in range(5)]
    judge = ScriptedClaimJudge("opened a chip")
    (claim,) = (await proved(papers[0], judge=judge, to_compare={words_of(PLANT): gone})).claims
    assert claim.not_compared_with == (gone[4], *gone[:4])


@pytest.mark.asyncio
async def test_an_article_stays_noted_when_the_same_words_in_another_got_no_verdict_either() -> None:
    papers = [article("Orbit", PLANT), article("Wired", DENIAL, CAMERAS), article("Herald", DENIAL, SENSORS)]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "unchecked")
    (claim,) = (await proved(*papers, judge=judge, to_compare=_herald(papers[2]))).claims
    assert "Herald" in [known.publisher for known in claim.not_compared_with]


@pytest.mark.asyncio
@pytest.mark.parametrize("now", [CAMERAS, "Acme will have a chip for cars soon."])
async def test_an_article_without_the_close_words_any_more_leaves_the_mark(now: str) -> None:
    orbit, herald = article("Orbit", PLANT), article("Herald", now)
    judge = ScriptedClaimJudge("opened a chip")
    (claim,) = (await proved(orbit, herald, judge=judge, to_compare=_herald(herald))).claims
    assert (claim.label, claim.not_compared_with) == ("one_source", (KnownArticle("Herald", herald.address),))


@pytest.mark.asyncio
async def test_every_close_passage_of_a_copy_that_got_no_verdict_is_asked_about() -> None:
    near = "Acme opened a chip plant in Ghent in 2026, it said."
    orbit = article("Orbit", PLANT, address="https://herald.example/other")
    herald = article("Herald", near, DENIAL)
    judge = ScriptedClaimJudge("opened a chip plant in Ghent in 2026.", bears=_denied)
    (claim,) = (await proved(orbit, herald, judge=judge)).claims
    # Only its closest passage was asked about, so this settles nothing that another run noted.
    assert (claim.label, claim.compared_with) == ("one_source", frozenset())
    result = await proved(orbit, herald, judge=judge, to_compare=_herald(herald))
    assert [claim.label for claim in result.claims] == ["disputed"]


@pytest.mark.asyncio
async def test_a_claim_from_a_site_whose_address_accuses_somebody_counts_as_blame() -> None:
    paper = article("voltway-steals.com", PLANT, address="https://voltway-steals.com/a")
    judge = ScriptedClaimJudge("opened a chip")
    (claim,) = (await proved(paper, judge=judge)).claims
    assert (claim.blames, claim.label, judge.blamed) == (True, "one_source", [])


@pytest.mark.asyncio
async def test_the_words_that_contradict_a_claim_are_kept_short_whatever_judge_is_used() -> None:
    long = OTHER.rstrip(".") + ", and so it went on" * 12_000 + "."
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "contradicts")
    (claim,) = (await proved(article("The Verge", PLANT), article("Heise", long), judge=judge)).claims
    words = claim.sources[1].words
    assert 0 < len(words) <= 1_200 and words.removesuffix(" …") in long


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Short and whole.", "Short and whole."),
        (f"The first sentence is finished. Then {'word ' * 400}end.", "The first sentence is finished. …"),
        ("word " * 400, ("word " * 239).strip() + " …"),
        ("x" * 5_000, "x" * 1_198 + " …"),
    ],
    ids=["short", "at a sentence", "at a word", "no space"],
)
def test_long_words_end_at_a_sentence_where_they_can(text: str, kept: str) -> None:
    assert proving._shortened(text) == kept


@pytest.mark.asyncio
async def test_an_article_found_twice_is_read_once() -> None:
    verge = article("The Verge", PLANT)
    through_search = f"https://www.bing.com/news/apiclick.aspx?ref=x&url={verge.address.replace('/', '%2f')}&c=1"
    reader = ScriptedReader(verge)
    sources = [FoundSource(verge.address, "A", "", DAY), FoundSource(through_search, "B", "", None)]
    result = await prove(TOPIC, sources, judge=ScriptedClaimJudge("Ghent"), reader=reader)

    assert [asked[:2] for asked in reader.asked] == [(verge.address, "A")]
    assert (len(result.articles), result.not_considered) == (1, 0)


@pytest.mark.asyncio
async def test_no_more_than_forty_sentences_are_shown_in_the_articles_order() -> None:
    lines = [f"Acme opened chip plant number {n} in Ghent in 2026." for n in range(60)]
    judge = ScriptedClaimJudge("Ghent")
    result = await proved(article("The Verge", *lines), judge=judge)

    ((topic, shown),) = judge.shown
    assert (topic, list(shown)) == (TOPIC, lines[:40])
    assert len(result.claims) == 3


@pytest.mark.asyncio
async def test_the_sentence_before_is_shown_but_never_becomes_a_claim() -> None:
    before = "It is false, she told them."
    judge = ScriptedClaimJudge("false", "Ghent")
    result = await proved(article("The Verge", CAMERAS, f"{before} {PLANT}"), judge=judge)

    ((_, shown),) = judge.shown
    assert shown == (CAMERAS, before, PLANT)
    assert [claim.text for claim in result.claims] == [PLANT]


@pytest.mark.asyncio
async def test_only_sentences_that_stand_alone_in_the_goals_language_are_offered() -> None:
    german = "Der Chiphersteller Acme aus Gent beliefert seit 2026 auch Autohersteller."
    judge = ScriptedClaimJudge("Gent")
    paper = article("Heise", german)
    assert (await proved(paper, judge=judge)).claims == ()
    german_topic = replace(TOPIC, language="de")
    result = await prove(german_topic, found(paper), judge=judge, reader=ScriptedReader(paper))
    assert [claim.text for claim in result.claims] == [german]


@pytest.mark.asyncio
async def test_a_run_takes_twelve_claims_and_the_best_supported_come_first() -> None:
    papers = [
        article(f"Paper {n}", *(f"{name} sold {n}{m} {goods} here in Ghent." for m in (1, 2, 3)))
        for n, (name, goods) in enumerate([
            ("Audi", "cars"), ("Bosch", "drills"), ("Canon", "cameras"), ("Dell", "laptops"), ("Epson", "printers"),
        ])
    ]
    papers.append(article("The Verge", PLANT))
    papers.append(article("Wired", SAME))
    judge = ScriptedClaimJudge(
        "Ghent", bears=lambda claim, passage: "supports" if (claim, passage) == (PLANT, SAME) else "neither"
    )
    result = await proved(*papers, judge=judge)

    assert len(result.claims) == len(judge.compared) == 12
    assert result.not_compared == 5
    assert (result.claims[0].text, result.claims[0].label) == (PLANT, "confirmed")
    assert {claim.label for claim in result.claims[1:]} == {"one_source"}
    # Then as recent as they are.
    rest = [claim.article for claim in result.claims[1:]]
    assert rest == sorted(rest)


@pytest.mark.asyncio
async def test_the_closest_passage_of_every_other_source_is_compared_first() -> None:
    between = "People came to look at it. They had lunch there. It was a cold day."
    papers = [article("The Verge", PLANT)]
    papers += [
        article(
            f"Paper {n}", f"{n}{n} people saw that Acme opened a plant.", between, f"Acme makes chip {n}{n} for cars."
        )
        for n in range(1, 6)
    ]
    papers.append(article("Wired", SAME))
    judge = ScriptedClaimJudge("opened a chip")
    await proved(*papers, judge=judge)

    ((claim, passages),) = judge.compared
    assert claim == PLANT
    assert len(passages) == 8
    assert passages[0] == SAME, "the closest"
    assert sorted(p[:2] for p in passages[1:6]) == ["11", "22", "33", "44", "55"], "then one of every source"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("claim", "passage"),
    [
        (PLANT, "Acme sells cameras, phones and cars to farmers in Peru."),
        # Two of its twelve main words.
        (
            "Acme opened a chip plant in Ghent in 2026 that employs 300 people and makes radio parts for cars.",
            "Acme people met farmers in Peru to sell them cameras.",
        ),
    ],
    ids=["one word", "few of many words"],
)
async def test_a_passage_that_shares_little_is_not_worth_asking_about(claim: str, passage: str) -> None:
    judge = ScriptedClaimJudge("Ghent")
    papers = [article("The Verge", claim), article("Wired", passage)]
    result = await proved(*papers, judge=judge)

    assert judge.compared == []
    # Nothing it says bears on the claim, so it is not listed as a source of it.
    assert [s.article for s in result.claims[0].sources] == [0]


@pytest.mark.asyncio
async def test_the_same_words_in_two_articles_are_one_claim() -> None:
    judge = ScriptedClaimJudge("Ghent")
    long = "Birch Optics sells cameras to farms, and nobody else in Kenya does that at such a low price today."
    result = await proved(article("The Verge", PLANT), article("Wired", PLANT, long, long), judge=judge)
    assert [(claim.text, claim.article) for claim in result.claims] == [(PLANT, 0)]


@pytest.mark.asyncio
async def test_without_a_reader_only_what_the_feed_holds_is_used() -> None:
    lines = [f"Acme opened chip plant number {n} in Ghent for its phones." for n in range(10)]
    sources = [
        FoundSource("https://verge.example/a", "Acme opens chip plants", "\n\n".join(lines), DAY),
        FoundSource("https://wired.example/b", "Acme opens chip plants", "Acme opened a chip plant.", DAY - timedelta(days=1)),
        FoundSource("https://news.google.com/rss/articles/x", "Acme opens chip plants", "\n\n".join(lines), None),
    ]
    judge = ScriptedClaimJudge("Ghent")
    result = await prove(TOPIC, sources, judge=judge, reader=None)

    assert [(a.publisher, a.state) for a in result.articles] == [
        ("verge.example", "read"),
        ("wired.example", "headline_only"),
        # Nobody could say who says it.
        ("", "headline_only"),
    ]
    assert len(judge.shown) == 1
    assert {claim.article for claim in result.claims} == {0}
    assert all(a.reason for a in result.articles[1:])
    assert result.articles[0].published_at == DAY


@pytest.mark.asyncio
async def test_the_feed_says_when_an_article_came_out_if_its_page_does_not() -> None:
    undated, dated = article("The Verge", PLANT, published_at=None), article("Wired", CAMERAS, published_at=_of(1))
    judge, reader = ScriptedClaimJudge("Ghent"), ScriptedReader(undated, dated)
    result = await prove(TOPIC, found(undated, dated, published_at=DAY), judge=judge, reader=reader)
    assert [a.published_at for a in result.articles] == [DAY, dated.published_at]


@pytest.mark.asyncio
async def test_a_page_that_never_ends_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proving, "_READING_SECONDS", 0.05)
    verge, wired = article("The Verge", PLANT), article("Wired", SAME)
    reader = ScriptedReader(verge, wired, slow={wired.address: 60})
    result = await prove(TOPIC, found(verge, wired), judge=ScriptedClaimJudge("Ghent"), reader=reader)

    assert [(a.state, a.reason) for a in result.articles] == [
        ("read", ""),
        ("not_read", "There was no time left to read it."),
    ]
    assert [claim.text for claim in result.claims] == [PLANT]


class _Slow(ScriptedClaimJudge):
    """Takes a while for the tasks that are named."""

    def __init__(self, *words: str, slow: str, **options: Any) -> None:
        super().__init__(*words, **options)
        self._slow = slow

    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str]) -> Any:
        if self._slow == "pick" and self.shown:
            await asyncio.sleep(60)
        return await super().pick(topic, sentences)

    async def compare(self, claim: str, passages: Sequence[str]) -> Any:
        if self._slow == "compare" and self.compared:
            await asyncio.sleep(60)
        return await super().compare(claim, passages)


@pytest.mark.asyncio
async def test_what_there_was_no_time_for_is_said_and_the_rest_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proving, "_BLAME_SECONDS", 0.05)
    papers = [article("The Verge", PLANT), article("Wired", SAME), article("Heise", CAMERAS)]
    result = await proved(*papers, judge=_Slow("Ghent", "Kenya", slow="pick"), seconds=0.6)
    assert (result.not_judged, [claim.text for claim in result.claims]) == (2, [PLANT])

    judge = _Slow("Ghent", slow="compare", bears=lambda claim, passage: "supports")
    result = await proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge, seconds=0.6)
    assert [(c.label, c.sources[1].verdict) for c in result.claims] == [
        ("confirmed", "supports"),
        ("one_source", "unchecked"),
    ]


@pytest.mark.asyncio
async def test_a_run_that_is_stopped_ends_at_once() -> None:
    judge = _Slow("Ghent", slow="pick")
    running = asyncio.create_task(proved(article("The Verge", PLANT), article("Wired", SAME), judge=judge))
    async with asyncio.timeout(5):
        while not judge.shown:
            await asyncio.sleep(0.01)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running


@pytest.mark.asyncio
async def test_a_judge_that_points_nowhere_is_not_believed() -> None:
    class Astray(ScriptedClaimJudge):
        async def pick(self, topic: RelevanceTopic, sentences: Sequence[str]) -> Any:
            return replace(await super().pick(topic, sentences), numbers=(1, 9))

    result = await proved(article("The Verge", PLANT), judge=Astray("Ghent"))
    assert (result.claims, result.not_judged) == ((), 1)


@pytest.mark.asyncio
async def test_words_that_are_not_in_the_text_make_no_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof, "sentences", lambda text: ("Acme closed its chip plant in Ghent in 2026.",))
    assert (await proved(article("The Verge", PLANT), judge=ScriptedClaimJudge("Ghent"))).claims == ()


# --- When it was, and who paid for it ---------------------------------------------------------------------------------


def _of(month: int, year: int = 2026) -> datetime:
    return datetime(year, month, 27, tzinfo=UTC)


@pytest.mark.asyncio
async def test_words_like_this_year_are_said_with_their_month_or_not_used() -> None:
    papers = [
        article("CIO", "Birch will spend $261 billion on chips this year.", published_at=_of(3)),
        article("Wired", "Dorval will spend $5 billion on sensors this year.", published_at=_of(3, 2025)),
        article("Heise", "Corvid will spend $7 billion on screens this year.", published_at=None),
        article("Orbit", "Elmwood spent $9 billion on cameras in 2024.", published_at=_of(3, 2025)),
        article("Herald", "Fennel spent $3 billion on cables in 2025.", published_at=_of(3)),
    ]
    sources = [replace(source, published_at=None) for source in found(*papers)]
    judge = ScriptedClaimJudge("spen")
    result = await prove(TOPIC, sources, judge=judge, reader=ScriptedReader(*papers))
    stored = proven_claims(result, {place: f"e{place}" for place in range(5)})
    sources_of = {c.claim.text.split()[0]: claim_source(c.claim.provenance) for c in stored}
    assert [sources_of[name]["said_when"] for name in ("Birch", "Elmwood", "Fennel")] == [
        "March 2026", "March 2025", "March 2026",
    ]
    assert len(stored) == 3
    assert sources_of["Birch"]["said_by"] == "CIO"


@pytest.mark.asyncio
async def test_the_month_follows_the_label_and_the_words() -> None:
    judge = ScriptedClaimJudge("opened a chip", "will open", bears=lambda claim, passage: "supports")
    plan, same = "Acme will open a chip plant in Kenya in 2027.", "In 2027 Acme will open its plant for chips in Kenya."
    papers = [article("Orbit", PLANT, *LINES, plan), article("Wired", SAME, CAMERAS, SENSORS, same)]
    stored = {c.claim.text: c.claim.provenance for c in await _stored(judge, *papers)}
    said = {text: (p["proof"]["label"], p["proof"]["said_when"]) for text, p in stored.items()}
    assert (said[PLANT], said[plan]) == (("confirmed", ""), ("confirmed", "March 2026"))
    # Another run notes an article that nobody compared: now it is one source's again, and said with its month.
    noted = {"proof": {**stored[PLANT]["proof"], "not_compared_with": [{"publisher": "Herald", "address": "h"}]}}
    joined = joined_provenance(noted, stored[PLANT], frozenset(), {})
    assert (joined["proof"]["label"], joined["proof"]["said_when"]) == ("one_source", "March 2026")
    # A later cycle that finds it in an article of another month says that month, and who says it there.
    later = {"proof": {**stored[plan]["proof"], "label": "one_source", "said_by": "Bild",
                       "published_at": "2026-11-02T00:00:00+00:00"}}
    source = claim_source(joined_provenance(stored[plan], later, frozenset(), {}))
    assert (source["said_by"], source["said_when"]) == ("Bild", "November 2026")
    # A brief written later, or from what was stored before the month was, works it out again.
    old = {**stored[PLANT], "proof": {k: v for k, v in stored[PLANT]["proof"].items() if k != "said_when"}}
    assert claim_source(old)["said_when"] == ""
    old["proof"]["published_at"] = "2025-03-01T00:00:00+00:00"
    assert claim_source(old)["said_when"] == "March 2025"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page", "feed", "said"),
    [
        (datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 5, 1, tzinfo=UTC), "May 2026"),
        (datetime(2026, 5, 1, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC), "May 2026"),
        # More than a year apart: one of them is false, and nobody knows which.
        (datetime(2026, 12, 20, tzinfo=UTC), datetime(2019, 5, 1, tzinfo=UTC), ""),
        (datetime(1996, 3, 1, tzinfo=UTC), datetime(2026, 12, 22, tzinfo=UTC), ""),
        (None, datetime(2026, 11, 20, tzinfo=UTC), "November 2026"),
        (datetime(2026, 11, 20, tzinfo=UTC), None, "November 2026"),
        (datetime(2026, 11, 20, tzinfo=UTC), datetime(1994, 12, 31, tzinfo=UTC), "November 2026"),
        (datetime(1994, 12, 31, tzinfo=UTC), datetime(2026, 11, 20, tzinfo=UTC), "November 2026"),
        (datetime(2026, 11, 20, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC), "November 2026"),
        (None, None, ""),
    ],
)
async def test_the_earlier_of_two_dates_is_the_articles(page: Any, feed: Any, said: str) -> None:
    paper = article("Orbit", "Acme sells its robots to 300 farms in Kenya.", published_at=page)
    sources = [FoundSource(paper.address, paper.title, "", feed)]
    result = await prove(TOPIC, sources, judge=ScriptedClaimJudge("Kenya"), reader=ScriptedReader(paper))
    (claim,) = proven_claims(result, {0: "e"})
    assert claim_source(claim.claim.provenance)["said_when"] == said


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "said"),
    [
        ("2019/05/robots", ""), ("news/2019-05-12/robots", ""), ("2025/01/robots", ""), ("2024/robots", ""),
        ("2024-toyota-robots", "November 2026"), ("2019-05-robots-in-ghent", "November 2026"),
        ("2026/10/robots", "November 2026"), ("2025/robots", "November 2026"), ("2025/12/robots", "November 2026"),
        # No year of an article.
        ("a/3855254/robots", "November 2026"), ("the-2019-robots", "November 2026"), ("2099/robots", "November 2026"),
        ("1900/robots", "November 2026"), ("a?from=/2019/05/", "November 2026"),
    ],
)
async def test_a_year_in_the_address_can_show_that_a_date_is_false(path: str, said: str) -> None:
    text = "Acme sells its robots to 300 farms in Kenya."
    paper = article("Orbit", text, address=f"https://orbit.example/{path}", published_at=_of(11))
    result = await proved(paper, judge=ScriptedClaimJudge("Kenya"), dated=_of(11))
    (claim,) = proven_claims(result, {0: "e"})
    assert claim_source(claim.claim.provenance)["said_when"] == said


@pytest.mark.asyncio
async def test_a_false_early_date_is_never_said_as_a_fact() -> None:
    papers = [article("Orbit", PLANT, published_at=datetime(1996, 3, 1, tzinfo=UTC)), article("Wired", SAME)]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    result = await proved(*papers, judge=judge, dated=datetime(2026, 12, 22, tzinfo=UTC))
    assert [claim.label for claim in result.claims] == ["one_source"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page", "others", "label"),
    [
        (datetime(1996, 3, 1, tzinfo=UTC), [_of(10)], "one_source"),
        (datetime(2025, 3, 1, tzinfo=UTC), [_of(10), _of(11)], "one_source"),
        # Nobody knows how far away the only other source is.
        (_of(11), [None], "one_source"),
        (_of(1), [_of(10)], "confirmed"),
        (_of(11), [datetime(2019, 5, 1, tzinfo=UTC), _of(10)], "confirmed"),
    ],
)
async def test_a_claim_far_in_time_from_all_its_support_is_said_with_its_source(
    page: datetime, others: list[datetime | None], label: str
) -> None:
    texts = (SAME, "Since 2026 Acme has a chip plant in Ghent, opened for its cameras, a union says.")
    papers = [article("Orbit", PLANT, published_at=page)]
    papers += [article(f"Paper {n}", text, published_at=day) for n, (text, day) in enumerate(zip(texts, others))]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    sources = [FoundSource(a.address, a.title, "", None) for a in papers]
    result = await prove(TOPIC, sources, judge=judge, reader=ScriptedReader(*papers))
    claim = proven_claims(result, {place: f"e{place}" for place in range(3)})[0].claim.provenance
    assert claim["proof"]["label"] == label
    if label == "one_source":
        said = claim_source(claim)
        assert (said["said_by"], bool(said["said_when"]), len(claim["evidence_relations"])) == ("Orbit", True, 1)


@pytest.mark.asyncio
async def test_what_holds_a_claim_back_stays_when_another_run_does_not_see_it() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    accusing = article("voltway-steals.com", PLANT, address="https://voltway-steals.com/a")
    before = (await _stored(judge, accusing))[0].claim.provenance
    assert before["proof"]["blames"] is True
    # The same words on a clean site without a date: the first source is named again, and it still accuses.
    clean = article("Orbit", PLANT, published_at=None)
    result = await prove(
        TOPIC, [FoundSource(clean.address, "", "", None)], judge=judge, reader=ScriptedReader(clean)
    )
    joined = joined_provenance(before, proven_claims(result, {0: "e"})[0].claim.provenance, frozenset(), {})
    assert (joined["proof"]["said_by"], joined["proof"]["blames"]) == ("voltway-steals.com", True)
    # Also when this run would confirm it.
    confirmed = (await _stored(judge, article("Orbit", PLANT), article("Wired", SAME)))[0].claim.provenance
    assert confirmed["proof"]["label"] == "confirmed"
    joined = joined_provenance(before, confirmed, frozenset(), {})
    assert (joined["proof"]["label"], joined["proof"]["blames"]) == ("one_source", True)
    assert len(joined["evidence_relations"]) == 1
    # A mark from before the articles were listed.
    marked = {"proof": {**confirmed["proof"], "partly_compared": True, "not_compared_with": []}}
    joined = joined_provenance(marked, confirmed, frozenset(), {})
    assert (joined["proof"]["label"], joined["proof"]["partly_compared"]) == ("one_source", True)


@pytest.mark.asyncio
async def test_a_dated_article_with_the_same_words_is_named_rather_than_an_undated_one() -> None:
    false = datetime(1996, 3, 1, tzinfo=UTC)
    papers = [article("Copyist", PLANT, published_at=false), article("Orbit", PLANT, CAMERAS)]
    result = await proved(*papers, judge=ScriptedClaimJudge("opened a chip"), dated=datetime(2026, 12, 22, tzinfo=UTC))
    assert [claim.said_by for claim in result.claims] == ["Orbit"]


@pytest.mark.asyncio
async def test_an_undated_copy_does_not_take_the_place_of_a_dated_source() -> None:
    first = (await _stored(ScriptedClaimJudge("opened a chip"), article("Orbit", PLANT)))[0].claim.provenance
    copyist = replace(article("Copyist", f"{PLANT}", published_at=None), promotion="release")
    result = await prove(
        TOPIC,
        [FoundSource(copyist.address, "", "", None)],
        judge=ScriptedClaimJudge("opened a chip"),
        reader=ScriptedReader(copyist),
    )
    later = proven_claims(result, {0: "copy"})[0].claim.provenance
    joined = joined_provenance(first, later, frozenset(), {})
    kept = ("said_by", "is_release", "address", "published_at", "quote")
    assert {key: joined["proof"][key] for key in kept} == {key: first["proof"][key] for key in kept}
    assert joined["proof"]["sources"][0] == first["proof"]["sources"][0]
    assert joined["evidence_relations"] == first["evidence_relations"]
    assert claim_source(joined) == claim_source(first) and claim_source(first)["said_when"] == "March 2026"
    # The other way round the dated one is taken.
    assert joined_provenance(later, first, frozenset(), {})["proof"]["said_by"] == "Orbit"


@pytest.mark.asyncio
async def test_a_claim_without_a_date_is_never_confirmed() -> None:
    papers = [article("Orbit", PLANT, published_at=None), article("Wired", SAME)]
    sources = [FoundSource(a.address, a.title, "", None) for a in papers]
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    result = await prove(TOPIC, sources, judge=judge, reader=ScriptedReader(*papers))
    (claim,) = proven_claims(result, {0: "e0", 1: "e1"})
    stored = claim.claim.provenance["proof"]
    assert (stored["label"], stored["published_at"], claim.links) == ("one_source", None, (("e0", "supporting"),))


@pytest.mark.asyncio
async def test_a_press_release_is_said_as_one_and_confirms_nothing() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=says(employs="supports"))
    release = replace(article("Orbit", PLANT, *LINES), promotion="release")
    # The claim is the release's: a report beside it is one source only.
    (claim,) = await _stored(judge, release, article("Wired", SAME))
    proof_stored = claim.claim.provenance["proof"]
    assert (proof_stored["label"], proof_stored["said_by"]) == ("one_source", "a press release on Orbit")
    assert proof_stored["is_release"] is True and claim.links == (("evidence-0", "supporting"),)
    # The claim is a report's, and only a release supports it.
    beside = replace(article("Wired", SAME), promotion="release")
    (claim,) = await _stored(judge, article("The Verge", PLANT), beside)
    assert claim.claim.provenance["proof"]["label"] == "one_source"
    # A copy that lost the mark is the same release.
    copied = article("Heise", SAME, *LINES)
    marked = replace(article("Wired", SAME, *LINES), promotion="release")
    (claim,) = await _stored(judge, article("The Verge", PLANT), copied, marked)
    assert claim.claim.provenance["proof"]["label"] == "one_source"


@pytest.mark.asyncio
async def test_a_press_release_can_still_contradict_a_claim() -> None:
    papers = [article("Orbit", PLANT), replace(article("Herald", DENIAL), promotion="release")]
    result = await proved(*papers, judge=ScriptedClaimJudge("opened a chip", bears=_denied))
    assert [claim.label for claim in result.claims] == ["disputed"]


@pytest.mark.asyncio
async def test_a_report_with_the_same_words_is_named_rather_than_the_release() -> None:
    papers = [replace(article("Orbit", PLANT, *LINES), promotion="release"), article("The Verge", PLANT, CAMERAS)]
    (claim,) = await _stored(ScriptedClaimJudge("opened a chip"), *papers)
    assert claim.claim.provenance["proof"]["said_by"] == "The Verge"


@pytest.mark.asyncio
async def test_a_release_is_named_in_the_goals_language() -> None:
    release = replace(article("Orbit", "Acme eröffnete 2026 ein Werk für Chips in Gent."), promotion="release")
    topic = replace(TOPIC, language="de")
    judge = ScriptedClaimJudge("Werk")
    result = await prove(topic, found(release), judge=judge, reader=ScriptedReader(release))
    assert [claim.said_by for claim in result.claims] == ["Pressemitteilung auf Orbit"]


@pytest.mark.asyncio
async def test_what_somebody_paid_for_is_not_used_at_all() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=lambda claim, passage: "supports")
    result = await proved(replace(article("Orbit", PLANT), promotion="paid"), article("Wired", SAME), judge=judge)
    assert (result.claims, judge.compared) == ((), [])
    paid = result.articles[0]
    assert (paid.state, paid.text, paid.reason) == ("not_read", "", proving.PAID_FOR)


# --- What is stored of a claim ----------------------------------------------------------------------------------------


async def _stored(judge: ScriptedClaimJudge, *articles: Any) -> list[ClaimVerification]:
    result = await proved(*articles, judge=judge)
    return proven_claims(result, {place: f"evidence-{place}" for place in range(len(articles))})


@pytest.mark.asyncio
async def test_a_stored_claim_says_who_says_it_and_what_every_source_does() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=says(employs="supports"))
    verge, wired = article("The Verge", PLANT), article("Wired", SAME, published_at=None)
    (stored,) = await _stored(judge, verge, wired)

    assert stored.claim.fingerprint == claim_fingerprint(PLANT)
    assert (stored.claim.text, stored.claim.verification_status) == (PLANT, "unverified")
    assert stored.links == (("evidence-0", "supporting"), ("evidence-1", "supporting"))
    assert stored.claim.provenance["proof"] == {
        "label": "confirmed",
        "quote": PLANT,
        "said_by": "The Verge",
        "is_release": False,
        "said_when": "",
        "language": "en",
        "published_at": "2026-03-01T00:00:00+00:00",
        "address": verge.address,
        "sources": [
            {"publisher": "The Verge", "address": verge.address, "state": "read", "verdict": "supports"},
            {"publisher": "Wired", "address": wired.address, "state": "read", "verdict": "supports"},
        ],
        "judge_id": "scripted-claims",
        "blames": False,
        "partly_compared": False,
        "not_compared_with": [],
    }


@pytest.mark.asyncio
async def test_only_a_source_that_says_something_of_the_claim_is_linked_to_it() -> None:
    judge = ScriptedClaimJudge("opened a chip", bears=says(employs="neither", mayor="contradicts"))
    papers = [article("The Verge", PLANT), article("Wired", SAME), article("Heise", OTHER)]
    (stored,) = await _stored(judge, *papers)

    assert stored.links == (("evidence-0", "supporting"), ("evidence-2", "contradicting"))
    # What a source contradicts is never asked about or verified, as for every claim.
    assert (stored.claim.verification_status, stored.claim.confidence) == ("contradicted", 0.0)
    sources = stored.claim.provenance["proof"]["sources"]
    assert [(s["verdict"], s.get("words")) for s in sources] == [
        ("supports", None), ("neither", None), ("contradicts", OTHER),
    ]


def test_a_claims_fingerprint_is_its_words_only() -> None:
    assert claim_fingerprint("“Acme’s plant”  opened.") == claim_fingerprint('"Acme\'s plant" opened')
    assert claim_fingerprint(PLANT) != claim_fingerprint(CAMERAS)


def test_without_a_judge_a_claim_is_as_before_but_says_it_was_not_checked() -> None:
    link = "https://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.verge.example%2fstory"
    observations = [
        {"evidence_id": "e1", "canonical_url": link, "content": {"summary": PLANT},
         "published_at": "2026-03-01T00:00:00+00:00"},
        {"evidence_id": "e2", "canonical_url": "https://wired.example/b", "content": {"summary": CAMERAS}},
        {"evidence_id": "e3", "canonical_url": "https://heise.example/c", "content": {"summary": SENSORS}},
    ]
    claims, already = not_checked_claims(observations, {"e1", "e2"}, frozenset({words_of(CAMERAS)}), "en")

    assert already == 1
    (stored,) = claims
    before, _ = propose_excerpt_claims(observations, {"e1", "e2"})
    assert (stored.claim.text, stored.links) == (before.claim.text, before.links)
    assert stored.claim.provenance["source_excerpts"] == before.claim.provenance["source_excerpts"]
    assert stored.claim.fingerprint == claim_fingerprint(PLANT)
    assert stored.claim.provenance["proof"] == {
        "label": "not_checked",
        "quote": PLANT,
        "said_by": "verge.example",
        "is_release": False,
        "said_when": "March 2026",
        "language": "en",
        "published_at": "2026-03-01T00:00:00+00:00",
        "address": "https://www.verge.example/story",
        "sources": [],
        "judge_id": "",
        "blames": False,
        "partly_compared": False,
        "not_compared_with": [],
    }
    # The same rule for dates as with a judge.
    false_dates = ("2099-01-01T00:00:00+00:00", "1970-01-01T00:00:00+00:00", "soon", None)
    for date in false_dates:
        ((stored,), _) = not_checked_claims([{**observations[0], "published_at": date}], {"e1"}, frozenset(), "en")
        assert stored.claim.provenance["proof"]["published_at"] is None
        assert claim_source(stored.claim.provenance)["said_when"] == ""
    old = {**observations[0], "canonical_url": "https://verge.example/2019/05/story"}
    ((stored,), _) = not_checked_claims([old], {"e1"}, frozenset(), "en")
    assert stored.claim.provenance["proof"]["published_at"] is None
    blaming = [{**observations[0], "content": {"summary": BRIBE}}]
    # Nobody can be asked, so this is what the words alone tell for sure.
    ((stored,), _) = not_checked_claims(blaming, {"e1"}, frozenset(), "en")
    assert stored.claim.provenance["proof"]["blames"] is True


def _brief(*claims: tuple[str, ClaimInput], video: bool = True) -> Any:
    package = {
        "target_audience": "engineers", "audience_problem_or_desire": "know", "promise": "facts", "format": "video",
        "opening_visual_concept": "a chip", "risk_notes": [],
    }
    intent = VideoIntent(
        objective="Explain", visual_style="clean", audience="engineers", language="en", region="US",
        duration_seconds=35, required_actions=(), requires_subject_motion=False, allow_still_fallback=True,
    )
    return ContentBriefAssembler().create(
        program_id="p", opportunity_id="o", package_id="k", strategy_version_id=None, claims=claims,
        opportunity=OpportunityInput(fingerprint="f", topic="Chips", score=1, signal_ids=[], explanation="e"),
        package=PackageInput(diversity_fingerprint="d", content=package),
        video_intent=intent if video else None,
    )


def _claim(label: str, status: str = "verified") -> ClaimInput:
    proof = {"label": label, "quote": PLANT, "said_by": "The Verge", "address": "https://verge.example/story"}
    return ClaimInput(fingerprint="f", text=PLANT, verification_status=status, provenance={"proof": proof})


def test_the_brief_names_who_says_a_claim_unless_independent_sources_confirm_it() -> None:
    same = {"text": PLANT, "said_when": "", "address": "https://verge.example/story"}
    brief = _brief(("a", _claim("one_source")), ("b", _claim("confirmed")), ("c", _claim("not_checked")))
    assert brief.content["supported_claims"] == [
        {"id": "a", "said_by": "The Verge", "label": "one_source", **same},
        {"id": "b", "said_by": "", "label": "confirmed", **same},
        {"id": "c", "said_by": "The Verge", "label": "not_checked", **same},
    ]
    assert brief.content["required_claims"] == [PLANT] * 3


def test_the_month_is_in_the_language_of_the_goal_that_writes_the_brief() -> None:
    # A German goal of the same program met the claim last.
    proof = {
        "label": "one_source", "quote": PLANT, "said_by": "The Verge", "address": "a", "language": "de",
        "published_at": "2026-03-01T00:00:00+00:00", "said_when": "März 2026",
    }
    claim = ClaimInput(fingerprint="f", text=PLANT, verification_status="verified", provenance={"proof": proof})
    assert _brief(("a", claim)).content["supported_claims"][0]["said_when"] == "March 2026"
    assert _brief(("a", claim), video=False).content["supported_claims"][0]["said_when"] == "March 2026"


def test_a_press_release_is_named_in_the_language_of_the_goal_that_writes_the_brief() -> None:
    proof = {
        "label": "one_source", "quote": PLANT, "said_by": "Pressemitteilung auf Orbit", "is_release": True,
        "address": "a", "language": "de", "published_at": "2026-03-01T00:00:00+00:00",
        "sources": [{"publisher": "Orbit", "address": "a", "state": "read", "verdict": "supports"}],
    }
    claim = ClaimInput(fingerprint="f", text=PLANT, verification_status="verified", provenance={"proof": proof})
    assert _brief(("a", claim)).content["supported_claims"][0]["said_by"] == "a press release on Orbit"


def test_a_brief_whose_claims_changed_their_sources_is_another_brief() -> None:
    assert _brief(("a", _claim("one_source"))).brief_key != _brief(("a", _claim("confirmed"))).brief_key
    assert _brief(("a", _claim("confirmed"))).brief_key == _brief(("a", _claim("confirmed"))).brief_key


def test_a_claim_still_to_be_checked_shows_its_proof_in_the_review_queue() -> None:
    claim = _claim("one_source", "unverified")
    content = _brief(("a", claim)).content
    assert content["claim_review_queue"] == [
        {"claim_id": "a", "claim_text": PLANT, "status": "unverified", "proof": claim.provenance["proof"]}
    ]
    assert "supported_claims" not in content


def test_a_brief_of_claims_without_proof_is_as_before() -> None:
    plain = ClaimInput(fingerprint="f", text=PLANT, verification_status="verified")
    brief = _brief(("a", plain))
    assert "supported_claims" not in brief.content
    assert brief.brief_key == hashlib.sha256(b"p:o:k:a").hexdigest()[:32]
