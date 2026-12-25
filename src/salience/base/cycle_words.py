"""What is said of a cycle wherever it is told: in its timeline, in the status, on the page and in answers of the API."""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from salience.base import going_out, spending
from salience.base.contracts import Approval, Event, Gate, Stage

GOAL_STOPPED_SENTENCE = "The goal was stopped, so this stopped too."
REPLIES_NOT_DROPPED = "Replies to comments could not be dropped, so one that had a yes may still be sent."
STEP_WORDS: dict[Stage, str] = {
    "research": "research",
    "brief": "brief",
    "creative": "creative",
    "publication": "publishing",
}
WAITING_SENTENCES: dict[Gate, str] = {
    "evidence": "Waiting for a person to check the research claims.",
    "create": "Waiting for a person to allow the video to be made.",
    "publish": "Waiting for a person to allow publishing.",
}
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def plain_sentence(prefix: str, reason: Any) -> str:
    """Build a summary from outside text; ids in that text are replaced so summaries never carry them."""
    text = _UUID.sub("a record", str(reason or "")).strip().rstrip(".").strip()
    return f"{prefix}: {text}." if text else f"{prefix}."


def refusal_sentence(prefix: str, reason: str) -> str:
    """A refusal that is already a sentence (capitalised, ending in ".", "!" or "?") as it stands; a fragment
    after `prefix`.

    Ids are replaced either way, so summaries never carry them.
    """
    text = _UUID.sub("a record", reason).strip()
    if text[:1].isupper() and text.endswith((".", "!", "?")):
        return text
    return plain_sentence(prefix, text)


def without_ids(sentence: str) -> str:
    return _UUID.sub("a record", sentence)


def waiting_sentence(approval: Approval) -> str:
    """What a cycle waits for while a person has this request."""
    goes_out = going_out.waits_for_a_person(approval.subject)
    if goes_out is not None:
        return goes_out
    most = spending.most_micros(approval.subject) if approval.gate == "create" else 0
    return spending.waits_for_money(most) if most > 0 else WAITING_SENTENCES[approval.gate]


def replies_being_sent(count: int) -> str:
    """What a stop came too late for; empty when there is nothing."""
    if not count:
        return ""
    what = "One reply to a comment was" if count == 1 else f"{count} replies to comments were"
    return f"{what} being sent at that moment and may appear. It is not tried again."


def shown_advice(said: Mapping[str, Any]) -> dict[str, Any]:
    return {name: said[name] for name in ("by", "action", "reason")}


def advice_on(approval_id: str, events: Sequence[Event]) -> list[dict[str, Any]]:
    """What agents said of a request, the last word of each, in the order in which they said it."""
    last: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.kind == "advised" and event.detail.get("approval_id") == approval_id:
            last.pop(event.detail["by"], None)
            last[event.detail["by"]] = {**shown_advice(event.detail), "at": event.at.isoformat()}
    return list(last.values())
