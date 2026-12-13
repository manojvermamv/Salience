"""Initialize a project from a brief and an operator-approved local planner."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from salience.creative.editable_plan import EditablePlanBrief, _unique_fields, draft_editable_plan
from salience.creative.project_generation import _digest, _regular_copy, _run_worker
from salience.creative.project_store import (
    _MAX_PLAN_BYTES,
    Project,
    _check_private_directory,
    _is_digest,
    _read_bytes,
    revision_digest,
)
from salience.models.contracts import ModelRequest, ModelResult
from salience.models.gateway import ModelOutputInvalidError


@dataclass(frozen=True)
class _OperatorPlannerGateway:
    executable: Path
    timeout_seconds: int

    async def complete(self, request: ModelRequest) -> ModelResult:
        staging = self.executable.parent
        request_path = staging / "request.json"
        response_path = staging / "response.json"
        request_path.write_text(json.dumps({
            "capability": request.capability,
            "prompt": request.prompt,
            "output_schema": request.output_schema,
        }, ensure_ascii=False), encoding="utf-8")
        request_path.chmod(0o400)
        _run_worker(self.executable, request_path, response_path, timeout_seconds=self.timeout_seconds)
        try:
            output = json.loads(_read_bytes(response_path, _MAX_PLAN_BYTES), object_pairs_hook=_unique_fields)
        except (OSError, ValueError, RecursionError) as error:
            raise ModelOutputInvalidError("planner output must be a regular file containing bounded JSON") from error
        if not isinstance(output, dict):
            raise ModelOutputInvalidError("planner output must be a JSON object")
        return ModelResult(runtime_id="operator-planner", output=output, usage={}, latency_ms=0)


def draft_project(
    project: Project, brief_path: Path, *, executable: Path, executable_sha256: str, timeout_seconds: int = 60,
) -> dict[str, object]:
    """Run a pinned planner and commit revision 1 only after validating its output."""
    if not executable.is_absolute() or not _is_digest(executable_sha256):
        raise ValueError("planner requires an absolute executable path and a lowercase SHA-256 digest")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
        raise ValueError("planner timeout must be between 1 and 3600 seconds")
    project._check_root_path()
    if project.root.exists():
        _check_private_directory(project.root)
        if (project.root / "HEAD").exists() or (project.root / "HEAD").is_symlink():
            raise ValueError("project is already initialized")

    brief_bytes = _read_bytes(brief_path, _MAX_PLAN_BYTES)
    try:
        brief = EditablePlanBrief.model_validate(json.loads(brief_bytes, object_pairs_hook=_unique_fields))
    except (ValueError, RecursionError) as error:
        raise ValueError("brief must match the editable plan brief contract") from error

    with TemporaryDirectory(prefix="salience-planner-") as temporary:
        staging = Path(temporary)
        staged = staging / "planner"
        _regular_copy(executable, staged, executable=True)
        if _digest(staged) != executable_sha256:
            raise ValueError("approved planner executable digest mismatch")
        gateway = _OperatorPlannerGateway(staged, timeout_seconds)
        try:
            plan = asyncio.run(draft_editable_plan(brief, gateway=gateway))
        except ModelOutputInvalidError as error:
            raise ValueError(str(error)) from error
        # Write the validated model separately from the worker-controlled output.
        plan_path = staging / "validated-plan.json"
        with plan_path.open("x", encoding="utf-8") as destination:
            destination.write(plan.model_dump_json() + "\n")
        manifest = project.init(plan_path)

    return {
        "status": "initialized",
        "revision": manifest["revision"],
        "revision_sha256": revision_digest(manifest),
        "plan_sha256": manifest["plan_sha256"],
        "brief_sha256": sha256(brief_bytes).hexdigest(),
        "planner_sha256": executable_sha256,
    }
