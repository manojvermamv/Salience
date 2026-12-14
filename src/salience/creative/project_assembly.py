"""Assemble a verified local project revision with installed media tools."""

import fcntl
import hashlib
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import textwrap

from salience.creative.media import MediaEngine, MediaToolUnavailable
from salience.creative.production_review import plan_digest
from salience.creative.project_store import Project, read_caption_cues, revision_digest


_WIDTH = 1280
_HEIGHT = 720
_FPS = 30
_TIMEOUT_SECONDS = 900
_SHOT_PROFILE = f"h264-{_WIDTH}x{_HEIGHT}-{_FPS}fps-v1"


def missing_composition(plan) -> tuple[str, ...]:
    if plan is None:
        return ()
    return tuple(feature for feature in plan.required_composition_features if feature not in ("text_overlays", "transitions", "asset_requirements"))


def assemble_project(project: Project, revision: int, *, authorize_delivery=None) -> dict[str, object]:
    manifest = project.load(revision)
    voice_slots = set()
    if "avatar_selection" in manifest:
        from salience.creative.project_avatars import authorize_project_avatars, voice_override_slots

        authorize_project_avatars(project, manifest, purpose="reuse")
        voice_slots = voice_override_slots(manifest)
        if manifest["avatar_selection"]["selection"].get("format") == "audio":
            raise ValueError("use the verified speech candidate for audio-only output")
    plan = project.plan_for(manifest)
    if not plan.shots:
        raise ValueError("use export-audio for an audio-only project")
    missing = [shot.sequence for shot in plan.shots if str(shot.sequence) not in manifest["shots"]]
    if missing:
        raise ValueError(f"revision is missing shot slots {missing}")
    editable = project.editable_plan(manifest)
    from salience.creative.project_inputs import verify_inputs

    verify_inputs(project, manifest)
    pending = missing_composition(editable)
    if pending:
        raise ValueError("composition support required for: " + ", ".join(pending))
    if manifest["speech"] is None or (manifest["captions"] is None and editable is None):
        raise ValueError("revision is missing speech or captions")
    if voice_slots != {int(slot) for slot in manifest.get("shot_speech", {})}:
        raise ValueError("per-shot speech assets must match the explicit voice overrides")

    shots = []
    for shot in plan.shots:
        record = manifest["shots"][str(shot.sequence)]
        shots.append((shot, record["sha256"], project.asset(record)))
    speech = project.asset(manifest["speech"])
    duration = plan.video_intent.duration_seconds
    if manifest["captions"] is not None:
        captions = project.asset(manifest["captions"])
        cues = read_caption_cues(captions, duration_ms=duration * 1000)
    else:
        cues = [
            {"start_seconds": cue.start_ms / 1000, "end_seconds": cue.end_ms / 1000, "text": cue.text}
            for cue in editable.captions
        ]
    identity = {
        "revision": revision,
        "revision_sha256": revision_digest(manifest),
        "plan_sha256": plan_digest(plan),
        "original_plan_sha256": manifest["plan_sha256"],
        "status": "review_pending",
    }

    exports = _private_directory(project.root / "exports")
    output = exports / str(revision)
    lock_fd = os.open(
        exports / ".assembly.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
    )
    with os.fdopen(lock_fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if output.exists() or output.is_symlink():
            return _read_export(output, identity)

        previous = _reusable_master(project, revision, manifest)
        media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=project.root)
        with tempfile.TemporaryDirectory(prefix=".assembly-", dir=exports) as temporary:
            work = Path(temporary)
            staged = _private_directory(work / "export")
            master = staged / "master.mp4"
            reused_master_revision = None
            if previous is None:
                if voice_slots:
                    speech = _mix_shot_speech(project, media, manifest, plan, voice_slots, speech, work)
                overlays = editable.text_overlays if editable else ()
                properties, reused_shots = _build_master(
                    project, media, shots, speech, duration, work, master, overlays,
                    editable.transitions if editable else (),
                )
            else:
                prior_master, prior_receipt = previous
                # A separate copy preserves revision isolation if local files are later edited.
                shutil.copyfile(prior_master, master)
                if _digest(master) != prior_receipt["asset_sha256"]:
                    raise ValueError("previous master changed during reuse")
                properties = prior_receipt["media"]
                reused_shots = [shot.sequence for shot, _, _ in shots]
                reused_master_revision = prior_receipt["revision"]
            vtt = staged / "captions.vtt"
            vtt.write_text(media.render_caption_track(cues), encoding="utf-8")
            receipt = {
                **identity,
                "asset_sha256": _digest(master),
                "captions_sha256": _digest(vtt),
                "media": properties,
                "reused_shots": reused_shots,
                "reused_master_revision": reused_master_revision,
                "required_review_checks": list(plan.review_requirements),
            }
            if "avatar_selection" in manifest:
                authorize_project_avatars(project, manifest, purpose="reuse")
                receipt["avatar_selection"] = manifest["avatar_selection"]
            (staged / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
            for artifact in staged.iterdir():
                artifact.chmod(0o400)
            if authorize_delivery:
                authorize_delivery()
            staged.rename(output)

    return receipt


def _reusable_master(project: Project, revision: int, manifest: dict) -> tuple[Path, dict] | None:
    if revision == 1:
        return None
    prior_export = project.root / "exports" / str(revision - 1)
    if not prior_export.is_dir():
        return None
    prior = project.load(revision - 1)
    if any(prior.get(key) != manifest.get(key) for key in ("shots", "speech", "shot_speech")):
        return None
    if prior.get("avatar_selection") != manifest.get("avatar_selection"):
        return None
    if project.plan_for(prior).shots != project.plan_for(manifest).shots:
        return None
    old, new = project.editable_plan(prior), project.editable_plan(manifest)
    if (old.text_overlays if old else ()) != (new.text_overlays if new else ()):
        return None
    if (old.transitions if old else ()) != (new.transitions if new else ()):
        return None
    receipt = _read_export(prior_export, {
        "revision": revision - 1,
        "revision_sha256": revision_digest(prior),
        "original_plan_sha256": prior["plan_sha256"],
        "status": "review_pending",
    })
    return prior_export / "master.mp4", receipt


def _mix_shot_speech(project, media, manifest, plan, slots, speech, work):
    ffmpeg = media.require_available("compose")
    arguments = ["-protocol_whitelist", "file", "-i", str(speech)]
    filters = []
    parts = []
    labels = []
    base_duration = _inspect(media, speech)["duration_seconds"]
    if not _valid_duration(base_duration) or base_duration > plan.video_intent.duration_seconds + 1 / _FPS:
        raise ValueError("base speech exceeds the production duration")
    cursor = 0
    for index, shot in enumerate((item for item in plan.shots if item.sequence in slots), 1):
        source = project.asset(manifest["shot_speech"][str(shot.sequence)])
        start, end = shot.start_ms / 1000, shot.end_ms / 1000
        source_duration = _inspect(media, source)["duration_seconds"]
        if not _valid_duration(source_duration) or source_duration > end - start + 0.001:
            raise ValueError(f"speech for shot {shot.sequence} exceeds its planned duration")
        arguments.extend(["-protocol_whitelist", "file", "-i", str(source)])
        if shot.start_ms > cursor:
            parts.append((cursor, shot.start_ms))
            labels.append(f"[part{len(parts)}]")
        filters.append(
            f"[{index}:a]aresample=48000,aformat=channel_layouts=mono,apad,"
            f"atrim=end_sample={(shot.end_ms-shot.start_ms)*48}[shot{index}]",
        )
        labels.append(f"[shot{index}]")
        cursor = shot.end_ms
    end_ms = plan.video_intent.duration_seconds * 1000
    if cursor < end_ms:
        parts.append((cursor, end_ms))
        labels.append(f"[part{len(parts)}]")
    if parts:
        base = "[0:a]aresample=48000,aformat=channel_layouts=mono,apad"
        if len(parts) > 1:
            base += f",asplit={len(parts)}" + "".join(f"[base{i}]" for i in range(1, len(parts)+1))
        else:
            base += "[base1]"
        filters.insert(0, base)
        filters[1:1] = [
            f"[base{i}]atrim=start_sample={start*48}:end_sample={end*48},asetpts=PTS-STARTPTS[part{i}]"
            for i, (start, end) in enumerate(parts, 1)
        ]
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[mixed]")
    output = work / "speech-with-overrides.wav"
    _run_ffmpeg(ffmpeg, "mix per-shot speech", [
        *arguments, "-filter_complex", ";".join(filters), "-map", "[mixed]",
        "-t", str(plan.video_intent.duration_seconds), "-ar", "48000", str(output),
    ])
    return output


def _build_master(project, media, shots, speech, duration, work, master, overlays=(), transitions=()):
    cache = _private_directory(project.root / "shot-cache")
    try:
        ffmpeg = media.require_available("compose")
        ffprobe = media.require_available("inspect")
    except MediaToolUnavailable as error:
        raise ValueError(str(error)) from error

    clips = []
    reused_shots = []
    for shot, source_digest, source in shots:
        frames = _frame_at(shot.end_ms) - _frame_at(shot.start_ms)
        key = f"{_SHOT_PROFILE}-{source_digest}-{frames}"
        segment, reused = _normalized_shot(ffmpeg, ffprobe, source, cache / key, frames, shot.sequence)
        clips.append(segment)
        if reused:
            reused_shots.append(shot.sequence)
    video = work / "video.mp4"
    effects = {item.from_shot: item for item in transitions if item.kind != "cut"}
    if effects:
        _render_transitions(ffmpeg, clips, shots, effects, video)
    else:
        composition = media.compose(clips, video, timeout_seconds=_TIMEOUT_SECONDS)
        if composition.status != "completed":
            raise ValueError(f"could not join normalized shots: {composition.reason}")
    if overlays:
        video = _render_overlays(ffmpeg, video, overlays, work)
    _mux_speech(ffmpeg, media, video, speech, duration, master)
    return _verify_master(ffmpeg, ffprobe, media, master, duration), reused_shots


def _render_transitions(ffmpeg, clips, shots, effects, video):
    # Center each transition on the cut. Hold the edge frames across the cut
    # so the overlap consumes no footage and never moves later shots or speech.
    arguments = []
    filters = []
    groups = []
    group_start = 0
    previous_end = 0
    for index, (clip, (shot, _, _)) in enumerate(zip(clips, shots, strict=True)):
        arguments.extend(["-protocol_whitelist", "file", "-threads", "1", "-i", str(clip)])
        start, end = _frame_at(shot.start_ms), _frame_at(shot.end_ms)
        incoming = effects.get(shot.sequence - 1)
        outgoing = effects.get(shot.sequence)
        chain = ["setpts=PTS-STARTPTS"]
        if incoming:
            frames = _frame_at(incoming.duration_ms)
            before = frames // 2
            if incoming.kind == "crossfade":
                chain.append(f"tpad=start_mode=clone:start={before}")
            else:
                chain.append(f"fade=in:s=0:n={frames-before}")
        if outgoing:
            width = _frame_at(outgoing.duration_ms)
            left = width // 2
            if width < 2 or end - left < previous_end:
                raise ValueError("transition needs at least two frames and cannot overlap another transition")
            previous_end = end + width - left
            if outgoing.kind == "crossfade":
                chain.append(f"tpad=stop_mode=clone:stop={width-left}")
            else:
                chain.insert(1, f"fade=out:s={end-start-left}:n={left}")
        filters.append(f"[{index}:v]{','.join(chain)}[clip{index}]")
        if incoming and incoming.kind == "crossfade":
            offset = start - group_start - before
            filters.append(
                f"{groups[-1]}[clip{index}]xfade=transition=fade:duration={frames/_FPS:.6f}:"
                f"offset={offset/_FPS:.6f}[mix{index}]",
            )
            groups[-1] = f"[mix{index}]"
        else:
            groups.append(f"[clip{index}]")
            group_start = start

    filters.append(f"{''.join(groups)}concat=n={len(groups)}:v=1:a=0[out]")
    _run_ffmpeg(ffmpeg, "render transitions", [
        *arguments, "-filter_complex_threads", "2", "-filter_complex", ";".join(filters),
        "-map", "[out]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-threads", "2",
        "-pix_fmt", "yuv420p", str(video),
    ])


def _render_overlays(ffmpeg, source, overlays, work):
    filters = []
    lane_end = {}
    position = {"top": "h/12", "center": "(h-th)/2", "bottom": "h-th-h/12"}
    for index, item in enumerate(sorted(overlays, key=lambda overlay: overlay.start_ms)):
        name = f"overlay-{index}.txt"
        lines = [
            wrapped
            for line in item.text.splitlines()
            for wrapped in textwrap.wrap(line, width=32)
        ]
        if len(lines) > 4:
            raise ValueError("overlay text exceeds four lines; shorten it or split it into cues")
        if math.ceil(item.start_ms * _FPS / 1000) >= math.ceil(item.end_ms * _FPS / 1000):
            raise ValueError("overlay timing must contain a video frame")
        if item.start_ms < lane_end.get(item.position, 0):
            raise ValueError("overlapping overlays require different screen positions")
        lane_end[item.position] = item.end_ms
        (work / name).write_text("\n".join(lines), encoding="utf-8")
        # Neither the text nor a user-provided path enters the filter syntax.
        filters.append(
            f"drawtext=textfile={name}:expansion=none:x=(w-tw)/2:y={position[item.position]}:"
            f"fontsize=38:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=12:"
            f"enable='gte(t,{item.start_ms/1000})*lt(t,{item.end_ms/1000})'",
        )
    output = work / "overlays.mp4"
    result = subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
        "-i", source.name, "-map", "0:v:0", "-an", "-vf", ",".join(filters),
        "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-pix_fmt", "yuv420p", output.name,
    ], cwd=work, capture_output=True, timeout=_TIMEOUT_SECONDS)
    if result.returncode:
        raise ValueError("could not render text overlays; check FFmpeg drawtext and font support")
    return output


