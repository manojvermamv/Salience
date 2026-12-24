"""The base's side of a video: how a goal orders one, and how a plan is put to whoever allows it.

The studio writes a plan, and a person or a rule says yes to what is made of it here. So what they are shown has to be
exactly what is made: the words, the shots, the tools and the most that all of it can cost.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

from salience.base.contracts import Cycle, Goal, subject_digest
from salience.base.payloads import (
    ClaimNotTold,
    CreateSubject,
    CycleData,
    PlannedLine,
    PlannedPart,
    PlannedShot,
    StepIn,
)
from salience.base.timetable import dollars
from salience.studio.production import Production, VideoSettings

NO_TOOLS_ANY_MORE = (
    "This installation has no tools to make videos any more. Set them up again and resume the cycle, or end it."
)
PLAN_LOST = (
    "The plan of this video cannot be read any more. Change the video to have it planned again, or end the cycle."
)
STOOD_STILL = (
    "Nothing has moved on this video for 10 minutes, so it was asked to stop. "
    "Look whether the worker is running and has the video tools, then resume the cycle."
)
POSTING_NOT_CONNECTED = "Posting is not connected yet; the video is saved."
ALLOWED_BEFORE = "The plan is the one that was allowed before, so nobody is asked again."
PLANNED_AGAIN = "The video is planned again."
RESUMING_HELPS = "Resume the cycle to try again."
_CHANGING_HELPS = "Change the video, or resume the cycle to try again."

# What a run says of itself is written every 20 seconds, and it ends a step that hangs by itself. So a time that stands
# still for this long means that no worker is there.
STILL_AT_MOST = timedelta(minutes=10)
# A computer that slept has no look for hours, and the video no progress. So the time between two looks counts as no
# more than this.
_ONE_LOOK = timedelta(minutes=1)


def production_id_of(cycle_id: str) -> str:
    """The same each time, so a cycle whose save was lost does not order a second video."""
    return str(uuid5(NAMESPACE_URL, f"base-video:{cycle_id}"))


def ordered(goal: Goal, cycle: Cycle, *, brief_id: str, budget_id: str | None) -> Production:
    """The video that a cycle orders, with nothing written yet."""
    spec = goal.spec
    if spec.video_intent is None:
        raise ValueError("only a goal with a video intent orders a video")
    return Production(
        production_id=production_id_of(cycle.cycle_id),
        workspace_id=spec.workspace_id,
        content_program_id=spec.content_program_id,
        brief_id=brief_id,
        cycle_id=cycle.cycle_id,
        budget_id=budget_id,
        settings=spec.video or VideoSettings(),
        topic=spec.niche,
        intent=spec.video_intent,
    )


def plan_of(output: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The plan in the output of a planning run, or None when there is none that can be read."""
    plan = output.get("plan")
    if not isinstance(plan, dict) or plan.get("contract_version") != "VideoPlan@v1":
        return None
    return plan


def notes_of(output: Mapping[str, Any]) -> list[str]:
    """What whoever says yes to a finished video has to know of it, as sentences."""
    notes = output.get("notes")
    return [str(note) for note in notes] if isinstance(notes, list) else []


def plan_sentence(plan: Mapping[str, Any], begin: str) -> str:
    """"The video is planned: 2 shots in 12 seconds. It costs $0.20, and at most $0.60." with this beginning."""
    shots = len(plan["shots"])
    return f"{begin}: {shots} shot{'' if shots == 1 else 's'} in {plan['seconds']} seconds. {_cost(plan)}"


def _cost(plan: Mapping[str, Any]) -> str:
    price, most = plan["price_micros"], plan["most_micros"]
    if not most:
        return "It costs nothing."
    return f"It costs {dollars(price)}, and at most {dollars(most)}."


def with_plan(subject: CreateSubject, plan: Mapping[str, Any]) -> CreateSubject:
    """The create request with all that is about to be made."""
    subject["production_id"] = plan["production_id"]
    subject["plan_sha256"] = subject_digest(plan)
    subject["revision"] = plan["revision"]
    subject["headline"] = plan["headline"]
    subject["seconds"] = plan["seconds"]
    subject["lines"] = [
        PlannedLine(line_id=line["line_id"], speaker=line["speaker"], text=line["text"], **_part(line))
        for line in plan["lines"]
    ]
    subject["shots"] = [
        PlannedShot(shot_id=shot["shot_id"], what=shot["wanted"], seconds=shot["seconds"], **_part(shot))
        for shot in plan["shots"]
    ]
    subject["music"] = _part(plan["music"]) if plan["music"] else None
    subject["price_micros"] = plan["price_micros"]
    subject["most_micros"] = plan["most_micros"]
    subject["spent_micros"] = plan["spent_micros"]
    subject["notes"] = list(plan["notes"])
    subject["not_told"] = [ClaimNotTold(text=claim["text"], why=claim["why"]) for claim in plan["not_told"]]
    return subject


