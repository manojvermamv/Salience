import asyncio
import inspect

import httpx
import pytest
from datetime import UTC, datetime
from uuid import uuid4

from support.video_fixtures import VIDEO_INTENT, ScriptedJudge, judge_program

from salience.agents.execution import AgentExecutionContext, AgentInvocation
from salience.agents.fixtures import fixture_agent_service
from salience.agents.intelligence import BrowserResearchAgentRuntime
from salience.browser.contracts import BrowserResearchRequest, BrowserResearchResult
from salience.config import Settings
from salience.observability.tracing import TraceContext
from salience.research.contracts import ResearchFinding
from salience.research import proving, relevance, rss
from salience.research.articles import ArticleReader
from salience.research.claim_judge import CommandClaimJudge
from salience.research.relevance import (
    CommandRelevanceJudge,
    RelevanceJudgeUnavailable,
    RelevanceReport,
    RelevanceTopic,
    SourceText,
    SourceVerdict,
)
from salience.research.rss import ConfiguredRssResearchConnector
from salience.workflows import worker
from salience.workflows.intelligence import FETCH_TIMEOUT_SECONDS, PROVE_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_intelligence_agents_emit_versioned_provider_neutral_contracts() -> None:
    service = fixture_agent_service()

    research = await service.invoke(
        AgentInvocation("research_agent", {"niche": "home gardening"})
    )
    strategy = await service.invoke(
        AgentInvocation("strategy_agent", {"niche": "home gardening"})
    )
    browser = await service.invoke(
        AgentInvocation("browser_research_agent", {"url": "https://example.test/article"})
    )

    assert research.output["contract_version"] == "ResearchResult@v1"
    assert {"findings", "contradictions", "unresolved_questions"} <= research.output.keys()
    assert strategy.output["contract_version"] == "StrategyProposal@v1"
    assert {"audience", "positioning", "topic_priorities", "uncertainties"} <= strategy.output.keys()
    assert browser.output["contract_version"] == "BrowserResearchResult@v1"
    assert browser.output["effect_classification"] == "read"


class _RecordingBrowserTool:
    request: BrowserResearchRequest | None = None

    async def read(self, request: BrowserResearchRequest) -> BrowserResearchResult:
        self.request = request
        return BrowserResearchResult(
            canonical_url=request.url,
            text_artifact_key="browser/evidence.txt",
            screenshot_artifact_key="browser/evidence.png",
            trace_artifact_key="browser/evidence.zip",
            text_hash="text-hash",
            screenshot_hash="screenshot-hash",
            trace_hash="trace-hash",
            fetched_at="2026-09-12T00:00:00+00:00",
            playwright_version="1.62.0",
            browser_version="Chromium",
        )


@pytest.mark.asyncio
async def test_browser_agent_forwards_canonical_run_lineage() -> None:
    browser_tool = _RecordingBrowserTool()
    run_id = uuid4()
    trace_context = TraceContext.new_root()
    runtime = BrowserResearchAgentRuntime(browser_tool=browser_tool)

    output = await runtime.invoke(
        AgentInvocation("browser_research_agent", {"url": "https://allowed.test/page"}),
        AgentExecutionContext(run_id=run_id, trace_context=trace_context),
    )

    assert browser_tool.request is not None
    assert browser_tool.request.agent_run_id == str(run_id)
    assert browser_tool.request.tool_run_id == f"browser:{run_id}"
    assert browser_tool.request.trace_id == trace_context.trace_id
    assert output["trust_level"] == "untrusted_external"


def test_external_finding_keeps_only_supplied_scoring_features():
    from salience.workflows.intelligence import _source_from_finding

    source = _source_from_finding({
        "source_uri": "https://research.example/item",
        "content": {"title": "Source title", "features": {"confidence": 0.5}},
        "provenance": {"connector": "rss_atom"},
    }, "Topic")
    assert source.features == {"confidence": 0.5}


