"""Private local intake for a fixed production plan and revisioned assets."""

from collections.abc import Iterator
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import BinaryIO

from salience.creative.media import MediaEngine
from salience.creative.production_plan import VideoProductionPlan, validate_video_production_plan


_MAX_PLAN_BYTES = 1024 * 1024
_MAX_MANIFEST_BYTES = 1024 * 1024
_MAX_CAPTION_BYTES = 1024 * 1024
_MAX_MEDIA_BYTES = 512 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TIMESTAMP = r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}"
_TIMING = re.compile(rf"({_TIMESTAMP})[ \t]+-->[ \t]+({_TIMESTAMP})")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORMATS = {
    "shot": "mov,matroska,avi,mpegts",
    "speech": "wav,mp3,ogg,flac,mov,matroska,aac",
}


def revision_digest(manifest: dict) -> str:
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


class Project:
    """Store immutable, content-addressed inputs under one private project root."""

    def __init__(self, root: Path) -> None:
        self.root = Path(os.path.abspath(root))

    def init(self, plan_path: Path, *, planning_receipt: dict | None = None) -> dict:
        plan_bytes = _read_bytes(plan_path, _MAX_PLAN_BYTES)
        _validate_plan(plan_bytes)
        self._check_root_path()
        self.root.mkdir(mode=0o700, exist_ok=True)
        with self._lock():
            if (self.root / "HEAD").exists() or (self.root / "HEAD").is_symlink():
                raise ValueError("project is already initialized")
            allowed = {".lock", "assets", "plan.json", "plans", "revisions"}
            if any(path.name not in allowed for path in self.root.iterdir()):
                raise ValueError("project directory contains unrelated files")
            for name in ("assets", "revisions"):
                path = self.root / name
                path.mkdir(mode=0o700, exist_ok=True)
                _check_private_directory(path)
            manifest = {
                "revision": 1,
                "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
                "shots": {},
                "speech": None,
                "captions": None,
            }
            if planning_receipt is not None:
                manifest["planning"] = planning_receipt
            _write_bytes(self.root / "plan.json", plan_bytes)
            self._commit(manifest)
        return manifest

    def show(self) -> dict:
        return self.load(self._head())

    def load(self, revision: int) -> dict:
        if type(revision) is not int or revision < 1 or revision > self._head():
            raise ValueError("project revision does not exist")
        path = self._directory("revisions") / f"{revision}.json"
        data = _load_json(path)
        if (
            not isinstance(data, dict)
            or data.get("revision") != revision
            or not _is_digest(data.get("plan_sha256"))
            or not isinstance(data.get("shots"), dict)
            or "speech" not in data
            or "captions" not in data
        ):
            raise ValueError("invalid project revision")
        for slot, record in data["shots"].items():
            if re.fullmatch(r"[1-9][0-9]?", slot) is None:
                raise ValueError("invalid shot slot in project revision")
            _check_record(record, "shot")
        for kind in ("speech", "captions"):
            if data[kind] is not None:
                _check_record(data[kind], kind)
        for slot, record in data.get("shot_speech", {}).items():
            if re.fullmatch(r"[1-9][0-9]?", slot) is None:
                raise ValueError("invalid speech slot in project revision")
            _check_record(record, "speech")
        if "inputs" in data:
            editable = self.editable_plan(data)
            requirements = {item.id: item.kind for item in editable.asset_requirements} if editable else {}
            if not isinstance(data["inputs"], dict) or data["inputs"].keys() - requirements.keys():
                raise ValueError("unknown input in project revision")
            for key, record in data["inputs"].items():
                _check_record(record, requirements[key])
        self._plan_bytes(data["plan_sha256"])
        return data

    def plan(self) -> VideoProductionPlan:
        return self.plan_for(self.show())

    def plan_for(self, manifest: dict) -> VideoProductionPlan:
        return _validate_plan(self._plan_bytes(manifest["plan_sha256"]))

    def editable_plan(self, manifest: dict):
        data = self._plan_bytes(manifest["plan_sha256"])
        if _editable_contract(data):
            from salience.creative.editable_plan import parse_editable_plan

            return parse_editable_plan(data)
        return None

    def edit_plan(self, source: Path, expected_revision: int) -> dict:
        from salience.creative.editable_plan import parse_editable_plan

        data = _read_bytes(source, _MAX_PLAN_BYTES)
        edited = parse_editable_plan(data)
        replacement = edited.as_video_plan()
        digest = hashlib.sha256(data).hexdigest()
        with self._lock():
            manifest = self.show()
            if manifest["revision"] != expected_revision:
                raise ValueError("stale project revision")
            old = self.editable_plan(manifest)
            if old is None:
                raise ValueError("the source plan is immutable; initialize a separate editable project")
            if (edited.format != old.format or replacement.brief_id != old.brief_id
                    or replacement.brief_version != old.brief_version
                    or replacement.target_profile_key != old.target_profile_key
                    or replacement.target_profile_version != old.target_profile_version):
                raise ValueError("plan edits must retain the original brief and project format")
            if digest == manifest["plan_sha256"]:
                return manifest
            if "avatar_selection" in manifest:
                from salience.creative.project_avatars import authorize_project_avatars

                authorize_project_avatars(self, manifest, purpose="reuse")
                if len(old.shots) != len(edited.shots):
                    raise ValueError("clear avatar selections before changing the shot count")
            plans = self.root / "plans"
            plans.mkdir(mode=0o700, exist_ok=True)
            _check_private_directory(plans)
            _write_bytes(plans / f"{digest}.json", data)
            changed_slots = {
                index for index, shot in enumerate(edited.shots, 1)
                if index > len(old.shots) or old.shots[index-1] != shot
            }
            if edited.video_intent != old.video_intent:
                changed_slots.update(range(1, len(edited.shots) + 1))
            old_assets = {item.id: item for item in old.asset_requirements}
            new_assets = {item.id: item for item in edited.asset_requirements}
            changed_slots.update(
                shot.sequence for shot in edited.shots
                if any(old_assets.get(asset) != new_assets.get(asset) for asset in shot.asset_ids)
            )
            from salience.creative.project_inputs import invalidate_inputs

            changed = {key for key in old_assets if old_assets[key] != new_assets.get(key)}
            for key in changed:
                manifest.get("inputs", {}).pop(key, None)
            invalidate_inputs(manifest, old, edited, changed)
            old_scenes = {scene.id: scene for scene in old.scenes}
            new_scenes = {scene.id: scene for scene in edited.scenes}
            changed_slots.update(
                shot.sequence for shot in edited.shots
                if old_scenes.get(shot.scene_id) != new_scenes.get(shot.scene_id)
            )
            manifest["shots"] = {
                slot: record for slot, record in manifest["shots"].items()
                if int(slot) <= len(edited.shots) and int(slot) not in changed_slots
            }
            if "shot_speech" in manifest:
                manifest["shot_speech"] = {
                    slot: record for slot, record in manifest["shot_speech"].items()
                    if int(slot) <= len(edited.shots) and int(slot) not in changed_slots
                }
            if (old.spoken_lines != edited.spoken_lines or old.audio_instructions != edited.audio_instructions
                    or old.video_intent.language != edited.video_intent.language
                    or old.video_intent.duration_seconds != edited.video_intent.duration_seconds):
                manifest["speech"] = None
                manifest.pop("shot_speech", None)
            if old.captions != edited.captions or old.video_intent.duration_seconds != edited.video_intent.duration_seconds:
                manifest["captions"] = None
            manifest.update(plan_sha256=digest, revision=expected_revision+1)
            self._commit(manifest)
            return manifest

    def _plan_bytes(self, expected_hash: str) -> bytes:
        try:
            candidate = self._directory("plans") / f"{expected_hash}.json"
        except FileNotFoundError:
            candidate = self.root / "plan.json"
        if not candidate.exists():
            candidate = self.root / "plan.json"
        plan_bytes = _read_bytes(candidate, _MAX_PLAN_BYTES)
        if hashlib.sha256(plan_bytes).hexdigest() != expected_hash:
            raise ValueError("project plan digest mismatch")
        return plan_bytes

    def asset(self, record: dict) -> Path:
        digest = record.get("sha256")
        if not _is_digest(digest):
            raise ValueError("invalid project asset digest")
        path = self._directory("assets") / digest
        with _open_regular(path, _MAX_MEDIA_BYTES) as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError("project asset digest mismatch")
        return path

    def bind_asset(self, name: str, source: Path, *, expected_revision: int,
                   rights: str, attested_by: str) -> dict:
        from salience.creative.project_inputs import invalidate_inputs

        rights = _attestation(rights, "rights reference")
        attested_by = _attestation(attested_by, "operator identity")
        with self._lock():
            manifest = self.show()
            if type(expected_revision) is not int or manifest["revision"] != expected_revision:
                raise ValueError("stale project revision")
            plan = self.editable_plan(manifest)
            requirements = {item.id: item.kind for item in plan.asset_requirements} if plan else {}
            if name not in requirements:
                raise ValueError("unknown named input")
            if "avatar_selection" in manifest:
                from salience.creative.project_avatars import authorize_project_avatars

                authorize_project_avatars(self, manifest, purpose="reuse")
            record = self._ingest(requirements[name], source, 0, manifest, None)
            record.update(rights=rights, attested_by=attested_by)
            inputs = manifest.setdefault("inputs", {})
            if inputs.get(name) == record:
                return manifest
            inputs[name] = record
            invalidate_inputs(manifest, plan, plan, {name})
            manifest["revision"] += 1
            self._commit(manifest)
            return manifest

    def put(
        self, kind: str, source: Path, *, expected_revision: int, slot: int | None = None,
        rights: str, attested_by: str,
    ) -> dict:
        if kind not in ("shot", "speech", "captions"):
            raise ValueError("invalid project asset kind")
        rights = _attestation(rights, "rights reference")
        attested_by = _attestation(attested_by, "operator identity")
        with self._lock():
            manifest = self.show()
            if type(expected_revision) is not int or manifest["revision"] != expected_revision:
                raise ValueError("stale project revision")
            plan = self.plan_for(manifest)
            if kind == "shot" or (kind == "speech" and slot is not None):
                if type(slot) is not int or not any(shot.sequence == slot for shot in plan.shots):
                    raise ValueError("shot slot is not in the production plan")
                if kind == "speech" and "avatar_selection" not in manifest:
                    raise ValueError("speech slots require an explicit project avatar selection")
            elif slot is not None:
                raise ValueError("only shot assets take a slot")
            asset = self._ingest(kind, source, plan.video_intent.duration_seconds * 1000, manifest, slot)
            asset.update(rights=rights, attested_by=attested_by)
            if kind == "shot":
                manifest["shots"][str(slot)] = asset
            elif kind == "speech" and slot is not None:
                manifest.setdefault("shot_speech", {})[str(slot)] = asset
            else:
                manifest[kind] = asset
            manifest["revision"] += 1
            self._commit(manifest)
        return manifest

    def _ingest(self, kind: str, source: Path, duration_ms: int, manifest: dict, slot: int | None) -> dict:
        limit = _MAX_CAPTION_BYTES if kind == "captions" else _MAX_MEDIA_BYTES
        assets = self._directory("assets")
        with tempfile.TemporaryDirectory(prefix=".intake-", dir=assets) as staging:
            candidate = Path(staging) / "asset"
            digest = hashlib.sha256()
            size = 0
            with _open_regular(source, limit) as original, candidate.open("xb") as output:
                while chunk := original.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("project source exceeds size limit")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            record = {"kind": kind, "sha256": digest.hexdigest(), "byte_size": size}
            if kind != "captions":
                from salience.creative.project_inputs import candidate_provenance

                provenance = candidate_provenance(self, manifest, kind, slot, record["sha256"])
                if provenance:
                    record.update(provenance)
            if kind == "captions":
                read_caption_cues(candidate, duration_ms=duration_ms)
            elif kind == "image":
                from salience.creative.project_inputs import inspect_image

                inspect_image(candidate)
            else:
                inspect_project_media(candidate, kind={"audio": "speech", "video": "shot"}.get(kind, kind))
            candidate.chmod(0o400)
            try:
                os.link(candidate, assets / record["sha256"])
            except FileExistsError:
                self.asset(record)
            _sync_directory(assets)
        return record

    def _check_root_path(self) -> None:
        if self.root.resolve() != self.root:
            raise ValueError("project root must not traverse a symlink")

    def _directory(self, name: str) -> Path:
        self._check_root_path()
        _check_private_directory(self.root)
        directory = self.root / name
        _check_private_directory(directory)
        return directory

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self._check_root_path()
        _check_private_directory(self.root)
        fd = os.open(
            self.root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
        )
        try:
            details = os.fstat(fd)
            if not stat.S_ISREG(details.st_mode) or details.st_uid != os.geteuid() or details.st_nlink != 1:
                raise ValueError("invalid project lock")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _head(self) -> int:
        self._check_root_path()
        _check_private_directory(self.root)
        data = _load_json(self.root / "HEAD")
        if type(data) is not int or data < 1:
            raise ValueError("invalid project head revision")
        return data

    def _commit(self, manifest: dict) -> None:
        from salience.creative.project_inputs import invalidate_speaking_shots

        invalidate_speaking_shots(manifest)
        revision = manifest["revision"]
        payload = json.dumps(manifest, sort_keys=True, indent=2).encode() + b"\n"
        # A revision becomes visible only when the HEAD replacement succeeds.
        _write_bytes(self._directory("revisions") / f"{revision}.json", payload)
        _write_bytes(self.root / "HEAD", f"{revision}\n".encode())