def _part(made: Mapping[str, Any]) -> PlannedPart:
    return PlannedPart(
        tool=made["tool"],
        price_micros=made["price_micros"],
        may_step_in=[StepIn(tool=one["tool"], price_micros=one["price_micros"]) for one in made["may_step_in"]],
        differs=list(made["differs"]),
    )


def was_allowed_before(before: Mapping[str, Any], now: CreateSubject, data: CycleData) -> bool:
    """Whether a yes that a person gave to `before` also covers this plan, so that they are not asked the same twice.

    It does when they would read the same words and shots, made by tools they have read of, for no more in all than they
    allowed. A video that was finished with that yes has used it up, unless making it again costs nothing.
    """
    if "production_id" not in before or before["production_id"] != now.get("production_id"):
        return False
    if now["most_micros"] and data.get("go_ahead_used"):
        return False
    if now["spent_micros"] + now["most_micros"] > before["spent_micros"] + before["most_micros"]:
        return False
    if any(_as_read(before, key) != _as_read(now, key) for key in ("lines", "shots")):
        return False
    if any(before[key] != now.get(key) for key in ("headline", "seconds", "not_told")):
        return False
    if not set(now["notes"]) <= set(before["notes"]) or (before["music"] is None) != (now["music"] is None):
        return False
    return all(_adds_nothing(old, new) for old, new in zip(_parts(before), _parts(now), strict=True))


def _as_read(subject: Mapping[str, Any], key: str) -> list[tuple[Any, ...]]:
    names = ("speaker", "text") if key == "lines" else ("what", "seconds")
    return [tuple(one[name] for name in names) for one in subject[key]]


def _parts(subject: Mapping[str, Any]) -> list[PlannedPart]:
    music: Iterable[PlannedPart] = [subject["music"]] if subject["music"] else []
    return [*subject["lines"], *subject["shots"], *music]


def _adds_nothing(before: PlannedPart, now: PlannedPart) -> bool:
    """Whether a part is made by a tool that was named for it, and differs from the wish in nothing new."""
    return _tools(now) <= _tools(before) and set(now["differs"]) <= set(before["differs"])


def _tools(part: PlannedPart) -> set[str | None]:
    return {part["tool"], *(one["tool"] for one in part["may_step_in"])}


def going_back(data: CycleData) -> dict[str, object]:
    """Forget the runs of a video that has changed, so that none of them is taken for the next one, and give back what
    they were. The files that they made stay with the video."""
    before: dict[str, object] = {}
    stored = cast(dict[str, Any], data)
    for key in ("plan_job_id", "creative_job_id", "video_sha256", "publish_approval_id"):
        if key in stored:
            before[key] = stored.pop(key)
    for key in ("video_revision", "stage_started_at", "held_reason"):
        stored.pop(key, None)
    # What was resumed was the video as it was.
    for stage in ("brief", "create_gate", "creative", "publish_gate"):
        data.get("attempts", {}).pop(stage, None)
    return before


def why_not_done(output: Mapping[str, Any], state: str) -> str | None:
    """Why a run did not end well, and what to do about it. None when it said nothing."""
    reason = str(output.get("denial_reason") or "").strip()
    if not reason:
        return None
    return f"{reason} {_CHANGING_HELPS if state == 'denied' else RESUMING_HELPS}"


@dataclass
class _Looked:
    progress_at: datetime | None
    looked_at: datetime
    still_for: timedelta = timedelta()


@dataclass
class Progress:
    """How long each run has shown no progress. Only this process remembers it, so a restart begins to count anew."""

    _runs: dict[str, _Looked] = field(default_factory=dict)

    def stands_still(self, job_id: str, progress_at: datetime | None, now: datetime) -> bool:
        before = self._runs.get(job_id)
        if before is None or before.progress_at != progress_at:
            self._runs[job_id] = _Looked(progress_at, now)
            return False
        before.still_for += min(max(now - before.looked_at, timedelta()), _ONE_LOOK)
        before.looked_at = now
        return before.still_for >= STILL_AT_MOST

    def forget(self, job_id: str) -> None:
        self._runs.pop(job_id, None)
