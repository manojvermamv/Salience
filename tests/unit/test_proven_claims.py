"""Claims are exact words from articles that were read, labelled by the independent sources that bear them out."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from salience.research import proof, proving
from salience.research.claim_judge import ClaimJudgeUnavailable, ClaimVerdict
from salience.research.proving import FoundSource, Proven, prove, words_of
from salience.research.relevance import RelevanceTopic
from support.claim_fixtures import FORBIDDEN, ScriptedClaimJudge, ScriptedReader, article, not_read

TOPIC = RelevanceTopic("Edge AI chips", "Explain chips for edge AI", "en")
PLANT = "Acme opened a chip plant in Ghent on Monday."
SAME = "The chip plant that Acme opened in Ghent on Monday employs 300 people."
OTHER = "The mayor of Ghent told a crowd that Acme has no chip plant there and opened none on Monday."
CAMERAS = "Birch Optics sold 40,000 smart cameras to farms in Kenya last year."
SENSORS = "Dorval Systems shipped its first soil sensors to growers in Peru."


def found(*articles: Any, **changes: Any) -> list[FoundSource]:
    """The sources these articles are read from, the first the most recent."""
    return [
        replace(FoundSource(a.address, a.title, "", 1 - place / 100), **changes) for place, a in enumerate(articles)
    ]


async def proved(*articles: Any, judge: ScriptedClaimJudge, **options: Any) -> Proven:
    return await prove(TOPIC, found(*articles), judge=judge, reader=ScriptedReader(*articles), **options)


def says(**words: ClaimVerdict) -> Any:
    """What a passage does to any claim, by a word that is in it."""
    return lambda claim, passage: next((verdict for word, verdict in words.items() if word in passage), "neither")


@pytest.mark.asyncio
async def test_a_claim_is_the_articles_exact_words() -> None:
    typed = "Acme\u00a0opened a “smart” chip plant in Ghent on Monday."
    verge = article("The Verge", "Chips are small.", f"{typed} It is big.")
    result = await proved(verge, judge=ScriptedClaimJudge("Ghent"))

    (claim,) = result.claims
    assert claim.quote == typed and claim.quote in verge.text
    # Read by a person, so with plain spaces.
    assert claim.text == "Acme opened a “smart” chip plant in Ghent on Monday."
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
    result = await proved(article("The Verge", "They opened it on a Monday in May."), judge=judge)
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
    retold = "ACME opened a chip\u00a0plant in Ghent on Monday."
    papers = [article("The Verge", PLANT, CAMERAS), article("Wired", retold)]
    result = await proved(*papers, judge=judge, turned_down=frozenset({words_of(PLANT)}))

    assert [claim.text for claim in result.claims] == [CAMERAS]
    assert result.already_turned_down == 1, "the same words twice are one claim"
    assert all(PLANT not in shown and retold not in shown for _, shown in judge.shown)


def test_claims_are_the_same_by_their_words_alone() -> None:
    assert words_of("“Acme’s  plant,” she said") == words_of("\"Acme's plant,\" she said.")
    assert words_of("It cost $5 more") != words_of("It cost €5 more")
    assert words_of("It rose 1.5 million") != words_of("It rose 1-5 million")
    assert words_of("It fell by 10² units") != words_of("It fell by 102 units")
    assert words_of("Acme opened it") != words_of("Acme did not open it")


@pytest.mark.asyncio
async def test_the_most_recent_articles_are_read_and_the_rest_counted() -> None:
    papers = [article(f"Paper {n}", f"Acme opened chip plant number {n} in Ghent on Monday.") for n in range(11)]
    sources = found(*papers)
    # Without a date it comes after those that have one.
    sources[0] = replace(sources[0], freshness=None)
    reader = ScriptedReader(*papers)
    result = await prove(TOPIC, sources[::-1], judge=ScriptedClaimJudge("Ghent"), reader=reader)

    assert [a.publisher for a in result.articles] == [f"Paper {n}" for n in range(1, 9)]
    assert (len(reader.asked), result.not_considered) == (8, 3)


@pytest.mark.asyncio
async def test_an_article_found_twice_is_read_once() -> None:
    verge = article("The Verge", PLANT)
    through_search = f"https://www.bing.com/news/apiclick.aspx?ref=x&url={verge.address.replace('/', '%2f')}&c=1"
    reader = ScriptedReader(verge)
    sources = [FoundSource(verge.address, "A", "", 0.9), FoundSource(through_search, "B", "", 0.8)]
    result = await prove(TOPIC, sources, judge=ScriptedClaimJudge("Ghent"), reader=reader)

    assert [asked[:2] for asked in reader.asked] == [(verge.address, "A")]
    assert (len(result.articles), result.not_considered) == (1, 0)


@pytest.mark.asyncio
async def test_no_more_than_forty_sentences_are_shown_in_the_articles_order() -> None:
    lines = [f"Acme opened chip plant number {n} in Ghent on Monday." for n in range(60)]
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
    german = "Der Chiphersteller Acme aus Gent beliefert seit Montag auch Autohersteller."
    judge = ScriptedClaimJudge("Gent")
    paper = article("Heise", german)
    assert (await proved(paper, judge=judge)).claims == ()
    german_topic = replace(TOPIC, language="de")
    result = await prove(german_topic, found(paper), judge=judge, reader=ScriptedReader(paper))
    assert [claim.text for claim in result.claims] == [german]


@pytest.mark.asyncio
async def test_a_run_takes_twelve_claims_and_the_best_supported_come_first() -> None:
    papers = [
        article(f"Paper {n}", *(f"Acme built {n}{m} chip plants for {name} in Ghent." for m in (1, 2, 3)))
        for n, name in enumerate(["Audi", "Bosch", "Canon", "Dell", "Epson"])
    ]
    papers.append(article("The Verge", PLANT))
    papers.append(article("Wired", SAME))
    judge = ScriptedClaimJudge(
        "Ghent", bears=lambda claim, passage: "supports" if (claim, passage) == (PLANT, SAME) else "neither"
    )
    result = await proved(*papers, judge=judge)

    assert len(result.claims) == len(judge.compared) == 12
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
async def test_a_passage_that_shares_only_one_word_is_not_worth_asking_about() -> None:
    judge = ScriptedClaimJudge("Ghent")
    papers = [article("The Verge", PLANT), article("Wired", "Acme sells cameras, phones and cars to farmers in Peru.")]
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
    lines = [f"Acme opened chip plant number {n} in Ghent on Monday." for n in range(10)]
    sources = [
        FoundSource("https://verge.example/a", "Acme opens chip plants", "\n\n".join(lines), 0.9),
        FoundSource("https://wired.example/b", "Acme opens chip plants", "Acme opened a chip plant.", 0.8),
        FoundSource("https://news.google.com/rss/articles/x", "Acme opens chip plants", "\n\n".join(lines), 0.7),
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
async def test_what_there_was_no_time_for_is_said_and_the_rest_is_kept() -> None:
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
    monkeypatch.setattr(proof, "sentences", lambda text: ("Acme closed its chip plant in Ghent on Monday.",))
    assert (await proved(article("The Verge", PLANT), judge=ScriptedClaimJudge("Ghent"))).claims == ()
