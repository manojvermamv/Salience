"""Read-only, commit-bound GitHub CI and merge-enforcement evidence."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


REQUIRED = {"verify", "p0-regression"}
APP_ID = 15368


def enforcement_errors(protection):
    errors = []
    checks = protection.get("required_status_checks") or {}
    configured = {(item.get("context"), item.get("app_id")) for item in checks.get("checks", [])}
    if not checks.get("strict") or not {(name, APP_ID) for name in REQUIRED} <= configured:
        errors.append("missing strict app-bound required checks")
    if not protection.get("enforce_admins", {}).get("enabled"):
        errors.append("administrator bypass is enabled")
    reviews = protection.get("required_pull_request_reviews") or {}
    if reviews.get("required_approving_review_count", 0) < 1 or not reviews.get("dismiss_stale_reviews") or not reviews.get("require_last_push_approval"):
        errors.append("missing current independent pull-request approval")
    if reviews.get("bypass_pull_request_allowances") and any(reviews["bypass_pull_request_allowances"].values()):
        errors.append("pull-request bypass allowance exists")
    for flag in ["allow_force_pushes", "allow_deletions"]:
        if protection.get(flag, {}).get("enabled", True):
            errors.append(f"unsafe branch permission: {flag}")
    return errors


def required_results(checks, commit):
    """A retry supersedes its own suite's job, never another suite's failure."""
    suites = {}
    for item in checks:
        if (item.get("name") not in REQUIRED or item.get("head_sha") != commit
                or (item.get("app") or {}).get("id") != APP_ID):
            continue
        suite = (item.get("check_suite") or {}).get("id")
        latest = suites.setdefault(suite, {})
        name = item["name"]
        if name not in latest or item["id"] > latest[name]["id"]:
            latest[name] = item
    for suite, jobs in (suites or {None: {}}).items():
        for name in sorted(REQUIRED):
            job = jobs.get(name, {})
            if job.get("status") != "completed":
                yield suite, name, "NOT RUN"
            elif job.get("conclusion") != "success":
                yield suite, name, "FAIL"


def ci_errors(checks, commit):
    return [f"current-commit CI not successful: {name} (suite {suite}, {status})"
            for suite, name, status in required_results(checks, commit)]


def ci_status(checks, commit):
    statuses = {status for _, _, status in required_results(checks, commit)}
    if "FAIL" in statuses:
        return "FAIL"
    return "NOT RUN" if statuses else "PASS"


def resolve_repository(repository):
    if repository is None:
        origin = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True)
        match = re.fullmatch(
            r"(?:https://(?:[^/@\s]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
            r"([^/]+/[^/]+)/?", origin.stdout.rstrip("\n"), re.ASCII | re.IGNORECASE,
        )
        if origin.returncode or not match:
            raise ValueError("Cannot infer a GitHub origin. Supply --repository OWNER/REPO.")
        repository = match[1].removesuffix(".git")
    if (not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}", repository)
            or repository.endswith(("/.", "/.."))):
        raise ValueError("Expected a GitHub repository in OWNER/REPO format.")
    return repository


def validate_branch(branch):
    if (not isinstance(branch, str) or not branch or branch.startswith("-") or "\0" in branch
            or subprocess.run(["git", "check-ref-format", "refs/heads/" + branch], capture_output=True).returncode):
        raise ValueError("Invalid or missing target branch. Supply --target-branch BRANCH.")
    return branch


def resolve_commit(revision):
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"],
        capture_output=True, text=True,
    )
    commit = result.stdout.strip()
    if result.returncode or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Cannot resolve --commit to a Git commit.")
    return commit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", "--repo", help="GitHub OWNER/REPO (defaults to origin)")
    parser.add_argument("--target-branch", "--branch", help="Protection target (defaults to the GitHub default branch)")
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        commit = resolve_commit(args.commit)
        repository = resolve_repository(args.repository)
        if args.target_branch is not None:
            validate_branch(args.target_branch)
    except ValueError as error:
        parser.error(str(error))
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        result = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, check=True)
        token = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line).get("password")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def fetch(path):
        request = Request(f"https://api.github.com/repos/{repository}{path}", headers=headers)
        if token:
            request.add_unredirected_header("Authorization", "Bearer " + token)
        try:
            with urlopen(request, timeout=30) as response:
                return json.load(response)
        except HTTPError as error:
            return {"http_status": error.code}

    branch = args.target_branch
    if branch is None:
        metadata = fetch("")
        try:
            branch = validate_branch(metadata.get("default_branch") if isinstance(metadata, dict) else None)
        except ValueError as error:
            parser.error(str(error))
    encoded_branch = quote(branch, safe="")
    responses = {
        "protection": fetch(f"/branches/{encoded_branch}/protection"),
        "rulesets": fetch("/rulesets?includes_parents=true"),
        "effective_rules": fetch(f"/rules/branches/{encoded_branch}"),
        "checks": fetch(f"/commits/{commit}/check-runs?per_page=100"),
    }
    enforcement = enforcement_errors(responses["protection"])
    checks = responses["checks"].get("check_runs", [])
    ci = ci_errors(checks, commit)
    status = ci_status(checks, commit)
    if responses["checks"].get("total_count") != len(checks):
        ci.append("incomplete check-run inventory")
        if status == "PASS":
            status = "NOT RUN"
    inspection = []
    for name in ["rulesets", "effective_rules"]:
        if not isinstance(responses[name], list):
            inspection.append(f"cannot inspect {name}")
    report = {
        "inspected_at": datetime.now(timezone.utc).isoformat(),
        "repository": repository,
        "target_branch": branch,
        "commit": commit,
        "enforcement_status": "FAIL" if enforcement or inspection else "PASS",
        "ci_status": status,
        "merge_status": "HELD" if enforcement or inspection or ci else "CHECKS PASS; independent PR approval still required",
        "errors": enforcement + inspection + ci,
        "responses": responses,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "responses"}, indent=2))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
