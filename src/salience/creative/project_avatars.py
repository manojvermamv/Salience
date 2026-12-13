"""Bridge private project revisions to the authenticated avatar inventory."""

from hashlib import sha256
import json
import os
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from salience.creative.avatar_selection import AvatarOutputSelection, AvatarReference, resolve_avatar_selection


class ProjectAvatarSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program_id: UUID
    channel: Literal["video", "short", "audio"]
    territory: str = Field(pattern=r"^[A-Z]{2}$")
    commercial_use: bool = Field(default=False, strict=True)
    selection: AvatarOutputSelection

    @model_validator(mode="after")
    def enforce_output_channel(self):
        required_channel = {"full": "video", "short": "short", "audio": "audio"}
        if self.channel != required_channel[self.selection.format]:
            raise ValueError("avatar consent channel must match the production format")
        return self


def _purpose(settings, purpose, channel=None):
    return {
        "purpose": purpose, "channel": channel or settings.channel,
        "territory": settings.territory, "commercial_use": settings.commercial_use,
    }


def _route(settings, ref, role):
    return f"/v1/programs/{settings.program_id}/avatars/{ref.artifact_id}/revisions/{ref.revision}/{role}"


def authorize_avatar(settings, ref, role, *, purpose, channel=None, attempt_id=None):
    from salience.cli import _v4_request

    try:
        return _v4_request(
            method="POST", path=_route(settings, ref, role) + "/authorize",
            payload={
                **_purpose(settings, purpose, channel),
                **({"job_id": str(attempt_id)} if attempt_id else {}),
            },
        )
    except (httpx.HTTPError, KeyError) as error:
        raise ValueError("avatar authorization denied or unavailable") from error


def bindings(project, command, *, manifest=None, slot=None, speech=False, include_defaults=False):
    settings = ProjectAvatarSelection.model_validate(command)
    assignments = resolve_avatar_selection(
        settings.selection, shot_sequences=tuple(
            shot.sequence for shot in project.plan_for(manifest or project.show()).shots
        ),
    )
    selected = set()
    if include_defaults:
        for role in ("likeness", "voice"):
            ref = getattr(settings.selection.defaults, role)
            if ref is not None:
                selected.add((role, ref.artifact_id, ref.revision))
    for assignment in assignments:
        if slot is not None and assignment.sequence != slot:
            continue
        for role in (("voice",) if speech else ("likeness", "voice")):
            if role == "voice" and speech and slot is None:
                ref = settings.selection.defaults.voice
            else:
                ref = getattr(assignment, role)
            if ref is not None:
                selected.add((role, ref.artifact_id, ref.revision))
    return settings, tuple(
        (role, AvatarReference(artifact_id=artifact, revision=revision))
        for role, artifact, revision in sorted(selected)
    )


def voice_override_slots(manifest) -> set[int]:
    if "avatar_selection" not in manifest:
        return set()
    settings = ProjectAvatarSelection.model_validate(manifest["avatar_selection"])
    return {
        item.sequence for item in settings.selection.shot_overrides
        if "voice" in item.model_fields_set and item.voice != settings.selection.defaults.voice
    }


def export_audio(project, revision: int, output):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from salience.creative.project_assembly import _digest, _run_ffmpeg, missing_composition
    from salience.creative.project_store import revision_digest

    destination = output.parent.resolve(strict=True) / output.name
    if destination.suffix.lower() != ".wav" or destination.is_relative_to(project.root):
        raise ValueError("use a new WAV filename outside the project")
    if os.path.lexists(destination):
        raise ValueError("audio output already exists")
    manifest = project.load(revision)
    selection = manifest.get("avatar_selection", {})
    editable = project.editable_plan(manifest)
    format = editable.format if editable else selection.get("selection", {}).get("format")
    if format != "audio" or not manifest["speech"]:
        raise ValueError("audio export requires an audio-only revision with speech")
    pending = missing_composition(editable)
    if pending:
        raise ValueError("composition support required for: " + ", ".join(pending))
    authorize_project_avatars(project, manifest, purpose="deliver")
    source = project.asset(manifest["speech"])
    with TemporaryDirectory(prefix=".salience-audio-", dir=destination.parent) as work:
        candidate = Path(work) / "narration.wav"
        _run_ffmpeg("ffmpeg", "export audio narration", [
            "-protocol_whitelist", "file", "-i", str(source), "-map", "0:a:0",
            "-map_metadata", "-1", "-c:a", "pcm_s16le", str(candidate),
        ])
        _run_ffmpeg("ffmpeg", "decode audio narration", [
            "-protocol_whitelist", "file", "-i", str(candidate), "-map", "0:a:0", "-f", "null", "-",
        ])
        digest = _digest(candidate)
        authorize_project_avatars(project, manifest, purpose="deliver")
        candidate.chmod(0o400)
        os.link(candidate, destination)
    return {
        "output": str(output), "asset_sha256": digest, "revision": revision,
        "revision_sha256": revision_digest(manifest), "avatar_selection": selection,
        "plan_sha256": manifest["plan_sha256"], "playback_review": "not_run",
    }


