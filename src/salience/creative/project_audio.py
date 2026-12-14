"""Revision-pinned private audio masters and independent WAV delivery."""

from pathlib import Path
import json
import os
import shutil
from tempfile import TemporaryDirectory

from salience.creative.project_assembly import _digest, _private_directory, _run_ffmpeg, missing_composition
from salience.creative.project_store import inspect_project_media, revision_digest


AUDIO_CHECKS = ("audio_and_language", "rights")


def is_audio_revision(project, manifest):
    editable = project.editable_plan(manifest)
    if editable is not None:
        return editable.format == "audio"
    return manifest.get("avatar_selection", {}).get("selection", {}).get("format") == "audio"


def _receipt(manifest, digest):
    return {
        "revision": manifest["revision"], "revision_sha256": revision_digest(manifest),
        "asset_sha256": digest, "plan_sha256": manifest["plan_sha256"],
        "avatar_selection": manifest.get("avatar_selection", {}),
        "required_review_checks": list(AUDIO_CHECKS), "playback_review": "not_run",
    }


def load_audio_export(project, manifest, *, purpose="reuse"):
    from salience.creative.project_avatars import authorize_project_avatars

    authorize_project_avatars(project, manifest, purpose=purpose, speech=True)
    directory = project.root / "exports" / str(manifest["revision"])
    master = directory / "narration.wav"
    receipt = directory / "receipt.json"
    if not directory.exists():
        raise ValueError("run export-audio for this revision before review")
    if any(path.resolve() != path or not path.is_file() for path in (master, receipt)):
        raise ValueError("missing or unsafe WAV or audio export receipt")
    expected = _receipt(manifest, _digest(master))
    if json.loads(receipt.read_bytes()) != expected:
        raise ValueError("audio export receipt does not match the WAV or revision")
    return master, expected


def export_audio(project, revision: int, output: Path, *, authorize_delivery=None):
    from salience.creative.project_avatars import authorize_project_avatars
    from salience.creative.project_inputs import verify_inputs

    destination = output.parent.resolve(strict=True) / output.name
    if destination.suffix.lower() != ".wav" or destination.is_relative_to(project.root):
        raise ValueError("use a new WAV filename outside the project")
    if os.path.lexists(destination):
        raise ValueError("audio output already exists")
    manifest = project.load(revision)
    if not is_audio_revision(project, manifest) or not manifest["speech"]:
        raise ValueError("audio export requires an audio-only revision with speech")
    verify_inputs(project, manifest)
    pending = missing_composition(project.editable_plan(manifest))
    if pending:
        raise ValueError("composition support required for: " + ", ".join(pending))
    authorize_project_avatars(project, manifest, purpose="deliver", speech=True)
    source = project.asset(manifest["speech"])
    with project._lock():
        exports = _private_directory(project.root / "exports")
        directory = exports / str(revision)
        if not os.path.lexists(directory):
            with TemporaryDirectory(prefix=".audio-", dir=exports) as work:
                staged = Path(work) / "export"
                staged.mkdir(mode=0o700)
                candidate = staged / "narration.wav"
                _run_ffmpeg("ffmpeg", "export audio narration", [
                    "-protocol_whitelist", "file", "-i", str(source), "-map", "0:a:0",
                    "-map_metadata", "-1", "-c:a", "pcm_s16le", str(candidate),
                ])
                _run_ffmpeg("ffmpeg", "decode audio narration", [
                    "-protocol_whitelist", "file", "-i", str(candidate), "-map", "0:a:0", "-f", "null", "-",
                ])
                editable = project.editable_plan(manifest)
                if editable is not None:
                    actual = inspect_project_media(candidate, kind="speech")["duration_seconds"]
                    if abs(actual - editable.video_intent.duration_seconds) > 1 / 30:
                        raise ValueError("WAV duration differs from the editable audio plan")
                receipt = staged / "receipt.json"
                receipt.write_text(json.dumps(_receipt(manifest, _digest(candidate))), encoding="utf-8")
                candidate.chmod(0o400)
                receipt.chmod(0o400)
                authorize_project_avatars(project, manifest, purpose="deliver", speech=True)
                if authorize_delivery:
                    authorize_delivery()
                staged.rename(directory)
    master, record = load_audio_export(project, manifest)
    with TemporaryDirectory(prefix=".salience-audio-", dir=destination.parent) as work:
        copy = Path(work) / "narration.wav"
        shutil.copyfile(master, copy)
        if _digest(copy) != record["asset_sha256"]:
            raise ValueError("private WAV changed during delivery")
        authorize_project_avatars(project, manifest, purpose="deliver", speech=True)
        copy.chmod(0o400)
        if authorize_delivery:
            authorize_delivery()
        os.link(copy, destination)
    return {**record, "output": str(output)}
