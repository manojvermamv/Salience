"""What is written on a row for each thing that can become of it, and what the owner is told.

Nothing here asks or waits. Each function takes a row and gives it back as it now stands, with a notice when the owner
has something to know. `name` is the place's name in sentences.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from salience.posting import kinds
from salience.posting.checks import DAY, Obstacle
from salience.posting.contracts import Standing
from salience.posting.ledger import LATEST, Notice, Row, with_new_key
from salience.posting.loans import LONGEST_WAIT
from salience.posting.rules import SEEN_BY

Written = tuple[Row, Notice | None]

FIRST_WAITS = (5.0, 15.0, 60.0)  # seconds between looks that change nothing
EVERY = 300.0  # and from then on
SELDOM = 3600.0  # once the owner was asked to do it by hand
TRY_AGAIN_AFTER = (3600.0, 7200.0, 14400.0)
MEND_AFTER = (300.0, 900.0, 3600.0)  # between looks at a live post that lacks something, which a look may mend
MEND_EVERY = 6 * 3600.0
MEND_FOR = timedelta(days=1)
SLOW = timedelta(hours=6)
# About an hour of tries or looks. Nothing is given up after less, also when the system was off for days before.
MANY = 15
FAULTS = 3

NEW_TIME = "Give it a new time to send it."
SOME_PLACE = "the place it was sent to"
_CONTROL = {**dict.fromkeys(range(32)), ord("\t"): " ", ord("\n"): " "}


# --- Times


def next_time(now: datetime, looks: int, wait_seconds: float | None = None) -> datetime:
    """When to do something again. A place's own wish is followed up to a week, so no answer can lose a row."""
    if wait_seconds is None:
        wait_seconds = FIRST_WAITS[looks] if looks < len(FIRST_WAITS) else EVERY
    return now + timedelta(seconds=min(wait_seconds, LONGEST_WAIT))


def too_late(row: Row, at: datetime) -> bool:
    return row.send_at is not None and at > row.send_at + LATEST


def worn_out(row: Row, since: datetime, now: datetime) -> bool:
    """Whether it has been tried for a day, and often enough in it."""
    return row.looks >= MANY and now - since >= DAY


# --- Not sent


def refused(row: Row, reason: str, again: str = "later") -> Written:
    """`again` is `later` when asking for another try makes sense, as when the owner can mend the cause."""
    return replace(
        row, state="refused", reason=plain(reason), again="never" if again == "never" else "later", next_look_at=None
    ), None


def held(row: Row, reason: str) -> Written:
    return replace(row, state="planned", reason=reason, next_look_at=None), Notice("post_held", reason)


def held_as_late(row: Row, name: str) -> Written:
    return held(
        row, f"The planned time for {name} passed more than 2 hours ago, so the {row.post.called} was not sent. {NEW_TIME}"
    )


def checked_ahead(row: Row, now: datetime, send_at: datetime, obstacles: list[Obstacle]) -> Written:
    """An hour before its time: tell a problem while there is time to act. Nothing is decided yet."""
    told = [obstacle for obstacle in obstacles if obstacle.kind != "passing"] or obstacles
    row = replace(row, reason=" ".join(obstacle.sentence for obstacle in told) or None, looks=row.looks + 1)
    if row.reason is None:
        return replace(row, next_look_at=send_at), None
    if told[0].kind == "passing":
        # What it kept from being checked may still be found before the time.
        return replace(row, next_look_at=min(send_at, next_time(now, row.looks - 1, told[0].wait_seconds))), None
    return replace(row, next_look_at=send_at), Notice("post_problem", row.reason)


def obstructed(row: Row, name: str, now: datetime, obstacles: list[Obstacle]) -> Written:
    """The post is not sent now. `row` is `planned`, or `sending` when an earlier send may have got there."""
    final = " ".join(obstacle.sentence for obstacle in obstacles if obstacle.kind == "final")
    if final:
        return refused(row, final) if row.state == "planned" else owner_asked(row, name, now, final)
    # What the owner has to do comes first; the rest only takes time.
    first = next((obstacle for obstacle in obstacles if obstacle.kind == "setup"), obstacles[0])
    return waiting(row, name, now, first)


def waiting(row: Row, name: str, now: datetime, obstacle: Obstacle) -> Written:
    if row.state == "sending":
        return unanswered(row, name, now, obstacle.sentence, obstacle.wait_seconds)
    if row.send_at is None and worn_out(row, row.planned_at, now):
        return refused(row, f"{capital(name)} could not be used for a whole day. {obstacle.sentence}")
    at = next_time(now, row.looks, obstacle.wait_seconds)
    notice = Notice("post_waits", obstacle.sentence) if obstacle.kind == "setup" else None
    return _planned_again(replace(row, looks=row.looks + 1), obstacle.sentence, at, notice)