@pytest.mark.asyncio
async def test_normalize_links_shared_item_ids_to_their_own_source():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from salience.workflows.intelligence import IntelligenceActivities

    repository = SimpleNamespace(
        record_signal=AsyncMock(side_effect=["signal-a", "signal-b"]),
        link_signal_support=AsyncMock(),
    )
    activities = IntelligenceActivities(SimpleNamespace(repository=repository))
    activities._run = AsyncMock(return_value=SimpleNamespace(
        workspace_id="workspace", content_program_id="program",
        trace_context=SimpleNamespace(trace_id="trace"),
    ))
    activities._checkpoint = AsyncMock()
    await activities.normalize({"observations": [
        {
            "source_id": suffix, "resource_identity": "same-guid",
            "canonical_url": f"https://{suffix}.example/item", "raw_hash": suffix,
            "content": {"title": suffix}, "title": suffix, "features": {},
            "evidence_id": f"evidence-{suffix}", "fetch_id": f"fetch-{suffix}",
        }
        for suffix in ("a", "b")
    ]})
    links = repository.link_signal_support.await_args_list
    assert {(call.kwargs["source_id"], call.kwargs["evidence_id"]) for call in links} == {
        ("a", "evidence-a"), ("b", "evidence-b"),
    }


def _finding(
    key: str, title: str | None = None, summary: str | None = None, uri: str | None = None,
    trust: str = "untrusted_external",
) -> ResearchFinding:
    return ResearchFinding(
        trust_level=trust,
        source_uri=uri or f"https://feeds.example/{key}",
        fetched_at=datetime(2026, 12, 22, tzinfo=UTC),
        content={"title": title, "summary": summary},
        source_identity=key,
    )


class _Feed:
    def __init__(self, *findings: ResearchFinding) -> None:
        self._findings = list(findings)

    async def research(self, niche):
        return self._findings

    async def research_video(self, request):
        return self._findings


class _Judge:
    """Returns the given verdicts whatever it is asked, or raises the given failure."""

    def __init__(self, *verdicts: str, failure: Exception | None = None) -> None:
        self._verdicts, self._failure = verdicts, failure

    async def judge(self, topic, sources):
        if self._failure is not None:
            raise self._failure
        return RelevanceReport("fixed", "a meaning", tuple(SourceVerdict(v) for v in self._verdicts))


async def _research(connector, judge, niche="Edge AI", video=True):
    service = fixture_agent_service(research_connector=connector, relevance_judge=judge)
    invocation = {"niche": niche, **({"video_intent": VIDEO_INTENT} if video else {})}
    return (await service.invoke(AgentInvocation("research_agent", invocation))).output


def _kept(output) -> list[str]:
    return [finding["source_identity"] for finding in output["findings"]]


COMPUTING = _finding("computing", "Edge AI deployments rise", "Models now run on devices near the sensors.")
ADVANTAGE = _finding("advantage", "Skill stacking is the new hiring edge", "AI skills give applicants an advantage.")


@pytest.mark.asyncio
async def test_only_sources_about_the_topic_are_used() -> None:
    judge = ScriptedJudge(lambda source: "devices" in source.text)

    output = await _research(_Feed(ADVANTAGE, COMPUTING), judge)

    assert _kept(output) == ["computing"]
    assert output["research_plan"]["status"] == "findings_unreviewed"
    assert output["relevance"] == {
        "outcome": "kept",
        "judge_id": "scripted",
        "topic_meaning": "The scripted meaning of Edge AI",
        "found": 2,
        "about": 1,
        "not_about": 1,
        "unchecked": 0,
        "not_considered": 0,
        "left_out": [{
            "title": "Skill stacking is the new hiring edge",
            "source_uri": "https://feeds.example/advantage",
            "verdict": "not_about",
            "subject": "Subject of Skill stacking is the new hiring edge",
        }],
    }
    assert judge.asked == [(
        RelevanceTopic("Edge AI", VIDEO_INTENT["objective"], "en"),
        (
            SourceText("Skill stacking is the new hiring edge", "AI skills give applicants an advantage."),
            SourceText("Edge AI deployments rise", "Models now run on devices near the sensors."),
        ),
    )]


@pytest.mark.asyncio
async def test_the_judge_is_given_the_intent_language() -> None:
    judge = ScriptedJudge(lambda source: True)
    service = fixture_agent_service(research_connector=_Feed(COMPUTING), relevance_judge=judge)

    await service.invoke(AgentInvocation(
        "research_agent", {"niche": "Edge AI", "video_intent": {**VIDEO_INTENT, "language": "pt-BR"}},
    ))

    assert judge.asked[0][0].language == "pt-BR"


