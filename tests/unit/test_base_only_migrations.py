"""Every migration after 0067 must touch only base tables, so verifier v14 stays the last.

The runtime accepts any revision listed in BASE_ONLY_MIGRATIONS without reading
its SQL, so this walk is the only guard. It never imports or runs a migration:
it parses each source with ast, accepts only a fixed shape (alembic's op import,
literal metadata, and upgrade/downgrade bodies made of op.execute("<literal SQL>")
calls), then reads every target out of that literal SQL with regular expressions.
A foreign key may point only at a base table or at workspaces, content_programs,
budgets or approval_requests.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re
import textwrap

import pytest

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
_METADATA_NAMES = frozenset({"revision", "down_revision", "branch_labels", "depends_on", "base_only"})

# A target is any token after the keyword, so "%I", "'" or a schema-qualified name never slips past.
_NAME = r"""(?:public\.)?"?([^\s"(;,]+)"""


def _patterns(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern.format(name=_NAME), re.IGNORECASE) for pattern in patterns)


# Statements whose target must be a base_ table, function or other object.
_TABLE_TARGETS = _patterns(
    r"\b(?:CREATE(?:\s+OR\s+REPLACE)?|ALTER)\s+(?:UNLOGGED\s+|TEMP(?:ORARY)?\s+)?"
    r"(?:TABLE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|PROCEDURE|SEQUENCE|TYPE|DOMAIN)\s+"
    r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?(?:ONLY\s+)?{name}",
    r"\bDROP\s+(?:FUNCTION|PROCEDURE)\s+(?:IF\s+EXISTS\s+)?{name}",
    r"\b(?:CREATE(?:\s+OR\s+REPLACE)?(?:\s+CONSTRAINT)?|ALTER|DROP)\s+TRIGGER\b[^;]*?\bON\s+(?:ONLY\s+)?{name}",
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^;]*?\bON\s+(?:ONLY\s+)?{name}",
    r"\bCREATE(?:\s+OR\s+REPLACE)?\s+RULE\b[^;]*?\bTO\s+(?:ONLY\s+)?{name}",
    r"\b(?:ALTER|DROP)\s+RULE\b[^;]*?\bON\s+{name}",
    r"\b(?:CREATE|ALTER|DROP)\s+POLICY\b[^;]*?\bON\s+{name}",
    r"\bRENAME\s+TO\s+{name}",
    r"\bINSERT\s+INTO\s+{name}",
    r"\bUPDATE\s+(?:ONLY\s+)?{name}\s+SET\b",
    r"\bDELETE\s+FROM\s+(?:ONLY\s+)?{name}",
    r"\bCOPY\s+{name}",
    r"\bCOMMENT\s+ON\s+(?:TABLE|COLUMN|VIEW|FUNCTION)\s+{name}",
    r"\b(?:GRANT|REVOKE)\b[^;]*?\bON\s+(?:TABLE\s+|FUNCTION\s+|SEQUENCE\s+)?{name}",
)
# Statements whose target is an index name, such as ix_base_cycles_goal.
_INDEX_TARGETS = _patterns(r"\bALTER\s+INDEX\s+(?:IF\s+EXISTS\s+)?{name}")
# Statements that name a comma-separated list of objects.
_LISTED_TARGETS = re.compile(
    r"\b(DROP\s+(?:TABLE|VIEW|MATERIALIZED\s+VIEW|SEQUENCE|TYPE|DOMAIN|INDEX(?:\s+CONCURRENTLY)?)"
    r"|TRUNCATE(?:\s+TABLE)?)\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([^;]*)",
    re.IGNORECASE,
)
# SQL built or redirected at run time cannot be read from the source.
_RUNTIME_SQL = _patterns(
    r"\bEXECUTE\b(?!\s+(?:FUNCTION|PROCEDURE)\b)",
    r"\bformat\s*\(",
    r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?(?:search_path|ROLE|SESSION\s+AUTHORIZATION)\b",
)
# A foreign key from a base table holds rows of the table it points at, so it may point only at
# base tables or at these non-base tables the base already depends on.
_REFERENCES = _patterns(r"\bREFERENCES\s+(?:ONLY\s+)?{name}")
_REFERABLE = frozenset({"workspaces", "content_programs", "budgets", "approval_requests"})
_BASE_TABLE = re.compile(r"^base_")
_BASE_INDEX = re.compile(r"^(?:[a-z]+_)?base_")


def _bare(name: str) -> str:
    return name.strip('"').lower().removeprefix("public.")


def _is_base(name: str, rule: re.Pattern[str]) -> bool:
    return rule.match(_bare(name)) is not None


def _sql_problems(sql: str) -> list[str]:
    """Reasons a literal SQL string may touch something outside the base tables."""
    problems = [
        f"touches {match.group(1)}"
        for pattern in _TABLE_TARGETS
        for match in pattern.finditer(sql)
        if not _is_base(match.group(1), _BASE_TABLE)
    ]
    problems.extend(
        f"touches {match.group(1)}"
        for pattern in _INDEX_TARGETS
        for match in pattern.finditer(sql)
        if not _is_base(match.group(1), _BASE_INDEX)
    )
    for match in _LISTED_TARGETS.finditer(sql):
        rule = _BASE_INDEX if "INDEX" in match.group(1).upper() else _BASE_TABLE
        for item in match.group(2).split(","):
            words = item.split()
            if words and not _is_base(words[0], rule):
                problems.append(f"touches {words[0]}")
    problems.extend(
        f"refers to {match.group(1)}"
        for pattern in _REFERENCES
        for match in pattern.finditer(sql)
        if not (_is_base(match.group(1), _BASE_TABLE) or _bare(match.group(1)) in _REFERABLE)
    )
    problems.extend(
        f"builds SQL at run time ({match.group(0)})"
        for pattern in _RUNTIME_SQL
        for match in pattern.finditer(sql)
    )
    return problems


def _is_literal(node: ast.expr | None, *types: type) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, types)


def _allowed_import(node: ast.ImportFrom) -> bool:
    names = [(alias.name, alias.asname) for alias in node.names]
    if node.level != 0:
        return False
    if node.module == "alembic":
        return names == [("op", None)]
    return node.module == "__future__" and names == [("annotations", None)]


def _body_problems(function: ast.FunctionDef) -> list[str]:
    problems: list[str] = []
    arguments = function.args
    if (
        function.decorator_list
        or arguments.posonlyargs or arguments.args or arguments.kwonlyargs
        or arguments.vararg or arguments.kwarg
        or getattr(function, "type_params", ())
        or not (function.returns is None or _is_literal(function.returns, type(None)))
    ):
        problems.append(f"{function.name}() has an unsupported signature")
    for index, statement in enumerate(function.body):
        if index == 0 and isinstance(statement, ast.Expr) and _is_literal(statement.value, str):
            continue
        call = statement.value if isinstance(statement, ast.Expr) else None
        target = call.func if isinstance(call, ast.Call) else None
        if not (
            isinstance(call, ast.Call)
            and isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == "op"
        ):
            problems.append(f"{function.name}() line {statement.lineno} is not an op.execute call")
        elif target.attr != "execute":
            problems.append(f"calls op.{target.attr}")
        elif len(call.args) != 1 or call.keywords or not _is_literal(call.args[0], str):
            problems.append(f"op.execute at line {statement.lineno} runs SQL that is not a plain string")
        else:
            problems.extend(_sql_problems(call.args[0].value))
    return problems


def _fence_problems(source: str) -> list[str]:
    """Reasons a migration source cannot be read as base-only."""
    problems: list[str] = []
    for index, statement in enumerate(ast.parse(source).body):
        if index == 0 and isinstance(statement, ast.Expr) and _is_literal(statement.value, str):
            continue
        if isinstance(statement, ast.ImportFrom) and _allowed_import(statement):
            continue
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            problems.append(f"imports something other than alembic's op at line {statement.lineno}")
        elif (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id in _METADATA_NAMES
            and _is_literal(statement.value, str, bool, type(None))
        ):
            continue
        elif isinstance(statement, ast.FunctionDef) and statement.name in {"upgrade", "downgrade"}:
            problems.extend(_body_problems(statement))
        else:
            problems.append(f"has unsupported module code at line {statement.lineno}")
    return problems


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


def _require_base_only(
    migrations: dict[str, tuple[str | None, str]],
    base_only_migrations: frozenset[str] = BASE_ONLY_MIGRATIONS,
) -> None:
    parents = {revision: parent for revision, (parent, _source) in migrations.items()}
    after_frozen = set(migrations) - _frozen_lineage(parents)

    problems: dict[str, list[str]] = {}
    for revision in sorted(after_frozen):
        source = migrations[revision][1]
        reasons = _fence_problems(source)
        if revision not in base_only_migrations:
            reasons.append("is not listed in BASE_ONLY_MIGRATIONS")
        if _BASE_ONLY_FLAG.search(source) is None:
            reasons.append("does not declare base_only = True")
        if reasons:
            problems[revision] = reasons
    assert not problems, FENCE_MESSAGE

    assert base_only_migrations <= after_frozen, FENCE_MESSAGE


def test_every_migration_after_0067_is_base_only() -> None:
    migrations = _migrations()
    parents = {revision: parent for revision, (parent, _source) in migrations.items()}
    assert {"0068_base_safety", "0069_base_studio", "0070_base_posts", "0071_base_steady", "0072_base_delivery"} <= set(migrations) - _frozen_lineage(parents)

    _require_base_only(migrations)

    assert dict(BASE_ONLY_PARENTS) == {
        revision: parents[revision] for revision in BASE_ONLY_MIGRATIONS
    }, FENCE_MESSAGE


def _probe_migration(upgrade: str, *, imports: str = "from alembic import op") -> str:
    return (
        '"""Probe a base-only migration."""\n\n'
        f"{imports}\n\n\n"
        'revision = "0073_probe"\n'
        'down_revision = "0072_base_delivery"\n'
        "branch_labels = None\n"
        "depends_on = None\n"
        "base_only = True\n\n\n"
        "def upgrade() -> None:\n"
        f"{textwrap.indent(upgrade, '    ')}\n\n\n"
        "def downgrade() -> None:\n"
        '    op.execute("DROP TABLE base_probe")\n'
    )


def _with_probe(source: str) -> dict[str, tuple[str | None, str]]:
    return _migrations() | {"0073_probe": ("0072_base_delivery", source)}


def test_fence_accepts_a_plain_base_only_probe() -> None:
    probe = _probe_migration('op.execute("CREATE TABLE base_probe (id UUID PRIMARY KEY)")')

    _require_base_only(_with_probe(probe), BASE_ONLY_MIGRATIONS | {"0073_probe"})


def test_fence_accepts_references_to_base_and_listed_tables_only() -> None:
    probe = _probe_migration(
        'op.execute("CREATE TABLE base_probe (id UUID PRIMARY KEY, '
        "workspace_id UUID REFERENCES workspaces(id), program_id UUID REFERENCES content_programs(id), "
        "budget_id UUID REFERENCES budgets(id), approval_id UUID REFERENCES approval_requests(id), "
        'cycle_id UUID REFERENCES base_cycles(id))")'
    )

    _require_base_only(_with_probe(probe), BASE_ONLY_MIGRATIONS | {"0073_probe"})
    assert _sql_problems("CREATE TABLE base_x (a UUID REFERENCES publication_attempts(id))") == [
        "refers to publication_attempts"
    ]


@pytest.mark.parametrize(
    "upgrade,imports",
    [
        ('op.execute(f"ALTER TABLE {\'publication_attempts\'} ADD COLUMN x int")', None),
        ('op.execute("ALTER TABLE " + "publication_attempts" + " ADD COLUMN x int")', None),
        ("op.execute(SQL)", None),
        ('op.execute(str("ALTER TABLE publication_attempts ADD COLUMN x int"))', None),
        ('op.execute(sql="CREATE TABLE base_probe (id int)")', None),
        (
            "op.execute(\"DO $$ BEGIN EXECUTE format('ALTER TABLE %I ADD COLUMN x int', "
            "'publication_attempts'); END $$\")",
            None,
        ),
        ('op.execute("CREATE RULE r AS ON UPDATE TO publication_attempts DO INSTEAD NOTHING")', None),
        ('op.execute("CREATE POLICY p ON publication_attempts USING (true)")', None),
        ('op.execute("ALTER INDEX ix_publication_attempts_job SET (fillfactor = 50)")', None),
        ('op.execute("ALTER TABLE base_cycle_budgets RENAME TO v4_shadow")', None),
        ('op.execute("DROP TABLE base_probe, publication_attempts")', None),
        ('op.execute("SET search_path = shadow")', None),
        ('op.add_column("base_goals", None)', None),
        ('run = op.execute\nrun("CREATE TABLE base_probe (id int)")', None),
        ('for _ in range(1):\n    op.execute("CREATE TABLE base_probe (id int)")', None),
        ('op.execute("CREATE TABLE base_probe (id int)")', "from importlib import import_module\nfrom alembic import op"),
        ('op.execute("CREATE TABLE base_probe (id int)")', "import alembic\nfrom alembic import op"),
        ('op.execute("CREATE TABLE base_probe (id int)")', "from alembic import op as run"),
        ('op.execute("CREATE TABLE base_probe (attempt_id UUID REFERENCES publication_attempts(id))")', None),
        (
            'op.execute("ALTER TABLE base_cycles ADD CONSTRAINT fk_job FOREIGN KEY (job_id) '
            'REFERENCES public.\\"jobs\\" (id)")',
            None,
        ),
    ],
    ids=[
        "f-string",
        "concatenation",
        "name",
        "call",
        "keyword-argument",
        "format-in-sql",
        "rule",
        "policy",
        "alter-index",
        "rename-to",
        "drop-list",
        "search-path",
        "other-op-call",
        "aliased-execute",
        "loop",
        "other-import",
        "plain-import",
        "aliased-op",
        "foreign-key-to-publication",
        "foreign-key-constraint-to-jobs",
    ],
)
def test_fence_refuses_sql_it_cannot_prove_base_only(upgrade: str, imports: str | None) -> None:
    probe = _probe_migration(upgrade, imports=imports or "from alembic import op")
    assert _fence_problems(probe)

    with pytest.raises(AssertionError, match=FENCE_MESSAGE):
        _require_base_only(_with_probe(probe), BASE_ONLY_MIGRATIONS | {"0073_probe"})


def test_fence_reads_targets_outside_the_base_tables() -> None:
    migrations = _migrations()
    # Going back withdraws the open requests of the base, whose table was there before it.
    assert _fence_problems(migrations["0067_base_contract"][1]) == ["touches approval_requests"]
    assert _fence_problems(migrations["0068_base_safety"][1]) == []
    assert _fence_problems(migrations["0069_base_studio"][1]) == []
    assert _fence_problems(migrations["0070_base_posts"][1]) == []
    assert _fence_problems(migrations["0071_base_steady"][1]) == []
    assert _fence_problems(migrations["0072_base_delivery"][1]) == []
    assert _sql_problems("ALTER TABLE publication_attempts ADD COLUMN x int") == [
        "touches publication_attempts"
    ]
    assert _sql_problems(
        "CREATE OR REPLACE FUNCTION public.v4_p1_recovery_rollback_inventory_v12() RETURNS jsonb"
    ) == ["touches v4_p1_recovery_rollback_inventory_v12"]
    assert _sql_problems("CREATE INDEX ix_budget_scope ON budgets (scope)") == ["touches budgets"]
    assert _sql_problems("INSERT INTO budgets (name) VALUES (1)") == ["touches budgets"]
    assert _sql_problems("DROP INDEX ix_publication_attempts_job") == ["touches ix_publication_attempts_job"]
    assert _sql_problems("ALTER TABLE base_x RENAME TO v4_shadow") == ["touches v4_shadow"]
    assert _sql_problems("CREATE TABLE shadow.base_x (id int)") == ["touches shadow.base_x"]


def test_frozen_head_for() -> None:
    parents: dict[str, str | None] = {
        revision: parent for revision, (parent, _source) in _migrations().items()
    }
    parents["0073_other"] = "0072_base_delivery"

    assert frozen_head_for("0067_base_contract", parents) == "0067_base_contract"
    assert frozen_head_for("0068_base_safety", parents) == "0067_base_contract"
    assert frozen_head_for("0069_base_studio", parents) == "0067_base_contract"
    assert frozen_head_for("0070_base_posts", parents) == "0067_base_contract"
    assert frozen_head_for("0071_base_steady", parents) == "0067_base_contract"
    assert frozen_head_for("0072_base_delivery", parents) == "0067_base_contract"
    assert frozen_head_for("0073_other", parents) is None
    assert frozen_head_for("0066_avatar_inventory", parents) == "0066_avatar_inventory"


def test_frozen_head_for_leaves_unknown_lineage_and_refuses_loops() -> None:
    # Without its parent the head is left as is, so an exact comparison with 0067 still refuses it.
    assert frozen_head_for("0068_base_safety", {}) == "0068_base_safety"
    assert frozen_head_for("0068_base_safety", BASE_ONLY_PARENTS) == FROZEN_HEAD
    assert frozen_head_for("0069_base_studio", BASE_ONLY_PARENTS) == FROZEN_HEAD
    assert frozen_head_for("0070_base_posts", BASE_ONLY_PARENTS) == FROZEN_HEAD
    assert frozen_head_for("0072_base_delivery", BASE_ONLY_PARENTS) == FROZEN_HEAD
    assert frozen_head_for("0068_base_safety", {"0068_base_safety": "0068_base_safety"}) is None
