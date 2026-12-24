"""What a goal's next video tries, what it became, and what the results have shown.

A goal with places tries how a video opens and at what pace, as far as its owner left that open. A result counts only
for a video that turned out as it was chosen: a writer that cannot open with a question must not make questions look
bad, and neither must a person who changed the pace.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal, get_args

from salience.base.contracts import GoalSpec
from salience.base.policy import last_stage
from salience.base.videos import OPENS
from salience.posting.learning import Choice, Lesson, Opening, Tried, choose, learned
from salience.posting.records import KeptChoice, Tries
from salience.studio.production import Production, Take, VideoSettings, timeline
from salience.studio.writing import SCENE_FIRST_SECONDS

_PACE_STAYS = " The pace stays steady until then."  # the end of `choose`'s reason, which a goal with a pace has not
# Which openings a writer can be asked for. One that is not here can be asked for all of them. The writer's own card would
# be the right place to say this; there is no field for it yet. The Mac's tells claims in their own words and takes no wish.
_CAN_BE_ASKED_FOR: Mapping[str, tuple[Opening, ...]] = {"mac-writer": ()}
# What stands for the opening of videos about whose opening nothing was tried, so that their paces can be compared.
_ANY: Opening = "fact"
NOT_ASKED_FOR = "The writer here takes no wish for how a video opens, so this one opens as the writer begins it."
NOT_AS_CHOSEN = "{} It does not count for what is learned from the results."


def openings_of(writers: Iterable[str]) -> tuple[Opening, ...]:
    """The openings that every one of these writers can be asked for, since any of them may write the script."""
    known = [_CAN_BE_ASKED_FOR.get(writer, get_args(Opening)) for writer in writers]
    return tuple(one for one in get_args(Opening) if known and all(one in can for can in known))


def tries(spec: GoalSpec, can_open: Sequence[Opening]) -> Tries:
    """What the goal's next video tries; empty when nothing can be learned. A goal that fixed the opening tries nothing,
    as before. Where a video can be opened in one way only, or in none that can be asked for, only the pace is tried."""
    if not spec.places or last_stage(spec.mode) != "publication":
        return ()
    if spec.video is not None and spec.video.opening is not None:
        return ()
    about: list[Literal["opening", "pace"]] = []
    if len(can_open) > 1:
        about.append("opening")
    if not pace_is_fixed(spec):
        about.append("pace")
    return tuple(about)


def pace_is_fixed(spec: GoalSpec) -> bool:
    return spec.video is not None and "pace" in spec.video.model_fields_set


def chosen_settings(spec: GoalSpec, choice: KeptChoice | None, can_open: Sequence[Opening]) -> VideoSettings:
    """What the video is ordered with. A writer is never asked for an opening that it cannot give."""
    settings = spec.video or VideoSettings()
    if settings.opening is not None and settings.opening not in can_open:
        settings = settings.model_copy(update={"opening": None})
    if choice is None:
        return settings
    given = {"opening": choice.opening, "pace": choice.pace}
    return settings.model_copy(update={name: value for name, value in given.items() if value is not None})


def next_choice(
    history: Sequence[KeptChoice], number: int, *, about: Tries, can_open: Sequence[Opening]
) -> Choice:
    """The opening and the pace for the goal's video of this number, and why."""
    if "opening" not in about:
        return choose(_tried(history, about), number=number, can_open=(_ANY,))
    choice = choose(_tried(history, about), number=number, can_open=can_open)
    if "pace" in about:
        return choice
    # Such a goal learns about openings only, so nothing is said of its pace.
    if choice.pace == "steady":
        return choice.model_copy(update={"why": choice.why.removesuffix(_PACE_STAYS)})
    why = f"This video {OPENS[choice.opening]}, which has the best results so far."
    return Choice(opening=choice.opening, pace="steady", why=why)


def lessons(history: Sequence[KeptChoice], *, about: Tries, can_open: Sequence[Opening]) -> tuple[Lesson, ...]:
    said = learned(_tried(history, about), can_open if "opening" in about else (_ANY,))
    if "pace" in about:
        return said
    return tuple(
        Lesson(kind="pace", winner=None, says="The goal fixes the pace, so nothing is tried there.")
        if lesson.kind == "pace"
        else lesson
        for lesson in said
    )


def _tried(history: Sequence[KeptChoice], about: Tries) -> list[Tried]:
    """The videos that tried the same kind of thing. Another writer can have changed what can be tried since. A pace that
    the goal fixed is not counted, which for `learning` is the steady one."""
    return [
        Tried(
            number=one.number,
            opening=one.opening or _ANY,
            pace=one.pace or "steady",
            standing=one.standing,
            made_at=one.made_at,
            standing_at=one.standing_at,
        )
        for one in history
        if (one.opening is not None) == ("opening" in about)
    ]


def why_not_counted(choice: KeptChoice, video: Production, takes: Sequence[Take]) -> str | None:
    """Why this video says nothing about what was chosen for it, or None when it turned out so."""
    if choice.opening is not None and not opens_with(choice.opening, video, takes):
        return NOT_AS_CHOSEN.format(f"This video was meant to be one that {OPENS[choice.opening]}, and it does not.")
    if choice.pace is not None and video.settings.pace != choice.pace:
        return NOT_AS_CHOSEN.format("The pace of this video was changed after it was chosen.")
    return None


def opens_with(opening: Opening, video: Production, takes: Sequence[Take]) -> bool:
    """Whether the video really begins like this, by its own lines and times."""
    places = timeline(video, takes).lines
    if not places:
        return False
    begins = min(places, key=lambda place: place.start_ms)
    if begins.start_ms >= SCENE_FIRST_SECONDS * 1000:
        return opening == "scene"  # Whatever is said then, the video opened with the scene.
    first = next(line for line in video.lines if line.line_id == begins.line_id)
    if opening == "question":
        return first.text.rstrip().endswith("?")
    return opening == "fact" and bool(first.claim_ids) and not first.text.rstrip().endswith("?")
