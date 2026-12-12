import pytest

from salience.research.fixtures import FixtureResearchConnector


@pytest.mark.asyncio
async def test_fixture_research_connector_returns_repeatable_evidence() -> None:
    connector = FixtureResearchConnector()

    first = await connector.research("Personal Finance")
    second = await connector.research("Personal Finance")

    assert first == second


def test_bootstrap_wires_the_configured_connector_to_its_research_agent(monkeypatch):
    from salience.bootstrap import service

    connector = FixtureResearchConnector()
    seen = []

    def agent_service(**kwargs):
        seen.append(kwargs["research_connector"])

    monkeypatch.setattr(service, "fixture_agent_service", agent_service)
    service.ContentProgramService(database_url="unused", research_connector=connector)
    assert seen == [connector]