def authorize_project_avatars(project, manifest, *, purpose: Literal["select", "generate", "reuse", "retry", "deliver"],
                              slot=None, speech=False, channel=None, attempt_id=None):
    command = manifest.get("avatar_selection")
    if command is None:
        return []
    settings, selected = bindings(
        project, command, manifest=manifest if "plan_sha256" in manifest else None, slot=slot, speech=speech,
        include_defaults=purpose == "select" or (slot is None and not speech),
    )
    return [
        (role, ref, authorize_avatar(
            settings, ref, role, purpose=purpose, channel=channel,
            **({"attempt_id": attempt_id} if attempt_id else {}),
        ))
        for role, ref in selected
    ]


def begin_avatar_attempt(project, revision: int, request_id: UUID) -> None:
    """An interrupted attempt is retained as started and must be reconciled."""
    from salience.creative.project_store import _check_private_directory, _sync_directory

    with project._lock():
        directory = project.root / "avatar-attempts"
        directory.mkdir(mode=0o700, exist_ok=True)
        _check_private_directory(directory)
        try:
            descriptor = os.open(
                directory / str(request_id), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
            )
        except FileExistsError as error:
            raise ValueError("avatar attempt already started; reconcile before using a new request ID") from error
        with os.fdopen(descriptor, "w") as handle:
            json.dump({"revision": revision, "status": "started"}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        _sync_directory(directory)


def stage_avatar_media(settings, ref, role, receipt, path):
    from salience.cli import _v4_response

    expected = receipt["content_hash"]
    if not 0 < receipt["byte_size"] <= 100_000_000:
        raise ValueError("protected avatar asset exceeds the local input limit")
    progress = sha256()
    size = 0
    try:
        with _v4_response(
            method="GET", path=_route(settings, ref, role) + "/media",
            params={**_purpose(settings, "retrieve"), "commercial_use": str(settings.commercial_use).lower()},
        ) as response, path.open("xb") as handle:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > receipt["byte_size"]:
                    raise ValueError("avatar input exceeds its authorized size")
                progress.update(chunk)
                handle.write(chunk)
    except (httpx.HTTPError, KeyError) as error:
        raise ValueError("protected avatar media unavailable") from error
    if size != receipt["byte_size"] or progress.hexdigest() != expected:
        raise ValueError("avatar input differs from the authorized asset")
    path.chmod(0o400)


def record_avatar_candidate(project, revision, kind, slot, receipt):
    from salience.creative.project_store import _check_private_directory, _write_bytes

    with project._lock():
        directory = project.root / "avatar-candidates"
        directory.mkdir(mode=0o700, exist_ok=True)
        _check_private_directory(directory)
        name = f"{revision}-{kind}-{slot or 0}-{receipt['asset_sha256']}.json"
        if not (directory / name).exists():
            evidence = {key: value for key, value in receipt.items() if key != "output"}
            _write_bytes(directory / name, json.dumps(evidence, sort_keys=True).encode())


def require_avatar_candidate(project, manifest, kind, slot, digest):
    from salience.creative.project_store import _check_private_directory, _load_json

    if kind == "captions" or "avatar_selection" not in manifest:
        return
    settings, selected = bindings(
        project, manifest["avatar_selection"], manifest=manifest, slot=slot, speech=kind == "speech",
    )
    if not selected:
        return
    # Candidate generation and manual intake may be separated by other edits of
    # this same selection. A changed selection always needs a new candidate.
    current = manifest["revision"]
    directory = project.root / "avatar-candidates"
    try:
        _check_private_directory(directory)
    except (OSError, ValueError) as error:
        raise ValueError("selected avatar media requires an approved generation candidate") from error
    while current > 0:
        path = directory / f"{current}-{kind}-{slot or 0}-{digest}.json"
        if path.is_file():
            receipt = _load_json(path)
            if receipt["avatar_selection"] == manifest["avatar_selection"]:
                authorize_project_avatars(project, manifest, purpose="reuse", slot=slot, speech=kind=="speech")
                from salience.creative.project_store import revision_digest

                return {
                    "avatar_inputs": receipt["avatar_inputs"],
                    "generation_receipt_sha256": revision_digest(receipt),
                }
        current -= 1
        if current and project.load(current).get("avatar_selection") != manifest["avatar_selection"]:
            break
    raise ValueError("selected avatar media requires an approved generation candidate")


def select_avatars(project, expected_revision: int, command: object) -> dict:
    with project._lock():
        current = project.show()
        if current["revision"] != expected_revision:
            raise ValueError("stale project revision")
        settings, _ = bindings(project, command, manifest=current)
        editable = project.editable_plan(current)
        if editable is not None and settings.selection.format != {"shot": "short"}.get(editable.format, editable.format):
            raise ValueError("avatar selection format does not match the plan")
        selection = settings.model_dump(mode="json")
        if current.get("avatar_selection") == selection:
            authorize_project_avatars(project, current, purpose="select")
            return current
        authorize_project_avatars(project, {"avatar_selection": selection}, purpose="select")
        if not settings.selection.shot_overrides and not any(
            (settings.selection.defaults.likeness, settings.selection.defaults.voice)
        ):
            if not editable and settings.selection.format == "audio":
                current["avatar_selection"] = selection
            else:
                current.pop("avatar_selection", None)
        else:
            current["avatar_selection"] = selection
        # Keep old inputs in their historical revision. A new identity must never
        # relabel existing footage or speech.
        current.update(shots={}, speech=None, revision=expected_revision + 1)
        current.pop("shot_speech", None)
        project._commit(current)
        return current
