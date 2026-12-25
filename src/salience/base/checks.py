"""The reviewer `checks`: a yes that rests on checks which really ran, or the reason why there is none.

The judges of topic, claims and pictures have said by now what they saw. Here plain code decides from the record of
that, and says what the yes rests on. Nothing here asks a model, and nothing here can pay or let anything leave this
computer: such a step is always for a person, or for what the owner allowed ahead of time.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from salience.base import going_out, spending
from salience.base.contracts import Gate, Goal
from salience.base.holds import Hold
from salience.base.payloads import Subject, is_about_posts, is_about_words, nobody_checked, subject_claims
from salience.base.timetable import dollars
from salience.studio.accepting import what_was_taken
from salience.studio.inspect import why_not_ready
from salience.studio.production import NOBODY_IS_HARMED, Production, Render, Take, shot_part

BY_CHECKS = "checks"
LOOK_AGAIN = "Let it go on to have it looked at again."
NOT_COMPARED = "No program has compared these claims with other sources, so a person has to check them."
NOT_KNOWN = "Nothing has checked this step, so a person decides."
NOBODY_CHECKED = "Nobody has checked whether what these words say is true, so a person decides."
NO_FILE = "The finished file that would go out is not the one that was checked, or it is not known any more."
_RIGHTS = "rights_known"
_A_PERSONS_WORD = "a_persons_word"  # the studio's finding for a clip in doubt that a person took


@dataclass(frozen=True)
class Results:
    """What ran before the gate, as it was recorded. None or False is what did not run."""

    were_compared: bool = False  # the claims, with other sources
    plan: Mapping[str, Any] | None = None  # what planning the video came to
    video: Production | None = None
    render: Render | None = None  # the finished file that would go out
    takes: tuple[Take, ...] = ()  # everything that was ever tried for the video


@dataclass(frozen=True)
class Passed:
    says: str
    basis: tuple[str, ...]  # one sentence for each check that the yes rests on

    @property
    def reason(self) -> str:
        return " ".join((self.says, *self.basis))


@dataclass(frozen=True)
class Failed:
    """A check says no. The cycle is held, so that nothing finished is lost; only a person's no ends it."""

    hold: Hold


@dataclass(frozen=True)
class AskPerson:
    says: str


Verdict = Passed | Failed | AskPerson


def look(gate: Gate, goal: Goal, subject: Subject, results: Results, *, may_go_ahead: bool = False) -> Verdict:
    """Whether everything that a yes at this gate needs was checked and passed.

    `may_go_ahead`: somebody else says whether this may pay or go outside, so only the checks are asked for.
    """
    if gate == "evidence":
        return _evidence(subject, results)
    if gate == "create":
        return _create(goal, subject, results, may_go_ahead)
    return _publish(subject, results, may_go_ahead)


def _no(sentence: str) -> Failed:
    return Failed(Hold("needs_owner", f"{sentence} {LOOK_AGAIN}"))


def _evidence(subject: Subject, results: Results) -> Verdict:
    claims = subject_claims(subject)
    if not claims:
        return AskPerson(NOT_KNOWN)
    if not results.were_compared or any(claim.get("label", "not_checked") == "not_checked" for claim in claims):
        return AskPerson(NOT_COMPARED)
    if any(
        claim["supporting"] < 1 or claim["contradicting"] or claim.get("label") == "disputed" or not claim.get("quote")
        for claim in claims
    ):
        return _no("A claim has no source with its words, or a source contradicts it.")
    confirmed = sum(claim.get("label") == "confirmed" for claim in claims)
    basis = ["Each claim has the exact words of an article that the topic check took to be about the topic."]
    if confirmed:
        basis.append(f"{_claims(confirmed)} by more than one source that did not copy the other.")
    if confirmed < len(claims):
        basis.append(f"{len(claims) - confirmed} from one source only, which is named with what it says.")
    return Passed("No source that was compared contradicts any of the claims.", tuple(basis))


def _claims(count: int) -> str:
    return "One claim is reported" if count == 1 else f"{count} claims are reported"


