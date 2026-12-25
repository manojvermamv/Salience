"""What a person reads about the articles that research read, and about the claims it took from them."""

from datetime import datetime

from salience.api.dependencies import ResearchReading
from salience.base.payloads import ClaimProof, ClaimRecord

_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")

# What the reader's own reasons come to for a person who only wants to know whether the site was asked and said no. Any
# other reason counts as "could not be read"; each article's own reason is in the timeline's detail.
_NOT_ALLOWED = frozenset({
    "The page asks programs not to read it.",
    "The site did not say whether programs may read it.",
    "The site's rules for programs are too long to read.",
    "The site refused to show the page to a program.",
    "The page asked for a check that only a person can pass.",
})
_SUBSCRIBERS = frozenset({
    "The page shows the whole article only to subscribers.",
    "The page needs a login or a payment.",
})

PAID_FOR = "The page says that somebody paid for it, so nothing was taken from it."

NEVER_COMPARED = "This research did not compare its claims with other sources, so a person has to check them."
LEFT_OUT_AS_PARTLY_COMPARED = "Another article says something close to it that could not be compared."
LEFT_OUT_AS_UNDATED = "The date of its article is not known."
LEFT_OUT_AS_BLAMING = "It may say that someone did something wrong."
_TURNED_DOWN_BEFORE = "The only claims research found were turned down before, so there is nothing new to check."
_NO_CLAIMS = "so there were no claims to check."


def reading_lines(reading: ResearchReading) -> list[str]:
    """The timeline's lines about a research run: what was read and why not more, then the claims found in it."""
    turned_down = _turned_down(reading.already_turned_down)
    if not reading.has_judge:
        no_judge = "No program is set to compare claims with other sources, so a person has to check them."
        return [_joined(no_judge, turned_down)]
    read = _joined(
        _read(reading), _more(reading.not_considered), _as_sources(reading), _not_searched(reading.not_judged)
    )
    found = _found(reading)
    if not found:
        return [_joined(read, _turned_down(reading.already_turned_down, in_them=_them(reading)))]
    return [read, _joined(found, _not_all(reading.partly_compared), _too_many(reading.not_compared), turned_down)]


def no_claims_sentence(reading: ResearchReading) -> str | None:
    """Why a run found no claims, to hold its cycle with; None when what it read does not tell."""
    total = len(reading.articles)
    if not reading.has_judge:
        return _TURNED_DOWN_BEFORE if reading.already_turned_down else None
    if reading.read == 0:
        if not reading.from_pages:
            return f"Reading articles is turned off, and the feeds hold only headlines or short summaries, {_NO_CLAIMS}"
        if total == 1:
            return f"The one article about the topic could not be read, {_NO_CLAIMS}"
        return f"None of the {total} articles about the topic could be read, {_NO_CLAIMS}"
    if reading.not_judged == reading.read:
        return f"The articles were read, but the search for claims in them failed, {_NO_CLAIMS}"
    if reading.not_judged:
        some = "The search for claims failed in some of the articles, and the others gave no new ones"
        return f"{some}, {_NO_CLAIMS}"
    if reading.already_turned_down:
        return _TURNED_DOWN_BEFORE
    return f"No sentence in the articles that were read states a fact about the topic by itself, {_NO_CLAIMS}"


def sources_say(claim: ClaimRecord, now: datetime) -> str:
    """Who says the claim, what the other sources do to it, and that it blames somebody when it does."""
    careful = "It may say that someone did something wrong, so check it before you keep it."
    return _joined(_support(claim, now), careful if claim.get("blames") else "")


def _support(claim: ClaimRecord, now: datetime) -> str:
    who = _who(claim, now)
    label = claim["label"]
    undated = "The date of this article is not known." if is_undated(claim) else ""
    if label == "disputed":
        return "Sources disagree about this."
    if label == "confirmed":
        # A claim is only confirmed by a second source.
        sources = _spelled(max(2, claim["supporting"]))
        words = f"These words are from {who}." if who else ""
        return _joined(f"{sources} sources that do not copy each other say this.", words, undated)
    if label == "one_source":
        alone = "" if claim.get("compared", True) else "It could not be compared with the others."
        if claim.get("partly_compared"):
            alone = _not_compared([article["publisher"] for article in claim.get("not_compared_with", [])])
        return _joined(f"One source says this: {who}.", undated, alone)
    return _joined("This was not compared with other sources.", f"It is from {who}." if who else "")


def _not_compared(publishers: list[str]) -> str:
    names = [name for name in dict.fromkeys(publishers) if name]
    *others, last = names or [""]
    listed = f"{', '.join(others)} and {last}" if others else last
    articles = "Other articles" if others else "Another article"
    who, say = f", from {listed}," if listed else "", "say" if others else "says"
    return f"{articles}{who} {say} something close to this, and they could not be compared."


def left_out_sentence(count: int) -> str:
    """That claims were not put to anybody, because a source contradicts them; empty when there are none."""
    if not count:
        return ""
    were, them = ("was", "it") if count == 1 else ("were", "them")
    return f"{_spelled(count)} more {were} left out, because sources disagree about {them}."


def blaming_left_out_sentence(count: int) -> str:
    """That claims which may say somebody did something wrong were not put to the automated reviewer."""
    if count == 1:
        return "Left out one claim that may say someone did something wrong; only a person may keep it."
    return f"Left out {count} claims that may say someone did something wrong; only a person may keep those."


def partly_compared_left_out_sentence(count: int) -> str:
    """That claims were not put to the automated reviewer, because a contradiction may have been missed."""
    claims, them = ("one claim", "it") if count == 1 else (f"{count} claims", "them")
    return f"Left out {claims}, because another article says something close and could not be compared with {them}."


