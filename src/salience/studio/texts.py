"""A text from the brief's checked claims: one post, or a thread of several.

It is written and checked line by line as a video's script is, by the same writer and the same rules. What differs is
where the lines stand: in posts instead of over shots. Each post can be shared without the others. So each says itself
who says something and from when, and what is only fair together stands in one post. No line is ever cut.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from salience.research.blame import names_a_wrong
from salience.studio.bench import Held, Step, Trouble
from salience.studio.browser import BrowserFailed, BrowserMissing
from salience.studio.fronts import each_in_its_own
from salience.studio.line_checks import can_stand, check_lines
from salience.studio.objections import MOST_CLAIMS
from salience.studio.own_words import BriefClaim, can_be_told_in, told_together
from salience.studio.price import notes_on_lines
from salience.studio.production import Line, Production, TextSettings, post_id, posts_of, words_of
from salience.studio.script import fair, new_ones, not_told, script_of, shorter, with_claims_as_told_now
from salience.studio.search import shortened
from salience.studio.slides import (
    MOST_HOOK_WORDS,
    MOST_WORDS,
    SHORT_LETTERS,
    SlideDrawer,
    count_words,
    deck_of,
    faults_in,
    faults_seen,
)
from salience.studio.writing import WORDS_A_SECOND, ScriptClaim, ScriptGiven, ScriptLine

PARAGRAPH = "\n\n"  # between two lines of a post, as between two posts where a place has no threads
_LETTERS_A_WORD = 6
_WORDS_IN_A_POST = 40  # of a thread: one fact is read, and not a page
_FOR_A_SOURCE = 200  # characters that further facts leave free in a single post, where one can be so long
_ROOM_FOR_ONE = 400
_DRAWING_SECONDS = 120.0  # that may pass while slides are drawn, without a word of how far it is
NOTHING_DRAWS = "Nothing here can draw slides. They are drawn by Google Chrome, so install it and start the worker again."
NO_HOOK = (
    "There are no words for the cover, because the topic may say that somebody did something wrong. Order the slides with "
    "another topic."
)

Post = tuple[Line, ...]


async def write(step: Step) -> Production:
    """The text with its lines. When it has them already, only what a person changed is checked."""
    video, text = await _text(step)
    if not can_be_told_in(video.intent.language):
        raise Held(
            "Texts can be written in English, German, French, Spanish, Italian and Portuguese so far. "
            "In any other language it could not be said rightly whose word something is."
        )
    claims = await step.bench.claims.of(video)
    if video.lines:
        video = await with_claims_as_told_now(step, video, claims)
        await check_lines(step, video, claims)
        return video
    if text.slides:
        await _can_be_drawn(step)
    everything, claims = claims, new_ones(video, claims)
    async with step.scratch() as folder:
        script = await script_of(step, video, _given(video, text, claims), claims, folder)

        async def right(lines: Sequence[ScriptLine]) -> list[Post]:
            if text.slides:
                lines = _one_fact_each(lines, claims, video.intent.language)
            fitting = await _that_fit(step, video, text, _in_posts(lines, claims), claims, folder)
            return [post for post in fitting if can_stand(video, post, everything)]

        posts = await right(script.lines)
        if not posts:  # a claim that is much the same as one that is too long can be short enough
            every = ScriptLine(text="", claims=tuple(range(1, len(claims) + 1)), shot=1)
            posts = await right(fair(each_in_its_own(every, claims, video.intent.language), claims))
    if not posts and text.slides:
        raise Held(
            f"None of the brief's checked claims fits on a slide with {MOST_WORDS} words, and none is cut. Have a text "
            "written instead, or try another topic."
        )
    if not posts:
        raise Held(
            f"None of the brief's checked claims fits into a post of {text.characters} characters, and none is cut. "
            "Allow longer posts, or leave out the place that takes no longer ones."
        )
    lines = [(number, line) for number, post in enumerate(_chosen(posts, text), 1) for line in post]
    told = tuple(
        line.model_copy(update={"line_id": f"line-{at}", "shot_id": post_id(number)})
        for at, (number, line) in enumerate(lines, 1)
    )
    headline = _hook(video, script.headline) if text.slides else script.headline
    return await step.save(video.model_copy(update={"headline": headline, "lines": told}))


async def plan(step: Step) -> dict[str, Any]:
    """Exactly what the text says, with what whoever says yes has to know of it. Nothing is paid for it."""
    video, text = await _text(step)
    claims = await step.bench.claims.of(video)
    await check_lines(step, video, claims)
    for number, post in enumerate(posts_of(video) if not text.slides else (), 1):
        length = len(as_read(post))
        if length > text.characters:
            raise Held(
                f"Post {number} is {length:,} characters long, and {text.characters:,} fit. "
                "Change its lines, and the text is checked again."
            )
    drawn = await _slides(step, video, claims) if text.slides else None
    now, _ = await _text(step)  # a plan for what somebody has changed meanwhile is none
    return {
        "contract_version": "TextPlan@v1",
        "production_id": now.production_id,
        "revision": now.revision,
        "headline": now.headline,
        "lines": [
            {"line_id": line.line_id, "post": line.shot_id, "text": line.text, "claim_ids": list(line.claim_ids)}
            for line in now.lines
        ],
        "notes": await notes_on_lines(step, now, claims),
        "not_told": not_told(now, claims),
        **({"slides": drawn} if drawn is not None else {}),
    }


async def _can_be_drawn(step: Step) -> SlideDrawer:
    """Told before anything is written, since nothing else of slides could be shown."""
    drawer = step.bench.slides
    why = NOTHING_DRAWS if drawer is None else await drawer.check()
    if drawer is None or why is not None:
        raise Held(why or NOTHING_DRAWS)
    return drawer


async def _slides(step: Step, video: Production, claims: Sequence[BriefClaim]) -> list[dict[str, str]]:
    """The slides as pictures that are kept, each by the hash of its file and with its words. Raises Held when one cannot
    be read as it is."""
    drawer = await _can_be_drawn(step)
    deck = deck_of(video, claims, await step.bench.claims.under(video))
    if not deck[0].heading:
        raise Held(NO_HOOK)
    _hold_for(faults_in(deck))
    await step.pulse.doing("Drawing the slides.")
    try:
        with step.pulse.patience(_DRAWING_SECONDS):
            drawn = await drawer.draw(deck)
    except BrowserMissing as missing:
        raise Held(str(missing)) from None
    except BrowserFailed as failed:
        raise Trouble(str(failed)) from None
    if len(drawn) != len(deck):
        raise Trouble("Not every slide was drawn.")
    _hold_for([says for at, one in enumerate(drawn) for says in faults_seen(at + 1, deck[at], one)])
    kept = []
    async with step.scratch() as folder:
        for slide, one in zip(deck, drawn, strict=True):
            file = folder / "slide.jpg"
            file.write_bytes(one.picture)
            kept.append({"sha256": await step.bench.files.keep(file), "says": slide.says})
    return kept


def _hold_for(faults: Sequence[str]) -> None:
    if faults:
        raise Held(f"{' '.join(faults)} Change the line, and the slides are checked and drawn again.")


def _hook(video: Production, headline: str) -> str:
    """What the cover says: the headline, or when that is too long to be read at a glance the topic. The topic is never
    shown where it may say that somebody did wrong."""
    if count_words(headline) <= MOST_HOOK_WORDS:
        return headline
    return "" if names_a_wrong(video.topic, video.intent.language) else video.topic


def _one_fact_each(lines: Sequence[ScriptLine], claims: Sequence[BriefClaim], language: str) -> list[ScriptLine]:
    """One line for each claim, and none that states no fact: a slide says nothing that no claim says."""
    single = [line for line in lines if len(line.claims) == 1]
    told: list[ScriptLine] = []
    for line in lines:
        told += [line] if line in single else each_in_its_own(line, claims, language, (*single, *told))
    return told


async def _text(step: Step) -> tuple[Production, TextSettings]:
    video = await step.video()
    if video.text is None:
        raise RuntimeError("only a text is written here")
    return video, video.text


def as_read(post: Sequence[Line]) -> str:
    """The lines of one post, as they stand in it."""
    return PARAGRAPH.join(line.text for line in post)


def _given(video: Production, text: TextSettings, claims: Sequence[BriefClaim]) -> ScriptGiven:
    """The writer knows scripts, so it is told how long the text would take to say."""
    if text.posts == 1:
        words = (text.characters - _kept_free(text)) / _LETTERS_A_WORD
    else:
        each = _WORDS_IN_A_POST if text.slides else min(_WORDS_IN_A_POST, text.characters / _LETTERS_A_WORD)
        words = text.most_told * each
    return ScriptGiven(
        topic=video.topic,
        objective=shortened(video.intent.objective, 600),
        audience=video.intent.audience,
        actions=(shortened(video.topic, 400),),
        claims=tuple(ScriptClaim(claim_id=one.claim_id, text=one.text) for one in claims[:MOST_CLAIMS]),
        seconds=min(600, words / WORDS_A_SECOND),
    )


def _kept_free(text: TextSettings) -> int:
    return _FOR_A_SOURCE if text.characters >= _ROOM_FOR_ONE else 0


def _in_posts(lines: Sequence[ScriptLine], claims: Sequence[BriefClaim]) -> list[Post]:
    """The lines in as many posts as they can stand in. Those whose claims are only fair together, and those that tell the
    same claim, are in one. A line that states no fact leads to the next one, so it stands before that."""
    together = [set(group) for group in told_together(claims)]
    posts: list[list[Line]] = []
    leading: list[Line] = []
    for number, said in enumerate(lines, 1):
        ids = tuple(claims[claim - 1].claim_id for claim in said.claims)
        line = Line(line_id=f"line-{number}", shot_id=post_id(1), text=said.text, claim_ids=ids)
        if not ids:
            leading.append(line)
            continue
        kin = set(ids).union(*(group for group in together if group & set(ids)))
        same = [post for post in posts if any(kin & set(one.claim_ids) for one in post)]
        joined = [*(one for post in same for one in post), *leading, line]
        if same:
            posts[posts.index(same[0])] = joined
            posts = [post for post in posts if not any(post is other for other in same[1:])]
        else:
            posts.append(joined)
        leading = []
    if posts:
        posts[-1] += leading
    return [tuple(post) for post in posts]


async def _that_fit(
    step: Step,
    video: Production,
    text: TextSettings,
    posts: Sequence[Post],
    claims: Sequence[BriefClaim],
    folder: Path,
) -> list[Post]:
    """The posts that are short enough. One that is not goes first without what states no fact, and then in the writer's
    fewer words, which are checked as all others. Several lines that belong together are never put in fewer words: they
    are told whole or not at all."""
    known = {claim.claim_id: claim for claim in claims}
    whole = video.model_copy(update={"lines": tuple(line for post in posts for line in post)})
    fitting: list[Post] = []
    for post in posts:
        if not _fits(post, text):
            post = tuple(line for line in post if line.claim_ids)
        if not _fits(post, text) and len(post) == 1:
            await step.pulse.doing(f"Shortening a line, so that it fits {'on one slide' if text.slides else 'into one post'}.")
            most = SHORT_LETTERS if text.slides else text.characters
            words = await shorter(step, whole, post[0], known, most, folder)
            post = (post[0].model_copy(update={"text": words}),) if words is not None else post
        if _fits(post, text):
            fitting.append(post)
    return fitting


def _fits(post: Post, text: TextSettings) -> bool:
    """Whether a post is short enough. On a slide its words count, and the browser says later how much room they take."""
    if text.slides:
        return sum(count_words(words_of(line.text).text) for line in post) <= MOST_WORDS
    return len(as_read(post)) <= text.characters


def _chosen(posts: Sequence[Post], text: TextSettings) -> list[Post]:
    """What is told: in a thread one post for each, with the last one left for the sources, and otherwise all that one post
    has room for."""
    if text.posts > 1:
        return list(posts[: text.most_told])
    told = posts[0]
    for post in posts[1:]:
        if len(as_read((*told, *post))) <= text.characters - _kept_free(text):
            told = (*told, *post)
    return [told]
