"""A text from the brief's checked claims: one post, or a thread of several.

It is written and checked line by line as a video's script is, by the same writer and the same rules. What differs is
where the lines stand: in posts instead of over shots. Each post can be shared without the others. So each says itself
who says something and from when, and what is only fair together stands in one post. No line is ever cut.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from salience.studio.bench import Held, Step
from salience.studio.fronts import each_in_its_own
from salience.studio.line_checks import can_stand, check_lines
from salience.studio.objections import MOST_CLAIMS
from salience.studio.own_words import BriefClaim, can_be_told_in, told_together
from salience.studio.price import notes_on_lines
from salience.studio.production import Line, Production, TextOrder, TextSettings, post_id, posts_of
from salience.studio.script import fair, not_told, script_of, shorter, with_claims_as_told_now
from salience.studio.search import shortened
from salience.studio.writing import WORDS_A_SECOND, ScriptClaim, ScriptGiven, ScriptLine

PARAGRAPH = "\n\n"  # between two lines of a post, as between two posts where a place has no threads
_LETTERS_A_WORD = 6
_WORDS_IN_A_POST = 40  # of a thread: one fact is read, and not a page
_FOR_A_SOURCE = 200  # characters that further facts leave free in a single post, where one can be so long
_ROOM_FOR_ONE = 400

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
    everything, claims = claims, _new(claims, text)
    if not claims:
        raise Held("The brief has no checked claim that was not told before, so there is nothing that this text may say.")
    async with step.scratch() as folder:
        script = await script_of(step, video, _given(video, text, claims), claims, folder)

        async def right(lines: Sequence[ScriptLine]) -> list[Post]:
            fitting = await _that_fit(step, video, text, _in_posts(lines, claims), claims, folder)
            return [post for post in fitting if can_stand(video, post, everything)]

        posts = await right(script.lines)
        if not posts:  # a claim that is much the same as one that is too long can be short enough
            every = ScriptLine(text="", claims=tuple(range(1, len(claims) + 1)), shot=1)
            posts = await right(fair(each_in_its_own(every, claims, video.intent.language), claims))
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
    return await step.save(video.model_copy(update={"headline": script.headline, "lines": told}))


async def plan(step: Step) -> dict[str, Any]:
    """Exactly what the text says, with what whoever says yes has to know of it. Nothing is paid for it."""
    video, text = await _text(step)
    claims = await step.bench.claims.of(video)
    await check_lines(step, video, claims)
    for number, post in enumerate(posts_of(video), 1):
        length = len(as_read(post))
        if length > text.characters:
            raise Held(
                f"Post {number} is {length:,} characters long, and {text.characters:,} fit. "
                "Change its lines, and the text is checked again."
            )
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
    }


async def _text(step: Step) -> tuple[Production, TextOrder]:
    video = await step.video()
    if video.text is None:
        raise RuntimeError("only a text is written here")
    return video, video.text


def _new(claims: Sequence[BriefClaim], text: TextOrder) -> tuple[BriefClaim, ...]:
    """The claims that no earlier text of the goal told, and with a new one what it is only fair beside."""
    told = set(text.leave_out)
    kept = {claim.claim_id for claim in claims} - told
    kept |= {one for group in told_together(claims) if kept & set(group) for one in group}
    return tuple(claim for claim in claims if claim.claim_id in kept)


def as_read(post: Sequence[Line]) -> str:
    """The lines of one post, as they stand in it."""
    return PARAGRAPH.join(line.text for line in post)


def _given(video: Production, text: TextSettings, claims: Sequence[BriefClaim]) -> ScriptGiven:
    """The writer knows scripts, so it is told how long the text would take to say."""
    if text.posts == 1:
        words = (text.characters - _kept_free(text)) / _LETTERS_A_WORD
    else:
        words = (text.posts - 1) * min(_WORDS_IN_A_POST, text.characters / _LETTERS_A_WORD)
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
        if len(as_read(post)) > text.characters:
            post = tuple(line for line in post if line.claim_ids)
        if len(as_read(post)) > text.characters and len(post) == 1:
            await step.pulse.doing("Shortening a line, so that it fits into one post.")
            words = await shorter(step, whole, post[0], known, text.characters, folder)
            post = (post[0].model_copy(update={"text": words}),) if words is not None else post
        if len(as_read(post)) <= text.characters:
            fitting.append(post)
    return fitting


def _chosen(posts: Sequence[Post], text: TextSettings) -> list[Post]:
    """What is told: in a thread one post for each, with the last one left for the sources, and otherwise all that one post
    has room for."""
    if text.posts > 1:
        return list(posts[: text.posts - 1])
    told = posts[0]
    for post in posts[1:]:
        if len(as_read((*told, *post))) <= text.characters - _kept_free(text):
            told = (*told, *post)
    return [told]
