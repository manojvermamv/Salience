import pytest
from pathlib import Path


def test_settings_reject_an_empty_control_plane_token() -> None:
    """An empty admin token must never enable the control plane."""
    try:
        from salience.config import ConfigurationError, Settings
    except ModuleNotFoundError:
        pytest.fail("configuration model is missing")

    with pytest.raises(ConfigurationError, match="CONTROL_PLANE_TOKEN"):
        Settings.from_mapping({"CONTROL_PLANE_TOKEN": ""})


def test_settings_parse_optional_intelligence_runtime_configuration() -> None:
    from salience.config import Settings

    settings = Settings.from_mapping(
        {
            "CONTROL_PLANE_TOKEN": "development-token",
            "RESEARCH_ALLOWED_DOMAINS": "news.example, feeds.example ",
            "RESEARCH_RSS_FEED_URLS": "https://feeds.example/news.xml,https://news.example/rss.xml",
            "RESEARCH_REQUEST_TIMEOUT_SECONDS": "12",
            "RESEARCH_MAX_RESPONSE_BYTES": "250000",
            "CREATIVE_PROVIDER_TIMEOUT_SECONDS": "75",
        }
    )

    assert settings.research_allowed_domains == ("news.example", "feeds.example")
    assert settings.research_rss_feed_urls == (
        "https://feeds.example/news.xml",
        "https://news.example/rss.xml",
    )
    assert settings.research_request_timeout_seconds == 12
    assert settings.research_max_response_bytes == 250000
    assert settings.creative_provider_timeout_seconds == 75


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("RESEARCH_REQUEST_TIMEOUT_SECONDS", "0"),
        ("RESEARCH_MAX_RESPONSE_BYTES", "0"),
        ("CREATIVE_PROVIDER_TIMEOUT_SECONDS", "0"),
    ],
)
def test_settings_reject_non_positive_intelligence_limits(field: str, value: str) -> None:
    from salience.config import ConfigurationError, Settings

    with pytest.raises(ConfigurationError, match=field):
        Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token", field: value})


def test_worker_settings_do_not_require_or_retain_preview_credentials(monkeypatch):
    from salience.config import ConfigurationError, Settings

    monkeypatch.delenv("CONTROL_PLANE_TOKEN", raising=False)
    with pytest.raises(ConfigurationError, match="CONTROL_PLANE_TOKEN"):
        Settings.from_environment()
    monkeypatch.setenv("WORKER_TASK_QUEUE", "isolated-fixture")
    assert Settings.for_worker().worker_task_queue == "isolated-fixture"
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "unused-fixture")
    assert "unused-fixture" not in repr(Settings.for_worker()) + repr(Settings.from_environment())


JUDGES = pytest.mark.parametrize("name", ["RELEVANCE_JUDGE_COMMAND", "CLAIM_JUDGE_COMMAND"])


@JUDGES
@pytest.mark.parametrize(
    ("value", "expected"), [(None, None), ("  ", None), (" /opt/salience/judge ", Path("/opt/salience/judge"))]
)
def test_settings_read_the_judges_commands(name: str, value: str | None, expected: Path | None) -> None:
    from salience.config import Settings

    settings = Settings.from_mapping(
        {"CONTROL_PLANE_TOKEN": "development-token", **({name: value} if value is not None else {})}
    )

    assert getattr(settings, name.lower()) == expected


@JUDGES
def test_settings_reject_a_judge_command_that_is_relative(name: str) -> None:
    from salience.config import ConfigurationError, Settings

    with pytest.raises(ConfigurationError, match=f"{name} must be an absolute path"):
        Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token", name: "bin/judge"})


@pytest.mark.parametrize(("value", "expected"), [(None, False), ("", False), ("0", False), ("1", True)])
def test_articles_are_read_only_when_that_is_turned_on(value: str | None, expected: bool) -> None:
    from salience.config import Settings

    given = {} if value is None else {"RESEARCH_READ_ARTICLES": value}
    settings = Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token", **given})

    assert settings.research_read_articles is expected


def test_settings_reject_an_unclear_word_for_reading_articles() -> None:
    from salience.config import ConfigurationError, Settings

    with pytest.raises(ConfigurationError, match="RESEARCH_READ_ARTICLES must be a boolean"):
        Settings.from_mapping({"CONTROL_PLANE_TOKEN": "development-token", "RESEARCH_READ_ARTICLES": "maybe"})
