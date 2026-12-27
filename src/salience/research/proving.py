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
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from salience.research import proof, relative_time
from salience.research.articles import A_YEAR, Article, article_date, believable_date, feed_article, publisher_address
from salience.research.blame import blames_someone
from salience.research.claim_judge import ClaimJudge, ClaimJudgeUnavailable, ClaimVerdict
from salience.research.claim_words import release_on, words_of
from salience.research.copies import groups, word_copies
from salience.research.encyclopedia import is_reference_page
from salience.research.origins import registered_labels
from salience.research.relevance import RelevanceTopic
from salience.research.site_name import accuses, plain_address, site_address

logger = logging.getLogger(__name__)

# `confirmed`: a second source that is independent of the first reports it too, which does not make it true. `disputed`:
# a source says the opposite.
ClaimLabel = Literal["confirmed", "one_source", "disputed"]

_MOST_ARTICLES = 8
_AT_ONCE = 3  # questions to the judge, which then takes a third of the time for each
# Of the articles that got no verdict in an earlier run: this many are read again before newer ones, and as many more by
# their address. One that can never be read must not keep research from what is new.
_MOST_READ_AGAIN = 4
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

PAID_FOR = "The page says that somebody paid for it, so nothing was taken from it."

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
class KnownArticle:
    """An article by its name and address, whether this run read it or not."""

    publisher: str
    address: str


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
    # Who has to be named with it.
    said_by: str
    # The goal's, which the month that is said with the claim has to be in.
    language: str
    # Whether its article is a press release. It confirms nothing, and nothing confirms it.
    is_release: bool = False
    # Whether it may say that somebody did something wrong; also true when nobody could tell. Judges take a charge or
    # hearsay for the deed too often, so no judge's word confirms such a claim, and only a person may keep it. A
    # disputed claim is offered to nobody, so nobody is asked about it.
    blames: bool = False
    # The articles with a passage close to the claim that got no verdict, for whatever reason, in this run or an earlier
    # one. It may have contradicted the claim, so such a claim is never confirmed. Empty for a disputed one, where
    # nothing can have been missed.
    not_compared_with: tuple[KnownArticle, ...] = ()
    # The addresses of the articles that got a verdict on all they say that is close to the claim. What another run
    # noted about one of them in the meantime is settled.
    compared_with: frozenset[str] = frozenset()

    @property
    def partly_compared(self) -> bool:
        return bool(self.not_compared_with)


@dataclass(frozen=True)
class Proven:
    # The articles about the topic that were asked for, the most recent first, then those read again by their address.
    articles: tuple[Article, ...]
    # For each article, which of the sources that were found it is, or the address it was read again by.
    found: tuple[int | str, ...]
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
    said_by: str


@dataclass(frozen=True)
class _Passage:
    text: str
    article: int
    # How many of the claim's main words it has.
    shared: int
    is_close: bool
    # Every article that has these words.
    said_in: frozenset[int]
    # False for one from an article that is taken for the claim's own source, or from a press release: it can
    # contradict, but not support.
    is_independent: bool


# A claim with the passages near it, the articles it still has to be compared with, and where those are.
type _Ranked = tuple[_Candidate, Sequence[_Passage], Sequence[KnownArticle], AbstractSet[int]]


