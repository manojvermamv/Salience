"""Initialize a project from a brief and an operator-approved local planner."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
from salience.models.openai_compatible import OpenAICompatibleAdapter
from salience.models.recording import InMemoryModelInvocationRepository, RecordedModelGateway

if TYPE_CHECKING:
    from salience.creative.project_providers import Route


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


def _check_uninitialized(project: Project) -> None:
    project._check_root_path()
    if project.root.exists():
        _check_private_directory(project.root)
        if (project.root / "HEAD").exists() or (project.root / "HEAD").is_symlink():
            raise ValueError("project is already initialized")


def _read_brief(brief_path: Path, limit: int) -> tuple[bytes, EditablePlanBrief]:
    brief_bytes = _read_bytes(brief_path, min(limit, _MAX_PLAN_BYTES))
    try:
        brief = EditablePlanBrief.model_validate(json.loads(brief_bytes, object_pairs_hook=_unique_fields))
    except (ValueError, RecursionError):
        raise ValueError("brief must match the editable plan brief contract") from None
    return brief_bytes, brief


def draft_project(
    project: Project, brief_path: Path, *, executable: Path, executable_sha256: str, timeout_seconds: int = 60,
) -> dict[str, object]:
    """Run a pinned planner and commit revision 1 only after validating its output."""
    if not executable.is_absolute() or not _is_digest(executable_sha256):
        raise ValueError("planner requires an absolute executable path and a lowercase SHA-256 digest")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
        raise ValueError("planner timeout must be between 1 and 3600 seconds")
    _check_uninitialized(project)
    brief_bytes, brief = _read_brief(brief_path, _MAX_PLAN_BYTES)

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


class _Research(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=3000)
    questions: list[Annotated[str, StringConstraints(min_length=1, max_length=500)]] = Field(
        min_length=1, max_length=12,
    )


async def _research(brief: EditablePlanBrief, gateway: RecordedModelGateway) -> _Research:
    schema = _Research.model_json_schema()
    result = await gateway.complete(ModelRequest(
        capability="creative.research",
        output_schema=schema,
        prompt=json.dumps({
            "task": (
                "Summarize the supplied brief and list open research questions for human verification. "
                "Use only the brief as evidence. Return one JSON object matching output_schema."
            ),
            "brief": brief.model_dump(mode="json"),
            "output_schema": schema,
        }, ensure_ascii=False),
    ))
    return _Research.model_validate(result.output)


async def _invoke(brief: EditablePlanBrief, route: "Route"):
    config = route.config
    repository = InMemoryModelInvocationRepository()
    gateway = RecordedModelGateway(
        gateway=OpenAICompatibleAdapter.local(
            runtime_id=route.provider, base_url=config.base_url, model=config.model,
            credential_env=config.credential_env, timeout_seconds=config.timeout_seconds,
            max_input_bytes=config.max_input_bytes,
        ),
        repository=repository,
    )
    try:
        async with asyncio.timeout(config.timeout_seconds):
            if route.capability == "planning":
                output = await draft_editable_plan(brief, gateway=gateway)
            else:
                output = await _research(brief, gateway)
    except TimeoutError:
        raise ValueError("configured model request timed out") from None
    except ModelOutputInvalidError:
        raise ValueError("configured model returned invalid output") from None
    except Exception:
        # Provider and validation errors can contain credentials, prompts or raw output.
        raise ValueError("configured model request failed") from None
    invocation = await repository.latest()
    return output, {
        "id": str(invocation.id), "status": invocation.status, "capability": invocation.capability,
        "runtime_id": invocation.runtime_id, "model": invocation.model,
        "input_hash": invocation.input_hash, "output_hash": invocation.output_hash,
        "usage": invocation.usage, "latency_ms": invocation.latency_ms,
        "actual_cost_micros": invocation.actual_cost_micros,
    }


def _configured_call(brief_path: Path, route: "Route", capability: str):
    if route.capability != capability:
        raise ValueError("model route does not support this operation")
    data, brief = _read_brief(brief_path, route.config.max_input_bytes)
    route.authorize()
    output, invocation = asyncio.run(_invoke(brief, route))
    return output, {"brief_sha256": sha256(data).hexdigest(), "route": route.pin, "invocation": invocation}


def configured_draft(project: Project, brief_path: Path, route: "Route") -> dict[str, object]:
    _check_uninitialized(project)
    plan, receipt = _configured_call(brief_path, route, "planning")
    with TemporaryDirectory(prefix="salience-planner-") as temporary:
        plan_path = Path(temporary) / "validated-plan.json"
        plan_path.write_text(plan.model_dump_json() + "\n", encoding="utf-8")
        manifest = project.init(plan_path, planning_receipt=receipt)
    return {
        **receipt, "status": "initialized", "revision": manifest["revision"],
        "revision_sha256": revision_digest(manifest), "plan_sha256": manifest["plan_sha256"],
    }


def configured_research(brief_path: Path, route: "Route") -> dict[str, object]:
    research, receipt = _configured_call(brief_path, route, "research")
    return {**receipt, "status": "researched", "verified": False, "research": research.model_dump(mode="json")}
