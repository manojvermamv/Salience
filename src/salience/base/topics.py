"""What a channel's next post is about: where topics come from, and which one is next.

A headline or a question from outside is never repeated in our words: only its main words become a topic, with the
channel's field in front. What is chosen follows from the ideas and results that were there, so it can be told and asked
again.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from salience.base.ideas import LONGEST_IDEA, Source
from salience.research.blame import names_a_wrong
from salience.research.reserve_marks import SMALL_WORDS

NEWS_IS_OLD_AFTER = timedelta(days=7)
_MOST_WORDS, _FEWEST_WORDS = 5, 2
_ALIKE = 0.6  # the share of the shorter topic's words from which two topics are the same
_LOOKED_BACK = 30  # topics that are not taken up again
_TRY_SOMETHING_NEW_EVERY = 3
_AS_USUAL = 3.0  # how many posts "as usual" stand against the few that are known
_BEST_COUNTED = 3.0  # one post that ran away says no more than this
_LETTERS = 5  # that "record", "records" and "recording" share
_WORD = re.compile(r"[^\W_]+(?:['’.-][^\W_]+)*")
_SMALL = frozenset(word for listed in SMALL_WORDS.values() for word in listed.split()) | frozenset(
    "how why what when where who which does did can could will would should may might has have had was were been being "
    "new news says said after before over amid into more most than top best year years day days week month today "
    "video watch live update updates report reports here this that these those your you our its their his her inside "
    "another just soon made make making old everything anything something behind beyond sets set hits hit need know study "
    "finds found reveals revealed opens open really actually explained explainer things ways faqs answered".split()
)


@dataclass(frozen=True)
class Headline:
    title: str
    publisher: str


@dataclass(frozen=True)
class Found:
    """A topic that headlines or a question gave, and how many publishers or people it is from."""

    topic: str
    seen: int = 1


@dataclass(frozen=True)
class Candidate:
    idea_id: str
    topic: str
    source: Source
    seen: int
    added_at: datetime


@dataclass(frozen=True)
class Told:
    """What an earlier post was about, and how it did against the usual, once that is known."""

    topic: str
    standing: float | None = None


@dataclass(frozen=True)
class Pick:
    topic: str
    why: str
    idea_id: str | None = None
    is_owners: bool = True  # whether the words are the owner's own, so that they may be shown as a headline


def found_in(about: str, headlines: Sequence[Headline], language: str) -> list[Found]:
    """The topics of these headlines, those that most publishers write about first. Headlines about one thing are one."""
    told = [(one, _telling(one.title, about)) for one in headlines if not names_a_wrong(one.title, language)]
    shared = Counter(stem for _, words in told for stem in {_stem(word) for word in words})
    found: list[tuple[set[str], set[str], str]] = []  # its words, who writes about it, and the topic
    for headline, words in told:
        topic = _topic(about, words, shared)
        if topic is None:
            continue
        mine = about_words(topic, about)
        same = next((one for one in found if _alike(mine, one[0]) >= _ALIKE), None)
        if same is not None:
            same[1].add(headline.publisher.casefold())
        else:
            found.append((mine, {headline.publisher.casefold()}, topic))
    return [Found(topic, len(who)) for _, who, topic in sorted(found, key=lambda one: -len(one[1]))]


def asked_in(about: str, comment: str, language: str) -> Found | None:
    """The topic of a question that somebody wrote under a post, or None when it asks nothing that can be looked up."""
    asked = [part for part in re.findall(r"[^.!?\n]*\?", comment[:1000]) if len(part.split()) >= 3]
    if not asked or names_a_wrong(comment, language) or re.search(r"https?://|www\.", comment):
        return None
    topic = _topic(about, _telling(asked[0], about), Counter())
    return None if topic is None else Found(topic)


def choose(
    about: str, candidates: Sequence[Candidate], told: Sequence[Told], *, number: int, now: datetime
) -> Pick:
    """The topic for a channel's post of this number, and why. `told` is oldest first."""
    before = [(about_words(one.topic, about), one.standing) for one in told]
    recent = [words for words, _ in before[-_LOOKED_BACK:] if words]
    # What somebody asked for is made also when it is close to an earlier one: no fact is told twice in any case.
    owners = [one for one in candidates if one.source == "person"]
    if owners:
        first = min(owners, key=lambda one: (one.added_at, one.idea_id))
        return Pick(first.topic, "It was asked for, and what is asked for comes first.", first.idea_id)
    fresh = [one for one in candidates if not is_told(about_words(one.topic, about), recent)]
    fresh = [one for one in fresh if one.source == "question" or now - one.added_at <= NEWS_IS_OLD_AFTER]
    if not fresh:
        return Pick(about, "There is no idea that was not told yet, so it is about the field itself.")
    if number % _TRY_SOMETHING_NEW_EVERY == 0 and recent:
        one = min(fresh, key=lambda one: (_nearest(about_words(one.topic, about), recent), -one.seen, one.idea_id))
        why = f"It is the least like anything before. One choice in {_TRY_SOMETHING_NEW_EVERY} tries something new."
        return Pick(one.topic, f"{why} {_whose(one)}", one.idea_id, is_owners=False)
    expected = {one.idea_id: _expected(about_words(one.topic, about), before) for one in fresh}
    one = max(fresh, key=lambda one: (round(expected[one.idea_id][0], 2), one.seen, one.added_at, one.idea_id))
    value, count = expected[one.idea_id]
    if count:
        posts = "one post" if count == 1 else f"{count} posts"
        why = f"From {posts} about something like it, {value:.1f} times the usual is expected."
    else:
        why = "No result says yet what does well."
    return Pick(one.topic, f"{why} {_whose(one)}", one.idea_id, is_owners=False)


