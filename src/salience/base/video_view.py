"""A video as a person reads it: its words and shots, what was tried for each, and the files that were made."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from salience.base.claim_sentences import sources_say
from salience.base.payloads import ClaimRecord
from salience.base.plain import objection_to, without_commands
from salience.intelligence.claims import checked_by_person, has_fallen
from salience.studio.inspect import notes, why_not_ready
from salience.studio.money import spent_micros
from salience.studio.production import (
    MUSIC,
    ChangeRecord,
    Production,
    Render,
    SettleUnknown,
    Take,
    current_take,
    line_part,
    parts,
    shot_part,
)
from salience.studio.shoot import may_be_taken
from salience.studio.store import StudioStore

_NONE: Mapping[str, str] = MappingProxyType({})


async def video_view(
    store: StudioStore, production_id: str, pictures: Mapping[str, str] = _NONE
) -> dict[str, Any]:
    """`pictures`: what is shown before it plays, by the finished file that it was made of."""
    video = await store.get(production_id)
    takes, renders = await store.takes(production_id), await store.renders(production_id)
    changes = await store.changes(production_id)
    known = parts(video)
    return {
        "production_id": video.production_id,
        "cycle_id": video.cycle_id,
        "revision": video.revision,
        "topic": video.topic,
        "headline": video.headline,
        "seconds": video.intent.duration_seconds,
        "settings": video.settings.model_dump(mode="json"),
        "text": video.text.model_dump(mode="json") if video.text is not None else None,  # there when it is no video
        "doing": video.doing,
        "preview_sha256": await store.preview(production_id),
        "progress_at": video.progress_at.isoformat() if video.progress_at else None,
        "lines": [
            {
                "number": number,
                **line.model_dump(mode="json", exclude={"chosen"}),
                "chosen_take_id": line.chosen,
                # What a person would answer for, when the video is held because of these words.
                "objection": objection_to(video.doing, number),
                "takes": _takes(video, line_part(line.line_id), takes),
            }
            for number, line in enumerate(video.lines, 1)
        ],
        "shots": [
            {
                "number": number,
                "what": shot.wanted,
                **shot.model_dump(mode="json", exclude={"wanted", "chosen", "redone"}),
                "chosen_take_id": shot.chosen,
                "takes": _takes(video, shot_part(shot.shot_id), takes),
            }
            for number, shot in enumerate(video.shots, 1)
        ],
        "music": None
        if video.music is None
        else {
            **video.music.model_dump(mode="json", exclude={"chosen"}),
            "chosen_take_id": video.music.chosen,
            "takes": _takes(video, MUSIC, takes),
        },
        # For parts that the video had once. Nothing that was made is lost.
        "other_takes": [_take(take, counts=False) for take in takes if take.part not in known],
        "spent_micros": spent_micros(takes),
        "may_be_taken": may_be_taken(video, takes),
        "file": {**_file(video, renders[-1], changes), "picture_sha256": pictures.get(renders[-1].file_sha256)} if renders else None,
        "earlier_files": [
            {
                "file_sha256": render.file_sha256,
                "revision": render.revision,
                "seconds": render.seconds,
                "made_at": render.made_at.isoformat(),
                "is_ready": why_not_ready(video, render.checks) is None,
                "why_not": why_not_ready(video, render.checks),
                "has_captions": render.captions_sha256 is not None,
                "picture_sha256": pictures.get(render.file_sha256),
                "notes": notes(video, render.checks),
            }
            for render in renders[:-1]
        ],
        "changes": [
            {
                "revision": one.revision,
                "changed_by": one.changed_by,
                "changed_at": one.changed_at.isoformat(),
                "change": one.change.model_dump(mode="json", exclude_none=True),
            }
            for one in changes
        ],
    }


def for_buttons(view: dict[str, Any]) -> dict[str, Any]:
    """The same view with its sentences without the terminal's commands."""
    view["doing"] = without_commands(view["doing"])
    if view["file"] is not None:
        view["file"]["why_not"] = without_commands(view["file"]["why_not"] or "") or None
        view["file"]["notes"] = [one for note in view["file"]["notes"] if (one := without_commands(note))]
    for line in view["lines"]:
        line["against"] = without_commands(line["objection"] or "") or None
    for clip in view["may_be_taken"]:
        clip["why"] = without_commands(clip["why"] or "")
    return view


