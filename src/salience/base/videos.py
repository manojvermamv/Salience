"""The base's side of a video: how a goal orders one, and how a plan is put to whoever allows it.

The studio writes a plan, and a person or a rule says yes to what is made of it here. So what they are shown has to be
exactly what is made: the words, the shots, the tools and the most that all of it can cost.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

from pydantic import TypeAdapter

from salience.base.contracts import Cycle, Goal, GoalSpec, called, subject_digest
from salience.base.payloads import (
    ClaimNotTold,
    CreateSubject,
    CycleData,
    PendingChange,
    PlannedLine,
    PlannedPart,
    PlannedShot,
    StepIn,
)
from salience.shared.wording import dollars, of_a_text
from salience.studio.edit.editlist import Join
from salience.studio.production import (
    Captions,
    Change,
    ChangeRecord,
    Opening,
    Production,
    Shot,
    TextSettings,
    VideoSettings,
    captions_of,
)
from salience.studio.story import parts_of
from salience.told import Refused

NO_TOOLS_ANY_MORE = (
    "This installation has no tools to make videos any more. Set them up and start it again, and it goes on by "
    "itself. Or end it."
)
PLAN_LOST = (
    "The plan of this video cannot be read any more. Change the video to have it planned again, or end it."
)
STOOD_STILL = (
    "Nothing has moved on this video for 10 minutes, so it was asked to stop. "
    "Look whether the worker is running and has the video tools, then let it go on."
)
POSTING_NOT_CONNECTED = "Posting is not connected yet; the video is saved."
ALLOWED_BEFORE = "The plan is the one that was allowed before, so nobody is asked again."
TURNED_DOWN = "This video was just turned down, so it is not changed. Start a new one instead."
NOBODY_ANSWERS = (
    "The words of a line can only be confirmed where a person decides, and in this goal nobody does. Let a person "
    "decide on its videos, or change the line."
)
NOBODY_ACCEPTS = (
    "A finished video can only be taken as it is where a person decides, and in this goal nobody does. Let a person "
    "decide on its videos, or have a shot made again."
)
ACCEPTED_ALONE = "A finished video is taken as it is, so send that by itself, without another change."
NOT_THE_NEWEST = (
    "This is not the newest finished file of the video, or the video was changed after it was made. Look at the file "
    "that is there now."
)
PLANNED_AGAIN = "The video is planned again."
RESUMING_HELPS = "Let it go on to try again."
_CHANGING_HELPS = "Change the video, or let it go on to try again."

# What a run says of itself is written every 20 seconds, and it ends a step that hangs by itself. So a time that stands
# still for this long means that no worker is there.
STILL_AT_MOST = timedelta(minutes=10)
# A computer that slept has no look for hours, and the video no progress. So the time between two looks counts as no
# more than this.
_ONE_LOOK = timedelta(minutes=1)


def about(spec: GoalSpec, sentence: str) -> str:
    """One of the base's own sentences about a video, as it is said where a goal makes texts: see `of_a_text`."""
    return sentence if spec.text is None else of_a_text(sentence)


def changed_by(who: str, spec: GoalSpec) -> str:
    """Why a video is planned again after a change. An agent's own name stays as it is."""
    return f"{called(who)} {about(spec, 'changed the video, so it is planned again.')}"


def production_id_of(cycle_id: str) -> str:
    """The same each time, so a cycle whose save was lost does not order a second video."""
    return str(uuid5(NAMESPACE_URL, f"base-video:{cycle_id}"))