def is_told(words: set[str], before: Sequence[set[str]]) -> bool:
    return any(_alike(words, one) >= _ALIKE for one in before)


def about_words(topic: str, about: str) -> set[str]:
    """What tells a topic from others of its field."""
    return {_stem(word) for word in _telling(topic, about)}


def _expected(words: set[str], before: Sequence[tuple[set[str], float | None]]) -> tuple[float, int]:
    """How a post about this is likely to do, 1.0 being the usual, and from how many earlier ones that is. Posts count by
    how much they are alike, and against them stand a few that did as usual, so that one lucky post decides little."""
    weight, total, count = _AS_USUAL, _AS_USUAL, 0
    for other, standing in before:
        alike = _alike(words, other)
        if standing is not None and alike > 0:
            weight, total, count = weight + alike, total + alike * min(standing, _BEST_COUNTED), count + 1
    return total / weight, count


def _nearest(words: set[str], before: Sequence[set[str]]) -> float:
    return max((_alike(words, one) for one in before), default=0.0)


def _whose(one: Candidate) -> str:
    if one.source == "question":
        return "Somebody asked about it under a post." if one.seen == 1 else f"{one.seen} people asked about it."
    return "It was in the news." if one.seen == 1 else f"{one.seen} publishers write about it."


def _alike(ones: set[str], others: set[str]) -> float:
    least = min(len(ones), len(others))
    return len(ones & others) / least if least else 0.0


def _topic(about: str, words: Sequence[str], shared: Counter[str]) -> str | None:
    """The field and the words that say most, in their order. None when too few are left to tell anything."""
    ranked = sorted(
        range(len(words)), key=lambda at: (-shared[_stem(words[at])], not words[at][:1].isupper(), -len(words[at]), at)
    )
    chosen = [words[at] for at in sorted(ranked[:_MOST_WORDS])]
    topic = " ".join([about, *chosen])
    while len(topic) > LONGEST_IDEA and chosen:
        chosen.pop()
        topic = " ".join([about, *chosen])
    return topic if len(chosen) >= _FEWEST_WORDS else None


def _telling(text: str, about: str) -> list[str]:
    """The words of a text that say what it is about beside the field, each once."""
    known = {_stem(word) for word in _WORD.findall(_plain(about))}
    kept: dict[str, str] = {}
    for word in (re.sub(r"['’]s$", "", one) for one in _WORD.findall(_plain(text))):
        stem = _stem(word)
        says_not = re.search(r"n['’]t$", word) is not None  # "aren’t", "can’t"
        if len(word) > 2 and not says_not and word.casefold() not in _SMALL and not word[0].isdigit() and stem not in known:
            kept.setdefault(stem, word)
    return list(kept.values())


def _plain(text: str) -> str:
    """Without what follows a bar or dash at the end, which is the publisher's name, and without unseen letters."""
    text = re.sub(r"\s+[|–—-]\s+[^|–—-]{2,40}$", "", " ".join(unicodedata.normalize("NFC", text).split()))
    return "".join(letter for letter in text if unicodedata.category(letter)[0] != "C")


def _stem(word: str) -> str:
    return word.casefold()[:_LETTERS]
