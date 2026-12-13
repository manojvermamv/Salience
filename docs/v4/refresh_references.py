"""Check rolling checkout references. Only --write updates derived fields."""

import argparse
import ast
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
LOCK = "docs/v4/evidence-lock.json"
MATRIX = "docs/v4/p1-qualification-matrix.json"
REVIEW = "docs/v4/p1-rg0-rg1-audit-and-spec-review.md"
AUDIT = "docs/v4/documentation-status-audit.json"
MARKER = "## Local creative project handoff hashes"
BUILD_INPUTS = frozenset({
    ".dockerignore", ".env.example", "Dockerfile", "alembic.ini",
    "compose.p0.yaml", "compose.yaml", "pyproject.toml",
})
SOURCE = ("src/", "scripts/", "tests/", "migrations/")
DOCS = (".agents/", ".superpowers/sdd/", "docs/")
SUFFIXES = {".md", ".json", ".html", ".snapshot", ".mermaid", ".b64", ".txt"}


def is_mutable(path):
    if path in {LOCK, MATRIX, REVIEW, "README.md", "docs/README.md",
                "docs/remaining-work.md", "docs/v4/progress.md", "docs/v4/validation.md",
                "docs/v4/IMPLEMENTATION-BLUEPRINT.md", "docs/v4/test_checks.py"}:
        return True
    return (
        ".." not in Path(path).parts
        and path.startswith(("docs/dev/", "docs/planning/", "docs/superpowers/plans/"))
        and path.endswith(".md")
        and not path.startswith("docs/superpowers/plans/2026-10-27-")
    )


def validate_change(path):
    if not is_mutable(path):
        raise ValueError(f"Requires independent review of protected input: {path}")


def source_paths(files):
    # Preserve explicitly reviewed non-source inputs. Generated deployment locks
    # are independently pinned by the launcher and are never source files.
    deploy = "deployment/v4/"
    return BUILD_INPUTS | {p for p in files if p.startswith(SOURCE) or (
        p.startswith(deploy) and p != deploy + "single-host.md"
        and not p.startswith(deploy + "publication-worker-launch-lock")
    )}


def verify_history(path, content):
    """Refuse to sign off on an edited historical record during local refresh."""
    original = subprocess.check_output(["git", "show", "HEAD:" + path], cwd=ROOT)
    if content == original:
        return

    def protected(data):
        if path == REVIEW:
            return handoff(data.decode(), lambda _: "0" * 64)
        record = json.loads(data)
        if path == LOCK:
            record.pop("files")
        else:
            current = record["current_p1_follow_up"]
            for key in ("source_lock_sha256", "migration_head"):
                current.pop(key)
            if path == MATRIX:
                record.pop("source_lock_sha256")
            if path == AUDIT:
                # Compare protected rows to committed bytes even when a caller
                # has also changed their hashes in the working inventory.
                record["files"] = [row for row in record["files"] if not is_mutable(row["path"])]
                totals = record["tracked_markdown_disposition_counts"]
                record["tracked_markdown_disposition_counts"] = {
                    k: totals[k] for k in ("historical_immutable", "generated_vendor", "already_current")
                }
                for key in ("summary", "documentation_artifacts"):
                    record.pop(key)
                for obj in (record, record["verification"]):
                    for key in ("tracked_markdown_paths", "tracked_markdown_files",
                                "current_documentation_artifacts", "active_project_markdown_files"):
                        obj.pop(key)
                record["current_handoff_hashes"] = sorted(record["current_handoff_hashes"])
        return record

    if protected(original) != protected(content):
        raise ValueError(f"Protected fields differ from HEAD: {path}")


def migration_head(files):
    # The documentation job has only Python. Read literal IDs without importing migration code.
    parents = {}
    for path in sorted(files):
        if not path.startswith("migrations/versions/") or not path.endswith(".py") or path.endswith("/__init__.py"):
            continue
        values = {node.targets[0].id: ast.literal_eval(node.value)
                  for node in ast.parse((ROOT / path).read_bytes()).body
                  if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                  and node.targets[0].id in {"revision", "down_revision"}}
        revision = values["revision"]
        if revision in parents or not isinstance(revision, str):
            raise ValueError(f"Invalid migration identity: {path}")
        parents[revision] = values["down_revision"]
    head, = parents.keys() - set(parents.values())
    node = head
    while node is not None:
        if node not in parents:
            raise ValueError("Missing migration parent or cycle")
        node = parents.pop(node)
    if parents:
        raise ValueError("Disconnected migration history")
    return head


