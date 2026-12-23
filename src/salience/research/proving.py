"""Takes claims out of articles that were really read, and says how well other sources bear each one out.

A claim is one of an article's own sentences: a judge only points at it, and its words are looked for in the text
again. Only a source that is independent of the claim's own can confirm it, and one that contradicts it is enough to
dispute it.

Nothing is stored here, so a run that is stopped leaves nothing behind. What there was no time for, or what a judge
could not tell, is said and never taken for support.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from salience.research import proof
from salience.research.articles import Article, believable_date, feed_article, publisher_address
from salience.research.blame import blames_someone
from salience.research.claim_judge import ClaimJudge, ClaimJudgeUnavailable, ClaimVerdict
from salience.research.claim_words import words_of
from salience.research.copies import groups, word_copies
from salience.research.origins import registered_labels
from salience.research.relevance import RelevanceTopic
from salience.research.site_name import accuses, plain_address, site_address

logger = logging.getLogger(__name__)

# `confirmed`: a second source that is independent of the first reports it too, which does not make it true. `disputed`:
# a source says the opposite.
ClaimLabel = Literal["confirmed", "one_source", "disputed"]

_MOST_ARTICLES = 8
_MOST_SENTENCES = 40
_MOST_PICKED = 3
_MOST_CLAIMS = 12
_MOST_PASSAGES = 8
# Of the words that contradict a claim. As much as the judge's own program is ever shown at once.
_LONGEST_WORDS = 1_200
# A passage that shares less of a claim's main words is about something else, and asking costs time that a closer one
# needs. Of 78 passages written to support a claim in their own words, 77 share this much.
_FEWEST_SHARED_WORDS = 2
_LEAST_SHARE = 0.25
# From here on a passage probably says the same thing, or the opposite.
_CLOSE = 0.5

# All of it fits into the step's 6 minutes, with time left to store what was found.
_SECONDS = 320
_READING_SECONDS = 60
# How much of what is left after reading may go into picking. Comparing is what makes a claim more than one source's.
_SHARE_FOR_PICKING = 0.5
# Kept free for every claim, to ask whether it blames somebody: without an answer it counts as if it did.
_BLAME_SECONDS = 6

_NO_TIME = "There was no time left to read it."
_BROKE = "The page could not be read."
_NO_PUBLISHER = "The link does not say who published the article, so nothing was taken from it."

_NO_DATE = datetime.min.replace(tzinfo=UTC)
_ORDER: dict[ClaimLabel, int] = {"confirmed": 0, "one_source": 1, "disputed": 2}
# What a source as a whole does to a claim, when its passages differ.
_WEIGHT: dict[ClaimVerdict, int] = {"contradicts": 0, "supports": 1, "neither": 2, "unchecked": 3}


class ReadsArticles(Protocol):
    """`ArticleReader`, or anything else that reads an article or says why it did not."""

    async def read(self, address: str, *, title: str, feed_text: str) -> Article: ...


@dataclass(frozen=True)
class FoundSource:
    """A source about the topic, as a feed or a search gave it."""

    address: str
    title: str
    feed_text: str
    # As the feed says it; None when it does not.
    published_at: datetime | None


@dataclass(frozen=True)
class SourceVerdict:
    """What one source says of a claim."""

    # Its place in `Proven.articles`. Of several that are one source, the one whose words decided.
    article: int
    verdict: ClaimVerdict
    # The words that contradict the claim, so that a person can judge the judge; empty for any other verdict.
    words: str = ""


@dataclass(frozen=True)
class ProvenClaim:
    # The quote with plain spaces, for a person to read.
    text: str
    # The words exactly as they stand in the article.
    quote: str
    label: ClaimLabel
    # Where the words were taken from: a place in `Proven.articles`.
    article: int
    # The claim's own source first, then every independent one that says something close to it.
    sources: tuple[SourceVerdict, ...]
    judge_id: str
    # Whether it may say that somebody did something wrong; also true when nobody could tell. Judges take a charge or
    # hearsay for the deed too often, so no judge's word confirms such a claim, and only a person may keep it. A
    # disputed claim is offered to nobody, so nobody is asked about it.
    blames: bool = False
    # Whether a passage that is close to the claim got no verdict, for whatever reason. It may have contradicted the
    # claim, so such a claim is never confirmed. Never true for a disputed one, where nothing can have been missed.
    partly_compared: bool = False


@dataclass(frozen=True)
class Proven:
    # The articles about the topic that were asked for, the most recent first.
    articles: tuple[Article, ...]
    # For each article, which of the sources that were found it is.
    found: tuple[int, ...]
    # How many of the articles that were read only repeat another, or go back to the same origin.
    copies: int
    # How many more there were than are read in one run.
    not_considered: int
    # How many articles were read but not searched for claims, because the judge could not, or there was no time.
    not_judged: int
    # How many claims a person had turned down were met again. Nobody is asked about them.
    already_turned_down: int
    # How many claims were found beyond the most that are compared in one run.
    not_compared: int
    # The best supported first, then the most recent.
    claims: tuple[ProvenClaim, ...]


@dataclass(frozen=True)
class _Candidate:
    text: str
    quote: str
    article: int
    judge_id: str


@dataclass(frozen=True)
class _Passage:
    text: str
    article: int
    # How many of the claim's main words it has.
    shared: int
    is_close: bool
    # False for one from an article that is taken for the claim's own source: it can contradict, but not support.
    is_independent: bool


async def prove(
    topic: RelevanceTopic,
    found: Sequence[FoundSource],
    *,
    judge: ClaimJudge,
    reader: ReadsArticles | None,
    turned_down: AbstractSet[str] = frozenset(),
    seconds: float = _SECONDS,
) -> Proven:
    """The claims that the sources hold, each with what the other sources say of it.

    Without a `reader` no page is asked for, and only what the feeds hold is used. `turned_down` are the claims a person
    does not want, as `words_of` gives them.
    """
    found = [_with_believable_date(source) for source in found]
    clock = asyncio.get_running_loop().time
    ends = clock() + seconds
    chosen, not_considered = _most_recent(found)
    articles = await asyncio.gather(*(_read(found[place], reader) for place in chosen))
    read = [place for place, article in enumerate(articles) if article.state == "read"]
    # Away from the event loop, as all work whose length a page decides.
    numbers = await asyncio.to_thread(groups, [articles[place] for place in read])
    group = dict(zip(read, numbers, strict=True))
    twins = await asyncio.to_thread(_same_site_or_words, articles, read)

    candidates: list[_Candidate] = []
    known: set[str] = set()
    met: set[str] = set()
    not_judged = 0
    picking_ends = clock() + (ends - clock()) * _SHARE_FOR_PICKING
    for place in read:
        offered, unwanted = await asyncio.to_thread(_offered, articles[place].text, topic.language, turned_down)
        met |= unwanted
        picked = await _picked(judge, topic, offered, picking_ends - clock())
        if picked is None:
            not_judged += 1
            continue
        judge_id, sentences = picked
        for sentence in sentences:
            words, where = words_of(sentence), proof.find(sentence, articles[place].text)
            if where is not None and words not in known:
                known.add(words)
                quote = articles[place].text[slice(*where)]
                candidates.append(_Candidate(" ".join(quote.split()), quote, place, judge_id))

    passages = [await asyncio.to_thread(_passages, candidate, articles, group, twins) for candidate in candidates]
    # Those that others probably speak of are compared first, since there may not be time for all.
    pairs = zip(candidates, passages, strict=True)
    ranked = sorted(pairs, key=lambda pair: -_likely_support(pair[0], pair[1], group))[:_MOST_CLAIMS]
    claims = []
    for later, (candidate, near) in zip(range(len(ranked) - 1, -1, -1), ranked, strict=True):
        kept_free = later * _BLAME_SECONDS
        seconds = ends - clock() - kept_free - _BLAME_SECONDS
        claim = await _compared(judge, candidate, near, group, seconds)
        if claim.label != "disputed" and (
            # Who says it is said with it, and an address can blame somebody as well as a claim.
            accuses(articles[claim.article].publisher)
            or await _blames(judge, claim.text, topic.language, ends - clock() - kept_free)
        ):
            claim = replace(claim, blames=True, label="one_source")
        claims.append(claim)
    return Proven(
        articles=tuple(articles),
        found=tuple(chosen),
        copies=len(read) - len(set(numbers)),
        not_considered=not_considered,
        not_judged=not_judged,
        already_turned_down=len(met),
        not_compared=max(0, len(candidates) - _MOST_CLAIMS),
        claims=tuple(sorted(claims, key=lambda claim: (_ORDER[claim.label], claim.article))),
    )


def _with_believable_date(source: FoundSource) -> FoundSource:
    """A feed can say anything, and a date that is still to come would always be read first."""
    if source.published_at is None:
        return source
    return replace(source, published_at=believable_date(source.published_at.isoformat(), datetime.now(UTC)))


def _most_recent(found: Sequence[FoundSource]) -> tuple[list[int], int]:
    """The places of the sources to read, and how many are left. One found twice, by a feed and a search, is one."""
    # A stable sort: those without a date come last, in the order they were given.
    order = sorted(range(len(found)), key=lambda place: found[place].published_at or _NO_DATE, reverse=True)
    first = {publisher_address(found[place].address) or found[place].address: place for place in reversed(order)}
    different = [place for place in order if place in first.values()]
    return different[:_MOST_ARTICLES], max(0, len(different) - _MOST_ARTICLES)


async def _read(source: FoundSource, reader: ReadsArticles | None) -> Article:
    try:
        async with asyncio.timeout(_READING_SECONDS):
            if reader is None:
                article = await asyncio.to_thread(
                    feed_article, source.address, title=source.title, feed_text=source.feed_text
                )
            else:
                article = await reader.read(source.address, title=source.title, feed_text=source.feed_text)
    except TimeoutError:
        return _not_read(source, _NO_TIME)
    except Exception as fault:
        # The kind only: a fault's own words can hold the page's text.
        logger.warning("an article could not be read: %s", type(fault).__name__)
        return _not_read(source, _BROKE)
    if article.state == "read" and not article.publisher:
        # A claim must say who says it, and nobody can tell whether such a source is independent.
        return replace(article, state="headline_only", text="", sha256="", reason=_NO_PUBLISHER)
    return replace(article, published_at=article.published_at or source.published_at)


def _not_read(source: FoundSource, reason: str) -> Article:
    address = publisher_address(source.address)
    return Article(
        address=plain_address(address or source.address),
        title=source.title,
        publisher=site_address(address or ""),
        published_at=None,
        state="not_read",
        text="",
        sha256="",
        reason=reason,
        credit="",
    )


def _offered(text: str, language: str, turned_down: AbstractSet[str]) -> tuple[list[tuple[str, bool]], set[str]]:
    """What to show the judge, in the article's order, and which claims that were turned down the article holds.

    True marks a sentence that can be a claim. The one before it is shown too when it cannot, so that the judge sees
    what a sentence belongs to: "It is false, she said."
    """
    shown: list[tuple[str, bool]] = []
    unwanted: set[str] = set()
    before: str | None = None
    for sentence in proof.sentences(text):
        words = words_of(sentence)
        if words in turned_down:
            unwanted.add(words)
            before = None
        elif proof.stands_alone(sentence, language):
            shown += [(before, False)] if before is not None else []
            shown.append((sentence, True))
            before = None
        else:
            before = sentence
    return shown[:_MOST_SENTENCES], unwanted


async def _picked(
    judge: ClaimJudge, topic: RelevanceTopic, offered: Sequence[tuple[str, bool]], seconds: float
) -> tuple[str, list[str]] | None:
    """The judge's name and the sentences it pointed at; None when it did not judge the article."""
    if not offered:
        return "", []
    if seconds <= 0:
        return None
    try:
        async with asyncio.timeout(seconds):
            picked = await judge.pick(topic, [sentence for sentence, _ in offered])
        chosen = [offered[number - 1] for number in picked.numbers[:_MOST_PICKED] if number > 0]
    except TimeoutError:
        return None
    except Exception as fault:
        _log("could not search an article for claims", fault)
        return None
    return picked.judge_id, [sentence for sentence, can_be_claim in chosen if can_be_claim]


