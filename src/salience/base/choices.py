"""What a goal's next video tries, what it became, and what the results have shown.

A goal with places tries how a video opens and at what pace, as far as its owner left that open. A result counts only
for a video that turned out as it was chosen: a writer that cannot open with a question must not make questions look
bad, and neither must a person who changed the pace.
"""

from __future__ import annotations

from collections.abc import Sequence

from salience.base.contracts import GoalSpec
from salience.base.policy import last_stage
from salience.base.videos import OPENS
from salience.posting.learning import Choice, Lesson, Opening, Tried, choose, learned
from salience.posting.records import KeptChoice
from salience.studio.production import Production, Take, VideoSettings, timeline
from salience.studio.writing import SCENE_FIRST_SECONDS

_PACE_STAYS = " The pace stays steady until then."  # the end of `choose`'s reason, which a goal with a pace has not
NOT_AS_CHOSEN = "{} It does not count for what is learned from the results."


def tries_something(spec: GoalSpec) -> bool:
    """Whether results are to be expected and the opening was left open. The opening comes first, so a goal that fixed
    it has nothing to compare."""
    fixed = spec.video is not None and spec.video.opening is not None
    return bool(spec.places) and last_stage(spec.mode) == "publication" and not fixed


def pace_is_fixed(spec: GoalSpec) -> bool:
    return spec.video is not None and "pace" in spec.video.model_fields_set


def chosen_settings(spec: GoalSpec, choice: KeptChoice | None) -> VideoSettings:
    settings = spec.video or VideoSettings()
    if choice is None:
        return settings
    new = {"opening": choice.opening} | ({} if choice.pace is None else {"pace": choice.pace})
    return settings.model_copy(update=new)


def next_choice(history: Sequence[KeptChoice], number: int, *, fixed_pace: bool) -> Choice:
    """The opening and the pace for the goal's video of this number, and why."""
    tried = _tried(history)
    choice = choose(tried, number=number)
    if not fixed_pace:
        return choice
    # Such a goal learns about openings only, so nothing is said of its pace.
    if choice.pace == "steady":
        return choice.model_copy(update={"why": choice.why.removesuffix(_PACE_STAYS)})
    why = f"This video {OPENS[choice.opening]}, which has the best results so far."
    return Choice(opening=choice.opening, pace="steady", why=why)


def lessons(history: Sequence[KeptChoice], *, fixed_pace: bool) -> tuple[Lesson, ...]:
    said = learned(_tried(history))
    if not fixed_pace:
        return said
    return tuple(
        Lesson(kind="pace", winner=None, says="The goal fixes the pace, so nothing is tried there.")
        if lesson.kind == "pace"
        else lesson
        for lesson in said
    )


def _tried(history: Sequence[KeptChoice]) -> list[Tried]:
    """A pace that the goal fixed is not counted, which for `learning` is the steady one."""
    return [
        Tried(
            number=one.number,
            opening=one.opening,
            pace=one.pace or "steady",
            standing=one.standing,
            made_at=one.made_at,
            standing_at=one.standing_at,
        )
        for one in history
    ]


def why_not_counted(choice: KeptChoice, video: Production, takes: Sequence[Take]) -> str | None:
    """Why this video says nothing about what was chosen for it, or None when it turned out so."""
    if not opens_with(choice.opening, video, takes):
        return NOT_AS_CHOSEN.format(f"This video was meant to be one that {OPENS[choice.opening]}, and it does not.")
    if choice.pace is not None and video.settings.pace != choice.pace:
        return NOT_AS_CHOSEN.format("The pace of this video was changed after it was chosen.")
    return None


def opens_with(opening: Opening, video: Production, takes: Sequence[Take]) -> bool:
    """Whether the video really begins like this, by its own lines and times."""
    first = next(iter(video.lines), None)
    if opening == "question":
        return first is not None and first.text.rstrip().endswith("?")
    if opening == "fact":
        return first is not None and bool(first.claim_ids) and not first.text.rstrip().endswith("?")
    places = timeline(video, takes).lines
    return bool(places) and min(place.start_ms for place in places) >= SCENE_FIRST_SECONDS * 1000