async def prove(
    topic: RelevanceTopic,
    found: Sequence[FoundSource],
    *,
    judge: ClaimJudge,
    reader: ReadsArticles | None,
    turned_down: AbstractSet[str] = frozenset(),
    to_compare: Mapping[str, Sequence[KnownArticle]] | None = None,
    seconds: float = _SECONDS,
    most_claims: int = _MOST_CLAIMS,
) -> Proven:
    """The claims that the sources hold, each with what the other sources say of it.

    Without a `reader` no page is asked for, and only what the feeds hold is used. `turned_down` are the claims a person
    does not want, as `words_of` gives them. `to_compare` are the articles that earlier runs could not compare with a
    claim, by the claim's words. They are read again if they can be, and the claim stays marked until each has a
    verdict. No more than `most_claims` are compared, which takes most of the time.
    """
    to_compare = to_compare or {}
    found = [_with_believable_date(source) for source in found]
    clock = asyncio.get_running_loop().time
    now = relative_time.utcnow()
    ends = clock() + seconds
    chosen, not_considered = _most_recent(
        found, {article.address for articles in to_compare.values() for article in articles}
    )
    articles = list(await asyncio.gather(*(_read(found[place], reader) for place in chosen)))
    read = [place for place, article in enumerate(articles) if article.state == "read"]

    candidates: list[_Candidate] = []
    known: set[str] = set()
    met: set[str] = set()
    not_judged = 0
    picking_ends = clock() + (ends - clock()) * _SHARE_FOR_PICKING

    def is_worse(place: int) -> tuple[bool, bool]:
        return articles[place].published_at is None, articles[place].promotion == "release"

    # Of the same words in several articles, those of a report with a date are taken.
    in_order = sorted(read, key=is_worse)
    at_once = asyncio.Semaphore(_AT_ONCE)

    async def pick_from(place: int) -> tuple[AbstractSet[str], tuple[str, list[str]] | None]:
        # Away from the event loop, as all work whose length a page decides.
        reference = is_reference_page(articles[place].address)
        offered, unwanted = await asyncio.to_thread(
            _offered, articles[place], topic.language, turned_down, now, topic.topic if reference else None
        )
        async with at_once:
            return unwanted, await _picked(judge, topic, offered, picking_ends - clock(), reference)

    for place, (unwanted, picked) in zip(in_order, await asyncio.gather(*map(pick_from, in_order)), strict=True):
        met |= unwanted
        if picked is None:
            not_judged += 1
            continue
        judge_id, sentences = picked
        for sentence in sentences:
            words, where = words_of(sentence), proof.find(sentence, articles[place].text)
            if where is not None and words not in known:
                known.add(words)
                quote = articles[place].text[slice(*where)]
                publisher = articles[place].publisher
                candidates.append(_Candidate(" ".join(quote.split()), quote, place, judge_id, publisher))

    where_read = {article.address: place for place, article in enumerate(articles)}
    where_read |= {_own_address(found[source].address): place for place, source in enumerate(chosen)}
    again: list[str] = []
    if reader is not None:
        # Only for claims that were met again: nothing else could come of it. Nobody judged whether such an article is
        # about this run's topic, so no new claim is taken from it.
        again = _to_read_again(candidates, to_compare, where_read)
        half = (ends - clock()) / 2
        by_address = (_read(FoundSource(address, "", "", None), reader, half) for address in again)
        articles += await asyncio.gather(*by_address)
        where_read |= {address: place for place, address in enumerate(again, len(chosen))}
        read = [place for place, article in enumerate(articles) if article.state == "read"]
    numbers = await asyncio.to_thread(groups, [articles[place] for place in read])
    group = dict(zip(read, numbers, strict=True))
    copies = await asyncio.to_thread(_copies, articles, read)
    twins = _same_site(articles, read) | copies
    marked = {place for place in read if articles[place].promotion == "release"}
    # A copy that lost the mark is the same release.
    releases = marked | {one for one, two in copies if two in marked}

    earlier = [to_compare.get(words_of(candidate.text), ()) for candidate in candidates]
    owed = [frozenset(where_read[a.address] for a in one if a.address in where_read) for one in earlier]
    passages = [
        await asyncio.to_thread(_passages, candidate, articles, group, twins, places, releases)
        for candidate, places in zip(candidates, owed, strict=True)
    ]
    # Those that others probably speak of are compared first, since there may not be time for all.
    pairs = zip(candidates, passages, earlier, owed, strict=True)
    ranked = sorted(pairs, key=lambda one: -_likely_support(one[0], one[1], group))[:most_claims]

    async def told(
        later: int,
        candidate: _Candidate,
        near: Sequence[_Passage],
        before: Sequence[KnownArticle],
        places: AbstractSet[int],
    ) -> ProvenClaim:
        kept_free = later * _BLAME_SECONDS
        seconds = ends - clock() - kept_free - _BLAME_SECONDS
        claim, unanswered = await _compared(judge, candidate, near, group, seconds)
        settled = _settled(near, unanswered)
        # Of the claim's own site or a copy only the closest passage was asked about, unless more was owed.
        in_full = {place for place in settled if place in places or (candidate.article, place) not in twins}
        compared_with = frozenset(address for address, place in where_read.items() if place in in_full)
        claim = replace(claim, compared_with=compared_with)
        if claim.label != "disputed":
            still = _still_to_compare(before, settled, unanswered, articles, where_read)
            claim = replace(claim, not_compared_with=still, label="one_source" if still else claim.label)
        if claim.label != "disputed" and (
            # Who says it is said with it, and an address can blame somebody as well as a claim.
            accuses(articles[claim.article].publisher)
            or await _blames(judge, claim.text, topic.language, ends - clock() - kept_free)
        ):
            claim = replace(claim, blames=True, label="one_source")
        said = articles[claim.article]
        if is_release := claim.article in releases:
            claim = replace(claim, said_by=release_on(said.publisher, topic.language))
        if claim.label == "confirmed" and (is_release or not _is_near_its_support(claim, articles)):
            claim = replace(claim, label="one_source")
        return replace(claim, is_release=is_release, language=topic.language)

    async def in_turn(later: int, one: _Ranked) -> ProvenClaim:
        async with at_once:
            return await told(later, *one)

    claims = await asyncio.gather(*(in_turn(len(ranked) - at, one) for at, one in enumerate(ranked, 1)))
    return Proven(
        articles=tuple(articles),
        found=(*chosen, *again),
        copies=len(read) - len(set(numbers)),
        not_considered=not_considered,
        not_judged=not_judged,
        already_turned_down=len(met),
        not_compared=max(0, len(candidates) - most_claims),
        claims=tuple(sorted(claims, key=lambda claim: (_ORDER[claim.label], claim.article))),
    )


