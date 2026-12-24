"""Validated process configuration with secret references only."""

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
class SecretReference:
    """A non-secret pointer resolved by a scoped secret resolver later."""

    uri: str

    def __post_init__(self) -> None:
        if not self.uri.startswith("env://"):
            raise ConfigurationError("secret references must use env:// URIs")


@dataclass(frozen=True, slots=True)
class Settings:
    """Settings safe to retain because they contain no secret values."""

    database_url: str
    temporal_target: str
    object_store_endpoint: str
    worker_task_queue: str
    mock_effect_provider_url: str
    control_plane_token: SecretReference | None
    model_runtime_id: str | None
    model_base_url: str | None
    model_name: str | None
    model_secret_ref: SecretReference | None
    research_allowed_domains: tuple[str, ...]
    research_rss_feed_urls: tuple[str, ...]
    research_request_timeout_seconds: int
    research_max_response_bytes: int
    browser_enabled: bool
    browser_timeout_seconds: int
    browser_step_limit: int
    mcp_endpoint: str | None
    mcp_auth_secret_ref: SecretReference | None
    a2a_endpoint: str | None
    a2a_auth_secret_ref: SecretReference | None
    creative_max_variants: int
    creative_max_storage_bytes: int
    creative_min_free_bytes: int
    creative_provider_timeout_seconds: int
    creative_temp_directory: Path
    creative_synthesia_secret_ref: SecretReference | None
    research_rss_search_urls: tuple[str, ...] = ()
    relevance_judge_command: Path | None = None
    studio_tools: tuple[str, ...] = ()
    studio_files_dir: Path | None = None
    claim_judge_command: Path | None = None
    research_read_articles: bool = False
    posting_places: tuple[str, ...] = ()
    own_page_dir: Path | None = None
    own_page_address: str = "http://127.0.0.1:8000"

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls.from_mapping(os.environ)

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "Settings":
        token = values.get("CONTROL_PLANE_TOKEN", "").strip()
        if not token:
            raise ConfigurationError("CONTROL_PLANE_TOKEN must be non-empty")
        return cls._settings(values, SecretReference("env://CONTROL_PLANE_TOKEN"))

    @classmethod
    def for_worker(cls) -> "Settings":
        return cls._settings(os.environ, None)

    @classmethod
    def _settings(cls, values: Mapping[str, str], token_ref: SecretReference | None) -> "Settings":
        return cls(
            database_url=values.get(
                "DATABASE_URL",
                "postgresql+asyncpg://salience:salience@postgres:5432/salience",
            ),
            temporal_target=values.get("TEMPORAL_TARGET", "temporal:7233"),
            object_store_endpoint=values.get("OBJECT_STORE_ENDPOINT", "http://garage:3900"),
            worker_task_queue=resolve_worker_queue(values),
            mock_effect_provider_url=values.get(
                "MOCK_EFFECT_PROVIDER_URL", "http://mock-effect-provider:8081"
            ),
            control_plane_token=token_ref,
            model_runtime_id=_optional_value(values, "MODEL_RUNTIME_ID"),
            model_base_url=_optional_value(values, "MODEL_BASE_URL"),
            model_name=_optional_value(values, "MODEL_NAME"),
            model_secret_ref=_optional_secret_reference(values, "MODEL_SECRET_REF"),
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
            own_page_address=_address(values, "OWN_PAGE_ADDRESS", default="http://127.0.0.1:8000"),
            research_request_timeout_seconds=_positive_integer(
                values, "RESEARCH_REQUEST_TIMEOUT_SECONDS", default=15
            ),
            research_max_response_bytes=_positive_integer(
                values, "RESEARCH_MAX_RESPONSE_BYTES", default=1_000_000
            ),
            browser_enabled=_boolean(values, "BROWSER_ENABLED", default=False),
            browser_timeout_seconds=_positive_integer(
                values, "BROWSER_TIMEOUT_SECONDS", default=30
            ),
            browser_step_limit=_positive_integer(values, "BROWSER_STEP_LIMIT", default=20),
            mcp_endpoint=_optional_value(values, "MCP_ENDPOINT"),
            mcp_auth_secret_ref=_optional_secret_reference(values, "MCP_AUTH_SECRET_REF"),
            a2a_endpoint=_optional_value(values, "A2A_ENDPOINT"),
            a2a_auth_secret_ref=_optional_secret_reference(values, "A2A_AUTH_SECRET_REF"),
            creative_max_variants=_positive_integer(values, "CREATIVE_MAX_VARIANTS", default=3),
            creative_max_storage_bytes=_positive_integer(
                values, "CREATIVE_MAX_STORAGE_BYTES", default=100_000_000
            ),
            creative_min_free_bytes=_positive_integer(
                values, "CREATIVE_MIN_FREE_BYTES", default=2_000_000_000
            ),
            creative_provider_timeout_seconds=_positive_integer(
                values, "CREATIVE_PROVIDER_TIMEOUT_SECONDS", default=300
            ),
            creative_temp_directory=Path(
                values.get("CREATIVE_TEMP_DIRECTORY", "/tmp/salience-creative")
            ),
            creative_synthesia_secret_ref=_optional_secret_reference(
                values, "SYNTHESIA_API_SECRET_REF"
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


def _optional_secret_reference(
    values: Mapping[str, str], name: str
) -> SecretReference | None:
    value = _optional_value(values, name)
    return SecretReference(value) if value else None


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
