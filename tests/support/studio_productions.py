"""One small video to test with: two people, three shots, four lines and quiet music, 12 seconds long."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from salience.intelligence.video_intent import VideoIntent
from salience.studio.contracts import Character, Charge, Option, Order, ShotOrder, ToolCard, VoiceOrder
from salience.studio.production import (
    Line,
    MusicPart,
    Production,
    Shot,
    Take,
    TakeState,
    VideoSettings,
    line_part,
)
from support.studio_tools import FREE, PAID

START = datetime(2026, 12, 23, 12, tzinfo=UTC)
DOLLAR = 1_000_000
CLIP = "c" * 64


def intent(**changes: Any) -> VideoIntent:
    fields: dict[str, Any] = {
        "objective": "Show how a robot learns to weld",
        "visual_style": "documentary",
        "audience": "beginners",
        "language": "en",
        "region": "GB",
        "duration_seconds": 12,
        "required_actions": ("A robot arm welds a car door", "A person checks the weld"),
        "requires_subject_motion": True,
        "allow_still_fallback": False,
    }
    return VideoIntent.model_validate(fields | changes)


def production(**changes: Any) -> Production:
    fields: dict[str, Any] = {
        "production_id": str(uuid4()),
        "workspace_id": "00000000-0000-0000-0000-000000000001",
        "content_program_id": "00000000-0000-0000-0000-000000000002",
        "brief_id": "00000000-0000-0000-0000-000000000003",
        "settings": VideoSettings(
            look="calm daylight",
            voices={"mac-voice": "Daniel"},
            cast=(
                Character(
                    character_id="maya", name="Maya", looks="a welder in a blue jacket", voices={"mac-voice": "Moira"}
                ),
                Character(character_id="tom", name="Tom", looks="an engineer with grey hair"),
            ),
        ),
        "topic": "Robots that weld",
        "intent": intent(),
        "headline": "How a robot learns to weld",
        "shots": (
            Shot(shot_id="arm", wanted="A robot arm welds a car door", search=("robot welding",), action=0, seconds=4),
            Shot(shot_id="check", wanted="A welder checks the seam", characters=("maya",), action=1, seconds=4),
            Shot(shot_id="street", wanted="The finished car drives away", seconds=4),
        ),
        "lines": (
            Line(line_id="one", shot_id="arm", text="This arm has never welded before.", claim_ids=("c1",)),
            Line(line_id="two", shot_id="arm", text="It learns by watching.", claim_ids=("c2",)),
            Line(line_id="three", shot_id="check", text="I check every seam.", speaker="maya"),
            Line(line_id="four", shot_id="street", text="Then it drives away."),
        ),
        "music": MusicPart(mood="calm piano"),
    }
    return Production.model_validate(fields | changes)


def card(tool_id: str = "free-maker", *, charge: Charge = FREE, **changes: Any) -> ToolCard:
    fields: dict[str, Any] = {
        "tool_id": tool_id,
        "version": "1",
        "name": "Free maker",
        "ability": "shot",
        "origin": "generated",
        "charge": charge,
        "cancel": "any_time",
        "same_key_same_job": True,
    }
    return ToolCard.model_validate(fields | changes)


PAID_CARD = card("paid-maker", charge=PAID, name="Paid maker", same_key_same_job=False)
SAME_KEY_CARD = card("careful-maker", charge=PAID, name="Careful maker", same_key_same_job=True)
ORDER = ShotOrder(wanted="A robot arm welds a car door", seconds=4, aspect="9:16")


def option(micros: int = 0) -> Option:
    return Option(settings={"model": "small"}, price_micros=micros)


def _order_for(video: Production, part: str) -> Order:
    said = next((line.text for line in video.lines if line_part(line.line_id) == part), None)
    return ORDER if said is None else VoiceOrder(text=said, language=video.intent.language)


def take(
    of: Production, part: str, recipe: str, state: TakeState = "ready", *, minutes: int = 0, **changes: Any
) -> Take:
    fields: dict[str, Any] = {
        "take_id": str(uuid4()),
        "production_id": of.production_id,
        "part": part,
        "recipe": recipe,
        "try_number": 1,
        "tool_id": "free-maker",
        "tool_version": "1",
        "tool_name": "Free maker",
        "order": _order_for(of, part),
        "option": option(),
        "state": state,
        "price_micros": 0,
        "charged_micros": None if state in ("starting", "working", "unknown") else 0,
        "file_sha256": CLIP if state == "ready" else None,
        "made_at": START + timedelta(minutes=minutes),
    }
    return Take.model_validate(fields | changes)