def _with_believable_date(source: FoundSource) -> FoundSource:
    """A feed can say anything, and a date that is still to come would always be read first."""
    date = source.published_at
    return replace(source, published_at=believable_date(date.isoformat(), relative_time.utcnow()) if date else None)


def _own_address(address: str) -> str:
    """The address as an article has it, whatever link it was found by."""
    return plain_address(publisher_address(address) or address)


def _most_recent(found: Sequence[FoundSource], first_of_all: AbstractSet[str]) -> tuple[list[int], int]:
    """The places of the sources to read, and how many are left. One found twice, by a feed and a search, is one.

    Those with an address in `first_of_all` get up to half of the places, however old they are.
    """
    # A stable sort: those without a date come last, in the order they were given.
    order = sorted(range(len(found)), key=lambda place: found[place].published_at or _NO_DATE, reverse=True)
    first = {publisher_address(found[place].address) or found[place].address: place for place in reversed(order)}
    different = [place for place in order if place in first.values()]
    wanted = [place for place in different if _own_address(found[place].address) in first_of_all][:_MOST_READ_AGAIN]
    chosen = set([*wanted, *(place for place in different if place not in wanted)][:_MOST_ARTICLES])
    return [place for place in different if place in chosen], len(different) - len(chosen)


def _to_read_again(
    candidates: Sequence[_Candidate], to_compare: Mapping[str, Sequence[KnownArticle]], asked: Mapping[str, int]
) -> list[str]:
    """The addresses that these claims still have to be compared with, and that this run did not ask for yet."""
    known = [article.address for one in candidates for article in to_compare.get(words_of(one.text), ())]
    return [address for address in dict.fromkeys(known) if address not in asked][:_MOST_READ_AGAIN]


async def _read(
    source: FoundSource, reader: ReadsArticles | None, seconds: float = _READING_SECONDS
) -> Article:
    try:
        async with asyncio.timeout(min(seconds, _READING_SECONDS)):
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
    if article.state == "read" and article.promotion == "paid":
        return replace(article, state="not_read", text="", sha256="", reason=PAID_FOR)
    if article.state == "read" and not article.publisher:
        # A claim must say who says it, and nobody can tell whether such a source is independent.
        return replace(article, state="headline_only", text="", sha256="", reason=_NO_PUBLISHER)
    now = relative_time.utcnow()
    if article.state == "read" and is_reference_page(article.address):
        # Such a page names the day it was begun, years ago, and is changed ever since. What counts is when it last
        # said so: its last change where the search told it, else the day it was read.
        return replace(article, published_at=source.published_at or now)
    dates = (article.published_at, source.published_at)
    return replace(article, published_at=article_date(dates, article.address, now))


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


