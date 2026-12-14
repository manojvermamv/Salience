"""Private playback and an independent review receipt for a local export."""

from hashlib import file_digest
from hmac import compare_digest
import json
import os
import re
from pathlib import Path
from secrets import token_urlsafe
from tempfile import NamedTemporaryFile

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated, Literal

from salience.creative.project_audio import AUDIO_CHECKS, is_audio_revision, load_audio_export
from salience.creative.project_store import revision_digest
from salience.creative.production_review import ReviewCheck, VideoReview, plan_digest, verify_video_review


class AudioReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: Literal["AudioReview@v1"]
    plan_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    asset_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    checks: dict[Literal["audio_and_language", "rights"], ReviewCheck]


class ProjectReview(VideoReview):
    revision_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    captions_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    action_timestamps_ms: dict[int, Annotated[int, Field(strict=True, ge=0)]]
    claims_and_labels_evidence: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def load_export(project, revision: int, *, purpose="reuse"):
    revision_record = project.load(revision)
    if "avatar_selection" in revision_record:
        from salience.creative.project_avatars import authorize_project_avatars

        authorize_project_avatars(project, revision_record, purpose=purpose)
    output = project.root / "exports" / str(revision)
    manifest = output / "receipt.json"
    if manifest.resolve() != manifest or not manifest.is_file():
        raise ValueError("assemble this revision before playback or review")
    receipt = json.loads(manifest.read_text(encoding="utf-8"))
    if (
        not isinstance(receipt, dict) or receipt.get("revision") != revision
        or receipt.get("plan_sha256") != plan_digest(project.plan_for(revision_record))
        or receipt.get("original_plan_sha256") != revision_record["plan_sha256"]
        or receipt.get("revision_sha256") != revision_digest(revision_record)
        or receipt.get("avatar_selection") != revision_record.get("avatar_selection")
        or not all(
            isinstance(receipt.get(key), str) and re.fullmatch(r"[a-f0-9]{64}", receipt[key])
            for key in ("asset_sha256", "captions_sha256")
        )
    ):
        raise ValueError("export receipt does not match project revision or plan")
    return output, receipt


def verified_export_asset(output: Path, name: str, digest: str) -> Path:
    path = output / name
    if path.resolve() != path or not path.is_file() or _digest(path) != digest:
        raise ValueError(f"{name} does not match the export receipt")
    return path


def record_review(project, revision: int, review_path: Path, *, reviewer: str) -> dict[str, object]:
    if not reviewer.strip() or len(reviewer) > 200:
        raise ValueError("an identified reviewer is required")
    revision_record = project.load(revision)
    if is_audio_revision(project, revision_record):
        master, receipt = load_audio_export(project, revision_record)
        audio = AudioReview.model_validate_json(review_path.read_bytes())
        for field in ("revision", "plan", "asset"):
            key = f"{field}_sha256"
            if getattr(audio, key) != receipt[key]:
                raise ValueError(f"review {field} digest does not match the export")
        missing = [name for name in AUDIO_CHECKS if name not in audio.checks]
        failed = [name for name, check in audio.checks.items() if check.status == "fail"]
        return _store_review(master.parent, {
            **audio.model_dump(exclude={"checks", "contract_version"}),
            "revision": revision, "reviewer": reviewer.strip(), "review": audio.model_dump(mode="json"),
            "status": "failed" if failed else "incomplete" if missing else "complete",
            "missing_checks": missing, "failed_checks": failed,
            "avatar_selection": receipt["avatar_selection"],
        })
    output, receipt = load_export(project, revision)
    review = ProjectReview.model_validate_json(review_path.read_bytes())
    plan = project.plan_for(revision_record)
    required = {shot.sequence: shot for shot in plan.shots if shot.required_actions}
    action_check = review.checks.get("action_coverage")
    timestamps = review.action_timestamps_ms
    if timestamps.keys() - required.keys() or any(
        not required[number].start_ms <= timestamp < required[number].end_ms
        for number, timestamp in timestamps.items()
    ) or (action_check and action_check.status == "pass" and timestamps.keys() != required.keys()):
        raise ValueError("an action-coverage pass requires an in-range timestamp for every required shot")
    if review.revision_sha256 != receipt["revision_sha256"]:
        raise ValueError("review revision digest does not match the export")
    if review.asset_sha256 != receipt["asset_sha256"]:
        raise ValueError("review asset digest does not match the export")
    if review.captions_sha256 != receipt["captions_sha256"]:
        raise ValueError("review captions digest does not match the export")
    verified_export_asset(output, "captions.vtt", receipt["captions_sha256"])
    asset = verified_export_asset(output, "master.mp4", receipt["asset_sha256"])
    legacy_fields = review.model_dump(mode="json", exclude={
        "revision_sha256", "captions_sha256", "action_timestamps_ms", "claims_and_labels_evidence",
    })
    result = verify_video_review(
        plan, asset, legacy_fields, editable_plan=project.editable_plan(revision_record),
    )
    record = {
        **result, "revision": revision, "reviewer": reviewer.strip(),
        "captions_sha256": review.captions_sha256, "review": review.model_dump(mode="json"),
    }
    if "avatar_selection" in revision_record:
        record["avatar_selection"] = revision_record["avatar_selection"]
    return _store_review(output, record)