@pytest.mark.asyncio
async def test_the_judge_is_given_the_name_of_the_owners_program() -> None:
    judge = ScriptedJudge(lambda source: True)
    service = fixture_agent_service(research_connector=_Feed(COMPUTING), relevance_judge=judge)

    await service.invoke(AgentInvocation("research_agent", {"niche": "Edge AI", "program_name": "Small chips"}))

    assert judge.asked[0][0] == RelevanceTopic("Edge AI", "", "en", program="Small chips")


@pytest.mark.asyncio
async def test_a_goal_without_a_video_intent_is_checked_against_its_niche() -> None:
    judge = ScriptedJudge(lambda source: "devices" in source.text)

    output = await _research(_Feed(ADVANTAGE, COMPUTING), judge, video=False)

    assert _kept(output) == ["computing"]
    assert output["relevance"]["outcome"] == "kept"
    assert judge.asked[0][0] == RelevanceTopic("Edge AI", "", "en")


@pytest.mark.asyncio
async def test_no_source_about_the_topic_leaves_no_finding() -> None:
    output = await _research(_Feed(ADVANTAGE), ScriptedJudge(lambda source: False))

    assert output["findings"] == []
    assert output["research_plan"]["status"] == "no_findings"
    assert output["relevance"]["outcome"] == "none_about_topic"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("judge", "outcome"),
    [
        (None, "no_judge"),
        (_Judge(failure=RelevanceJudgeUnavailable("no model")), "check_unavailable"),
        (_Judge("about"), "check_unavailable"),
        (_Judge("about", "about", "about"), "check_unavailable"),
    ],
    ids=["no-judge", "unavailable", "too-few-verdicts", "too-many-verdicts"],
)
async def test_a_check_that_is_missing_or_failed_uses_no_source(judge, outcome: str) -> None:
    output = await _research(_Feed(COMPUTING, ADVANTAGE), judge)

    assert output["findings"] == []
    assert output["research_plan"]["status"] == "no_findings"
    relevance = output["relevance"]
    assert {key: value for key, value in relevance.items() if key != "left_out"} == {
        "outcome": outcome,
        "judge_id": "",
        "topic_meaning": "",
        "found": 2,
        "about": 0,
        "not_about": 0,
        "unchecked": 2,
        "not_considered": 0,
    }
    assert [(item["verdict"], item["subject"]) for item in relevance["left_out"]] == [("unchecked", "")] * 2


@pytest.mark.asyncio
async def test_a_judge_that_could_tell_nothing_leaves_it_undecided() -> None:
    output = await _research(_Feed(COMPUTING, ADVANTAGE), _Judge("unchecked", "unchecked"))

    assert output["findings"] == []
    assert output["relevance"]["outcome"] == "undecided"
    assert output["relevance"]["judge_id"] == "fixed"


@pytest.mark.asyncio
async def test_sources_that_could_not_be_checked_are_left_out_and_counted() -> None:
    output = await _research(_Feed(COMPUTING, ADVANTAGE), _Judge("about", "unchecked"))

    assert _kept(output) == ["computing"]
    assert (output["relevance"]["outcome"], output["relevance"]["unchecked"]) == ("kept", 1)
    assert [item["verdict"] for item in output["relevance"]["left_out"]] == ["unchecked"]


@pytest.mark.asyncio
async def test_a_finding_without_text_is_not_judged() -> None:
    judge = ScriptedJudge(lambda source: False)

    output = await _research(_Feed(_finding("bare", " ", None, trust="fixture")), judge)

    assert _kept(output) == ["bare"]
    assert "relevance" not in output
    assert judge.asked == []


@pytest.mark.asyncio
async def test_findings_without_text_pass_next_to_judged_ones() -> None:
    judge = ScriptedJudge(lambda source: True)
    feed = _Feed(
        _finding("title-only", title="Edge AI"),
        _finding("bare", trust="fixture"),
        _finding("summary-only", summary="Edge AI"),
    )

    output = await _research(feed, judge)

    assert _kept(output) == ["title-only", "bare", "summary-only"]
    assert output["relevance"]["found"] == 2
    assert judge.asked[0][1] == (SourceText("Edge AI", ""), SourceText("", "Edge AI"))