def _same_site_or_words(articles: Sequence[Article], read: Sequence[int]) -> frozenset[tuple[int, int]]:
    """The pairs of articles that are one by more than a name: pages of one site, and copies by their words."""
    sites = {place: registered_labels(site_address(articles[place].address)) for place in read}
    copies = {(read[one], read[two]) for one, two in word_copies([articles[place] for place in read])}
    pairs = {(one, two) for one in read for two in read if one < two and sites[one] == sites[two]} | copies
    return frozenset(pairs | {(two, one) for one, two in pairs})


def _passages(
    candidate: _Candidate, articles: Sequence[Article], group: dict[int, int], twins: AbstractSet[tuple[int, int]]
) -> list[_Passage]:
    """What the other articles say that is close to the claim, in the order to ask: the closest passage of every article,
    then more, and the closest first each time. So a short time costs what matters least.

    Articles that are taken for the claim's own source are there too. That can be a mistake, or made up to hide what one
    of them says. A copy can have the one sentence that was turned round, so its closest passage is asked about, unless
    it is the claim itself.
    """
    wanted = proof.main_words(candidate.text)
    # A claim of few main words can share no more than it has.
    needed = max(min(_FEWEST_SHARED_WORDS, len(wanted)), len(wanted) * _LEAST_SHARE)
    near: dict[str, _Passage] = {}
    own = group[candidate.article]
    # Independent ones first: of the same words in two articles, these can support the claim.
    for place, number in sorted(group.items(), key=lambda item: item[1] == own):
        if place == candidate.article:
            continue
        texts = proof.closest(candidate.text, articles[place].text)
        if number == own and (candidate.article, place) in twins:
            texts = tuple(text for text in texts[:1] if words_of(text) != words_of(candidate.text))
        for text in texts:
            shared = len(proof.main_words(text) & wanted)
            if shared >= needed:
                is_close = shared >= len(wanted) * _CLOSE
                near.setdefault(text, _Passage(text, place, shared, is_close, number != own))
    asked: set[int] = set()
    first: list[_Passage] = []
    more: list[_Passage] = []
    for passage in sorted(near.values(), key=lambda passage: -passage.shared):
        (more if passage.article in asked else first).append(passage)
        asked.add(passage.article)
    return first + more


