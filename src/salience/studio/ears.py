"""Asking the ear what is said in a sound."""

from __future__ import annotations

from pathlib import Path

from salience.studio.bench import SaysNo, Step
from salience.studio.contracts import EarOrder
from salience.studio.edit.ffmpeg import reading
from salience.studio.hearing import Heard
from salience.studio.production import Production
from salience.studio.search import shortened

_PARTS_SHOWN = 3  # of a line, that were heard otherwise


async def written_down(step: Step, video: Production, path: Path, folder: Path, name: str) -> str:
    """What is said in a sound or video file. Raises SaysNo when that cannot be told, and Trouble or Held as any
    question does. `name` is for the file that the ear is given."""
    sound = folder / f"{name}.wav"
    plain = ["-map", "0:a:0", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le"]
    await step.media.run([*reading(path), *plain, sound], hard_seconds=300)
    job = await step.ask(EarOrder(sound=sound, language=video.intent.language), video.settings, folder)
    heard = (job.answer or {}).get("text")
    if not isinstance(heard, str):
        raise SaysNo("The tool that listens gave an answer that could not be understood.")
    return heard


def told_apart(heard: Heard) -> str:
    """What was meant and what was heard, for a person."""
    if not heard.heard:
        return f"Nothing is heard of “{shortened(heard.meant, 300)}”."
    fault = f": {heard.fault}" if heard.fault else ""
    parts = [
        f"“{shortened(meant, 150)}” is heard as “{shortened(other, 150)}”" if other else f"“{meant}” is not heard"
        for meant, other in heard.apart[:_PARTS_SHOWN]
    ]
    return f"{', and '.join(parts) or 'It is heard rightly'}{fault}."
