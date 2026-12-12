"""Run an operator-approved worker and return a local candidate for separate ingest."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from salience.creative.project_store import Project, inspect_project_media


AssetKind = Literal["shot", "speech"]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
_OUTPUT_SUFFIXES = {
    "shot": frozenset({".mp4", ".mov", ".webm", ".mkv"}),
    "speech": frozenset({".wav", ".mp3", ".ogg", ".flac", ".m4a"}),
}
_MAX_JSON_BYTES = 1024 * 1024
_MAX_CANDIDATE_BYTES = 512 * 1024 * 1024


class _Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    operator: NonBlank
    reference: NonBlank


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    plan_sha256: Sha256
    revision: Annotated[int, Field(ge=1)]
    provider: NonBlank
    kind: AssetKind
    slot: Annotated[int, Field(ge=1)] | None
    prompt: NonBlank
    approval: _Approval


class _Provider(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    executable: NonBlank
    sha256: Sha256
    kinds: Annotated[list[AssetKind], Field(min_length=1)]
    timeout_seconds: Annotated[int, Field(ge=1, le=3600)]


class _Registry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    providers: dict[NonBlank, _Provider]


def _unique_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate generation JSON key: {key}")
        result[key] = value
    return result


def _read_json_bytes(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        properties = os.fstat(handle.fileno())
        if not stat.S_ISREG(properties.st_mode):
            raise ValueError("generation JSON must be a regular file")
        if properties.st_size > _MAX_JSON_BYTES:
            raise ValueError("generation JSON exceeds 1 MiB")
        data = handle.read(_MAX_JSON_BYTES + 1)
    if len(data) > _MAX_JSON_BYTES:
        raise ValueError("generation JSON exceeds 1 MiB")
    return data


def _regular_copy(source: Path, destination: Path, *, executable: bool = False) -> None:
    label = "provider executable" if executable else "provider candidate"
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise ValueError(f"{label} must be a regular file") from error
    with os.fdopen(descriptor, "rb") as original:
        properties = os.fstat(original.fileno())
        if not stat.S_ISREG(properties.st_mode) or (not executable and properties.st_nlink != 1):
            raise ValueError(f"{label} must be a regular file")
        if executable and not properties.st_mode & 0o111:
            raise ValueError("provider executable must have execute permission")
        if not executable and properties.st_size > _MAX_CANDIDATE_BYTES:
            raise ValueError("provider candidate exceeds 512 MiB")
        mode = 0o500 if executable else 0o600
        with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "wb") as staged:
            if executable:
                shutil.copyfileobj(original, staged)
            else:
                copied = 0
                while chunk := original.read(1024 * 1024):
                    copied += len(chunk)
                    if copied > _MAX_CANDIDATE_BYTES:
                        raise ValueError("provider candidate exceeds 512 MiB")
                    staged.write(chunk)


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _run_worker(executable: Path, request: Path, candidate: Path, *, timeout_seconds: int) -> None:
    staging = executable.parent
    with subprocess.Popen(
        [str(executable), str(request), str(candidate)], cwd=staging,
        env={"PATH": os.defpath, "HOME": str(staging), "TMPDIR": str(staging), "LC_ALL": "C.UTF-8"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            if process.wait(timeout=timeout_seconds) != 0:
                raise ValueError(f"local provider exited with status {process.returncode}")
        except subprocess.TimeoutExpired as error:
            raise ValueError("local provider timed out") from error
        finally:
            # A wrapper can exit while its child processes are still running.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def generate_candidate(
    project: Project, revision: int, registry: Path, provider: str, kind: str,
    request: Path, output: Path, *, slot: int | None,
) -> dict[str, object]:
    if kind not in _OUTPUT_SUFFIXES or output.suffix.lower() not in _OUTPUT_SUFFIXES[kind]:
        raise ValueError("generation output extension must match the shot or speech kind")
    destination = output.parent.resolve(strict=True) / output.name
    if destination.is_relative_to(project.root.resolve()):
        raise ValueError("generation output must be outside the project store")
    if os.path.lexists(destination):
        raise ValueError("generation output already exists")

    manifest = project.load(revision)
    if kind == "shot" and (
        type(slot) is not int or slot not in {shot.sequence for shot in project.plan().shots}
    ):
        raise ValueError("shot generation requires a valid plan slot")
    if kind == "speech" and slot is not None:
        raise ValueError("speech generation requires no slot")

    approved = _Registry.model_validate(json.loads(_read_json_bytes(registry), object_pairs_hook=_unique_json_keys))
    worker = approved.providers.get(provider)
    if worker is None or kind not in worker.kinds:
        raise ValueError("provider is not approved for the requested asset kind")
    executable = Path(worker.executable)
    if not executable.is_absolute():
        raise ValueError("approved provider executable requires an absolute path")
    request_bytes = _read_json_bytes(request)
    reviewed = _Request.model_validate(json.loads(request_bytes, object_pairs_hook=_unique_json_keys))
    if (reviewed.plan_sha256, reviewed.revision, reviewed.provider, reviewed.kind, reviewed.slot) != (
        manifest["plan_sha256"], manifest["revision"], provider, kind, slot,
    ):
        raise ValueError("reviewed generation request differs from the plan, revision, provider, kind or slot")

    with tempfile.TemporaryDirectory(prefix=".salience-generate-", dir=destination.parent) as directory:
        staging = Path(directory)
        staged_worker = staging / "worker"
        staged_request = staging / "request.json"
        candidate = staging / f"candidate{destination.suffix.lower()}"
        _regular_copy(executable, staged_worker, executable=True)
        if _digest(staged_worker) != worker.sha256:
            raise ValueError("approved provider executable digest mismatch")
        staged_request.write_bytes(request_bytes)
        staged_request.chmod(0o400)
        _run_worker(staged_worker, staged_request, candidate, timeout_seconds=worker.timeout_seconds)

        # Inspect and publish the same private snapshot of the worker's output.
        with tempfile.TemporaryDirectory(dir=staging) as snapshot:
            publication = Path(snapshot) / candidate.name
            _regular_copy(candidate, publication)
            media = inspect_project_media(publication, kind=kind)
            asset_sha256 = _digest(publication)
            try:
                os.link(publication, destination)
            except FileExistsError as error:
                raise ValueError("generation output already exists") from error

    return {
        "status": "candidate_pending",
        "output": str(output),
        "plan_sha256": reviewed.plan_sha256,
        "revision": reviewed.revision,
        "slot": reviewed.slot,
        "provider": reviewed.provider,
        "kind": reviewed.kind,
        "approval": reviewed.approval.model_dump(),
        "executable_sha256": worker.sha256,
        "request_sha256": hashlib.sha256(request_bytes).hexdigest(),
        "asset_sha256": asset_sha256,
        "media": media,
    }