@pytest.mark.asyncio
async def test_twenty_candidates_are_judged_those_with_most_main_words_first() -> None:
    # One main word each, then two sources with both, late in the feed.
    feed = _Feed(
        *[_finding(f"one-{index}", "An edge story") for index in range(22)],
        _finding("both-a", "Edge", "AI"),
        _finding("both-b", "AI at the edge"),
    )
    judge = ScriptedJudge(lambda source: True)

    output = await _research(feed, judge)

    # The cap picks by main words, ties in feed order; what is kept stays in feed order.
    assert _kept(output) == [f"one-{index}" for index in range(18)] + ["both-a", "both-b"]
    assert [source.title for source in judge.asked[0][1]][:2] == ["Edge", "AI at the edge"]
    assert output["relevance"]["found"] == 24
    assert output["relevance"]["about"] == 20
    assert output["relevance"]["not_considered"] == 4
    assert output["relevance"]["left_out"] == []


@pytest.mark.asyncio
async def test_a_big_fixed_feed_does_not_crowd_the_search_out_of_what_is_judged() -> None:
    def serve(request: httpx.Request) -> httpx.Response:
        name, count = ("search", 1) if request.url.path == "/search" else ("feed", 30)
        items = "".join(
            f"<item><title>Edge AI from the {name}, {n}</title><guid>{name}-{n}</guid>"
            f"<link>https://feeds.example/{name}/{n}</link></item>"
            for n in range(count)
        )
        return httpx.Response(
            200, text=f"<rss><channel>{items}</channel></rss>", headers={"content-type": "application/rss+xml"},
        )

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        search_urls=("https://feeds.example/search?q={topic}",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
    )

    # Every item has both main words, so words alone would not put the search result among the 20.
    output = await _research(connector, ScriptedJudge(lambda source: "search" in source.title))

    assert _kept(output) == ["search-0"]
    assert (output["relevance"]["not_about"], output["relevance"]["not_considered"]) == (19, 11)


@pytest.mark.asyncio
async def test_left_out_holds_only_judged_sources_cut_short_and_without_url_secrets() -> None:
    long = "Edge " + "x" * 300
    feed = _Feed(*[
        _finding(f"s{index}", long, uri=f"https://name:secret@feeds.example/{index}?key=secret#part")
        for index in range(21)
    ])

    output = await _research(feed, _LongSubjectJudge())

    left_out = output["relevance"]["left_out"]
    assert len(left_out) == 20
    assert left_out[0] == {
        "title": long[:200],
        "source_uri": "https://feeds.example/0",
        "verdict": "not_about",
        "subject": "y" * 200,
    }


class _LongSubjectJudge:
    async def judge(self, topic, sources):
        return RelevanceReport("fixed", "a meaning", tuple(SourceVerdict("not_about", "y" * 300) for _ in sources))


def test_the_longer_limit_is_a_new_research_agent_version() -> None:
    # Stored versions are immutable: databases hold 1.0.0 with the 30 second limit.
    assert fixture_agent_service().describe_agent("research_agent").version == "1.1.0"


def _counts(relevance) -> tuple[int, int, int, int, int]:
    return tuple(relevance[key] for key in ("found", "about", "not_about", "unchecked", "not_considered"))


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [True, False], ids=["video", "ordinary"])
async def test_an_outside_source_without_text_is_never_kept(video: bool) -> None:
    judge = ScriptedJudge(lambda source: True)

    output = await _research(_Feed(_finding("unread")), judge, video=video)

    assert output["findings"] == []
    assert judge.asked == []
    assert output["relevance"] == {
        "outcome": "no_text",
        "judge_id": "",
        "topic_meaning": "",
        "found": 1,
        "about": 0,
        "not_about": 0,
        "unchecked": 1,
        "not_considered": 0,
        "left_out": [{
            "title": "", "source_uri": "https://feeds.example/unread", "verdict": "unchecked", "subject": "",
        }],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("judge", "outcome", "counts"),
    [
        (_Judge("about"), "kept", (2, 1, 0, 1, 0)),
        (_Judge("not_about"), "none_about_topic", (2, 0, 1, 1, 0)),
        (_Judge("unchecked"), "undecided", (2, 0, 0, 2, 0)),
        (None, "no_judge", (2, 0, 0, 2, 0)),
        (_Judge(failure=RelevanceJudgeUnavailable("no model")), "check_unavailable", (2, 0, 0, 2, 0)),
    ],
    ids=["kept", "none-about", "undecided", "no-judge", "failed"],
)
async def test_a_source_without_text_is_counted_next_to_judged_ones(judge, outcome: str, counts) -> None:
    output = await _research(_Feed(_finding("unread"), COMPUTING), judge)

    assert output["relevance"]["outcome"] == outcome
    assert _counts(output["relevance"]) == counts
    assert "unread" not in _kept(output)