def _create(goal: Goal, subject: Subject, results: Results, may_go_ahead: bool) -> Verdict:
    plan = results.plan
    if plan is None:
        dear = spending.most_micros(subject)
        if dear > 0 and not may_go_ahead:
            return AskPerson(spending.ONLY_A_PERSON)
        if dear > 0:
            known = "What it will cost is not known before it is done."
            return Passed("This step stays within its money.", (known, f"It cannot cost more than {dollars(dear)}."))
        return Passed("This step costs nothing.", ("It writes a script from the checked claims, and makes no video.",))
    most, price = spending.most_micros(plan), int(plan["price_micros"])
    if most > 0 and not may_go_ahead:
        return AskPerson(spending.ONLY_A_PERSON)
    parts = [*plan["lines"], *plan["shots"]]
    if not parts or any(part["tool"] is None for part in parts):
        return _no("The plan of this video has a part that no tool can make.")
    if most == 0 and any(part["price_micros"] for part in parts):
        return _no("The plan of this video names a tool that costs money, and says that it costs nothing.")
    dear_ones = [one for part in (*parts, plan.get("music") or {}) for one in part.get("may_step_in", ()) if one["price_micros"]]
    if most == 0 and goal.spec.max_cycle_spend_micros > 0 and dear_ones:
        return AskPerson("A tool that costs money may step in, and nothing is left to pay it with, so a person decides.")
    left = max(0, goal.spec.max_cycle_spend_micros - int(plan["spent_micros"]))
    if price > left:
        return _no(f"One take of everything would cost {dollars(price)}, but only {dollars(left)} is left.")
    costs = (
        "It can cost nothing now."
        if most == 0
        else f"One take of everything costs {dollars(price)}, and {dollars(left)} is left for this video."
    )
    basis = ("The words and shots passed the checks that a plan has to pass.", costs)
    return Passed("The video can be made as it is planned.", basis)


def _publish(subject: Subject, results: Results, may_go_ahead: bool) -> Verdict:
    if nobody_checked(subject):
        return AskPerson(NOBODY_CHECKED)
    video, render = results.video, results.render
    if video is None:
        return AskPerson(NOT_KNOWN)
    if is_about_posts(subject) and going_out.outside(subject) and not may_go_ahead:
        return AskPerson(going_out.ONLY_A_PERSON)
    if is_about_words(subject):
        return _text(video, results.plan)
    if render is None or render.file_sha256 != subject.get("video_sha256"):
        return _no(NO_FILE)
    why_not = why_not_ready(video, render.checks)
    if why_not is not None:
        return _no(why_not)
    found = {check.name: check for check in render.checks}
    rights = found.get(_RIGHTS)
    if rights is None or rights.status != "pass":
        return _no(rights.says if rights is not None else "It is not known whether everything in it may be used.")
    # Whoever took a file as it is said yes to the file, and not to where it goes.
    for_a_person = [what_was_taken(render.checks), _harm(video, render, results.takes)]
    if any(for_a_person):
        return AskPerson(" ".join(filter(None, for_a_person)))
    passed = [check.says for check in render.checks if check.status == "pass"]
    basis = (f"{len(passed)} checks of this very file passed.", rights.says)
    where = ("Every place can take it as it is.",) if is_about_posts(subject) else ()
    return Passed("The finished video passed every check that it has to pass.", (*basis, *where))


def _text(video: Production, plan: Mapping[str, Any] | None) -> Verdict:
    """The words are those of the plan, whose every line was checked before it was one. Whether what they rest on still
    stands is asked before every gate."""
    checked = [(line["line_id"], line["text"], tuple(line["claim_ids"])) for line in plan["lines"]] if plan else []
    if not checked or checked != [(line.line_id, line.text, line.claim_ids) for line in video.lines]:
        return _no("The words that would go out are not the ones that were checked.")
    facts = len({claim_id for line in video.lines for claim_id in line.claim_ids})
    lines = "Its one line rests" if len(checked) == 1 else f"Its {len(checked)} lines rest"
    basis = f"{lines} on {'one checked fact' if facts == 1 else f'{facts} checked facts'}."
    return Passed("Each line passed the check against the facts it rests on, or a person answers for it.", (basis,))


def _harm(video: Production, render: Render, takes: Sequence[Take]) -> str | None:
    """What a person has to look at before the video goes anywhere, also to a page on this computer: harm that was seen in
    the film of a clip, and harm that could not be ruled out, in whatever part of it. None when there is neither.

    The clip itself passed, or a person chose it, so the file counts as ready. Harm can be found later, in another part
    of the same film. This goes by the findings of the takes, since the notes of a finished video are only words.
    """
    word = next((check for check in render.checks if check.name == _A_PERSONS_WORD), None)
    if word is not None:
        return word.says
    known = {take.take_id: take for take in takes}
    for number, shot in enumerate(video.shots, 1):
        take_id = render.takes.get(shot_part(shot.shot_id))
        if take_id is None:
            continue
        used = known.get(take_id)
        # A take that broke before anybody looked at it says nothing.
        found = {_harm_in(one) for one in takes if used is not None and _is_same_film(used, one)} - {None}
        if "fail" in found:
            return f"Harm was seen in the film that shot {number} is from. Look at the shot again before you say yes."
        if used is None or _harm_in(used) != "pass" or found != {"pass"}:
            return f"It could not be ruled out that someone is hurt in shot {number}. Look at it before you say yes."
    return None


def _harm_in(take: Take) -> str | None:
    return next((check.status for check in take.checks if check.name == NOBODY_IS_HARMED), None)


def _is_same_film(take: Take, other: Take) -> bool:
    if take.source is not None and other.source is not None and take.source.item == other.source.item:
        return True
    return other.file_sha256 is not None and other.file_sha256 == take.file_sha256
