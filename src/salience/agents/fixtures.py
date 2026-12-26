from salience.agents.contracts import AgentManifest
from salience.agents.execution import AgentService
from salience.agents.registry import AgentRegistry
from salience.agents.specialists import fixture_specialist_runtimes
from salience.models.contracts import ModelGateway
from salience.research.contracts import ResearchConnector
from salience.research.relevance import RelevanceJudge


def fixture_agent_service(
    *,
    model_gateways: dict[str, ModelGateway] | None = None,
    research_connector: ResearchConnector | None = None,
    research_source_label: str = "fixture",
    relevance_judge: RelevanceJudge | None = None,
) -> AgentService:
    registry = AgentRegistry()
    registry.register(
        AgentManifest(
            agent_id="lead_content_agent",
            version="1.0.0",
            input_schema={"type": "object", "required": ["niche"]},
            output_schema={"type": "object", "required": ["niche", "source"]},
            tool_scopes=[],
            memory_scopes=[],
            effect_classification="read",
            supports_sync=True,
            supports_async=True,
        )
    )
    registry.register(
        AgentManifest(
            agent_id="research_agent",
            version="1.1.0",
            input_schema={"type": "object", "required": ["niche"]},
            output_schema={
                "type": "object",
                "required": [
                    "contract_version",
                    "niche",
                    "source",
                    "findings",
                    "contradictions",
                    "unresolved_questions",
                ],
            },
            tool_scopes=[],
            memory_scopes=["evidence"],
            effect_classification="read",
            supports_sync=True,
            supports_async=True,
            # Reading the feeds may take 60 seconds and judging their sources 183 more.
            timeout_seconds=255,
        )
    )
    registry.register(
        AgentManifest(
            agent_id="strategy_agent",
            version="1.0.0",
            input_schema={"type": "object", "required": ["niche"]},
            output_schema={
                "type": "object",
                "required": [
                    "contract_version",
                    "niche",
                    "source",
                    "content_pillars",
                    "audience",
                    "positioning",
                    "topic_priorities",
                    "uncertainties",
                ],
            },
            tool_scopes=[],
            memory_scopes=["semantic", "evidence"],
            effect_classification="read",
            supports_sync=True,
            supports_async=True,
        )
    )
    registry.register(
        AgentManifest(
            agent_id="browser_research_agent",
            version="1.0.0",
            input_schema={"type": "object", "required": ["url"]},
            output_schema={
                "type": "object",
                "required": [
                    "contract_version",
                    "url",
                    "effect_classification",
                    "artifacts",
                ],
            },
            tool_scopes=[],
            memory_scopes=[],
            effect_classification="read",
            supports_sync=True,
            supports_async=True,
        )
    )
    return AgentService(
        registry=registry,
        runtimes=fixture_specialist_runtimes(
            research_connector=research_connector,
            source_label=research_source_label,
            relevance_judge=relevance_judge,
        ),
        model_gateways=model_gateways,
    )
