"""What the migrations make: every table that the code names, the guard on the audit record, and nothing of the first
design."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

ROOT = Path(__file__).parents[2]
URL = os.environ.get("TEST_DATABASE_URL", "")
_IN_SQL = re.compile(r"(?i)\b(?:from|join|into|update|delete from)\s+(?:only\s+)?([a-z][a-z_0-9]+)\b")


def tables() -> set[str]:
    with psycopg.connect(URL) as connection:
        rows = connection.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        return {name for (name,) in rows}


def named_by_the_code() -> set[str]:
    """Every name after FROM, JOIN, INTO or UPDATE in the code that looks like one of our tables."""
    ours = re.compile(r"(?:base_|agent_|job|claim|research_|signal|budget|cost_|content_|strategic_|strategy_|topic_)")
    text = "\n".join(file.read_text(encoding="utf-8") for file in (ROOT / "src/salience").rglob("*.py"))
    return {name for name in _IN_SQL.findall(text) if ours.match(name)} | {"workspaces", "audit_events"}


def test_migrating_again_changes_nothing() -> None:
    again = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"database_url={URL}", "upgrade", "head"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert again.returncode == 0, again.stderr


def test_every_table_that_the_code_names_is_there() -> None:
    missing = {name for name in named_by_the_code() if name not in tables()}
    # Words of a sentence can stand behind "from" too: those are no tables, and the list below is all of them.
    assert missing <= {"jobs_of", "claims_of", "budget_of"}, sorted(missing)


def test_the_removal_of_the_first_design_does_nothing_to_a_new_database() -> None:
    before = tables()
    removal = import_module("migrations.versions.0075_first_design_removed")
    with psycopg.connect(URL) as connection:
        for statement in removal.STATEMENTS:
            connection.execute(statement)
    assert tables() == before
    assert not {name for name in before if name.startswith(("v4_", "avatar_", "parallel_", "publication"))}


def test_the_audit_record_of_a_run_only_grows() -> None:
    workspace, run = uuid4(), f"audit-{uuid4()}"
    event = (
        "INSERT INTO audit_events (workspace_id, run_id, sequence_no, actor_kind, action, resource_type, outcome,"
        " trace_id) VALUES (%s, %s, %s, 'system', 'contract.test', 'workspace', 'allowed', 'trace')"
    )
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO workspaces (id, slug, display_name) VALUES (%s, %s, 'Audit')", (workspace, f"w-{workspace}")
        )
        try:
            for number in (1, 2):
                connection.execute(event, (workspace, run, number))
            with pytest.raises(psycopg.errors.RaiseException, match="audit sequence must increase"):
                connection.execute(event, (workspace, run, 2))
        finally:
            connection.execute("DELETE FROM audit_events WHERE workspace_id = %s", (workspace,))
            connection.execute("DELETE FROM workspaces WHERE id = %s", (workspace,))
