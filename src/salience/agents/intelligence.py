"""Provider-neutral Phase 5 intelligence agent runtimes."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import asdict
from typing import Any

from salience.agents.execution import AgentExecutionContext, AgentInvocation
from salience.agents.browsing import BrowserResearchRequest, BrowserResearchTool
from salience.intelligence.video_intent import VideoIntent, research_plan
from salience.research.contracts import (
    ResearchConnector,
    ResearchFinding,
    VideoResearchConnector,
    without_url_secrets,
)
from salience.research.relevance import (
    RelevanceJudge,
    RelevanceJudgeUnavailable,
    RelevanceReport,
    RelevanceTopic,
    SourceText,
    SourceVerdict,
)
from salience.research.encyclopedia import is_reference_page
from salience.research.rss import main_words, words

logger = logging.getLogger(__name__)

_MAX_JUDGED = 20
_MAX_LEFT_OUT = 20
_MAX_RECORDED_TEXT = 200
_MAX_RECORDED_ADDRESS = 500
# Unicode's Bidi_Control characters, which make text read in another order than it is written.
_DIRECTION = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class ResearchAgentRuntime:
    def __init__(
        self,
        *,
        connector: ResearchConnector,
        source_label: str = "research-runtime",
        relevance_judge: RelevanceJudge | None = None,
    ) -> None:
        self._connector = connector
        self._source_label = source_label
        self._relevance_judge = relevance_judge

    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        niche = invocation.input["niche"]
        raw_intent = invocation.input.get("video_intent")
        intent = VideoIntent.model_validate(raw_intent) if raw_intent is not None else None
        plan = research_plan(niche, intent) if intent is not None else None
        if plan is not None and isinstance(self._connector, VideoResearchConnector):
            findings = await self._connector.research_video(plan)
            found_status = "findings_unreviewed"
        else:
            findings = await self._connector.research(niche)
            found_status = "topic_only"
        findings, relevance = await self._about_topic(
            RelevanceTopic(
                niche,
                intent.objective if intent else "",
                intent.language if intent else "en",
                program=invocation.input.get("program_name", ""),
            ),
            findings,
        )
        plan_status = found_status if findings else "no_findings"
        return {
            "contract_version": "ResearchResult@v1",
            "niche": niche,
            "source": self._source_label,
            **({"research_plan": {**asdict(plan), "status": plan_status}} if plan is not None else {}),
            **({"relevance": relevance} if relevance is not None else {}),
            "findings": [
                {
                    "source_uri": finding.source_uri,
                    "source_identity": finding.source_identity,
                    "fetched_at": finding.fetched_at.isoformat(),
                    "content": finding.content,
                    "trust_level": finding.trust_level,
                    "verification_status": finding.verification_status,
                    "provenance": finding.provenance,
                }
                for finding in findings
            ],
            "contradictions": [],
            "unresolved_questions": ["Verify fixture-derived findings with configured sources."],
        }

    async def _about_topic(
        self, topic: RelevanceTopic, findings: list[ResearchFinding]
    ) -> tuple[list[ResearchFinding], dict[str, Any] | None]:
        """Drop every finding not judged "about" the topic, and record what was dropped.

        A finding without a title or summary has nothing to judge. One from outside is never used and counts
        as unchecked; the offline source's passes, needing no check. When every finding passes there is no
        record. Fails closed: when the judge cannot run, no judged finding is kept.
        """
        texts: dict[int, SourceText] = {}
        passed: set[int] = set()
        for index, finding in enumerate(findings):
            if (text := _source_text(finding)) is not None:
                texts[index] = text
            elif finding.trust_level != "untrusted_external":
                passed.add(index)
        if len(passed) == len(findings):
            return findings, None
        terms = main_words(topic.topic)
        # A stable sort: sources with as many of the topic's main words stay in the order the connector gave.
        ranked = sorted(texts, key=lambda i: -len(terms & words(f"{texts[i].title} {texts[i].text}")))
        # Sent strongest first, so a judge that runs out of time has read those.
        considered = ranked[:_MAX_JUDGED]
        report = await self._judge(topic, [texts[index] for index in considered]) if considered else None
        verdicts = report.verdicts if report else (SourceVerdict("unchecked"),) * len(considered)
        judged = dict(zip(considered, verdicts, strict=True))
        unread = [index for index in range(len(findings)) if index not in passed and index not in texts]
        about, not_about = (sum(v.verdict == name for v in verdicts) for name in ("about", "not_about"))
        kept = [
            finding
            for index, finding in enumerate(findings)
            if index in passed or (index in judged and judged[index].verdict == "about")
        ]
        # Judged sources first, then the ones without text; those not looked at are not listed.
        left_out = [(index, verdict) for index, verdict in sorted(judged.items()) if verdict.verdict != "about"]
        left_out += [(index, SourceVerdict("unchecked")) for index in unread]
        if about:
            outcome = "kept"
        elif not_about:
            outcome = "none_about_topic"
        elif not texts:
            outcome = "no_text"
        elif self._relevance_judge is None:
            outcome = "no_judge"
        elif report is None:
            outcome = "check_unavailable"
        else:
            outcome = "undecided"
        return kept, {
            "outcome": outcome,
            "judge_id": _recorded_text(report.judge_id) if report else "",
            "topic_meaning": _recorded_text(report.topic_meaning) if report else "",
            "found": len(findings) - len(passed),
            "about": about,
            "not_about": not_about,
            "unchecked": len(considered) - about - not_about + len(unread),
            "not_considered": len(texts) - len(considered),
            "left_out": [
                {
                    "title": _recorded_text(findings[index].content.get("title"))[:_MAX_RECORDED_TEXT],
                    "source_uri": _recorded_address(findings[index].source_uri),
                    "verdict": verdict.verdict,
                    "subject": _recorded_text(verdict.subject)[:_MAX_RECORDED_TEXT],
                }
                for index, verdict in left_out[:_MAX_LEFT_OUT]
            ],
        }

    async def _judge(self, topic: RelevanceTopic, sources: list[SourceText]) -> RelevanceReport | None:
        """The judge's report, or None when the check did not run. There is no other way to decide."""
        if self._relevance_judge is None:
            return None
        try:
            return _usable(await self._relevance_judge.judge(topic, sources), len(sources))
        except RelevanceJudgeUnavailable as error:
            # Our own adapter writes this text, and it is what an operator needs.
            logger.warning("relevance judge unavailable: %s", error)
        except Exception as error:
            # Another failure's message may quote a source, so only its type is logged.
            logger.warning("relevance judge failed: %s", type(error).__name__)
        return None


