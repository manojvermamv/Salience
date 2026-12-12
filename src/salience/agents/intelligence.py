"""Provider-neutral Phase 5 intelligence agent runtimes."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from salience.agents.execution import AgentExecutionContext, AgentInvocation, AgentRuntime
from salience.browser.contracts import BrowserResearchRequest, BrowserResearchTool
from salience.intelligence.video_intent import VideoIntent, research_plan
from salience.research.contracts import ResearchConnector, VideoResearchConnector


class ResearchAgentRuntime:
    def __init__(self, *, connector: ResearchConnector, source_label: str = "research-runtime") -> None:
        self._connector = connector
        self._source_label = source_label

    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        niche = invocation.input["niche"]
        raw_intent = invocation.input.get("video_intent")
        plan = research_plan(niche, VideoIntent.model_validate(raw_intent)) if raw_intent is not None else None
        if plan is not None and isinstance(self._connector, VideoResearchConnector):
            findings = await self._connector.research_video(plan)
            plan_status = "findings_unreviewed" if findings else "no_findings"
        else:
            findings = await self._connector.research(niche)
            plan_status = "topic_only" if findings else "no_findings"
        return {
            "contract_version": "ResearchResult@v1",
            "niche": niche,
            "source": self._source_label,
            **({"research_plan": {**asdict(plan), "status": plan_status}} if plan is not None else {}),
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