def _validate_plan(plan_bytes: bytes) -> VideoProductionPlan:
    if _editable_contract(plan_bytes):
        from salience.creative.editable_plan import parse_editable_plan

        return parse_editable_plan(plan_bytes).as_video_plan()
    plan = VideoProductionPlan.model_validate_json(plan_bytes)
    validate_video_production_plan(plan)
    return plan


def _editable_contract(data: bytes) -> bool:
    document = json.loads(data)
    return isinstance(document, dict) and document.get("contract_version") == "EditableProductionPlan@v1"


def _check_record(record: object, kind: str) -> None:
    if not isinstance(record, dict) or record.get("kind") != kind or not _is_digest(record.get("sha256")):
        raise ValueError(f"invalid {kind} asset in project revision")
    _attestation(record.get("rights"), "rights reference")
    _attestation(record.get("attested_by"), "operator identity")


def _attestation(value: object, label: str) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or "\n" in value or "\r" in value:
        raise ValueError(f"invalid {label}")
    value = value.strip()
    if not value or len(value) > 500:
        raise ValueError(f"{label} must have 1 to 500 characters")
    return value


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _check_private_directory(path: Path) -> None:
    details = path.lstat()
    if (
        not stat.S_ISDIR(details.st_mode)
        or details.st_uid != os.geteuid()
        or details.st_mode & 0o077
    ):
        raise ValueError(f"project directory must be private and owned by the current user: {path}")