def _likely_support(candidate: _Candidate, near: Sequence[_Passage], group: dict[int, int]) -> float:
    """How much the other sources seem to speak of the claim, before anybody judged what they say of it."""
    words = max(1, len(proof.main_words(candidate.text)))
    # The closest passage of each source stands first.
    best: dict[int, float] = {}
    for passage in near:
        if passage.is_independent:
            best.setdefault(group[passage.article], passage.shared / words)
    return sum(share for share in best.values() if share >= _CLOSE)


async def _compared(
    judge: ClaimJudge, candidate: _Candidate, near: Sequence[_Passage], group: dict[int, int], seconds: float
) -> ProvenClaim:
    """The claim with what each other source says of it, and the label that follows."""
    shown, beyond = near[:_MOST_PASSAGES], near[_MOST_PASSAGES:]
    verdicts = await _verdicts(judge, candidate.text, [passage.text for passage in shown], seconds)
    unanswered = [passage for passage, verdict in zip(shown, verdicts, strict=True) if verdict == "unchecked"]
    is_partly = any(passage.is_close for passage in (*unanswered, *beyond))
    by_source: dict[int, SourceVerdict] = {}
    for passage, verdict in zip(shown, verdicts, strict=True):
        number = group[passage.article]
        if not passage.is_independent and verdict != "contradicts":
            continue
        if number not in by_source or _WEIGHT[verdict] < _WEIGHT[by_source[number].verdict]:
            words = _shortened(passage.text) if verdict == "contradicts" else ""
            by_source[number] = SourceVerdict(passage.article, verdict, words)
    others = sorted(by_source.values(), key=lambda source: source.article)
    said = {source.verdict for source in others}
    label: ClaimLabel = "one_source"
    if "contradicts" in said:
        label = "disputed"
    elif "supports" in said and not is_partly:
        label = "confirmed"
    return ProvenClaim(
        text=candidate.text,
        quote=candidate.quote,
        label=label,
        article=candidate.article,
        sources=(SourceVerdict(candidate.article, "supports"), *others),
        judge_id=candidate.judge_id,
        partly_compared=is_partly and label != "disputed",
    )