def update_candidate(current, digest, head):
    if (current.get("source_lock_sha256"), current.get("migration_head")) == (digest, head):
        return
    for key in ("artifact_build", "external_final_audit", "external_artifact_qualification"):
        if current.get(key) != "NOT RUN":
            raise ValueError(f"Cannot transfer {key} to changed inputs")
    current.update(source_lock_sha256=digest, migration_head=head)


def handoff(text, digest):
    if text.count(MARKER) != 1:
        raise ValueError("Missing or ambiguous rolling hash section")
    history, section = text.split(MARKER)
    if "\n## " in section:
        raise ValueError("Unexpected section after rolling hashes")
    return history + MARKER + re.sub(
        r"\| `([^`]+)` \| `[a-f0-9]{64}` \|",
        lambda m: f"| `{m[1]}` | `{digest(m[1])}` |", section,
    )


def render():
    files = {os.fsdecode(f) for f in subprocess.check_output(
        ["git", "ls-files", "-z"], cwd=ROOT).split(b"\0") if f}
    outputs = {}

    def read(path):
        if path not in files or not (ROOT / path).is_file() or (ROOT / path).resolve() != ROOT / path:
            raise ValueError(f"Expected regular tracked file: {path}")
        return (ROOT / path).read_bytes()

    def digest(path):
        return sha256(outputs[path] if path in outputs else read(path)).hexdigest()

    def save(path, value):
        outputs[path] = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()

    for record in (LOCK, MATRIX, REVIEW, AUDIT):
        verify_history(record, read(record))
    lock = json.loads(read(LOCK))
    sources = source_paths(files)
    lock["files"] = [{"path": f, "sha256": digest(f)} for f in sorted(sources)]
    save(LOCK, lock)

    matrix = json.loads(read(MATRIX))
    audit = json.loads(read(AUDIT))
    current = matrix["current_p1_follow_up"]
    if current != audit["current_p1_follow_up"]:
        raise ValueError("Reconcile conflicting candidate records before refresh")
    update_candidate(current, digest(LOCK), migration_head(files))
    matrix["source_lock_sha256"] = digest(LOCK)
    audit["current_p1_follow_up"] = current
    save(MATRIX, matrix)
    outputs[REVIEW] = handoff(read(REVIEW).decode(), digest).encode()

    old = {row["path"]: row for row in audit["files"]}
    docs = sorted(f for f in files if (f.startswith(DOCS) or f in {"README.md", "AGENTS.md"})
                  and Path(f).suffix.lower() in SUFFIXES)
    for removed in old.keys() - set(docs):
        validate_change(removed)
    rows = []
    for path in docs:
        checksum = None if path == AUDIT else digest(path)
        if path not in old or old[path]["sha256"] != checksum:
            validate_change(path)
        rows.append(dict(old.get(path, {"path": path, "disposition": "current guidance"}),
                         sha256=checksum))
    audit["files"] = rows
    md = [r for r in rows if r["path"].lower().endswith(".md")]
    totals = audit["tracked_markdown_disposition_counts"]
    preserved = totals["historical_immutable"] + totals["generated_vendor"]
    totals.update(tracked_markdown_paths=len(md), non_update_paths_preserved=preserved + totals["already_current"],
                  update_now_paths=len(md) - preserved - totals["already_current"],
                  dispositions=dict(Counter(r["disposition"] for r in md)))
    for record in (audit, audit["verification"]):
        record.update(current_documentation_artifacts=len(rows), tracked_markdown_files=len(md),
                      active_project_markdown_files=len(md) - preserved,
                      tracked_markdown_paths=[r["path"] for r in md])
    audit["documentation_artifacts"] = len(rows)
    hashes = audit["current_handoff_hashes"]
    if hashes != audit["summary"]["current_handoff_hashes"]:
        raise ValueError("Conflicting handoff inventories")
    for path, old_hash in hashes.items():
        if digest(path) != old_hash:
            validate_change(path)
            hashes[path] = digest(path)
    counts = Counter(r["disposition"] for r in rows)
    summary = audit["summary"]
    for key, value in list(summary.items()):
        if type(value) is int and key not in counts:
            del summary[key]
    summary.update(counts, current_handoff_hashes=hashes)
    save(AUDIT, audit)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="refresh after staging reviewed paths")
    args = parser.parse_args()
    try:
        outputs = render()
    except (ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    stale = [p for p, data in outputs.items() if (ROOT / p).read_bytes() != data]
    for path in stale:
        print("Refreshing" if args.write else "Stale", path)
        if args.write:
            (ROOT / path).write_bytes(outputs[path])
    return int(bool(stale) and not args.write)


if __name__ == "__main__":
    raise SystemExit(main())
