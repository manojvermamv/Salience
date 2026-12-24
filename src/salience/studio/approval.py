"""What somebody said yes to.

A yes covers the whole plan: the tool that comes first for each part, the others that may step in for it, and the most
that all of it can cost. Nothing is started that would go above that.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from salience.studio.production import MUSIC, line_part, shot_part


@dataclass(frozen=True)
class Planned:
    """The tool that the plan has for a part, by its name, and what it was to take."""

    tool: str
    price_micros: int
    kept_take_id: str | None = None  # the take that was there before the plan, which costs nothing more


@dataclass(frozen=True)
class Approval:
    # What every take of the video together may cost. Without a yes that is nothing, so only free tools are used.
    most_micros: int = 0
    parts: Mapping[str, Planned] = field(default_factory=dict)

    @classmethod
    def of(cls, plan: Mapping[str, Any]) -> Approval:
        """The yes to a `VideoPlan@v1`, which says how much was spent before it."""
        made = {
            **{line_part(line["line_id"]): line for line in plan["lines"]},
            **{shot_part(shot["shot_id"]): shot for shot in plan["shots"]},
            **({MUSIC: plan["music"]} if plan["music"] else {}),
        }
        parts = {
            part: Planned(one["tool"], one["price_micros"], one.get("kept_take_id"))
            for part, one in made.items()
            if one["tool"]
        }
        return cls(plan["spent_micros"] + plan["most_micros"], parts)
