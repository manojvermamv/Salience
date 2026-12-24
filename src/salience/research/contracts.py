import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from salience.told import ForAPerson


class NetworkScopeDenied(PermissionError):
    """Raised before a connector leaves its configured network allowlist."""


class SourceFetchError(RuntimeError):
    """A bounded source failure that cannot be converted into a signal. `says` goes on after a source's name, for a
    person: the error's own text is for the log."""

    def __init__(self, text: str = "", *, says: str = "gave an answer that cannot be used") -> None:
        super().__init__(text)
        self.says = says


class SourceOutOfReach(SourceFetchError):
    """One source is down or busy. Asking it again later may help."""


# Only the name of what was raised comes out of the worker's step, so each kind of failure has a class of its own.
class FeedsUnreachable(ForAPerson, SourceFetchError):
    """A feed is down, busy or slow. Asking again later may help."""


class FeedsNotUsable(ForAPerson, SourceFetchError):
    """Every feed that failed gave an answer that waiting does not change."""


class FeedsEmpty(ForAPerson, SourceFetchError):
    """The feeds were read, and nothing is in them."""


_FEED_FAILURES: dict[str, str] = {
    FeedsUnreachable.__name__: "feeds_unreachable",
    FeedsNotUsable.__name__: "feeds_not_usable",
    FeedsEmpty.__name__: "feeds_empty",
}


def feed_failure_code(raised: Iterable[str]) -> str | None:
    """The code of a failed search for sources, by the names of the classes that were raised; None for another failure."""
    return next((_FEED_FAILURES[name] for name in raised if name in _FEED_FAILURES), None)


_QUOTED_URL = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)(?:[^/\s?#]*@)?([^\s?#]*)(?:[?#].*)?", re.DOTALL)


_WHOLE_URL = re.compile(r"(?i)\b(https?://)(?:[^\s/@]*@)?([^\s/?#@]+)\S*")


def with_hosts_only(text: str) -> str:
    """For the log: of each URL only the scheme and the host, since a key can stand in the path too."""
    return _WHOLE_URL.sub(r"\1\2", without_url_secrets(text))


def without_url_secrets(failure: str) -> str:
    """A failure's text fit to record: a URL it quotes keeps its scheme, host and path, not what may be a
    credential (user info, query, fragment). A query ends the text with it, since it may hold spaces."""
    return _QUOTED_URL.sub(r"\1\2", failure)


@dataclass(frozen=True)
class SourceFetchRequest:
    source_id: str
    source_version: str
    url: str
    allowed_domains: frozenset[str]
    timeout_seconds: float
    max_response_bytes: int
    cursor: str | None = None
    window_key: str | None = None


@dataclass(frozen=True)
class FetchedSource:
    source_id: str
    source_version: str
    source_type: str
    resource_identity: str
    canonical_url: str
    raw_identity: str
    raw_hash: str
    fetched_at: datetime
    published_at: datetime | None
    title: str | None
    content: dict[str, Any]
    raw_payload: bytes
    features: dict[str, int | float]
    rate_limit: dict[str, str]
    trust_level: str
    provenance: dict[str, Any]


@dataclass(frozen=True)
class ResearchFinding:
    source_uri: str
    fetched_at: datetime
    content: dict[str, object]
    trust_level: str = "fixture"
    verification_status: str = "verified"
    source_identity: str | None = None
    provenance: dict[str, object] = field(default_factory=dict)
    raw_content_classification: str = "internal"


class ResearchConnector(Protocol):
    async def research(self, niche: str) -> list[ResearchFinding]: ...


@dataclass(frozen=True)
class VideoResearchRequest:
    topic: str
    audience: str
    language: str
    region: str
    questions: tuple[str, ...]


@runtime_checkable
class VideoResearchConnector(ResearchConnector, Protocol):
    async def research_video(self, request: VideoResearchRequest) -> list[ResearchFinding]: ...


class ResearchSourceConnector(Protocol):
    async def fetch(self, request: SourceFetchRequest) -> list[FetchedSource]: ...