def facts_of(video: Production, claims: Sequence[ClaimRecord], now: datetime) -> list[dict[str, Any]]:
    """The claims that the lines rest on as they are now, in the order in which they are said."""
    told: dict[str, list[int]] = {}
    for number, line in enumerate(video.lines, 1):
        for claim_id in line.claim_ids:
            told.setdefault(claim_id, []).append(number)
    known = {claim["claim_id"]: claim for claim in claims}
    return [
        {
            "text": claim["text"],
            "lines": lines,
            "said_by": claim.get("said_by", ""),
            "address": claim.get("address", ""),
            "published": claim.get("published"),
            "says": sources_say(claim, now) if "label" in claim else "This was not compared with other sources.",
            "checked_by_person": checked_by_person(claim["reviewed_by"]),
            "may_be_said": not has_fallen(claim["verification_status"], claim.get("label")),
        }
        for claim_id, lines in told.items()
        if (claim := known.get(claim_id)) is not None
    ]


def _takes(video: Production, part: str, takes: Sequence[Take]) -> list[dict[str, Any]]:
    now = current_take(video, part, takes)
    return [_take(take, counts=take == now) for take in takes if take.part == part]


def _take(take: Take, *, counts: bool) -> dict[str, Any]:
    return {
        "take_id": take.take_id,
        "counts": counts,  # whether the video uses it as it is wished for now
        "tool": take.tool_name,
        "state": take.state,
        "reason": take.reason,
        "price_micros": take.price_micros,
        "charged_micros": take.charged_micros,
        "charge_is_estimate": take.charge_is_estimate,
        "file_sha256": take.file_sha256,
        "start_seconds": take.start_seconds,  # where in its file the part that is used begins
        "seconds": take.seconds,
        "source": take.source.model_dump(mode="json") if take.source else None,
        "checks": [check.model_dump(mode="json") for check in take.checks],
        "made_at": take.made_at.isoformat(),
    }


def _file(video: Production, render: Render, changes: Sequence[ChangeRecord]) -> dict[str, Any]:
    why_not = why_not_ready(video, render.checks)
    since = [one.change for one in changes if one.revision > render.revision]
    return {
        "file_sha256": render.file_sha256,
        "revision": render.revision,
        # False when the video was changed since. What a lost request cost is no change of the video.
        "is_current": all(isinstance(change, SettleUnknown) for change in since),
        "is_ready": why_not is None,
        "why_not": why_not,
        "seconds": render.seconds,
        "made_at": render.made_at.isoformat(),
        "has_captions": render.captions_sha256 is not None,
        "credits": list(render.credits),
        "notes": notes(video, render.checks),
        "checks": [check.model_dump(mode="json") for check in render.checks],
    }


async def render_of(store: StudioStore, production_id: str, sha256: str | None) -> Render | None:
    """The newest finished file, ready or not, or the one with this hash."""
    renders = await store.renders(production_id)
    return next((one for one in reversed(renders) if sha256 in (None, one.file_sha256)), None)


async def file_of(store: StudioStore, production_id: str, sha256: str | None) -> str | None:
    """The hash of a file of this video: the newest finished one, ready or not, or the one asked for if it is a finished
    file or a take of it."""
    renders = await store.renders(production_id)
    if sha256 is None:
        return renders[-1].file_sha256 if renders else None
    known = {render.file_sha256 for render in renders}
    known |= {take.file_sha256 for take in await store.takes(production_id) if take.file_sha256 is not None}
    known |= {one for one in [await store.preview(production_id)] if one is not None}
    return sha256 if sha256 in known else None
