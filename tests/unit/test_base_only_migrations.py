"""Every migration after 0067 must touch only base tables, so verifier v14 stays the last.

The walk reads migration source text with regular expressions. It never imports
or runs a migration.
"""

from __future__ import annotations

from pathlib import Path
import re

from salience.db.base_only_migrations import (
    BASE_ONLY_MIGRATIONS,
    BASE_ONLY_PARENTS,
    FROZEN_HEAD,
    frozen_head_for,
)


ROOT = Path(__file__).parents[2]
VERSIONS = ROOT / "migrations" / "versions"
FENCE_MESSAGE = "a non-base migration after 0067 needs a new rollback verifier"

_REVISION = re.compile(r"""^revision\s*=\s*["']([^"']+)["']""", re.MULTILINE)
_DOWN_REVISION = re.compile(r"""^down_revision\s*=\s*(?:["']([^"']+)["']|None)""", re.MULTILINE)
_BASE_ONLY_FLAG = re.compile(r"^base_only\s*=\s*True\s*$", re.MULTILINE)
_NAME = r"""(?:public\.)?"?(\w+)"?"""
# Each pattern captures the table, function or other object a statement changes.
_TARGETS = tuple(
    re.compile(pattern.format(name=_NAME), re.IGNORECASE)
    for pattern in (
        r"\b(?:CREATE(?:\s+OR\s+REPLACE)?|ALTER|DROP)\s+(?:UNLOGGED\s+)?"
        r"(?:TABLE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|PROCEDURE|SEQUENCE|TYPE)\s+"
        r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?(?:ONLY\s+)?{name}",
        r"\b(?:CREATE(?:\s+OR\s+REPLACE)?(?:\s+CONSTRAINT)?|DROP)\s+TRIGGER\b[^;]*?\bON\s+{name}",
        r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^;]*?\bON\s+(?:ONLY\s+)?{name}",
        r"\bINSERT\s+INTO\s+{name}",
        r"\bUPDATE\s+(?:ONLY\s+)?{name}\s+SET\b",
        r"\bDELETE\s+FROM\s+(?:ONLY\s+)?{name}",
        r"\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?{name}",
        r"\b(?:GRANT|REVOKE)\b[^;]*?\bON\s+(?:TABLE\s+|FUNCTION\s+|SEQUENCE\s+)?{name}",
    )
)
_DROPPED_INDEX = re.compile(
    rf"\bDROP\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?{_NAME}", re.IGNORECASE
)
_BASE_TARGET = re.compile(r"^base_")
_BASE_INDEX = re.compile(r"^(?:[a-z]+_)?base_")
# Base-only migrations write plain SQL through op.execute so this walk can read every target.
_OTHER_OP_CALL = re.compile(r"\bop\.(?!execute\b)(\w+)\s*\(")


def _non_base_targets(source: str) -> list[str]:
    found = [
        match.group(1)
        for pattern in _TARGETS
        for match in pattern.finditer(source)
        if not _BASE_TARGET.match(match.group(1).lower())
    ]
    found.extend(
        match.group(1)
        for match in _DROPPED_INDEX.finditer(source)
        if not _BASE_INDEX.match(match.group(1).lower())
    )
    found.extend(f"op.{match.group(1)}" for match in _OTHER_OP_CALL.finditer(source))
    return found


def _migrations() -> dict[str, tuple[str | None, str]]:
    """Map each revision to its down_revision and source text."""
    migrations: dict[str, tuple[str | None, str]] = {}
    for path in sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py")):
        source = path.read_text(encoding="utf-8")
        revision = _REVISION.search(source)
        down_revision = _DOWN_REVISION.search(source)
        assert revision is not None and down_revision is not None, path.name
        assert revision.group(1) not in migrations, path.name
        migrations[revision.group(1)] = (down_revision.group(1), source)
    return migrations


def _frozen_lineage(parents: dict[str, str | None]) -> set[str]:
    """0067 and every revision before it."""
    lineage: set[str] = set()
    current: str | None = FROZEN_HEAD
    while current is not None:
        lineage.add(current)
        current = parents[current]
    return lineage


def test_every_migration_after_0067_is_base_only() -> None:
    migrations = _migrations()
    parents = {revision: parent for revision, (parent, _source) in migrations.items()}
    after_frozen = set(migrations) - _frozen_lineage(parents)
    assert "0068_base_safety" in after_frozen

    problems: dict[str, list[str]] = {}
    for revision in sorted(after_frozen):
        source = migrations[revision][1]
        reasons = [f"touches {target}" for target in _non_base_targets(source)]
        if revision not in BASE_ONLY_MIGRATIONS:
            reasons.append("is not listed in BASE_ONLY_MIGRATIONS")
        if _BASE_ONLY_FLAG.search(source) is None:
            reasons.append("does not declare base_only = True")
        if reasons:
            problems[revision] = reasons
    assert not problems, FENCE_MESSAGE

    assert BASE_ONLY_MIGRATIONS <= after_frozen, FENCE_MESSAGE
    assert dict(BASE_ONLY_PARENTS) == {
        revision: parents[revision] for revision in BASE_ONLY_MIGRATIONS
    }, FENCE_MESSAGE


def test_fence_reads_targets_outside_the_base_tables() -> None:
    assert _non_base_targets(_migrations()["0067_base_contract"][1]) == []
    assert _non_base_targets('op.execute("ALTER TABLE publication_attempts ADD COLUMN x int")') == [
        "publication_attempts"
    ]
    assert _non_base_targets(
        'op.execute("CREATE OR REPLACE FUNCTION public.v4_p1_recovery_rollback_inventory_v12() RETURNS jsonb")'
    ) == ["v4_p1_recovery_rollback_inventory_v12"]
    assert _non_base_targets('op.execute("CREATE INDEX ix_budget_scope ON budgets (scope)")') == ["budgets"]
    assert _non_base_targets('op.execute("INSERT INTO budgets (name) VALUES (1)")') == ["budgets"]
    assert _non_base_targets('op.execute("DROP INDEX ix_publication_attempts_job")') == [
        "ix_publication_attempts_job"
    ]
    assert _non_base_targets('op.add_column("base_goals", column)') == ["op.add_column"]


def test_frozen_head_for() -> None:
    parents: dict[str, str | None] = {
        revision: parent for revision, (parent, _source) in _migrations().items()
    }
    parents["0069_other"] = "0068_base_safety"

    assert frozen_head_for("0067_base_contract", parents) == "0067_base_contract"
    assert frozen_head_for("0068_base_safety", parents) == "0067_base_contract"
    assert frozen_head_for("0069_other", parents) is None
    assert frozen_head_for("0066_avatar_inventory", parents) == "0066_avatar_inventory"


def test_frozen_head_for_leaves_unknown_lineage_and_refuses_loops() -> None:
    # Without its parent the head is left as is, so an exact comparison with 0067 still refuses it.
    assert frozen_head_for("0068_base_safety", {}) == "0068_base_safety"
    assert frozen_head_for("0068_base_safety", BASE_ONLY_PARENTS) == FROZEN_HEAD
    assert frozen_head_for("0068_base_safety", {"0068_base_safety": "0068_base_safety"}) is None
