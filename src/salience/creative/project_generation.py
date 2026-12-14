"""Run an operator-approved worker and return a local candidate for separate ingest."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from salience.creative.project_inputs import required_inputs
from salience.creative.project_store import Project, inspect_project_media


if TYPE_CHECKING:
    from salience.creative.project_providers import Route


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


class _FictionalIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["fictional"]
    handle: NonBlank


class _SyntheticVoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["synthetic"]
    handle: NonBlank


class _FictionalRecipeApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    contract_version: Literal["FictionalGenerationRecipe@v1"]
    language: NonBlank
    identity: _FictionalIdentity
    voice: _SyntheticVoice
    model: NonBlank
    approval_ref: NonBlank


class _FictionalRecipe(_FictionalRecipeApproval):
    speech_sha256: Sha256 | None = None


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    plan_sha256: Sha256
    revision: Annotated[int, Field(ge=1)]
    provider: NonBlank
    kind: AssetKind
    slot: Annotated[int, Field(ge=1)] | None
    prompt: NonBlank
    approval: _Approval
    generation_recipe: _FictionalRecipe | None = None
    avatar_attempt_id: UUID | None = None
    input_sha256: dict[NonBlank, Sha256] = Field(default_factory=dict)


class _Provider(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    executable: NonBlank
    sha256: Sha256
    kinds: Annotated[list[AssetKind], Field(min_length=1)]
    timeout_seconds: Annotated[int, Field(ge=1, le=3600)]
    approved_recipes: Annotated[list[_FictionalRecipeApproval], Field(min_length=1)] | None = None
    approved_input_kinds: list[Literal["image", "video", "audio"]] = Field(default_factory=list)
    local_avatar_inputs: list[Literal["likeness", "voice"]] = Field(default_factory=list)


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


def _unique_json_keys_document(data: bytes) -> None:
    json.loads(data, object_pairs_hook=_unique_json_keys)


def _read_json_bytes(path: Path, *, operator_owned: bool = False) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        properties = os.fstat(handle.fileno())
        if operator_owned and (properties.st_uid not in (0, os.geteuid()) or properties.st_mode & 0o022):
            raise ValueError("unsafe policy")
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


def _load_registry(registry: Path) -> _Registry:
    return _Registry.model_validate(json.loads(_read_json_bytes(registry), object_pairs_hook=_unique_json_keys))


def _approved_worker(registry: _Registry, provider: str, kind: str) -> _Provider:
    worker = registry.providers.get(provider)
    if worker is None or kind not in worker.kinds:
        raise ValueError("provider is not approved for the requested asset kind")
    if not Path(worker.executable).is_absolute():
        raise ValueError("approved provider executable requires an absolute path")
    return worker


def _stage_worker(worker: _Provider, staged: Path) -> None:
    _regular_copy(Path(worker.executable), staged, executable=True)
    if _digest(staged) != worker.sha256:
        raise ValueError("approved provider executable digest mismatch")


def preflight_generation(
    project: Project, revision: int, *, mode: Literal["ai", "manual"] = "ai",
    registry: Path | None = None, shot_provider: str | None = None,
    speech_provider: str | None = None,
) -> dict[str, object]:
    """Check worker configuration without executing a worker or changing the project."""
    manifest = project.load(revision)
    workers: dict[str, dict[str, object]] = {}
    receipt = {
        "mode": mode,
        "status": "manual_intake_selected",
        "plan_sha256": manifest["plan_sha256"],
        "revision": manifest["revision"],
        "generation_qualification": "not_run",
        "workers": workers,
    }
    if mode == "manual":
        return receipt

    approved = None
    registry_error = "an approved provider registry is required"
    if registry is not None:
        try:
            approved = _load_registry(registry)
        except (OSError, ValueError):
            registry_error = "provider registry is unreadable or invalid"
    editable = project.editable_plan(manifest)
    requested = (("speech", speech_provider),) if editable and editable.format == "audio" else (
        ("shot", shot_provider), ("speech", speech_provider),
    )
    with tempfile.TemporaryDirectory(prefix="salience-preflight-") as directory:
        for kind, provider in requested:
            try:
                if not provider:
                    raise ValueError(f"select an approved {kind} provider")
                if approved is None:
                    raise ValueError(registry_error)
                worker = _approved_worker(approved, provider, kind)
                _stage_worker(worker, Path(directory) / kind)
                workers[kind] = {
                    "status": "pinned", "provider": provider, "executable_sha256": worker.sha256,
                }
                if worker.approved_input_kinds:
                    workers[kind]["approved_input_kinds"] = worker.approved_input_kinds
            except (OSError, ValueError) as error:
                workers[kind] = {"status": "blocked", "provider": provider, "reason": str(error)}
    receipt["status"] = (
        "workers_pinned" if all(worker["status"] == "pinned" for worker in workers.values())
        else "configuration_blocked"
    )
    if "avatar_selection" in manifest:
        from salience.creative.project_avatars import bindings

        _, selected = bindings(project, manifest["avatar_selection"], manifest=manifest, include_defaults=True)
        if selected:
            receipt.update(status="isolation_blocked", personal_execution="blocked",
                           reason="personal media requires a verified worker sandbox")
    return receipt


def _stage_inputs(project: Project, staging: Path, records: dict[str, dict]) -> None:
    """Expose only verified bytes and relative paths, without attestation details."""
    directory = staging / "inputs"
    directory.mkdir(mode=0o700)
    index = {}
    for number, (name, record) in enumerate(records.items(), 1):
        path = directory / str(number)
        _regular_copy(project.asset(record), path)
        if _digest(path) != record["sha256"]:
            raise ValueError("project input digest mismatch")
        path.chmod(0o400)
        index[name] = {
            "kind": record["kind"], "sha256": record["sha256"], "path": str(path.relative_to(staging)),
        }
    mapping = staging / "inputs.json"
    mapping.write_text(json.dumps(index), encoding="utf-8")
    mapping.chmod(0o400)


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise InterruptedError("generation cancelled")


def _run_worker(
    executable: Path, request: Path, candidate: Path, *, timeout_seconds: int,
    isolate_network: bool = False, cancelled: Callable[[], bool] | None = None,
) -> None:
    staging = executable.parent
    command = [str(executable), str(request), str(candidate)]
    if isolate_network:
        command = ["/usr/bin/unshare", "--user", "--map-root-user", "--net", "--", *command]
    _check_cancelled(cancelled)
    with subprocess.Popen(
        command, cwd=staging,
        env={"PATH": os.defpath, "HOME": str(staging), "TMPDIR": str(staging), "LC_ALL": "C.UTF-8"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            deadline = time.monotonic() + timeout_seconds
            while True:
                _check_cancelled(cancelled)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("local provider timed out")
                try:
                    process.wait(timeout=min(0.1, remaining) if cancelled else remaining)
                    break
                except subprocess.TimeoutExpired:
                    continue
            _check_cancelled(cancelled)
            if process.returncode != 0:
                raise ValueError(f"local provider exited with status {process.returncode}")
        finally:
            # A wrapper can exit while its child processes are still running.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _check_avatar_isolation() -> None:
    try:
        subprocess.run(
            ["/usr/bin/unshare", "--user", "--map-root-user", "--net", "--", "/usr/bin/true"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("isolated local avatar worker networking is unavailable") from error
    # A network namespace leaves host files, processes and local sockets reachable.
    # No reviewed personal worker sandbox is available, even if unshare succeeds.
    raise ValueError("personal worker isolation is unavailable beyond networking")


def _route_duration(project: Project, manifest: dict, route: Route, reviewed: _Request) -> float:
    recipe = reviewed.generation_recipe
    if recipe is None or recipe.model != route.config.model:
        raise ValueError("configured route requires a matching typed recipe model")
    expected = "speech" if reviewed.kind == "speech" else "footage"
    if recipe.speech_sha256 is not None:
        expected = "lip_sync"
    if expected != route.capability or (reviewed.kind == "speech" and recipe.speech_sha256 is not None):
        raise ValueError("configured route does not match the requested kind and speech dependency")
    plan = project.plan_for(manifest)
    duration = plan.video_intent.duration_seconds
    if reviewed.slot is not None:
        shot = next(item for item in plan.shots if item.sequence == reviewed.slot)
        duration = (shot.end_ms - shot.start_ms) / 1000
    if duration > route.config.max_duration_seconds:
        raise ValueError("planned duration exceeds the configured route limit")
    return duration


def _verify_candidate(path: Path, kind: str, media: dict, duration: float, limit: int) -> None:
    """Check decoded timing and frame changes. Subject motion still needs human review."""
    video = kind == "shot"
    if video:
        # FFprobe uses a shared demuxer name for QuickTime, MP4 and 3GP.
        with path.open("rb") as handle:
            header = handle.read(12)
        if header[4:8] != b"ftyp" or header[8:12] not in {
            b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1",
        }:
            raise ValueError("configured footage requires MP4")
        filters = [
            "-map", "0:V:0", "-vf", "setpts=PTS-STARTPTS,fps=30,scale=128:128,"
            "signalstats,metadata=print:key=lavfi.signalstats.YDIF:file=-",
        ]
    else:
        if media["container"] != "wav" or not media["audio_codec"].startswith("pcm_"):
            raise ValueError("configured speech requires PCM WAV")
        # Progress timestamps can refer to the start of the last audio packet.
        # Count the decoded samples, including the final partial packet.
        filters = ["-map", "0:a:0", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le"]
    if media["duration_seconds"] > limit:
        raise ValueError("candidate duration exceeds the configured route limit")
    try:
        result = subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file",
            "-format_whitelist", "mov" if video else "wav", "-err_detect", "explode", "-i", str(path),
            *filters, "-f", "null" if video else "framecrc", "-",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
    except subprocess.TimeoutExpired as error:
        raise ValueError("candidate decode timed out") from error
    if result.returncode:
        raise ValueError("candidate failed full decode")
    lines = result.stdout.splitlines()
    if video:
        changes = [float(line.split(b"=")[1]) for line in lines if line.startswith(b"lavfi.signalstats.YDIF=")]
        actual = len(changes) / 30
        # Ignore small luma variations from recompressing a single still.
        if not any(change > 0.1 for change in changes[:round(duration * 30)]):
            raise ValueError("configured footage requires moving video")
    else:
        actual = sum(int(line.split(b",")[3]) for line in lines if line.startswith(b"0,")) / 48000
    if actual <= 0 or actual > limit or actual < duration - 1 / 30 or (not video and actual > duration + 1 / 30):
        raise ValueError("decoded candidate duration differs from the planned duration")


def generate_candidate(
    project: Project, revision: int, registry: Path | None, provider: str, kind: str,
    request: Path, output: Path, *, slot: int | None, route: Route | None = None,
    cancelled: Callable[[], bool] | None = None,
    authorize_delivery: Callable[[], None] | None = None,
) -> dict[str, object]:
    if kind not in _OUTPUT_SUFFIXES or output.suffix.lower() not in _OUTPUT_SUFFIXES[kind]:
        raise ValueError("generation output extension must match the shot or speech kind")
    destination = output.parent.resolve(strict=True) / output.name
    if destination.is_relative_to(project.root.resolve()):
        raise ValueError("generation output must be outside the project store")
    if os.path.lexists(destination):
        raise ValueError("generation output already exists")

    manifest = project.load(revision)
    if slot is not None and not (kind == "shot" or "avatar_selection" in manifest):
        raise ValueError("speech slots require an explicit project avatar selection")
    if (kind == "shot" or slot is not None) and (
        type(slot) is not int or slot not in {shot.sequence for shot in project.plan_for(manifest).shots}
    ):
        raise ValueError("shot generation requires a valid plan slot")

    if route is None:
        if "planning" in manifest:
            raise ValueError("configured projects require an approved provider route")
        if registry is None:
            raise ValueError("an approved provider registry is required")
        worker = _approved_worker(_load_registry(registry), provider, kind)
    else:
        from salience.creative.project_providers import LocalWorker

        if registry is not None or route.provider != provider or not isinstance(route.config, LocalWorker):
            raise ValueError("configured worker route conflicts with provider or registry")
        if destination.suffix.lower() != (".mp4" if kind == "shot" else ".wav"):
            raise ValueError("configured routes require MP4 footage or PCM WAV speech")
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise ValueError("configured generation requires FFmpeg and FFprobe")
        if route.capability not in route.config.capabilities:
            raise ValueError("worker does not support this route capability")
        worker = _approved_worker(_Registry(providers={provider: route.config.worker}), provider, kind)
    editable_plan = project.editable_plan(manifest)
    if editable_plan is not None and editable_plan.format == "audio" and (kind != "speech" or slot is not None):
        raise ValueError("audio-only plans generate a single speech track")
    request_bytes = _read_json_bytes(request)
    request_sha256 = hashlib.sha256(request_bytes).hexdigest()
    if route is not None and request_sha256 != route.request_sha256:
        raise ValueError("reviewed request digest differs from the configured route")
    _unique_json_keys_document(request_bytes)
    reviewed = _Request.model_validate_json(request_bytes)
    if (reviewed.plan_sha256, reviewed.revision, reviewed.provider, reviewed.kind, reviewed.slot) != (
        manifest["plan_sha256"], manifest["revision"], provider, kind, slot,
    ):
        raise ValueError("reviewed generation request differs from the plan, revision, provider, kind or slot")

    required = required_inputs(editable_plan, kind, slot)
    bindings = manifest.get("inputs", {})
    for name, input_kind in required.items():
        if name not in bindings:
            raise ValueError(f"missing approved input {name}")
        if input_kind not in worker.approved_input_kinds:
            raise ValueError(f"worker is not approved for {input_kind} input")
    records = {name: bindings[name] for name in required}
    if reviewed.input_sha256 != {name: record["sha256"] for name, record in records.items()}:
        raise ValueError("reviewed input hashes differ from the required project inputs")

    recipe = reviewed.generation_recipe
    speech_record = None
    provenance: dict[str, object] = {}
    if route is not None:
        duration = _route_duration(project, manifest, route, reviewed)
        provenance["route"] = route.pin
        if reviewed.avatar_attempt_id is not None:
            raise ValueError("configured routes cannot use personal media")
    if any(item.get("avatar_inputs") for item in records.values()):
        raise ValueError("named worker inputs cannot use personal media")
    if recipe is not None:
        if recipe.language.casefold() != project.plan_for(manifest).video_intent.language.casefold():
            raise ValueError("generation recipe language differs from the plan")
        recipe_approval = recipe.model_dump(exclude={"speech_sha256"})
        if not worker.approved_recipes or not any(
            recipe_approval == item.model_dump() for item in worker.approved_recipes
        ):
            raise ValueError("worker requires a matching operator-approved recipe")
        if recipe.speech_sha256 is not None:
            if kind != "shot":
                raise ValueError("only a shot recipe can reference revision speech input")
            speech_record = manifest.get("shot_speech", {}).get(str(slot), manifest["speech"])
            if "avatar_selection" in manifest:
                from salience.creative.project_avatars import voice_override_slots

                if slot in voice_override_slots(manifest):
                    speech_record = manifest.get("shot_speech", {}).get(str(slot))
            if speech_record is None or speech_record["sha256"] != recipe.speech_sha256:
                raise ValueError("generation recipe speech input differs from the project revision")
            if speech_record.get("avatar_inputs"):
                raise ValueError("worker recipes cannot use personal speech")
            provenance["speech_input_rights"] = speech_record["rights"]
        document = recipe.model_dump(exclude_none=True)
        provenance["generation_recipe"] = document
        provenance["generation_recipe_sha256"] = hashlib.sha256(
            json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    elif worker.approved_recipes is not None:
        raise ValueError("worker requires a matching operator-approved recipe")
    if editable_plan is not None and recipe is None:
        raise ValueError("editable AI plans require a typed operator-approved worker recipe")

    avatar_work = None
    if "avatar_selection" in manifest:
        from salience.creative import project_avatars

        settings, selected = project_avatars.bindings(
            project, manifest["avatar_selection"], manifest=manifest, slot=slot, speech=kind == "speech",
        )
        if settings.selection.format == "audio" and kind != "speech":
            raise ValueError("audio-only selection cannot generate a shot")
        if settings.selection.format == "audio" and slot is not None:
            raise ValueError("audio-only selection cannot generate a speech slot")
        if selected:
            if route is not None:
                raise ValueError("configured routes cannot use personal media")
            if reviewed.avatar_attempt_id is None or any(
                role not in worker.local_avatar_inputs for role, _ in selected
            ):
                raise ValueError("a pinned local avatar-capable worker and attempt ID are required")
            avatar_work = settings
            provenance["avatar_selection"] = manifest["avatar_selection"]

    with tempfile.TemporaryDirectory(prefix=".salience-generate-", dir=destination.parent) as directory:
        staging = Path(directory)
        staged_worker = staging / "worker"
        staged_request = staging / "request.json"
        candidate = staging / f"candidate{destination.suffix.lower()}"
        _stage_worker(worker, staged_worker)
        staged_request.write_bytes(request_bytes)
        staged_request.chmod(0o400)
        if editable_plan is not None:
            staged_plan = staging / "editable-plan.json"
            staged_plan.write_bytes(project._plan_bytes(manifest["plan_sha256"]))
            staged_plan.chmod(0o400)
        if records:
            _stage_inputs(project, staging, records)
            provenance["input_sha256"] = reviewed.input_sha256
            provenance["input_rights"] = {name: record["rights"] for name, record in records.items()}
        if avatar_work is not None:
            def authorize(purpose):
                return project_avatars.authorize_project_avatars(
                    project, manifest, purpose=purpose, slot=slot, speech=kind == "speech",
                    attempt_id=reviewed.avatar_attempt_id,
                )

            authorized = authorize("generate")
            _check_avatar_isolation()
            for role, ref, authorization in authorized:
                project_avatars.stage_avatar_media(
                    avatar_work, ref, role, authorization, staging / f"avatar-{role}",
                )
            authorize("generate")
            project_avatars.begin_avatar_attempt(project, revision, reviewed.avatar_attempt_id)
            provenance["avatar_attempt_id"] = str(reviewed.avatar_attempt_id)
            provenance["avatar_inputs"] = [
                {"role": role, **ref.model_dump(mode="json"), "sha256": authorization["content_hash"]}
                for role, ref, authorization in authorized
            ]
        if speech_record is not None:
            staged_speech = staging / "speech-input"
            _regular_copy(project.asset(speech_record), staged_speech)
            if _digest(staged_speech) != speech_record["sha256"]:
                raise ValueError("project speech input digest mismatch")
            staged_speech.chmod(0o400)
        if route is not None:
            route.authorize()
        if authorize_delivery:
            authorize_delivery()
        _run_worker(
            staged_worker, staged_request, candidate, timeout_seconds=worker.timeout_seconds,
            **({"cancelled": cancelled} if cancelled is not None else {}),
            **({"isolate_network": True} if avatar_work is not None else {}),
        )

        # Inspect and publish the same private snapshot of the worker's output.
        with tempfile.TemporaryDirectory(dir=staging) as snapshot:
            publication = Path(snapshot) / candidate.name
            _regular_copy(candidate, publication)
            media = inspect_project_media(publication, kind=kind)
            if route is not None:
                _verify_candidate(publication, kind, media, duration, route.config.max_duration_seconds)
            asset_sha256 = _digest(publication)
            receipt = {
                "status": "candidate_pending",
                "output": str(output),
                "plan_sha256": reviewed.plan_sha256,
                "revision": reviewed.revision,
                "slot": reviewed.slot,
                "provider": reviewed.provider,
                "kind": reviewed.kind,
                "approval": reviewed.approval.model_dump(),
                "executable_sha256": worker.sha256,
                "request_sha256": request_sha256,
                "asset_sha256": asset_sha256,
                "media": media,
                **provenance,
            }
            if avatar_work is not None:
                authorize("deliver")
            from salience.creative.project_avatars import record_generation_candidate

            _check_cancelled(cancelled)
            def deliver():
                if avatar_work is not None:
                    authorize("deliver")
                _check_cancelled(cancelled)
                if authorize_delivery:
                    authorize_delivery()
                try:
                    os.link(publication, destination)
                except FileExistsError as error:
                    raise ValueError("generation output already exists") from error

            record_generation_candidate(project, revision, kind, slot, receipt, deliver=deliver)
            return receipt