@pytest.mark.asyncio
async def test_the_counts_add_up_when_every_kind_of_source_is_there() -> None:
    feed = _Feed(
        _finding("bare", trust="fixture"),
        _finding("unread"),
        *[_finding(f"s{index}", "Edge AI") for index in range(23)],
    )

    output = await _research(feed, _Judge(*["about"] * 5, *["not_about"] * 13, *["unchecked"] * 2))

    # The offline source's finding needed no check.
    assert _counts(output["relevance"]) == (24, 5, 13, 3, 3)


@pytest.mark.asyncio
async def test_judged_sources_are_listed_before_ones_without_text() -> None:
    feed = _Feed(_finding("unread"), ADVANTAGE, COMPUTING)

    output = await _research(feed, _Judge("not_about", "unchecked"))

    assert [item["source_uri"].rsplit("/", 1)[1] for item in output["relevance"]["left_out"]] == [
        "advantage", "computing", "unread",
    ]


@pytest.mark.asyncio
async def test_the_list_of_left_out_sources_is_cut_to_twenty() -> None:
    feed = _Feed(
        *[_finding(f"unread-{index}") for index in range(5)],
        *[_finding(f"s{index}", "Edge AI") for index in range(18)],
    )

    output = await _research(feed, ScriptedJudge(lambda source: False))

    left_out = [item["source_uri"].rsplit("/", 1)[1] for item in output["relevance"]["left_out"]]
    assert left_out == [f"s{index}" for index in range(18)] + ["unread-0", "unread-1"]


@pytest.mark.asyncio
async def test_recorded_text_has_no_control_characters() -> None:
    # The record is stored as jsonb, which refuses NUL.
    feed = _Feed(_finding("one", "Edge\x00 AI\ndevices\x07\x9f" + "x" * 300))

    output = await _research(feed, _Reports(RelevanceReport(
        "fix\x00ed", "a\x00 meaning", (SourceVerdict("not_about", "a\x00 subject"),),
    )))

    relevance = output["relevance"]
    assert relevance["left_out"][0]["title"] == ("Edge AI devices" + "x" * 300)[:200]
    assert relevance["left_out"][0]["subject"] == "a subject"
    assert (relevance["judge_id"], relevance["topic_meaning"]) == ("fixed", "a meaning")


@pytest.mark.asyncio
async def test_recorded_text_has_no_characters_that_change_its_direction() -> None:
    # Every character Unicode has for it. They make text read in another order than it is written.
    turning = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    feed = _Feed(_finding("one", f"Edge{turning} AI", uri=f"https://feeds.example/{turning}a"))

    output = await _research(feed, _Reports(RelevanceReport(
        f"fixed{turning}", f"a{turning} meaning", (SourceVerdict("not_about", f"a{turning} subject"),),
    )))

    relevance = output["relevance"]
    assert relevance["left_out"] == [{
        "title": "Edge AI", "source_uri": "https://feeds.example/a", "verdict": "not_about", "subject": "a subject",
    }]
    assert (relevance["judge_id"], relevance["topic_meaning"]) == ("fixed", "a meaning")


class _Reports:
    """A judge that returns whatever it was given, usable or not."""

    def __init__(self, report) -> None:
        self._report = report

    async def judge(self, topic, sources):
        return self._report


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "judge",
    [
        _Judge(failure=ValueError("quotes a source: Edge AI deployments rise")),
        _Judge(failure=OSError("broken pipe")),
        _Judge(failure=TimeoutError()),
        _Reports(None),
        _Reports(RelevanceReport("fixed", "a meaning", None)),
        _Reports(RelevanceReport("fixed", "a meaning", ("about",))),
        _Reports(RelevanceReport("fixed", None, (SourceVerdict("about"),))),
        _Reports(RelevanceReport("fixed", "a meaning", (SourceVerdict("about", None),))),
    ],
    ids=["value-error", "os-error", "timeout", "no-report", "no-verdicts", "bare-words", "no-meaning", "no-subject"],
)
async def test_any_judge_failure_or_unusable_report_is_not_a_check(judge, caplog) -> None:
    output = await _research(_Feed(COMPUTING), judge)

    assert output["findings"] == []
    assert output["relevance"]["outcome"] == "check_unavailable"
    assert output["relevance"]["judge_id"] == ""
    assert "Edge AI deployments" not in caplog.text