def tried_again(row: Row, name: str, now: datetime, standing: Standing) -> Written:
    """The place refused the post for now."""
    reason = plain(standing.reason or f"{name} refused the {row.post.called}.")
    if row.tries > len(TRY_AGAIN_AFTER):
        return refused(row, reason)
    if row.state == "delivered":
        # The place has a refused post for the old key, and the notes lead to it. The next try is a new post.
        row = replace(with_new_key(row), handle=None, address=None, who_can_see=None, delivered_at=None)
    wait = TRY_AGAIN_AFTER[max(row.tries, 1) - 1] if standing.wait_seconds is None else standing.wait_seconds
    return _planned_again(replace(row, looks=0), reason, next_time(now, 0, wait))


def _planned_again(row: Row, reason: str, at: datetime, notice: Notice | None = None) -> Written:
    if too_late(row, at):
        sentence = f"The next try would come more than 2 hours after the planned time, so the {row.post.called} was not sent."
        return held(row, f"{reason} {sentence} {NEW_TIME}")
    return replace(row, state="planned", reason=reason, next_look_at=at), notice


# --- Not known


def later(row: Row, now: datetime, reason: str | None, wait_seconds: float | None = None) -> Written:
    """Nothing is settled: the same state, and another look after a while."""
    at = next_time(now, row.looks, wait_seconds)
    return replace(row, reason=reason, looks=row.looks + 1, next_look_at=at), None


def unanswered(
    row: Row, name: str, now: datetime, sentence: str | None, wait_seconds: float | None = None
) -> Written:
    """Whether a cut-off send got there could not be asked."""
    if row.looks >= MANY:
        return owner_asked(row, name, now, sentence)
    return later(row, now, sentence, wait_seconds)


def owner_asked(
    row: Row, name: str, now: datetime, cause: str | None, could_be: tuple[str, ...] = ()
) -> Written:
    """Nobody can tell whether the post is there. The owner is told once, and nothing is sent meanwhile."""
    # Of a thread that is there in part it is known, and the cause says what to do.
    is_known = cause is not None and kinds.parts_there(row.post, row.notes) > 0
    parts = [
        plain(cause) if cause else None,
        None if is_known else f"It is not known whether the {row.post.called} is on {name}. Please look there and say whether it is.",
        f"It could be one of these: {', '.join(could_be)}" if could_be else None,
    ]
    reason = " ".join(part for part in parts if part)
    new = row.state != "unknown"
    looks = 0 if new else row.looks
    return (
        replace(row, state="unknown", reason=reason, looks=looks + 1, next_look_at=next_time(now, looks)),
        Notice("post_unknown", reason, could_be) if new else None,
    )


def faulty(row: Row, name: str, now: datetime) -> Written:
    """An error of our own came up while the row was worked on. The third in a row is told."""
    faults = row.faults + 1
    if row.state == "live":
        # It is there. All that can be missing is something that a look may mend.
        if faults >= FAULTS or row.next_look_at is None:
            return replace(row, faults=faults, next_look_at=None), _lacks(row)
        return replace(row, faults=faults, next_look_at=next_time(now, MANY)), None
    row = replace(row, faults=faults, next_look_at=next_time(now, MANY))
    if faults != FAULTS:
        return row, None
    begin = f"Something unexpected went wrong {FAULTS} times in a row"
    if row.state == "planned":
        sentence = f"{begin}, so the {row.post.called} was not sent to {name}."
        return refused(row, sentence)[0], Notice("post_fault", sentence)
    if row.state in ("sending", "delivered"):
        return owner_asked(row, name, now, f"{begin}.")
    if row.state == "removing":
        sentence = f"{begin} while the {row.post.called} was being taken down from {name}. Please look there."
        return replace(row, reason=sentence), Notice("post_not_taken_down", sentence)
    return row, None


# --- What the place says for certain


def recorded(row: Row, name: str, now: datetime, standing: Standing) -> Written:
    before, row = row, known(row, standing)
    if standing.state == "delivered" and standing.waits_for_owner:
        is_told = before.state == "delivered" and before.remark == row.remark
        return waits_for_owner(replace(row, not_yet_at=now), now, standing.wait_seconds, is_told=is_told)
    if standing.state == "delivered":
        return delivered(replace(row, not_yet_at=now), name, now, standing.wait_seconds)
    if standing.state == "live":
        return live(row, name, now, standing.wait_seconds)
    if standing.state == "removed":
        return replace(
            row, state="removed", reason=f"{name} says that the {row.post.called} was taken down.", next_look_at=None
        ), None
    if standing.again == "later" and row.state in ("sending", "delivered"):
        return tried_again(row, name, now, standing)
    return refused(row, standing.reason or f"{name} refused the {row.post.called}.", standing.again or "never")


def known(row: Row, standing: Standing) -> Row:
    """The row with what the place told beside the state. A handle or address that it leaves out stays as it was."""
    there = standing.state in ("delivered", "live")
    return replace(
        row,
        handle=standing.handle or row.handle,
        address=standing.address or row.address,
        who_can_see=standing.who_can_see or row.who_can_see,
        remark=(plain(standing.reason) if standing.reason else None) if there else row.remark,
    )


