"""What it takes for a video to cost something: artists that the owner chose, an allowance, and the most of one video.

It only says who may be paid and how much. Whether a video is made at its price a person says at the create gate.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from salience.studio.contracts import Ability
from salience.studio.production import VideoSettings
from salience.told import Refused

MOST_USD = 100.0  # for one video; more is rather a slip of the finger
A_MONTH = 31  # videos that the allowance of a goal lasts for which starts again and again
NOBODY_CHOSEN = (
    "No artist is chosen that could be paid. Connect one and choose its model first: "
    "`content artist list` shows who there is."
)

NOBODY_FILMS = "Nobody is chosen who films, and a story needs an artist for that. Choose one, such as `content artist use runway/happywan`."


def micros_of(usd: float) -> int:
    if not 0 < usd <= MOST_USD:
        raise Refused(f"A video may cost more than nothing and up to ${MOST_USD:.0f}.")
    return round(usd * 1_000_000)


def with_artists(chosen: Mapping[Ability, str], states: Sequence[Mapping[str, Any]], most_micros: int) -> VideoSettings:
    """How a video is wanted whose owner chose these tools. Those of a kind that nobody was chosen for stay free."""
    chosen = {ability: tool_id for ability, tool_id in chosen.items() if ability != "ear"}  # a check, which no video pays
    if not chosen:
        raise Refused(NOBODY_CHOSEN)
    here = {state["tool_id"]: state for state in states}
    for tool_id in chosen.values():
        state = here.get(tool_id)
        if state is None:
            raise Refused(f"The program that makes videos does not know {tool_id} yet. Try again in a minute.")
        if not state["works"]:
            raise Refused(f"{state['name']} cannot be used now. {state['why_not']}")
    return VideoSettings(first=dict(chosen), item_limit_micros=most_micros)
