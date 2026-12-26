"""Validated process configuration without any secret."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


def resolve_worker_queue(values: Mapping[str, str]) -> str:
    return values.get("WORKER_TASK_QUEUE") or "salience-phase-one"


class ConfigurationError(ValueError):
    """Raised when a required process setting is missing or invalid."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Settings safe to retain because they contain no secret values."""

    database_url: str
    temporal_target: str
    worker_task_queue: str
    mock_effect_provider_url: str
    research_allowed_domains: tuple[str, ...]
    research_rss_feed_urls: tuple[str, ...]
    research_request_timeout_seconds: int
    research_max_response_bytes: int
    creative_provider_timeout_seconds: int
    research_rss_search_urls: tuple[str, ...] = ()
    relevance_judge_command: Path | None = None
    studio_tools: tuple[str, ...] = ()
    studio_files_dir: Path | None = None
    claim_judge_command: Path | None = None
    research_read_articles: bool = False
    posting_places: tuple[str, ...] = ()
    own_page_dir: Path | None = None
    own_page_address: str = "http://127.0.0.1:8000"
    model_connections_dir: Path | None = None  # where the owner's choice of models and its keys lie

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls.from_mapping(os.environ)

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "Settings":
        if not values.get("CONTROL_PLANE_TOKEN", "").strip():
            raise ConfigurationError("CONTROL_PLANE_TOKEN must be non-empty")
        return cls._settings(values)

    @classmethod
    def for_worker(cls) -> "Settings":
        return cls._settings(os.environ)

    @classmethod
    def _settings(cls, values: Mapping[str, str]) -> "Settings":
        return cls(
            database_url=values.get(
                "DATABASE_URL",
                "postgresql+asyncpg://salience:salience@postgres:5432/salience",
            ),
            temporal_target=values.get("TEMPORAL_TARGET", "temporal:7233"),
            worker_task_queue=resolve_worker_queue(values),
            mock_effect_provider_url=values.get(
                "MOCK_EFFECT_PROVIDER_URL", "http://mock-effect-provider:8081"
            ),
            research_allowed_domains=_domain_list(values),
            research_rss_feed_urls=_url_list(values, "RESEARCH_RSS_FEED_URLS"),
            research_rss_search_urls=_url_list(values, "RESEARCH_RSS_SEARCH_URLS"),
            relevance_judge_command=_optional_absolute_path(values, "RELEVANCE_JUDGE_COMMAND"),
            studio_tools=_studio_tools(values),
            studio_files_dir=_optional_absolute_path(values, "STUDIO_FILES_DIR"),
            claim_judge_command=_optional_absolute_path(values, "CLAIM_JUDGE_COMMAND"),
            research_read_articles=(
                # Set but empty, as Compose passes what nobody set, is off.
                _optional_value(values, "RESEARCH_READ_ARTICLES") is not None
                and _boolean(values, "RESEARCH_READ_ARTICLES", default=False)
            ),
            posting_places=_names(values, "POSTING_PLACES"),
            own_page_dir=_optional_absolute_path(values, "OWN_PAGE_DIR"),
            model_connections_dir=_optional_absolute_path(values, "MODEL_CONNECTIONS_DIR"),
            own_page_address=_address(values, "OWN_PAGE_ADDRESS", default="http://127.0.0.1:8000"),
            research_request_timeout_seconds=_positive_integer(
                values, "RESEARCH_REQUEST_TIMEOUT_SECONDS", default=15
            ),
            research_max_response_bytes=_positive_integer(
                values, "RESEARCH_MAX_RESPONSE_BYTES", default=1_000_000
            ),
            creative_provider_timeout_seconds=_positive_integer(
                values, "CREATIVE_PROVIDER_TIMEOUT_SECONDS", default=300
            ),
        )


def _optional_value(values: Mapping[str, str], name: str) -> str | None:
    value = values.get(name, "").strip()
    return value or None


def _optional_absolute_path(values: Mapping[str, str], name: str) -> Path | None:
    value = _optional_value(values, name)
    if value is None:
        return None
    if not (path := Path(value)).is_absolute():
        raise ConfigurationError(f"{name} must be an absolute path")
    return path


def _studio_tools(values: Mapping[str, str]) -> tuple[str, ...]:
    """The tools that make videos, by built-in name or full path. None of them means that no videos are made."""
    tools = tuple(tool for value in values.get("STUDIO_TOOLS", "").split(",") if (tool := value.strip()))
    if tools == ("none",):  # turned off, where a script would otherwise fill it in
        return ()
    if tools and _optional_value(values, "STUDIO_FILES_DIR") is None:
        raise ConfigurationError("STUDIO_FILES_DIR must name the folder for videos when STUDIO_TOOLS is set")
    return tools


def _names(values: Mapping[str, str], name: str) -> tuple[str, ...]:
    """A list of names, each once. `none` alone turns off what a script would otherwise fill in."""
    names = tuple(dict.fromkeys(one for value in values.get(name, "").split(",") if (one := value.strip())))
    return () if names == ("none",) else names


def _address(values: Mapping[str, str], name: str, *, default: str) -> str:
    address = (_optional_value(values, name) or default).rstrip("/")
    if not address.startswith(("http://", "https://")):
        raise ConfigurationError(f"{name} must begin with http:// or https://")
    return address


def _domain_list(values: Mapping[str, str]) -> tuple[str, ...]:
    raw_domains = values.get("RESEARCH_ALLOWED_DOMAINS", "")
    return tuple(domain for value in raw_domains.split(",") if (domain := value.strip()))


def _url_list(values: Mapping[str, str], name: str) -> tuple[str, ...]:
    urls = tuple(value.strip() for value in values.get(name, "").split(",") if value.strip())
    if any(not url.startswith("https://") for url in urls):
        raise ConfigurationError(f"{name} must contain only https URLs")
    return urls


def _positive_integer(values: Mapping[str, str], name: str, *, default: int) -> int:
    raw_value = values.get(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ConfigurationError(f"{name} must be a positive integer") from error
    if value <= 0:
        raise ConfigurationError(f"{name} must be a positive integer")
    return value


def _boolean(values: Mapping[str, str], name: str, *, default: bool) -> bool:
    raw_value = values.get(name, str(default)).strip().lower()
    if raw_value in {"true", "1", "yes"}:
        return True
    if raw_value in {"false", "0", "no"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean")