def undated_left_out_sentence(count: int) -> str:
    """That claims were not put to the automated reviewer, because nobody can tell whether they are still true."""
    claims, their = ("one claim", "its") if count == 1 else (f"{count} claims", "their")
    return f"Left out {claims}, because the date of {their} article is not known."


def is_undated(claim: ClaimProof) -> bool:
    """Whether nobody knows when the claim was said. One that was not checked goes to a person anyway."""
    return claim.get("label") in ("one_source", "confirmed") and _day(claim) is None


def _day(claim: ClaimProof) -> datetime | None:
    try:
        return datetime.fromisoformat(claim.get("published") or "")
    except ValueError:
        return None


def _read(reading: ResearchReading) -> str:
    total = len(reading.articles)
    if not reading.from_pages:
        enough = "was long enough" if reading.read == 1 else "were long enough"
        return (
            "Reading articles is turned off, so only the feeds' own texts were used. "
            f"{reading.read} of the {total} {enough}."
        )
    if total == 1 and reading.read:
        return "Read the one article about the topic."
    if total == 1:
        ((_, why),) = _reasons(reading)
        return f"The one article about the topic {why}."
    if reading.read == total:
        return f"Read all {total} articles about the topic."
    return f"Read {reading.read or 'none'} of the {total} articles about the topic. {_why_not(reading)}"


def _reasons(reading: ResearchReading) -> list[tuple[int, str]]:
    """How many articles were not read for each kind of reason, and the words for it."""
    unread = [article.reason for article in reading.articles if article.state == "not_read"]
    refused, paid = (sum(reason in kind for reason in unread) for kind in (_NOT_ALLOWED, _SUBSCRIBERS))
    paid_for = sum(reason == PAID_FOR for reason in unread)
    headlines = reading.headline_only
    kinds = [
        (refused, "did not allow it"),
        (paid, "is only for subscribers" if paid == 1 else "are only for subscribers"),
        (headlines, "gave only its headline" if headlines == 1 else "gave only their headlines"),
        (paid_for, "is paid promotion" if paid_for == 1 else "are paid promotion"),
        (len(unread) - refused - paid - paid_for, "could not be read"),
    ]
    return [(count, words) for count, words in kinds if count]


def _why_not(reading: ResearchReading) -> str:
    """Why articles were not read, with how many each: "Two did not allow it and one could not be read."."""
    *others, last = [f"{_small(count)} {words}" for count, words in _reasons(reading)]
    sentence = f"{', '.join(others)} and {last}" if others else last
    return f"{sentence[0].upper()}{sentence[1:]}."


def _more(not_considered: int) -> str:
    if not not_considered:
        return ""
    return f"{not_considered} more {'was' if not_considered == 1 else 'were'} not looked at."


def _as_sources(reading: ResearchReading) -> str:
    if not reading.copies:
        return ""
    sources = reading.read - reading.copies
    if sources == 1:
        return (
            f"The {reading.read} count as one source, because they copy each other or go back to the same report."
        )
    return (
        f"The {reading.read} count as {sources} sources, because some copy another or go back to the same report."
    )


def _not_searched(count: int) -> str:
    return f"{_spelled(count)} could not be searched for claims." if count else ""


def _found(reading: ResearchReading) -> str:
    """How many claims there are to use, and how many were left out; empty when none was found at all."""
    confirmed, alone, disputed = reading.confirmed, reading.one_source, reading.disputed
    where = _them(reading)
    usable = confirmed + alone
    if not usable:
        if not disputed:
            return ""
        if disputed == 1:
            return f"Found one claim in {where}, but sources disagree about it."
        return f"Found {disputed} claims in {where}, but sources disagree about each."
    if usable == 1:
        how = "confirmed by independent sources" if confirmed else "from one source only"
        found = f"Found one claim in {where}, {how}."
    elif not alone:
        found = f"Found {usable} claims in {where}, all confirmed by independent sources."
    elif not confirmed:
        found = f"Found {usable} claims in {where}, each from one source only."
    else:
        found = (
            f"Found {usable} claims in {where}: {confirmed} that independent sources confirm and {alone} from one "
            "source only."
        )
    return _joined(found, left_out_sentence(disputed))


def _them(reading: ResearchReading) -> str:
    return "it" if reading.read == 1 else "them"


def _not_all(count: int) -> str:
    if not count:
        return ""
    return f"For {_small(count)} of them another article says something close that could not be compared."


def _too_many(count: int) -> str:
    if not count:
        return ""
    return f"{count} more {'was' if count == 1 else 'were'} not looked at, because a video of this length needs no more."


def _turned_down(count: int, *, in_them: str = "") -> str:
    if not count:
        return ""
    claims = f" {'claim' if count == 1 else 'claims'} in {in_them}" if in_them else ""
    were, them = ("was", "it") if count == 1 else ("were", "them")
    return f"{_spelled(count)}{claims} {were} left out, because a person turned {them} down before."


def _who(claim: ClaimProof, now: datetime) -> str:
    """The publisher and the day; without what is not known."""
    name = claim["said_by"].rstrip(". ")
    day = _day(claim)
    if day is None:
        return name
    year = "" if day.year == now.year else f" {day.year}"
    return f"{name}, {day.day} {day:%B}{year}" if name else ""


def _spelled(count: int) -> str:
    """A number to begin a sentence with."""
    return _small(count).capitalize()


def _small(count: int) -> str:
    return _NUMBERS[count] if count < len(_NUMBERS) else str(count)


def _joined(*sentences: str) -> str:
    return " ".join(sentence for sentence in sentences if sentence)
