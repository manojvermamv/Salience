"""Opt-in, zero-cost storyboard animation for isolated creative rehearsals."""

import asyncio
from html import escape
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from textwrap import wrap

from salience.creative.contracts import CreativeCapabilityRequest
from salience.creative.providers import FixtureCreativeProvider, ProviderResponseError


class LocalStoryboardProvider(FixtureCreativeProvider):
    """Render verified timed shots locally through the existing creative provider lifecycle."""

    provider_id = "local-storyboard"
    provider_version = "1.0.0"

    def __init__(self, *, ffmpeg: str = "/usr/bin/ffmpeg"):
        super().__init__()
        self._ffmpeg = ffmpeg
        self._plans = {}

    async def submit(self, request: CreativeCapabilityRequest):
        shots = _validated_shots(request)
        result = await super().submit(request)
        prior = self._plans.setdefault(result.external_job_id, (request.resolution, shots))
        if prior != (request.resolution, shots):
            raise ProviderResponseError("storyboard_identity_conflict")
        return result

    async def download(self, external_job_id: str) -> bytes:
        await super().download(external_job_id)
        size, shots = self._plans[external_job_id]
        return await asyncio.to_thread(_render, self._ffmpeg, size, shots)


def _validated_shots(request):
    shots = request.provider_extension.get("shots")
    if (request.aspect_ratio != "9:16" or request.resolution not in {"720x1280", "1080x1920"}
        or not 1 <= request.duration_seconds <= 60 or not isinstance(shots, list) or not 1 <= len(shots) <= 12):
        raise ProviderResponseError("unsupported_local_storyboard")
    start = 0
    valid = []
    for number, shot in enumerate(shots, start=1):
        if not isinstance(shot, dict):
            raise ProviderResponseError("invalid_local_shot")
        end = shot.get("end_seconds")
        text = [shot.get(key) for key in ("narration", "visual_direction", "camera_direction")]
        if (shot.get("sequence_no") != number or shot.get("start_seconds") != start
            or type(end) is not int or not start < end <= request.duration_seconds
            or any(not isinstance(value, str) or not value.strip() or len(value) > 1000 for value in text)):
            raise ProviderResponseError("invalid_local_shot")
        valid.append((end - start, *text))
        start = end
    if start != request.duration_seconds:
        raise ProviderResponseError("incomplete_local_storyboard")
    return valid


def _scene(number, narration, direction):
    topic = direction.split(". ", 1)[0].rstrip(".")[:72]
    greens = ("#a8d299", "#dce28a", "#84d6bc")
    background = ("#173c35", "#264939", "#204d49")
    accent = greens[number % len(greens)]
    caption = "".join(
        f'<text x="360" y="{905 + 43 * i}" text-anchor="middle" '
        f'font-size="30" fill="#f7f5e8">{escape(line)}</text>'
        for i, line in enumerate(wrap(narration, width=37)[:8])
    )
    artwork = (
        f'<circle cx="360" cy="630" r="157" fill="{accent}" opacity=".65"/>'
        '<path d="M198 705 L360 482 L522 705 Z" fill="#f5d29c" opacity=".7"/>'
    )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="720" height="1280" viewBox="0 0 720 1280">
      <rect width="720" height="1280" fill="{background[number % len(background)]}"/>
      <circle cx="360" cy="620" r="234" fill="#ffffff" opacity=".08"/>
      <text x="360" y="237" font-family="sans-serif" font-size="32" text-anchor="middle" fill="#f7f5e8">{escape(topic)}</text>
      <text x="360" y="285" font-family="sans-serif" font-size="20" text-anchor="middle" fill="{accent}">SCENE {number + 1:02d}</text>
      {artwork}
      <g font-family="sans-serif">{caption}</g>
    </svg>'''


def _render(ffmpeg, size, shots):
    with TemporaryDirectory(prefix="salience-storyboard-") as directory:
        root = Path(directory)
        segments = []
        for index, (seconds, narration, visual, camera) in enumerate(shots):
            source = root / f"scene-{index}.svg"
            source.write_text(_scene(index, narration, visual), encoding="utf-8")
            segment = root / f"scene-{index}.mp4"
            segments.append(segment)
            frames = seconds * 24
            if "pull back" in camera.casefold():
                zoom, x = f"1.13-0.12*on/{frames}", "iw/2-iw/zoom/2"
            elif "track" in camera.casefold():
                zoom, x = "1.12", f"(iw-iw/zoom)*on/{frames}"
            else:
                zoom, x = f"1.01+0.12*on/{frames}", "iw/2-iw/zoom/2"
            filt = f"scale=720:1280,zoompan=z='{zoom}':x='{x}':y='ih/2-ih/zoom/2':d={frames}:s={size}:fps=24"
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-vf", filt,
                            "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-pix_fmt", "yuv420p", str(segment)],
                           capture_output=True, check=True, timeout=60)
        manifest = root / "sequence.txt"
        manifest.write_text("".join(f"file '{segment.name}'\n" for segment in segments))
        output = root / "output.mp4"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "concat", "-safe", "1",
                        "-i", str(manifest), "-c", "copy", "-movflags", "+faststart", str(output)],
                       capture_output=True, check=True, timeout=15)
        return output.read_bytes()