def _offered(
    article: Article, language: str, turned_down: AbstractSet[str], now: datetime, near_topic: str | None = None
) -> tuple[list[tuple[str, bool]], set[str]]:
    """What to show the judge, in the article's order, and which claims that were turned down the article holds.

    True marks a sentence that can be a claim. The one before it is shown too when it cannot, so that the judge sees
    what a sentence belongs to: "It is false, she said."

    `near_topic` is given for a reference page, which is long and about more than the topic. Then the sentences that
    share the most main words with the topic are shown, the closest first, wherever they stand on the page.
    """
    if near_topic is not None:
        return _nearest(article, language, turned_down, now, proof.main_words(near_topic))
    shown: list[tuple[str, bool]] = []
    unwanted: set[str] = set()
    before: str | None = None
    for sentence in proof.sentences(article.text):
        words = words_of(sentence)
        if words in turned_down:
            unwanted.add(words)
            before = None
        elif (
            proof.stands_alone(sentence, language)
            and relative_time.is_usable(sentence, language, article.published_at, now)
        ):
            shown += [(before, False)] if before is not None else []
            shown.append((sentence, True))
            before = None
        else:
            before = sentence
    return shown[:_MOST_SENTENCES], unwanted


def _nearest(
    article: Article, language: str, turned_down: AbstractSet[str], now: datetime, topic_words: AbstractSet[str]
) -> tuple[list[tuple[str, bool]], set[str]]:
    near: list[tuple[int, int, str]] = []
    unwanted: set[str] = set()
    for place, sentence in enumerate(proof.sentences(article.text)):
        if words_of(sentence) in turned_down:
            unwanted.add(words_of(sentence))
            continue
        shared = len(proof.main_words(sentence) & topic_words)
        if (
            shared
            and proof.stands_alone(sentence, language)
            and relative_time.is_usable(sentence, language, article.published_at, now)
        ):
            near.append((-shared, place, sentence))
    return [(sentence, True) for _, _, sentence in sorted(near)[:_MOST_SENTENCES]], unwanted


async def _picked(
    judge: ClaimJudge, topic: RelevanceTopic, offered: Sequence[tuple[str, bool]], seconds: float,
    reference: bool = False,
) -> tuple[str, list[str]] | None:  # fmt: skip
    """The judge's name and the sentences it pointed at; None when it did not judge the article."""
    if not offered:
        return "", []
    if seconds <= 0:
        return None
    try:
        async with asyncio.timeout(seconds):
            sentences = [sentence for sentence, _ in offered]
            # Said only where it is so: a judge of news alone need not know the word.
            picked = await (judge.pick(topic, sentences, reference=True) if reference else judge.pick(topic, sentences))
        chosen = [offered[number - 1] for number in picked.numbers[:_MOST_PICKED] if number > 0]
    except TimeoutError:
        return None
    except Exception as fault:
        _log("could not search an article for claims", fault)
        return None
    return picked.judge_id, [sentence for sentence, can_be_claim in chosen if can_be_claim]


def _copies(articles: Sequence[Article], read: Sequence[int]) -> frozenset[tuple[int, int]]:
    """The pairs of articles that are mostly the same words, each both ways round."""
    pairs = {(read[one], read[two]) for one, two in word_copies([articles[place] for place in read])}
    return frozenset(pairs | {(two, one) for one, two in pairs})


def _same_site(articles: Sequence[Article], read: Sequence[int]) -> frozenset[tuple[int, int]]:
    """The pairs of articles that are pages of one site, each both ways round."""
    sites = {place: registered_labels(site_address(articles[place].address)) for place in read}
    return frozenset((one, two) for one in read for two in read if one != two and sites[one] == sites[two])