def _frame_at(milliseconds: int) -> int:
    return (milliseconds * _FPS + 500) // 1000


def _private_directory(path: Path) -> Path:
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("assembly path must be a private project directory")
    return path


def _normalized_shot(
    ffmpeg: str, ffprobe: str, source: Path, entry: Path, frames: int, sequence: int,
) -> tuple[Path, bool]:
    if entry.exists() or entry.is_symlink():
        segment = entry / "shot.mp4"
        checksum = entry / "sha256"
        if (
            entry.is_symlink() or segment.is_symlink() or checksum.is_symlink()
            or not segment.is_file() or not checksum.is_file()
            or checksum.read_text(encoding="ascii") != _digest(segment)
        ):
            raise ValueError(f"normalized shot {sequence} cache has a mismatched digest")
        return segment, True

    with tempfile.TemporaryDirectory(prefix=".shot-", dir=entry.parent) as temporary:
        staged = _private_directory(Path(temporary) / "shot")
        segment = staged / "shot.mp4"
        _run_ffmpeg(ffmpeg, f"normalize shot {sequence}", [
            "-protocol_whitelist", "file", "-err_detect", "explode", "-i", str(source),
            "-map", "0:V:0", "-an",
            "-map_metadata", "-1", "-map_chapters", "-1",
            "-vf", (
                f"setpts=PTS-STARTPTS,fps={_FPS},"
                f"scale='trunc(min({_WIDTH},{_HEIGHT}*dar)/2)*2':"
                f"'trunc(min({_HEIGHT},{_WIDTH}/dar)/2)*2':out_color_matrix=bt709:out_range=tv,"
                f"pad={_WIDTH}:{_HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            ),
            "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-threads", "2",
            "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-color_range", "tv", str(segment),
        ])
        result = _run([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
            "-of", "csv=p=0", str(segment),
        ], f"inspect normalized shot {sequence}")
        if result.stdout.strip() != str(frames):
            raise ValueError(f"shot {sequence} is too short for the planned duration")
        checksum = staged / "sha256"
        checksum.write_text(_digest(segment), encoding="ascii")
        segment.chmod(0o400)
        checksum.chmod(0o400)
        staged.rename(entry)
    return entry / "shot.mp4", False


def _mux_speech(
    ffmpeg: str, media: MediaEngine, video: Path, speech: Path, duration: int, master: Path,
) -> None:
    properties = _inspect(media, speech)
    speech_duration = properties["duration_seconds"]
    if not properties["audio_codec"] or not _valid_duration(speech_duration):
        raise ValueError("speech must have a decodable audio stream with positive duration")
    if speech_duration > duration + 1 / _FPS:
        raise ValueError("speech is longer than the planned video")
    _run_ffmpeg(ffmpeg, "mux speech", [
        "-protocol_whitelist", "file", "-i", str(video),
        "-protocol_whitelist", "file", "-err_detect", "explode", "-i", str(speech),
        "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
        "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-af", "asetpts=PTS-STARTPTS,apad",
        "-t", str(duration), "-movflags", "+faststart", str(master),
    ])


def _verify_master(
    ffmpeg: str, ffprobe: str, media: MediaEngine, master: Path, duration: int,
) -> dict[str, object]:
    properties = _inspect(media, master)
    actual_duration = properties["duration_seconds"]
    if (
        "mp4" not in str(properties["container"]).split(",")
        or properties["video_codec"] != "h264"
        or properties["audio_codec"] != "aac"
        or not _valid_duration(actual_duration)
        or abs(actual_duration - duration) > 1 / _FPS
    ):
        raise ValueError("assembled master has invalid streams or duration")
    result = _run([
        ffprobe, "-v", "error", "-show_entries", "stream=duration,nb_frames",
        "-of", "json", str(master),
    ], "inspect assembled stream timing")
    streams = json.loads(result.stdout)["streams"]
    try:
        video, audio = streams
        if (
            int(video["nb_frames"]) != duration * _FPS
            or any(abs(float(stream["duration"]) - duration) > 1 / _FPS for stream in (video, audio))
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("assembled video and audio streams must span the planned duration") from error

    _run_ffmpeg(ffmpeg, "fully decode assembled video and audio", [
        "-protocol_whitelist", "file", "-err_detect", "explode", "-i", str(master),
        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
    ])
    return properties


def _inspect(media: MediaEngine, path: Path) -> dict[str, object]:
    try:
        result = media.inspect(path)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"could not inspect {path.name}: timed out") from error
    if result.status != "valid":
        raise ValueError(f"could not inspect {path.name}: {result.reason}")
    return dict(result.properties)


def _valid_duration(value: object) -> bool:
    return isinstance(value, float) and math.isfinite(value) and value > 0


def _run_ffmpeg(ffmpeg: str, operation: str, arguments: list[str]) -> None:
    _run([
        ffmpeg, "-nostdin", "-v", "error", "-xerror", "-abort_on",
        "empty_output+empty_output_stream", *arguments,
    ], operation)


def _run(command: list[str], operation: str) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"could not {operation}: timed out") from error
    if result.returncode:
        raise ValueError(f"could not {operation}: {result.stderr.strip()}")
    return result


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _read_export(output: Path, identity: dict[str, object]) -> dict[str, object]:
    if output.is_symlink() or not output.is_dir():
        raise ValueError("existing assembly path is invalid")
    master = output / "master.mp4"
    vtt = output / "captions.vtt"
    saved = output / "receipt.json"
    if any(path.is_symlink() or not path.is_file() for path in (master, vtt, saved)):
        raise ValueError("existing assembly is incomplete")
    receipt = json.loads(saved.read_text(encoding="utf-8"))
    if (
        not isinstance(receipt, dict)
        or any(receipt.get(key) != value for key, value in identity.items())
        or receipt.get("asset_sha256") != _digest(master)
        or receipt.get("captions_sha256") != _digest(vtt)
    ):
        raise ValueError("existing assembly has a mismatched receipt or digest")
    return receipt
