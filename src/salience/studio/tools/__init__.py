"""The studio's built-in tools, one file for each service. A new one is a new file and a line in `BUILT_IN`."""

from collections.abc import Callable, Mapping

from salience.studio.contracts import Tool
from salience.studio.tools.composed import ComposedMusic
from salience.studio.tools.connected import ConnectedEye, ConnectedWriter
from salience.studio.tools.drawn import DrawnGraphic, DrawnTitles
from salience.studio.tools.edge import EdgeVoice
from salience.studio.tools.elevenlabs import ElevenLabsEar, ElevenLabsMusic, ElevenLabsVoice
from salience.studio.tools.google_speech import GeminiEar, GeminiVoice
from salience.studio.tools.higgsfield import HiggsfieldVideo
from salience.studio.tools.kling import KlingVideo
from salience.studio.tools.moving_titles import MovingTitles
from salience.studio.tools.nasa import NasaFootage
from salience.studio.tools.omni import OmniVideo
from salience.studio.tools.pictures import FreePictures
from salience.studio.tools.runway import RunwayVideo
from salience.studio.tools.sarvam import SarvamEar, SarvamVoice
from salience.studio.tools.seedance import SeedanceVideo
from salience.studio.tools.three_scene import ThreeScene
from salience.studio.tools.wikimedia import WikimediaFootage, WikimediaMusic

# Each is made from the installation's settings, and takes only the secrets that its card names. Free tools stand in the
# order in which they should be tried: footage, then pictures, then what is generated.
BUILT_IN: Mapping[str, Callable[[Mapping[str, str]], Tool]] = {
    "wikimedia-footage": WikimediaFootage,
    "wikimedia-music": WikimediaMusic,
    "nasa-footage": NasaFootage,
    "free-pictures": FreePictures,
    "three-scene": ThreeScene,
    "drawn-graphic": DrawnGraphic,
    "drawn-titles": DrawnTitles,
    "moving-titles": MovingTitles,
    "composed-music": ComposedMusic,
    "edge-voice": EdgeVoice,
    "connected-writer": ConnectedWriter,
    "connected-eye": ConnectedEye,
    "runway-video": RunwayVideo,
    "kling-video": KlingVideo,
    "omni-video": OmniVideo,
    "seedance-video": SeedanceVideo,
    "higgsfield-video": HiggsfieldVideo,
    "elevenlabs-voice": ElevenLabsVoice,
    "elevenlabs-music": ElevenLabsMusic,
    "elevenlabs-ear": ElevenLabsEar,
    "gemini-voice": GeminiVoice,
    "gemini-ear": GeminiEar,
    "sarvam-voice": SarvamVoice,
    "sarvam-ear": SarvamEar,
}

__all__ = ["BUILT_IN"]