@contextmanager
def _open_regular(path: Path, limit: int) -> Iterator[BinaryIO]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("project input must be a regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        details = os.fstat(source.fileno())
        if not stat.S_ISREG(details.st_mode):
            raise ValueError("project input must be a regular file")
        if details.st_size < 1 or details.st_size > limit:
            raise ValueError("project input is empty or exceeds size limit")
        yield source


def _read_bytes(path: Path, limit: int) -> bytes:
    with _open_regular(path, limit) as handle:
        payload = handle.read(limit + 1)
    if not payload or len(payload) > limit:
        raise ValueError("project input is empty or exceeds size limit")
    return payload


def _load_json(path: Path) -> object:
    return json.loads(_read_bytes(path, _MAX_MANIFEST_BYTES))


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_bytes(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".write-", delete=False) as stage:
        staged_path = Path(stage.name)
        try:
            stage.write(data)
            stage.flush()
            os.fchmod(stage.fileno(), 0o400)
            os.fsync(stage.fileno())
            staged_path.replace(path)
            _sync_directory(path.parent)
        finally:
            staged_path.unlink(missing_ok=True)


def inspect_project_media(source: Path, *, kind: str) -> dict[str, object]:
    """Validate local video or speech against the ingest probe rules."""
    if kind not in _FORMATS:
        raise ValueError("media kind must be shot or speech")
    with _open_regular(source, _MAX_MEDIA_BYTES):
        pass

    def run_probe(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        # Restrict demuxers as well as protocols to exclude playlist parsers.
        restrictions = ["-format_whitelist", _FORMATS[kind]]
        if kind == "shot":
            # FFprobe's uppercase V stream selector excludes attached artwork.
            restrictions.extend(("-select_streams", "V"))
        return subprocess.run([*args[:-1], *restrictions, args[-1]], **options)

    media = MediaEngine(
        ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=source.parent, command_runner=run_probe,
    )
    try:
        inspection = media.inspect(source.absolute())
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{kind} media inspection timed out") from error
    properties = inspection.properties
    duration = properties.get("duration_seconds")
    expected_codec = "video_codec" if kind == "shot" else "audio_codec"
    if (
        inspection.status != "valid"
        or not properties.get(expected_codec)
        or kind == "speech" and properties.get("video_codec")
        or not isinstance(duration, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise ValueError(f"invalid {kind} media: {inspection.reason or 'unexpected streams or duration'}")
    return dict(properties)


def read_caption_cues(path: Path, *, duration_ms: int) -> list[dict[str, object]]:
    """Read simple, ordered WebVTT cues for the production timeline."""
    try:
        text = _read_bytes(path, _MAX_CAPTION_BYTES).decode("utf-8-sig")
    except UnicodeError as error:
        raise ValueError("caption track must be UTF-8 WebVTT") from error
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    blocks = re.split(r"\n[ \t]*\n+", text)
    if blocks[0] != "WEBVTT" or len(blocks) < 2 or _CONTROL.search(text):
        raise ValueError("caption track must contain a WEBVTT header and cues")
    cues: list[dict[str, object]] = []
    previous_end = 0
    for block in blocks[1:]:
        lines = block.split("\n")
        timing = _TIMING.fullmatch(lines[0])
        if timing is None and len(lines) > 2 and re.fullmatch(r"[0-9]+", lines[0]):
            timing = _TIMING.fullmatch(lines[1])
            lines = lines[1:]
        cue = "\n".join(lines[1:]).strip()
        if not timing or not cue or any(marker in cue for marker in ("<", ">", "-->")):
            raise ValueError("caption cue requires a timestamp range and plain text")
        start, end = (_timestamp_ms(value) for value in timing.groups())
        if not previous_end <= start < end <= duration_ms:
            raise ValueError("caption cue timing must be ordered and within the production duration")
        cues.append({"start_seconds": start / 1000, "end_seconds": end / 1000, "text": cue})
        previous_end = end
    return cues


def _timestamp_ms(value: str) -> int:
    hms, millis = value.split(".")
    seconds = 0
    for unit in hms.split(":"):
        seconds = 60 * seconds + int(unit)
    return seconds * 1000 + int(millis)
