"""Versioned local short-video preflight presets. No platform requests."""

from fractions import Fraction
from hashlib import file_digest
import json
import math
from pathlib import Path
import os
import stat
import subprocess

from salience.creative.media import MediaEngine

PROFILE_LIMITS = {
    "youtube-shorts": (0, 180, None),
    "instagram-reels": (3, 900, 300_000_000),
    "tiktok": (0, 600, 4_000_000_000),
}


def _mp4_structure(path: Path) -> tuple[bool, bool]:
    """Inspect bounded box headers without reading media payloads."""
    moov = mdat = None
    edit_list = False
    with path.open("rb") as handle:
        def boxes(start, end):
            while start + 8 <= end:
                handle.seek(start)
                length = int.from_bytes(handle.read(4), "big")
                name = handle.read(4)
                header = 8
                if length == 1:
                    length = int.from_bytes(handle.read(8), "big")
                    header = 16
                if length == 0:
                    length = end - start
                if length < header or start + length > end:
                    return
                yield name, start + header, start + length
                start += length

        for name, start, end in boxes(0, path.stat().st_size):
            if name == b"moov" and moov is None:
                moov = start
                edit_list = any(
                    edit == b"elst"
                    for child, track_start, track_end in boxes(start, end) if child == b"trak"
                    for part, edit_start, edit_end in boxes(track_start, track_end) if part == b"edts"
                    for edit, _, _ in boxes(edit_start, edit_end)
                )
            elif name == b"mdat" and mdat is None:
                mdat = start
    return moov is not None and mdat is not None and moov < mdat, edit_list


def check_export(profile: str, path: Path) -> dict[str, object]:
    if profile not in PROFILE_LIMITS:
        raise ValueError("unknown local export profile")
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as handle:
        original = os.fstat(handle.fileno())
        if not stat.S_ISREG(original.st_mode):
            raise ValueError("export must be a regular file")
        stable_path = Path(f"/dev/fd/{handle.fileno()}")
        violations = _check_media(profile, stable_path, path.suffix, original.st_size, handle.fileno())
        handle.seek(0)
        digest = file_digest(handle, "sha256").hexdigest()
        checked = os.fstat(handle.fileno())
        if (original.st_size, original.st_mtime_ns, original.st_ctime_ns) != (
            checked.st_size, checked.st_mtime_ns, checked.st_ctime_ns
        ):
            violations.append("file_changed")
    return {
        "profile": profile, "profile_version": 1,
        "status": "local_profile_fail" if violations else "local_profile_pass",
        "asset_sha256": digest, "violations": violations,
        "platform_acceptance": "not_run",
    }


def _check_media(profile: str, path: Path, suffix: str, size: int, descriptor: int) -> list[str]:
    minimum, maximum, limit = PROFILE_LIMITS[profile]
    media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=path.parent)
    violations = []
    if limit and size > limit:
        violations.append("file_size")
    else:
        try:
            probe = subprocess.run([
                media.require_available("inspect"), "-v", "error", "-protocol_whitelist", "file",
                "-format_whitelist", "mov", "-show_format", "-show_streams", "-of", "json", str(path),
            ], check=True, capture_output=True, timeout=30, pass_fds=(descriptor,))
            data = json.loads(probe.stdout)
            video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
            audio = next(stream for stream in data["streams"] if stream["codec_type"] == "audio")
            duration = float(data["format"]["duration"])
            fps = Fraction(video["avg_frame_rate"])
            width, height = video["width"], video["height"]
            if not math.isfinite(duration) or not minimum <= duration <= maximum or duration == 0:
                violations.append("duration")
            if height < width or (profile == "instagram-reels" and width > 1920):
                violations.append("dimensions")
            if profile == "tiktok" and not all(360 <= n <= 4096 for n in (width, height)):
                violations.append("tiktok_dimensions")
            if profile != "youtube-shorts" and not 23 <= fps <= 60:
                violations.append("frame_rate")
            major_brand = data["format"].get("tags", {}).get("major_brand", "").strip()
            if (suffix.lower() != ".mp4" or not (
                major_brand.startswith("iso") or major_brand in {"avc1", "mp41", "mp42", "M4V"}
            ) or video["codec_name"] != "h264" or video.get("pix_fmt") != "yuv420p"
                or video.get("field_order") != "progressive" or audio["codec_name"] != "aac"):
                violations.append("project_mp4_h264_aac_preset")
            if profile in {"youtube-shorts", "instagram-reels"}:
                os.lseek(descriptor, 0, os.SEEK_SET)  # on a Mac, whoever reads /dev/fd moves the place in this one too
                faststart, edit_list = _mp4_structure(path)
                if not faststart or edit_list:
                    violations.append("mp4_layout")
            if profile == "instagram-reels":
                # The encoder targets 128 kbps, but quiet content can average far below it.
                if not 0 < int(video.get("bit_rate", 0)) <= 25_000_000:
                    violations.append("video_average_bitrate")
                if not (int(audio["sample_rate"]) <= 48000 and audio["channels"] in (1, 2)
                        and 0 < int(audio.get("bit_rate", 0)) <= 141_000):
                    violations.append("audio_profile")
            os.lseek(descriptor, 0, os.SEEK_SET)
            subprocess.run([
                media.require_available("compose"), "-nostdin", "-v", "error", "-xerror",
                "-protocol_whitelist", "file", "-format_whitelist", "mov", "-i", str(path),
                "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
            ], check=True, capture_output=True, timeout=180, pass_fds=(descriptor,))
        except (ValueError, KeyError, StopIteration, ZeroDivisionError, subprocess.SubprocessError):
            violations.append("media_probe_or_decode")
    return violations


