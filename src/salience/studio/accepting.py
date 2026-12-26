"""A person takes a finished video as it is, when only the eye did not find all that was wished for in it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from salience.creative.production_plan import build_video_production_plan
from salience.studio.bench import Step
from salience.studio.contracts import Check
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import (
    AcceptVideo,
    ChangeRecord,
    ConfirmCharacters,
    ConfirmWords,
    LockShot,
    Production,
    Render,
    SettleUnknown,
)

MAKE_AGAIN = " Have it made again, and another clip is looked for."
TAKEN = "taken_as_it_is"  # the name of the finding that tells of it
HOW_TO_ACCEPT = (
    "If you want it as it is, look at it first: “content base video save VIDEO --to FILE.mp4 --anyway”. Then take it: "
    "“content base video accept VIDEO --reason \"...\"”."
)
# Required of every video, whatever its goal says.
ALWAYS = ("plays", "exact_length", "nobody_is_harmed", "shots_show_it")
FIRST_PICTURE = "first_picture"  # the name of the finding whether a video begins with something to see
# What a person can see for themselves as well as any eye. Never harm, nor anything else that was measured or heard.
_FOR_A_PERSON = frozenset(
    ("shots_show_it", "actions_in_order", "action_coverage", "is_filmed", "no_foreign_lettering", "same_characters")
    + (FIRST_PICTURE,)
)
_TOLD_IF_TAKEN = ("shots_show_it", "actions_in_order", "same_characters")
_THE_REST_OF_CONTINUITY = ("clean_joins", "not_black")  # beside whether everyone looks the same
# None of these changes anything in the file.
_CHANGES_NOTHING = (AcceptVideo, SettleUnknown, ConfirmCharacters, ConfirmWords, LockShot)


def required(video: Production) -> tuple[str, ...]:
    """What the goal requires, by the same rule as for every other video of the base."""
    plan = build_video_production_plan(
        brief_id=video.brief_id,
        brief_version=1,
        target_profile_key="studio",
        target_profile_version=1,
        intent=video.intent,
    )
    return plan.review_requirements


def in_the_way(video: Production, checks: Iterable[Check]) -> list[Check]:
    """What keeps a video from being called ready. What nobody checked does too, but for its first picture: files from
    before that was looked at are as ready as they were, and where nobody could tell, whoever says yes is told."""
    found = {check.name: check for check in checks}
    needed = [told(found, name) for name in (*ALWAYS, *required(video))]
    needed += [found[FIRST_PICTURE]] if FIRST_PICTURE in found and found[FIRST_PICTURE].status == "fail" else []
    return [
        check
        for check in needed
        if check.status != "pass" and not (TAKEN in found and _is_for_a_person(check.name, found))
    ]


def _is_for_a_person(name: str, found: Mapping[str, Check]) -> bool:
    if name == "continuity":
        return all(told(found, part).status == "pass" for part in _THE_REST_OF_CONTINUITY)
    return name in _FOR_A_PERSON


def told(found: Mapping[str, Check], name: str) -> Check:
    nothing = Check(name=name, status="not_checked", says="Not everything in it was checked.", by="studio")
    return found.get(name) or nothing


def can_be_accepted(video: Production, checks: Iterable[Check]) -> bool:
    return why_not_acceptable(video, checks) is None


def why_not_acceptable(video: Production, checks: Iterable[Check]) -> str | None:
    """Why a person cannot take a finished video as it is, as a sentence, or None when they can."""
    checks = list(checks)
    wrong = in_the_way(video, checks)
    if not wrong:
        return "This video passed its checks, so there is nothing to take on yourself."
    failed = [check for check in checks if check.status == "fail"]
    found = {check.name: check for check in checks}
    others = dict.fromkeys(one.says for one in (*wrong, *failed) if not _is_for_a_person(one.name, found))
    if others:
        return f"Only what the eye did not find can be taken as it is, and this is something else: {' '.join(others)}"
    return None


def what_was_taken(checks: Iterable[Check]) -> str | None:
    """What the eye had found in a finished video that a person took all the same, and that they did. None when nobody
    had to."""
    found = {check.name: check for check in checks}
    if TAKEN not in found:
        return None
    not_seen = [found[name] for name in (*_TOLD_IF_TAKEN, FIRST_PICTURE) if name in found]
    says = [check.says.removesuffix(MAKE_AGAIN) for check in not_seen if check.status != "pass"]
    return " ".join((*says, found[TAKEN].says))


def is_as_it_was(revision: int, changes: Iterable[ChangeRecord]) -> bool:
    """Whether nothing that is in a file was changed by a person since this revision."""
    return all(isinstance(one.change, _CHANGES_NOTHING) for one in changes if one.revision > revision)


def _accepted_in(renders: Sequence[Render], changes: Sequence[ChangeRecord]) -> tuple[Render, ChangeRecord] | None:
    """The file that a person took last, and who took it. Not once a person changed the video, before or after that,
    even when the same file comes out: what was wished for is another thing then."""
    record = next((one for one in reversed(changes) if isinstance(one.change, AcceptVideo)), None)
    if record is None:
        return None
    assert isinstance(record.change, AcceptVideo)
    sha256 = record.change.file_sha256
    render = next((one for one in reversed(renders) if one.file_sha256 == sha256 and one.checks), None)
    if render is None or not is_as_it_was(min(render.revision, record.revision), changes):
        return None
    return render, record


async def accepted(step: Step) -> tuple[Render, ChangeRecord] | None:
    """The finished file that a person took as it is, with its findings, or None. Only where a person decides."""
    if not step.a_person_decides:
        return None
    changes = await step.store.changes(step.production_id)
    found = _accepted_in(await step.store.renders(step.production_id), changes)
    if found is None:
        return None
    checks = [check for check in found[0].checks if check.name != TAKEN]
    return found if can_be_accepted(await step.store.get(step.production_id), checks) else None


def as_taken(render: Render, record: ChangeRecord) -> tuple[Check, ...]:
    """The findings of the file as they were, and that a person took it all the same."""
    assert isinstance(record.change, AcceptVideo)
    says = f"A person looked at this file and took it as it is: “{record.change.reason}”"
    by = record.changed_by[:120] or "a person"
    taken = Check(name=TAKEN, status="not_checked", says=cut_to_a_sentence(says), by=by)
    return (*(check for check in render.checks if check.name != TAKEN), taken)