def waits_for_owner(row: Row, now: datetime, wait_seconds: float | None, *, is_told: bool) -> Written:
    """The place has it, and the owner has to publish it there. That can take them days, so it is never slow."""
    new = row.state != "delivered"
    looks = 0 if new else row.looks
    since = now if new or row.delivered_at is None else row.delivered_at
    row = replace(row, state="delivered", delivered_at=since, reason=row.remark, looks=looks + 1)
    row = replace(row, next_look_at=next_time(now, looks, wait_seconds))
    return row, None if is_told or row.remark is None else Notice("post_waits", row.remark)


def delivered(
    row: Row, name: str, now: datetime, wait_seconds: float | None, not_asked: str | None = None
) -> Written:
    new = row.state != "delivered"
    looks = 0 if new else row.looks
    since = now if new or row.delivered_at is None else row.delivered_at
    reason, notice = row.remark, None
    if now - since >= SLOW:
        slow = f"{capital(name)} has had the {row.post.called} for more than 6 hours and "
        reason = slow + (f"cannot be asked about it. {not_asked}" if not_asked else "is not done with it yet.")
        told = row.told is not None and row.told.startswith(slow)
        notice = None if told else Notice("post_slow", reason)
    at = next_time(now, looks, wait_seconds)
    if now - since < SLOW:
        at = min(at, since + SLOW)  # However long the place wants to take, the owner is told in time.
    row = replace(row, state="delivered", delivered_at=since, reason=reason, looks=looks + 1)
    return replace(row, next_look_at=at), notice


def live(row: Row, name: str, now: datetime, wait_seconds: float | None = None) -> Written:
    """There. What the place could not do yet is looked at for a day, because a look may mend it, and then told."""
    asked = row.post.who_can_see
    seen = None
    if row.who_can_see not in (None, asked):
        seen = (
            f"The {row.post.called} is on {name}, but {SEEN_BY[row.who_can_see or asked]} can see it. "
            f"It was meant for {SEEN_BY[asked]}."
        )
    reason = " ".join(part for part in (row.remark, seen) if part) or None
    notice = Notice("post_seen_by", seen) if seen and seen not in (row.reason or "") else None
    looks = 0 if row.state != "live" else row.looks
    since = row.live_at or now
    at = None
    if row.remark and now - since < MEND_FOR:
        wait = MEND_AFTER[looks] if looks < len(MEND_AFTER) else MEND_EVERY
        at = min(now + timedelta(seconds=wait), since + MEND_FOR)
        if wait_seconds is not None:
            at = max(at, next_time(now, 0, wait_seconds))
    elif row.remark:
        notice = notice or _lacks(row)
    row = replace(row, state="live", live_at=since, reason=reason, looks=looks + 1, next_look_at=at)
    return row, notice


def _lacks(row: Row) -> Notice | None:
    return Notice("post_remark", row.remark) if row.remark else None


# --- Taking down


def removed(row: Row, reason: str | None = None) -> Written:
    return replace(row, state="removed", reason=reason, looks=0, next_look_at=None), None


def not_taken_down_yet(
    row: Row, now: datetime, sentence: str, to_do: str | None, wait_seconds: float | None = None
) -> Written:
    """The place cannot be asked. The owner is told once: at once when it is up to them, else after about an hour."""
    if to_do is not None:
        sentence = f"{sentence} {to_do}, then the post can be taken down."
    elif row.looks >= MANY:
        sentence = (
            f"{sentence} The post could not be taken down yet. It is tried again; if it cannot wait, "
            "please take it down there."
        )
    tell = row.told is None and (to_do is not None or row.looks >= MANY)
    return later(row, now, sentence, wait_seconds)[0], Notice("post_not_taken_down", sentence) if tell else None


def still_there(row: Row, name: str, now: datetime, answer: Standing, after: Standing) -> Written:
    """The place was asked to take the post down, and a look after that did not find it gone."""
    if answer.state == "refused" and answer.again == "never":
        reason = plain(answer.reason or f"{name} would not take the {row.post.called} down.")
        notice = Notice("post_not_taken_down", reason)
        if after.state == "unknown":
            return later(row, now, reason, SELDOM)[0], notice
        said = recorded(replace(row, reason=None), name, now, after)[0]
        return replace(said, reason=said.reason if said.state == "refused" else reason), notice
    if row.looks >= MANY:
        reason = f"{name} agreed to take the {row.post.called} down, but it is still there. Please take it down there."
        return later(row, now, reason, SELDOM)[0], Notice("post_not_taken_down", reason)
    sentence = f"{name} was asked to take the {row.post.called} down, but it is still there. It is asked again."
    return later(row, now, sentence, answer.wait_seconds)


# --- Words


def plain(text: str) -> str:
    """A place's words without control characters, which a database may not take."""
    return text.translate(_CONTROL)


def capital(text: str) -> str:
    return text[:1].upper() + text[1:]