def ordered(
    goal: Goal,
    cycle: Cycle,
    *,
    brief_id: str,
    budget_id: str | None,
    settings: VideoSettings | None = None,
    text: TextSettings | None = None,
    leave_out: tuple[str, ...] = (),
) -> Production:
    """The video that a cycle orders, with nothing written yet. `settings` are the goal's, with what was chosen for this
    video. With `text` it is a text."""
    spec, plan = goal.spec, cycle.data.get("plan")
    if spec.video_intent is None:
        raise Refused("only a goal with a video intent orders a video")
    return Production(
        production_id=production_id_of(cycle.cycle_id),
        workspace_id=spec.workspace_id,
        content_program_id=spec.content_program_id,
        brief_id=brief_id,
        cycle_id=cycle.cycle_id,
        budget_id=budget_id,
        settings=settings or spec.video or VideoSettings(),
        text=text,
        leave_out=leave_out,
        # An outside headline gave the words of some topics, and those are never shown. Then it is about the field.
        topic=plan["about"] if plan is not None and not plan["is_owners"] else spec.niche,
        intent=spec.video_intent,
        **(parts_of(spec.story) if spec.story is not None else {}),
    )


def plan_of(output: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The plan of a video or a text in the output of a planning run, or None when there is none that can be read."""
    plan = output.get("plan")
    if not isinstance(plan, dict) or plan.get("contract_version") not in ("VideoPlan@v1", "TextPlan@v1"):
        return None
    return plan


def notes_of(output: Mapping[str, Any]) -> list[str]:
    """What whoever says yes to a finished video has to know of it, as sentences."""
    notes = output.get("notes")
    return [str(note) for note in notes] if isinstance(notes, list) else []


def plan_sentence(plan: Mapping[str, Any], begin: str) -> str:
    """"The video is planned: 2 shots in 12 seconds. It costs $0.20, and at most $0.60." with this beginning."""
    shots = len(plan["shots"])
    return f"{begin}: {shots} shot{'' if shots == 1 else 's'} in {plan.get('lasts', plan['seconds'])} seconds. {_cost(plan)}"


def _cost(plan: Mapping[str, Any]) -> str:
    price, most = plan["price_micros"], plan["most_micros"]
    if not most:
        return "It costs nothing."
    return f"It costs {dollars(price)}, and at most {dollars(most)}."


# What a video's own data says without a word about how it turns out. All else counts, also what is added one day.
_NOT_THE_RESULT: dict[str, Any] = {
    "leave_out": True,  # it decides which lines are written, and they count
    "revision": True,
    "doing": True,
    "progress_at": True,
    "credits": True,
    "music": {"chosen"},
    "lines": {"__all__": {"chosen"}},
    "shots": {"__all__": {"chosen", "locked"}},
}
# What a video does by its opening, to end a sentence.
OPENS: dict[Opening, str] = {
    "question": "opens with a question",
    "fact": "opens with a fact",
    "scene": "goes straight into the scene",
}
_JOINS: dict[Join, str] = {
    "cut": "",
    "crossfade": "a crossfade",
    "dip": "a dip to black",
    "slide": "a slide",
    "wipe": "a wipe",
    "zoom": "a zoom",
}
_CAPTIONS: dict[Captions, str] = {
    "words": "In the captions the word that is spoken is lit.",
    "pop": "The captions show a few large words at a time, and the word that is spoken is lit.",
}
_SHAPES = {"9:16": "upright, 9 by 16", "16:9": "wide, 16 by 9", "1:1": "square", "4:5": "upright, 4 by 5"}


def wishes_sha256(video: Production) -> str:
    """The same for two videos only when all that decides how they turn out is the same."""
    wishes = video.model_dump(mode="json", exclude=_NOT_THE_RESULT)
    for shot in wishes["shots"]:
        if shot["scene"] is None:
            del shot["scene"]  # so that a yes from before there were scenes still counts
    # So that a yes from before captions could follow each word, or before there was a full sound, still counts.
    for name, as_before in (("captions", "lines"), ("titles", "still"), ("sound", "plain")):
        if wishes["settings"][name] == as_before:
            del wishes["settings"][name]
    if wishes["text"] is None:
        del wishes["text"]  # and one from before there were texts
    return subject_digest(wishes)


def _how(video: Production) -> list[str]:
    """What holds for the whole video, as a person reads it."""
    settings = video.settings
    style = video.intent.visual_style.replace("_", " ")
    told = [
        f"Shape: {_SHAPES[settings.aspect]}.",
        f"Look: {settings.look.rstrip('.') or 'nothing special was asked for'}.",
        f"Style: {style}.",
        f"Pace: {settings.pace}.",
        *([_CAPTIONS[kind]] if (kind := captions_of(video)) in _CAPTIONS else []),
        *(["The headline comes and goes with a movement."] if settings.titles == "moving" else []),
        *([f"It {OPENS[settings.opening]}."] if settings.opening is not None else []),
        *(f"The narrator's voice: {voice}." for voice in settings.voices.values()),
        f"How it is spoken: {settings.voice_manner.rstrip('.') or 'as the voice speaks by itself'}.",
    ]
    for person in settings.cast:
        pictures = len(person.pictures)
        after = f" It has {pictures} picture{'' if pictures == 1 else 's'}." if pictures else ""
        told.append(f"{person.name}: {person.looks.rstrip('.')}.{after}")
        told += [f"{person.name}'s voice: {voice}." for voice in person.voices.values()]
    music = [settings.music, *([video.music.mood] if video.music and video.music.mood else [])]
    told.append(f"Music: {', '.join(music)}.")
    if settings.sound == "full":
        told.append(
            "Voices are made clearer, a quiet room lies under the whole video, and a slide, a wipe, a zoom and a moving "
            "headline are softly heard."
        )
    if video.music is not None and video.music.search:
        told.append(f"Music is searched for with: {', '.join(video.music.search)}.")
    return told


def _how_shown(video: Production, shot: Shot) -> list[str]:
    """What is wished of one shot beside what must be seen."""
    names = {person.character_id: person.name for person in video.settings.cast}
    camera = [word.replace("_", " ") for word in (shot.camera.framing, shot.camera.move) if word]
    join = _JOINS[shot.join]
    return [
        *([f"Camera: {', '.join(camera)}."] if camera else []),
        *([f"In it: {', '.join(names[one] for one in shot.characters)}."] if shot.characters else []),
        *([f"It follows the shot before with {join}."] if join else []),
        *([f"Drawn as a scene in space: {shot.scene.scene}."] if shot.scene is not None else []),
        *([f"Asked for: {shot.note.rstrip('.')}."] if shot.note else []),
        *([f"Searched for with: {', '.join(shot.search)}."] if shot.search else []),
    ]


def with_plan(subject: CreateSubject, plan: Mapping[str, Any], video: Production) -> CreateSubject:
    """The create request with all that is about to be made."""
    subject["production_id"] = plan["production_id"]
    subject["plan_sha256"] = subject_digest(plan)
    subject["revision"] = plan["revision"]
    subject["wishes_sha256"] = wishes_sha256(video)
    subject["headline"] = plan["headline"]
    subject["how"] = _how(video)
    how = {shot.shot_id: _how_shown(video, shot) for shot in video.shots}
    subject["seconds"] = plan["seconds"]
    subject["lines"] = [
        PlannedLine(line_id=line["line_id"], speaker=line["speaker"], text=line["text"], **_part(line))
        for line in plan["lines"]
    ]
    subject["shots"] = [
        PlannedShot(
            shot_id=shot["shot_id"],
            what=shot["wanted"],
            seconds=shot["seconds"],
            how=how.get(shot["shot_id"], []),
            **_part(shot),
        )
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
        is_made=made.get("kept_take_id") is not None,
    )


def was_allowed_before(before: Mapping[str, Any], now: CreateSubject, data: CycleData) -> bool:
    """Whether a yes that a person gave to `before` also covers this plan, so that they are not asked the same twice.

    It does when all that decides how the video turns out is the same, and the tools were named to them, for no more in
    all than they allowed. A video that was finished with that yes has used it up, unless making it again costs nothing.
    """
    if "production_id" not in before or before["production_id"] != now.get("production_id"):
        return False
    if now["most_micros"] and data.get("go_ahead_used"):
        return False
    if now["spent_micros"] + now["most_micros"] > before["spent_micros"] + before["most_micros"]:
        return False
    if before.get("wishes_sha256") != now.get("wishes_sha256") or before["headline"] != now["headline"]:
        return False
    if before["not_told"] != now["not_told"] or not set(now["notes"]) <= set(before["notes"]):
        return False
    old, new = _parts(before), _parts(now)
    return old.keys() == new.keys() and all(_adds_nothing(old[name], new[name]) for name in new)


def _parts(subject: Mapping[str, Any]) -> dict[str, PlannedPart]:
    lines = {f"line {line['line_id']}": line for line in subject["lines"]}
    shots = {f"shot {shot['shot_id']}": shot for shot in subject["shots"]}
    return {**lines, **shots, **({"music": subject["music"]} if subject["music"] else {})}


def _adds_nothing(before: PlannedPart, now: PlannedPart) -> bool:
    """Whether a part is made by a tool that was named for it, and differs from the wish in nothing new. One that is
    there already is not made any more."""
    return now["is_made"] or _tools(now) <= _tools(before) and set(now["differs"]) <= set(before["differs"])


def _tools(part: PlannedPart) -> set[str | None]:
    return {part["tool"], *(one["tool"] for one in part["may_step_in"])}


def going_back(data: CycleData) -> dict[str, object]:
    """Forget the runs of a video that has changed, so that none of them is taken for the next one, and give back what
    they were. The files that they made stay with the video."""
    before: dict[str, object] = {}
    stored = cast(dict[str, Any], data)
    for key in ("plan_job_id", "creative_job_id", "video_sha256", "picture_sha256", "publish_approval_id", "post_ids"):
        if key in stored:
            before[key] = stored.pop(key)
    for key in (
        "video_revision", "run_key", "stage_started_at", "held_reason", "post_from", "posts_again", "posts_hold", "words"
    ):
        stored.pop(key, None)
    # What was resumed was the video as it was.
    for stage in ("brief", "create_gate", "creative", "publish_gate"):
        data.get("attempts", {}).pop(stage, None)
    return before


_CHANGES: TypeAdapter[list[Change]] = TypeAdapter(list[Change])


def to_be_changed(
    expected_revision: int, changes: Sequence[Change], changed_by: str, *, approval_id: str | None, state_before: str
) -> PendingChange:
    return PendingChange(
        expected_revision=expected_revision,
        changes=[change.model_dump(mode="json") for change in changes],
        changed_by=changed_by,
        approval_id=approval_id,
        state_before=state_before,
    )


def changes_in(pending: PendingChange) -> list[Change]:
    return _CHANGES.validate_python(pending["changes"])


def is_the_same(pending: PendingChange, other: PendingChange) -> bool:
    """Whether two orders ask for the same change of the same revision."""
    return (
        pending["expected_revision"] == other["expected_revision"]
        and pending["changes"] == other["changes"]
        and pending["changed_by"] == other["changed_by"]
    )


def is_made(pending: PendingChange, records: Sequence[ChangeRecord]) -> bool:
    """Whether the video has this very change already: its records, right after the revision that was expected."""
    first = pending["expected_revision"] + 1
    wanted = [(first + at, change, pending["changed_by"]) for at, change in enumerate(changes_in(pending))]
    made = [(one.revision, one.change, one.changed_by) for one in records if one.revision >= first]
    return bool(wanted) and made[: len(wanted)] == wanted


def why_not_done(output: Mapping[str, Any], state: str, spec: GoalSpec) -> str | None:
    """Why a run did not end well, and what to do about it. None when it said nothing."""
    reason = str(output.get("denial_reason") or "").strip()
    if not reason:
        return None
    return f"{reason} {about(spec, _CHANGING_HELPS if state == 'denied' else RESUMING_HELPS)}"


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