def export_revision(project, revision: int, profile: str, output: Path, *, authorize_delivery=None) -> dict[str, object]:
    """Fit a verified review master into a vertical local export without cropping."""
    from tempfile import TemporaryDirectory

    from salience.creative.media import MediaToolUnavailable
    from salience.creative.project_review import load_export, verified_export_asset

    if profile not in PROFILE_LIMITS:
        raise ValueError("unknown local export profile")
    if output.suffix.lower() != ".mp4":
        raise ValueError("destination export must end in .mp4")
    destination = output.parent.resolve(strict=True) / output.name
    if destination.is_relative_to(project.root) or os.path.lexists(destination):
        raise ValueError("use a new output file outside the project directory")
    directory, receipt = load_export(project, revision)
    manifest = project.load(revision)
    if "avatar_selection" in manifest:
        from salience.creative.project_avatars import authorize_project_avatars

        authorize_project_avatars(project, manifest, purpose="deliver", channel=profile)
    verified_export_asset(directory, "captions.vtt", receipt["captions_sha256"])
    master = verified_export_asset(directory, "master.mp4", receipt["asset_sha256"])
    media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=destination.parent)
    with TemporaryDirectory(prefix=".salience-export-", dir=destination.parent) as work:
        candidate = Path(work) / "candidate.mp4"
        with master.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != receipt["asset_sha256"]:
                raise ValueError("master digest changed before export")
            source.seek(0)
            stable_path = f"/dev/fd/{source.fileno()}"
            try:
                subprocess.run([
                    media.require_available("compose"), "-nostdin", "-v", "error", "-xerror",
                    "-protocol_whitelist", "file", "-format_whitelist", "mov", "-i", stable_path,
                    "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                           "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                    "-threads", "2", "-g", "15", "-flags", "+cgop", "-maxrate", "12M", "-bufsize", "24M",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                    "-movflags", "+faststart", "-use_editlist", "0", str(candidate),
                ], check=True, capture_output=True, timeout=600, pass_fds=(source.fileno(),))
            except (MediaToolUnavailable, subprocess.SubprocessError) as error:
                raise ValueError(f"local destination encode failed: {error}") from error
            source.seek(0)
            if file_digest(source, "sha256").hexdigest() != receipt["asset_sha256"]:
                raise ValueError("master digest changed during export")
        result = check_export(profile, candidate)
        if result["violations"]:
            raise ValueError(f"destination export failed local checks: {', '.join(result['violations'])}")
        if "avatar_selection" in manifest:
            authorize_project_avatars(project, manifest, purpose="deliver", channel=profile)
        if authorize_delivery:
            authorize_delivery()
        os.link(candidate, destination)
    return {
        **result, "output": str(output), "revision": revision,
        "revision_sha256": receipt["revision_sha256"], "master_sha256": receipt["asset_sha256"],
        "captions_sha256": receipt["captions_sha256"], "playback_review": "not_run",
        **({"avatar_selection": manifest["avatar_selection"]} if "avatar_selection" in manifest else {}),
    }
