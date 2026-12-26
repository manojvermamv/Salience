"""Minimum-authority trust context for untrusted external material."""

from __future__ import annotations

from dataclasses import dataclass



@dataclass(frozen=True)
class TrustContext:
    """Authority fixed by the caller, never by content or model output."""

    trust_level: str
    source_identity: str | None
    effect_classification: str
    delegated_authority: frozenset[str]
    tool_scope: frozenset[str]
    network_scope: frozenset[str]
    memory_write_authority: frozenset[str]

    @classmethod
    def internal_memory_writer(
        cls, source_identity: str, *, scopes: frozenset[str]
    ) -> "TrustContext":
        return cls(
            trust_level="trusted_internal",
            source_identity=source_identity,
            effect_classification="read",
            delegated_authority=frozenset(),
            tool_scope=frozenset(),
            network_scope=frozenset(),
            memory_write_authority=scopes,
        )

