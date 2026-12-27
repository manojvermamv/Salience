"""Facts from a reference page, which is wide and long and names nobody, where news is narrow and names somebody."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel

from salience.agents.intelligence import _source_text
from salience.minds.checks import MindClaimJudge, MindRelevanceJudge
from salience.research import relative_time
from salience.research.contracts import ResearchFinding
from salience.research.encyclopedia import is_reference_page
from salience.research.proving import FoundSource, prove
from salience.research.relevance import RelevanceTopic, SourceText
from support.claim_fixtures import ScriptedClaimJudge, ScriptedReader, article

TOPIC = RelevanceTopic("How bees find their way home", "Explain how bees find their way home", "en")
WIKI = "https://en.wikipedia.org/wiki/Animal_navigation"
SUN = "Honey bees can find the way home by the position of the sun in the sky."
LANDMARKS = "A bee can learn the landmarks around the hive to fly home on later flights."
FILLER = [f"Pigeons of loft {number} were carried far away and released by researchers." for number in range(60)]


@pytest.fixture(autouse=True)
def today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(relative_time, "utcnow", lambda: datetime(2026, 12, 23, 12, tzinfo=UTC))


def test_a_page_of_a_known_encyclopedia_is_a_reference_page() -> None:
    assert is_reference_page(WIKI) and is_reference_page("https://hi.wikipedia.org/wiki/x")
    for other in ("https://news.example/wikipedia.org", "https://evil-wikipedia.org/wiki/Bee", "https://wikipedia.org.evil.example/", "not an address"):
        assert not is_reference_page(other)


def test_a_source_knows_whether_it_is_news_or_reference() -> None:
    def finding(address: str) -> ResearchFinding:
        return ResearchFinding(source_uri=address, fetched_at=datetime.now(UTC), content={"title": "Bee", "summary": "An insect."})

    assert _source_text(finding(WIKI)) == SourceText("Bee", "An insect.", kind="reference")
    assert _source_text(finding("https://news.example/1")) == SourceText("Bee", "An insect.")


class Asked:
    """Stands in for the brain, and keeps what it was asked."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer, self.instructions, self.question = answer, "", ""

    async def ask(self, role: str, instructions: str, question: str, shape: type[BaseModel], **more: Any) -> Any:
        self.instructions, self.question = instructions, question
        return shape.model_validate(self.answer)

    def name(self, role: str) -> str:
        return "stand-in"


@pytest.mark.asyncio
async def test_the_topic_check_is_told_which_sources_are_reference_pages_and_what_that_changes() -> None:
    mind = Asked({"meaning": "m", "articles": [{"number": 1, "verdict": "about", "subject": "s"}, {"number": 2, "verdict": "about", "subject": "s"}]})
    await MindRelevanceJudge(mind).judge(TOPIC, [SourceText("Animal navigation", "Animals find their way.", kind="reference"), SourceText("Bees today", "News.")])
    first, second = mind.question.split("Articles:\n")[1].split("\n2. ")
    assert "[reference page]" in first and "[reference page]" not in second
    assert "wider subject" in mind.instructions and "novel" in mind.instructions


@pytest.mark.asyncio
async def test_from_a_reference_page_the_sentences_nearest_to_the_topic_are_offered_wherever_they_stand() -> None:
    page = article("Wikipedia", *FILLER, SUN, LANDMARKS, address=WIKI, title="Animal navigation")
    judge = ScriptedClaimJudge("sun", "landmarks")
    proven = await prove(TOPIC, [FoundSource(WIKI, page.title, "", None)], judge=judge, reader=ScriptedReader(page))
    (_, shown), = judge.shown
    assert shown[:2] == (SUN, LANDMARKS)  # the most words shared with the topic first
    assert not any("Pigeons" in sentence for sentence in shown)  # they share no word with the topic
    assert {claim.text for claim in proven.claims} == {SUN, LANDMARKS}


@pytest.mark.asyncio
async def test_from_news_the_first_sentences_are_offered_as_before() -> None:
    news = article("Herald", *FILLER, SUN, address="https://herald.example/bees", title="Bees")
    judge = ScriptedClaimJudge("sun")
    await prove(TOPIC, [FoundSource(news.address, news.title, "", None)], judge=judge, reader=ScriptedReader(news))
    (_, shown), = judge.shown
    assert shown[0] == FILLER[0] and SUN not in shown and len(shown) == 40


@pytest.mark.asyncio
async def test_the_judge_is_told_of_a_reference_page_and_only_then() -> None:
    page = article("Wikipedia", SUN, address=WIKI, title="Animal navigation")
    news = article("Herald", SUN.replace("Honey bees", "Acme's bees"), address="https://herald.example/bees", title="Bees")
    judge = ScriptedClaimJudge("sun")
    found = [FoundSource(one.address, one.title, "", None) for one in (news, page)]
    await prove(TOPIC, found, judge=judge, reader=ScriptedReader(news, page))
    assert sorted(judge.reference) == [False, True]


@pytest.mark.asyncio
async def test_on_a_reference_page_a_fact_need_not_name_someone_but_must_share_a_word_with_the_topic() -> None:
    sentences = [SUN, "Pigeons were carried far away.", "Karl von Frisch studied honey bees in Munich."]
    mind = Asked({"facts": [{"number": 1, "blames": "no"}]})
    picked = await MindClaimJudge(mind).pick(TOPIC, sentences, reference=True)
    assert picked.numbers == (1,)
    assert "1. " + SUN in mind.question and "Pigeons" not in mind.question and "reference page" in mind.instructions
    news = Asked({"facts": []})
    await MindClaimJudge(news).pick(TOPIC, sentences)
    assert SUN not in news.question and "Karl von Frisch" in news.question  # as before: only what names someone


@pytest.mark.asyncio
async def test_a_reference_page_is_dated_by_when_it_last_said_so_and_not_by_when_it_was_begun() -> None:
    begun, changed = datetime(2003, 5, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)
    page = article("Wikipedia", SUN, address=WIKI, title="Animal navigation", published_at=begun)
    news = article("Herald", SUN.replace("Honey bees", "Acme's bees"), address="https://herald.example/bees", title="Bees", published_at=begun)
    judge = ScriptedClaimJudge("sun")
    found = [FoundSource(WIKI, page.title, "", changed), FoundSource(news.address, news.title, "", changed)]
    proven = await prove(TOPIC, found, judge=judge, reader=ScriptedReader(page, news))
    dated = {one.address: one.published_at for one in proven.articles}
    assert dated[WIKI] == changed
    assert dated[news.address] is None  # news with two dates so far apart: one is false, and nobody knows which
    alone = await prove(TOPIC, [FoundSource(WIKI, page.title, "", None)], judge=judge, reader=ScriptedReader(page))
    assert alone.articles[0].published_at == datetime(2026, 12, 23, 12, tzinfo=UTC)  # the day it was read
