"""Provider-neutral Phase 5 intelligence agent runtimes."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from salience.agents.execution import AgentExecutionContext, AgentInvocation, AgentRuntime
from salience.browser.contracts import BrowserResearchRequest, BrowserResearchTool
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
from salience.research.rss import main_words, words

_MAX_JUDGED = 20
_MAX_LEFT_OUT = 20
_MAX_RECORDED_TEXT = 200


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
            RelevanceTopic(niche, intent.objective if intent else "", intent.language if intent else "en"),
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
        """Drop every finding with text that is not judged "about" the topic, and record what was dropped.

        A finding without a title or summary has nothing to judge and passes; with no text at all there is
        no record. Fails closed: when the judge cannot run, no judged finding is kept.
        """
        texts = {
            index: text
            for index, finding in enumerate(findings)
            if (text := _source_text(finding)) is not None
        }
        if not texts:
            return findings, None
        terms = main_words(topic.topic)
        # A stable sort: sources with as many of the topic's main words stay in the feed's order.
        ranked = sorted(texts, key=lambda i: -len(terms & words(f"{texts[i].title} {texts[i].text}")))
        # Sent strongest first, so a judge that runs out of time has read those.
        considered = ranked[:_MAX_JUDGED]
        report = await self._judge(topic, [texts[index] for index in considered])
        verdicts = report.verdicts if report else (SourceVerdict("unchecked"),) * len(considered)
        judged = dict(zip(considered, verdicts, strict=True))
        counts = {name: sum(v.verdict == name for v in verdicts) for name in ("about", "not_about", "unchecked")}
        kept = [
            finding
            for index, finding in enumerate(findings)
            if index not in texts or (index in judged and judged[index].verdict == "about")
        ]
        left_out = [
            {
                "title": texts[index].title[:_MAX_RECORDED_TEXT],
                "source_uri": without_url_secrets(findings[index].source_uri),
                "verdict": verdict.verdict,
                "subject": verdict.subject[:_MAX_RECORDED_TEXT],
            }
            for index, verdict in sorted(judged.items())
            if verdict.verdict != "about"
        ]
        outcome = "kept" if counts["about"] else "none_about_topic" if counts["not_about"] else "not_checked"
        return kept, {
            "outcome": outcome,
            "judge_id": report.judge_id if report else "",
            "topic_meaning": report.topic_meaning if report else "",
            "found": len(considered),
            **counts,
            "not_considered": len(texts) - len(considered),
            "left_out": left_out[:_MAX_LEFT_OUT],
        }

    async def _judge(self, topic: RelevanceTopic, sources: list[SourceText]) -> RelevanceReport | None:
        """The judge's report, or None when the check did not run. There is no other way to decide."""
        if self._relevance_judge is None:
            return None
        try:
            report = await self._relevance_judge.judge(topic, sources)
        except RelevanceJudgeUnavailable:
            return None
        # Verdicts that cannot be matched to their sources decide nothing.
        return report if len(report.verdicts) == len(sources) else None


def _source_text(finding: ResearchFinding) -> SourceText | None:
    title, summary = (
        value.strip() if isinstance(value := finding.content.get(key), str) else ""
        for key in ("title", "summary")
    )
    return SourceText(title, summary) if title or summary else None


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