def _usable(report: RelevanceReport, count: int) -> RelevanceReport:
    """The report as it can be recorded, or an exception when it cannot be matched to its sources."""
    verdicts = tuple(
        SourceVerdict(
            item.verdict if item.verdict in ("about", "not_about") else "unchecked", item.subject
        )
        for item in report.verdicts
    )
    texts = (report.judge_id, report.topic_meaning, *(item.subject for item in verdicts))
    if len(verdicts) != count or not all(isinstance(text, str) for text in texts):
        raise ValueError("unusable relevance report")
    return RelevanceReport(report.judge_id, report.topic_meaning, verdicts)


def _recorded_text(value: object) -> str:
    """Outside text fit for the record, which is stored as jsonb and shown to a person: no NUL or other control
    characters, and none that changes its direction."""
    if not isinstance(value, str):
        return ""
    return "".join(
        " " if char.isspace() else char
        for char in value.strip()
        if char.isspace() or not (unicodedata.category(char) in ("Cc", "Cs") or char in _DIRECTION)
    )


def _recorded_address(uri: str) -> str:
    """A source's address without user info, query or fragment, whether or not it has a scheme, cut short."""
    # Unseen characters go first, so that they cannot hide what else must.
    address = re.split(r"[?#]", without_url_secrets(_recorded_text(uri)), maxsplit=1)[0]
    return re.sub(r"^//[^/]*@", "//", address)[:_MAX_RECORDED_ADDRESS]


def _source_text(finding: ResearchFinding) -> SourceText | None:
    title, summary = (
        value.strip() if isinstance(value := finding.content.get(key), str) else ""
        for key in ("title", "summary")
    )
    if not (title or summary):
        return None
    return SourceText(title, summary, kind="reference" if is_reference_page(finding.source_uri) else "news")


class StrategyAgentRuntime:
    def __init__(self, *, source_label: str = "strategy-runtime") -> None:
        self._source_label = source_label

    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        niche = invocation.input["niche"]
        raw_intent = invocation.input.get("video_intent")
        intent = VideoIntent.model_validate(raw_intent) if raw_intent is not None else None
        result = {
            "contract_version": "StrategyProposal@v1",
            "niche": niche,
            "source": self._source_label,
            "audience": "people seeking practical, trustworthy guidance",
            "positioning": f"Evidence-grounded guidance for {niche}",
            "content_pillars": ["education", "decision support"],
            "channels": ["owned editorial"],
            "topic_priorities": [niche],
            "cadence": "operator-approved",
            "metrics": ["evidence coverage", "source diversity"],
            "assumptions": ["No external source is trusted without verification."],
            "uncertainties": ["Live source availability and audience response remain unknown."],
        }
        if intent is not None:
            result["audience"] = intent.audience
            result["video_intent"] = intent.model_dump(mode="json")
        return result


class BrowserResearchAgentRuntime:
    def __init__(self, *, browser_tool: BrowserResearchTool | None = None) -> None:
        self._browser_tool = browser_tool

    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        url = invocation.input["url"]
        artifacts: list[dict[str, str]] = []
        if self._browser_tool is not None:
            result = await self._browser_tool.read(
                BrowserResearchRequest(
                    url=url,
                    agent_run_id=str(context.run_id),
                    tool_run_id=f"browser:{context.run_id}",
                    trace_id=context.trace_context.trace_id,
                )
            )
            artifacts = [
                {
                    "text_artifact_key": result.text_artifact_key,
                    "screenshot_artifact_key": result.screenshot_artifact_key,
                    "trace_artifact_key": result.trace_artifact_key or "",
                    "text_hash": result.text_hash,
                }
            ]
        return {
            "contract_version": "BrowserResearchResult@v1",
            "url": url,
            "source": "browser-runtime",
            "effect_classification": "read",
            "artifacts": artifacts,
            "trust_level": "untrusted_external",
        }
