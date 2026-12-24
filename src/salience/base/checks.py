"""The reviewer `checks`: a yes that rests on checks which really ran, or the reason why there is none.

The judges of topic, claims and pictures have said by now what they saw. Here plain code decides from the record of
that, and says what the yes rests on. Nothing here asks a model, and nothing here can pay or let anything leave this
computer: such a step is always for a person, or for what the owner allowed ahead of time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from salience.base import going_out, spending
from salience.base.contracts import Gate, Goal
from salience.base.holds import Hold
from salience.base.payloads import Subject, is_about_posts, subject_claims
from salience.base.timetable import dollars
from salience.studio.inspect import why_not_ready
from salience.studio.production import Production, Render

BY_CHECKS = "checks"
LOOK_AGAIN = "Resume the cycle to have it looked at again."
NOT_COMPARED = "No program has compared these claims with other sources, so a person has to check them."
NOT_KNOWN = "Nothing has checked this step, so a person decides."
NO_FILE = "The finished file that would go out is not the one that was checked, or it is not known any more."
_RIGHTS = "rights_known"


@dataclass(frozen=True)
class Results:
    """What ran before the gate, as it was recorded. None or False is what did not run."""

    were_compared: bool = False  # the claims, with other sources
    plan: Mapping[str, Any] | None = None  # what planning the video came to
    video: Production | None = None
    render: Render | None = None  # the finished file that would go out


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
    basis = ["Each claim has the exact words of an article that is about the topic."]
    if confirmed:
        basis.append(f"{_claims(confirmed)} by more than one source that did not copy the other.")
    if confirmed < len(claims):
        basis.append(f"{len(claims) - confirmed} from one source only, which the video names.")
    return Passed("No source that was compared contradicts any of the claims.", tuple(basis))


def _claims(count: int) -> str:
    return "One claim is reported" if count == 1 else f"{count} claims are reported"


def _create(goal: Goal, subject: Subject, results: Results, may_go_ahead: bool) -> Verdict:
    plan = results.plan
    if plan is None:
        if goal.spec.max_cycle_spend_micros > 0:
            return AskPerson("What this step will cost cannot be known before it is done, so a person decides.")
        return Passed("This step costs nothing.", ("It writes a script from the checked claims, and makes no video.",))
    most, price = spending.most_micros(plan), int(plan["price_micros"])
    if most > 0 and not may_go_ahead:
        return AskPerson(spending.ONLY_A_PERSON)
    parts = [*plan["lines"], *plan["shots"]]
    if not parts or any(part["tool"] is None for part in parts):
        return _no("The plan of this video has a part that no tool can make.")
    if most == 0 and any(part["price_micros"] for part in parts):
        return _no("The plan of this video names a tool that costs money, and says that it costs nothing.")
    left = max(0, goal.spec.max_cycle_spend_micros - int(plan["spent_micros"]))
    if price > left:
        return _no(f"One take of everything would cost {dollars(price)}, but only {dollars(left)} is left.")
    costs = (
        "Every tool in it is free."
        if most == 0
        else f"One take of everything costs {dollars(price)}, and {dollars(left)} is left for this video."
    )
    basis = ("The words and shots passed the checks that a plan has to pass.", costs)
    return Passed("The video can be made as it is planned.", basis)


def _publish(subject: Subject, results: Results, may_go_ahead: bool) -> Verdict:
    video, render = results.video, results.render
    if video is None:
        return AskPerson(NOT_KNOWN)
    if is_about_posts(subject) and going_out.outside(subject) and not may_go_ahead:
        return AskPerson(going_out.ONLY_A_PERSON)
    if render is None or render.file_sha256 != subject.get("video_sha256"):
        return _no(NO_FILE)
    why_not = why_not_ready(video, render.checks)
    if why_not is not None:
        return _no(why_not)
    found = {check.name: check for check in render.checks}
    rights = found.get(_RIGHTS)
    if rights is None or rights.status != "pass":
        return _no(rights.says if rights is not None else "It is not known whether everything in it may be used.")
    passed = [check.says for check in render.checks if check.status == "pass"]
    basis = (f"{len(passed)} checks of this very file passed.", rights.says)
    where = ("Every place can take it as it is.",) if is_about_posts(subject) else ()
    return Passed("The finished video passed every check that it has to pass.", (*basis, *where))