def _store_review(output, record):
    with NamedTemporaryFile(mode="w", dir=output, encoding="utf-8", delete=False) as handle:
        staged = Path(handle.name)
    try:
        staged.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        digest = _digest(staged)
        destination = output / f"review-{digest}.json"
        try:
            os.link(staged, destination)
        except FileExistsError:
            verified_export_asset(output, destination.name, digest)
    finally:
        staged.unlink()
    return record


def create_review_app(project, revision: int, access_token: str) -> FastAPI:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", access_token):
        raise ValueError("invalid playback access token")
    manifest = project.load(revision)
    audio_only = is_audio_revision(project, manifest)
    if audio_only:
        if manifest["speech"] is None:
            raise ValueError("add speech before audio preview")
        output, receipt = None, None
        from salience.creative.project_avatars import authorize_project_avatars
        from salience.creative.project_store import inspect_project_media

        if os.path.lexists(project.root / "exports" / str(revision)):
            _, receipt = load_audio_export(project, manifest)
            audio_type = "audio/wav"
        else:
            authorize_project_avatars(project, manifest, purpose="reuse", speech=True)
            track = project.asset(manifest["speech"])
            container = str(inspect_project_media(track, kind="speech")["container"]).split(",")[0]
            audio_type = {
                "wav": "audio/wav", "mp3": "audio/mpeg", "ogg": "audio/ogg",
                "flac": "audio/flac", "mov": "audio/mp4", "aac": "audio/aac",
                "matroska": "audio/webm",
            }.get(container, "application/octet-stream")
    else:
        output, receipt = load_export(project, revision)
    language = project.plan_for(manifest).video_intent.language
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def private_access(request: Request, call_next):
        if request.url.hostname != "127.0.0.1":
            return JSONResponse({"detail": "invalid host"}, status_code=403)
        parts = request.url.path.split("/")
        if len(parts) < 4 or parts[1] != "review" or not compare_digest(
            parts[2].encode(), access_token.encode(),
        ):
            return JSONResponse({"detail": "not found"}, status_code=404)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; media-src 'self'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    prefix = "/review/{access}"

    @app.get(prefix + "/", response_class=HTMLResponse)
    def player() -> str:
        if audio_only:
            identity = (
                f'Exported WAV · Revision {revision} · SHA-256 <code>{receipt["asset_sha256"]}</code>'
                if receipt else f'Speech preview · Revision {revision} · Export a WAV before review'
            )
            return (
                '<!doctype html><meta charset="utf-8"><title>Salience audio review</title>'
                f'<main><h1>Salience audio review</h1><p>{identity}</p><audio controls preload="metadata" '
                'src="speech"></audio><p><a href="speech" download>Download speech</a></p></main>'
            )
        return (
            '<!doctype html><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width, initial-scale=1"><title>Salience review</title>'
            '<main><h1>Salience video review</h1><video controls playsinline preload="metadata" width="320">'
            '<source src="master.mp4" type="video/mp4">'
            f'<track kind="captions" src="captions.vtt" srclang="{language}" label="Captions" default>'
            '</video><p><a href="master.mp4" download>Download MP4</a> '
            '<a href="captions.vtt" download>Download captions</a></p></main>'
        )

    @app.get(prefix + "/{name}")
    def media(name: str):
        if audio_only:
            if name != "speech":
                raise HTTPException(status_code=404)
            from salience.creative.project_avatars import authorize_project_avatars

            try:
                if receipt is not None:
                    source, current = load_audio_export(project, project.load(revision), purpose="deliver")
                    if current != receipt:
                        raise ValueError("audio export changed during playback")
                else:
                    authorize_project_avatars(project, manifest, purpose="deliver", speech=True)
                    source = project.asset(manifest["speech"])
            except (ValueError, OSError) as error:
                raise HTTPException(status_code=409, detail="speech preview unavailable") from error
            return FileResponse(source, media_type=audio_type)
        assets = {
            "master.mp4": ("asset_sha256", "video/mp4"),
            "captions.vtt": ("captions_sha256", "text/vtt"),
        }
        if name not in assets:
            raise HTTPException(status_code=404)
        digest_key, media_type = assets[name]
        try:
            if "avatar_selection" in receipt:
                load_export(project, revision, purpose="deliver")
            asset = verified_export_asset(output, name, receipt[digest_key])
        except (ValueError, OSError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return FileResponse(asset, media_type=media_type)

    return app


def serve_review(project, revision: int, *, port: int) -> None:
    import uvicorn

    if not 1 <= port <= 65535:
        raise ValueError("port must be within 1–65535")
    token = token_urlsafe(24)
    app = create_review_app(project, revision, token)
    print(f"http://127.0.0.1:{port}/review/{token}/", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)