@pytest.mark.asyncio
async def test_a_judge_failure_is_logged_by_its_type_only(caplog) -> None:
    await _research(_Feed(COMPUTING), _Judge(failure=ValueError("secret source text")))

    assert "ValueError" in caplog.text
    assert "secret source text" not in caplog.text


@pytest.mark.asyncio
async def test_cancelling_the_judge_is_not_swallowed() -> None:
    with pytest.raises(asyncio.CancelledError):
        await _research(_Feed(COMPUTING), _Judge(failure=asyncio.CancelledError()))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("uri", "recorded"),
    [
        ("/a?token=x", "/a"),
        ("a/b#token", "a/b"),
        ("//name:secret@feeds.example/a?key=x", "//feeds.example/a"),
        ("https://feeds.example/a b?token=x", "https://feeds.example/a b"),
        ("https://name:secret@feeds.example/a#part", "https://feeds.example/a"),
        # Taken out first, so that they cannot hide what must go.
        ("https:\u202e//name:secret@feeds.example/a\x07?key=x", "https://feeds.example/a"),
        ("https://feeds.example/" + "a" * 40_000, "https://feeds.example/" + "a" * 478),
    ],
    ids=["relative-query", "relative-fragment", "no-scheme", "space", "full", "hidden", "long"],
)
async def test_a_recorded_address_stops_before_its_query_or_fragment(uri: str, recorded: str) -> None:
    output = await _research(_Feed(_finding("one", "A title", uri=uri)), ScriptedJudge(lambda source: False))

    assert output["relevance"]["left_out"][0]["source_uri"] == recorded


@pytest.mark.asyncio
async def test_a_verdict_outside_the_known_words_counts_as_unchecked() -> None:
    output = await _research(_Feed(COMPUTING, ADVANTAGE), _Judge("about", "About"))

    relevance = output["relevance"]
    assert (relevance["found"], relevance["about"], relevance["not_about"], relevance["unchecked"]) == (2, 1, 0, 1)
    assert [item["verdict"] for item in relevance["left_out"]] == ["unchecked"]


@pytest.mark.asyncio
async def test_a_feed_article_sharing_no_word_with_the_topic_is_judged_and_kept() -> None:
    feed = b"""<rss><channel><item><title>Models that run on the sensor itself</title>
      <description>Inference moves next to where readings are taken.</description>
      <guid>no-shared-word</guid><link>https://feeds.example/1</link></item></channel></rss>"""
    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(200, content=feed, headers={"content-type": "application/rss+xml"}),
        )),
    )
    judge = ScriptedJudge(lambda source: True)

    output = await _research(connector, judge)

    assert [source.title for source in judge.asked[0][1]] == ["Models that run on the sensor itself"]
    assert _kept(output) == ["no-shared-word"]


@pytest.mark.asyncio
async def test_an_unavailable_judge_is_logged_with_its_own_message(caplog) -> None:
    # Our adapter writes this text, and it is what an operator needs. It is not recorded in the output.
    failure = RelevanceJudgeUnavailable("the on-device model is switched off")

    output = await _research(_Feed(COMPUTING), _Judge(failure=failure))

    assert [(record.levelname, record.getMessage()) for record in caplog.records
            if record.name == "salience.agents.intelligence"] == [
        ("WARNING", "relevance judge unavailable: the on-device model is switched off"),
    ]
    assert "switched off" not in str(output)