def _passages(
    candidate: _Candidate,
    articles: Sequence[Article],
    group: dict[int, int],
    twins: AbstractSet[tuple[int, int]],
    owed: AbstractSet[int],
    releases: AbstractSet[int],
) -> list[_Passage]:
    """What the other articles say that is close to the claim, in the order to ask: the closest passage of every article,
    then more, and the closest first each time. So a short time costs what matters least.

    Articles that are taken for the claim's own source are there too. That can be a mistake, or made up to hide what one
    of them says. A copy can have the one sentence that was turned round, so its closest passage is asked about, unless
    it is the claim itself. The articles in `owed` got no verdict in an earlier run: all they say that is close is asked
    about, and before anything else. A press release in `releases` can only contradict.
    """
    wanted = proof.main_words(candidate.text)
    # A claim of few main words can share no more than it has.
    needed = max(min(_FEWEST_SHARED_WORDS, len(wanted)), len(wanted) * _LEAST_SHARE)
    near: dict[str, _Passage] = {}
    own = group[candidate.article]
    # Independent ones first: of the same words in two articles, these can support the claim.
    can_support = {place: number != own and place not in releases for place, number in group.items()}
    for place, number in sorted(group.items(), key=lambda item: not can_support[item[0]]):
        if place == candidate.article:
            continue
        texts = proof.closest(candidate.text, articles[place].text)
        if number == own and (candidate.article, place) in twins:
            texts = texts if place in owed else texts[:1]
            texts = tuple(text for text in texts if words_of(text) != words_of(candidate.text))
        for text in texts:
            shared = len(proof.main_words(text) & wanted)
            if shared >= needed:
                is_close = shared >= len(wanted) * _CLOSE
                found = _Passage(text, place, shared, is_close, frozenset(), can_support[place])
                passage = near.setdefault(text, found)
                near[text] = replace(passage, said_in=passage.said_in | {place})
    asked: set[int] = set()
    again: list[_Passage] = []
    first: list[_Passage] = []
    more: list[_Passage] = []
    for passage in sorted(near.values(), key=lambda passage: -passage.shared):
        (again if passage.said_in & owed else more if passage.article in asked else first).append(passage)
        asked.add(passage.article)
    return again + first + more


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
) -> tuple[ProvenClaim, list[_Passage]]:
    """The claim with what each other source says of it and the label that follows, and the passages that are close to
    it and got no verdict."""
    shown, beyond = near[:_MOST_PASSAGES], near[_MOST_PASSAGES:]
    verdicts = await _verdicts(judge, candidate.text, [passage.text for passage in shown], seconds)
    unanswered = [passage for passage, verdict in zip(shown, verdicts, strict=True) if verdict == "unchecked"]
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
    elif "supports" in said:
        label = "confirmed"
    claim = ProvenClaim(
        text=candidate.text,
        quote=candidate.quote,
        label=label,
        article=candidate.article,
        sources=(SourceVerdict(candidate.article, "supports"), *others),
        judge_id=candidate.judge_id,
        said_by=candidate.said_by,
        language="",
    )
    return claim, [passage for passage in (*unanswered, *beyond) if passage.is_close]


def _settled(near: Sequence[_Passage], unanswered: Sequence[_Passage]) -> set[int]:
    """The articles that say something close to the claim, and got a verdict on all of it that was asked about.

    An article that was read, but no longer has anything close to the claim, got none: nobody knows what became of the
    words that nobody compared.
    """
    close = {place for passage in near if passage.is_close for place in passage.said_in}
    return close - {place for passage in unanswered for place in passage.said_in}


def _still_to_compare(
    earlier: Sequence[KnownArticle],
    settled: AbstractSet[int],
    unanswered: Sequence[_Passage],
    articles: Sequence[Article],
    asked: Mapping[str, int],
) -> tuple[KnownArticle, ...]:
    """The articles that could still contradict the claim: those of `earlier` runs that got no verdict in this one
    either, then the new ones."""
    owed = [article for article in earlier if asked.get(article.address) not in settled]
    # Not all may fit into one run, so those that nobody asked for this time are the first of the next.
    owed.sort(key=lambda article: article.address in asked)
    listed = {asked.get(article.address) for article in owed}
    new = dict.fromkeys(passage.article for passage in unanswered if passage.article not in listed)
    return (*owed, *(KnownArticle(articles[place].publisher, articles[place].address) for place in new))


def _is_near_its_support(claim: ProvenClaim, articles: Sequence[Article]) -> bool:
    """Whether a source that supports the claim is at most about a year away from it. Else one of the dates may be
    false, and a confirmed claim is said with its month and without its source. A date nobody knows is near none."""
    said = articles[claim.article].published_at
    others = [articles[source.article].published_at for source in claim.sources[1:] if source.verdict == "supports"]
    return said is not None and any(other and abs(said - other) <= A_YEAR for other in others)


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