def _shortened(words: str) -> str:
    """The words, or their beginning with a mark that shows the cut: after a whole sentence if there is one."""
    if len(words) <= _LONGEST_WORDS:
        return words
    beginning = words[: _LONGEST_WORDS - 2]
    kept = ""
    for sentence in proof.sentences(beginning):
        end = beginning.find(sentence, len(kept)) + len(sentence)
        # The last one may be cut in the middle, or go on after its stop.
        if end < len(beginning.rstrip()):
            kept = beginning[:end]
    return f"{(kept or beginning.rpartition(' ')[0] or beginning).rstrip()} …"


async def _verdicts(judge: ClaimJudge, claim: str, passages: Sequence[str], seconds: float) -> Sequence[ClaimVerdict]:
    unchecked: list[ClaimVerdict] = ["unchecked"] * len(passages)
    if not passages or seconds <= 0:
        return unchecked
    try:
        async with asyncio.timeout(seconds):
            verdicts = (await judge.compare(claim, passages)).verdicts
    except TimeoutError:
        return unchecked
    except Exception as fault:
        _log("could not compare a claim with other sources", fault)
        return unchecked
    return verdicts if len(verdicts) == len(passages) else unchecked


async def _blames(judge: ClaimJudge, claim: str, language: str, seconds: float) -> bool:
    try:
        async with asyncio.timeout(seconds):
            return await blames_someone(claim, language, judge)
    except TimeoutError:
        return True
    except Exception as fault:
        _log("could not tell whether a claim blames somebody", fault)
        return True


def _log(what: str, fault: Exception) -> None:
    # Our own adapter writes the first kind's words. Any other's may quote a page, so only its kind is logged.
    said = str(fault) if isinstance(fault, ClaimJudgeUnavailable) else type(fault).__name__
    logger.warning("the claim judge %s: %s", what, said)