@pytest.mark.asyncio
@pytest.mark.parametrize("judge_set", [True, False], ids=["set", "empty"])
async def test_the_worker_asks_the_program_its_setting_names(judge_set: bool, tmp_path, monkeypatch, caplog) -> None:
    program = judge_program(tmp_path, """
        result = {
            "contract_version": "RelevanceResult@v1",
            "judge_id": "the-set-program",
            "topic_meaning": "AI that runs on devices",
            "verdicts": [{"verdict": "about" if "devices" in source["text"] else "not_about"}
                         for source in request["sources"]],
        }
    """)
    # The worker's own feed connector, answered from memory.
    monkeypatch.setattr(worker, "ConfiguredRssResearchConnector", lambda **settings: _Feed(ADVANTAGE, COMPUTING))
    settings = Settings.from_mapping({
        "CONTROL_PLANE_TOKEN": "development-token",
        "RESEARCH_RSS_FEED_URLS": "https://feeds.example/rss.xml",
        "RESEARCH_ALLOWED_DOMAINS": "feeds.example",
        "RELEVANCE_JUDGE_COMMAND": str(program) if judge_set else "",
    })

    service = worker._intelligence_agent_service(settings)
    output = (await service.invoke(AgentInvocation("research_agent", {"niche": "Edge AI"}))).output

    relevance = output["relevance"]
    if judge_set:
        assert _kept(output) == ["computing"]
        assert (relevance["outcome"], relevance["judge_id"]) == ("kept", "the-set-program")
        assert _warnings(caplog) == []
    else:
        assert _kept(output) == []
        assert (relevance["outcome"], relevance["judge_id"]) == ("no_judge", "")
        # Said once, when the worker starts, not on every run.
        assert _warnings(caplog) == [
            "RELEVANCE_JUDGE_COMMAND is not set, so research will use nothing from the RSS feeds: no program checks "
            "that their sources are about the topic"
        ]


def test_a_worker_without_feeds_needs_no_judge(caplog) -> None:
    worker._intelligence_agent_service(Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token"}))

    assert _warnings(caplog) == []


def _live(**settings: str) -> Settings:
    return Settings.from_mapping({
        "CONTROL_PLANE_TOKEN": "development-token",
        "RESEARCH_RSS_FEED_URLS": "https://feeds.example/rss.xml",
        "RESEARCH_ALLOWED_DOMAINS": "feeds.example",
        **settings,
    })


@pytest.mark.parametrize("reads", ["", "1"])
def test_the_worker_reads_articles_only_when_told_to_and_compares_claims_with_the_set_program(reads, caplog) -> None:
    tools = worker._claim_tools(_live(CLAIM_JUDGE_COMMAND="/opt/judge", RESEARCH_READ_ARTICLES=reads))

    assert isinstance(tools["claim_judge"], CommandClaimJudge)
    assert isinstance(tools["article_reader"], ArticleReader) is bool(reads)
    assert _warnings(caplog) == []


def test_a_worker_without_a_claim_judge_says_that_a_person_has_to_check_claims(caplog) -> None:
    assert worker._claim_tools(_live(RESEARCH_READ_ARTICLES="1")) == {}
    assert _warnings(caplog) == [
        "CLAIM_JUDGE_COMMAND is not set, so no article is read and no claim is compared with other sources: a person "
        "has to check every claim"
    ]


def test_a_worker_without_feeds_needs_no_claim_judge(caplog) -> None:
    assert worker._claim_tools(Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token"})) == {}
    assert _warnings(caplog) == []


def test_proving_claims_ends_before_its_step_does() -> None:
    # What is left is for ending the judge's program and storing what was found.
    assert proving._SECONDS + 30 <= PROVE_TIMEOUT_SECONDS
    judge = inspect.signature(CommandClaimJudge).parameters
    assert proving._READING_SECONDS + judge["pick_seconds"].default + judge["compare_seconds"].default < proving._SECONDS


def _warnings(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name.startswith("salience.")]


def test_the_time_limits_of_a_fetch_fit_inside_each_other() -> None:
    judge = inspect.signature(CommandRelevanceJudge).parameters
    judging = judge["time_budget_seconds"].default + judge["grace_seconds"].default
    agent = fixture_agent_service().describe_agent("research_agent").timeout_seconds

    # A busy Mac needs about 7 seconds for an article, and at most 20 are judged.
    assert judge["time_budget_seconds"].default == 180
    # Reading the feeds, judging, and ending the judge's program; then the stage still has to store what was found.
    assert rss._TOTAL_FETCH_SECONDS + judging + 2 * relevance._REAP_SECONDS < agent
    assert agent + 5 < FETCH_TIMEOUT_SECONDS
