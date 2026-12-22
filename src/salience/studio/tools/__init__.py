"""The studio's built-in tools, one file for each service. A new one is a new file and a line in `BUILT_IN`."""

from collections.abc import Callable, Mapping

from salience.studio.contracts import Tool
from salience.studio.tools.elevenlabs import ElevenLabsMusic, ElevenLabsVoice
from salience.studio.tools.higgsfield import HiggsfieldVideo
from salience.studio.tools.nasa import NasaFootage
from salience.studio.tools.wikimedia import WikimediaFootage, WikimediaMusic

# Each is made from the installation's secrets, and takes only those its card names.
BUILT_IN: Mapping[str, Callable[[Mapping[str, str]], Tool]] = {
    "wikimedia-footage": WikimediaFootage,
    "wikimedia-music": WikimediaMusic,
    "nasa-footage": NasaFootage,
    "higgsfield-video": HiggsfieldVideo,
    "elevenlabs-voice": ElevenLabsVoice,
    "elevenlabs-music": ElevenLabsMusic,
}

__all__ = ["BUILT_IN"]
