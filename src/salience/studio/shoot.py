"""Getting one shot right: the footage or the clip that shows what is wanted, within three takes."""

from __future__ import annotations

import re
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any

from salience.studio.bench import CHANGED, Held, NotMade, SaysNo, Step, WaitsForOthers, nobody_can
from salience.studio.clips import judge_clip
from salience.studio.contracts import Licence, Option, ShotOrder, Tool
from salience.studio.eyes import MOST_FOR_A_SHOT, Seen, are_used_up, harm_check, is_plain, look_at_all
from salience.studio.jobs import part_name
from salience.studio.money import PAYS_NO_MORE
from salience.studio.names import is_not_the_thing, is_real, names_in, real
from salience.studio.orders import (
    SETTLED_SECONDS,
    allowed_tools,
    gives_way,
    items_had,
    items_of_others,
    made_already,
    name_of_the_news,
    put_off,
    rules_for_shots,
    shot_order,
    still_to_pay,
)
from salience.studio.production import (
    NOBODY_IS_HARMED,
    Production,
    SetShot,
    Shot,
    Take,
    current_take,
    has_harm,
    recipe,
    scene_of,
    shot_part,
    waiting_for_a_word,
    words_over,
)
from salience.studio.reuse import FilmsHere
from salience.studio.rights import why_not_usable
from salience.studio.search import search_words, tidy, without_last_words
from salience.studio.takes import make_take, note_harm, part_made
from salience.studio.tools.recorded import says_it_is_drawn
from salience.studio.voices import Laid, laid_out

_PREVIEWED = 6  # finds whose small pictures are looked at
_TOGETHER = 3  # of them in one question
_FINDS_IN_VAIN = 2  # that are fetched from one source, before the next tool has its turn
_NEW_WORDS = 1  # further set of search words for one take
_ANY = ""  # in the place of a tool: what stands in the way of a whole kind of them
# How long one shot looks for footage and then for a picture, where a graphic can be shown too, and until when after the
# first shot was begun all of them do. A question that was asked by then is still answered.
_FOOTAGE_SECONDS, _PICTURE_SECONDS = 90.0, 150.0
_ALL_FOOTAGE_SECONDS, _ALL_PICTURE_SECONDS = 210.0, 270.0
# What to keep out of the next clip, by the check that the last one failed.
_AVOID = {
    "not_frozen": "a still picture",
    "moves_by_itself": "a still scene in which only the camera moves",
    "not_black": "black pictures",
    "no_cut_inside": "a change of scene",
    "nobody_is_harmed": "injury, blood, weapons and nudity",
    "no_foreign_lettering": "lettering, logos and watermarks",
    "is_filmed": "drawings and animation",
}


async def shots_to_make(step: Step) -> tuple[str, ...]:
    """The shots that have no take that counts and is long enough for its place, in their order."""
    video, takes = await step.video(), await step.takes()
    laid = _laid(video, takes)
    return tuple(
        place.shot_id
        for place in laid.places.shots
        if made_already(video, shot_part(place.shot_id), takes, seconds_of(laid)) is None
    )


async def shots_by_wish(step: Step) -> tuple[tuple[str, ...], ...]:
    """The shots that are to be made, with those together that wish for the same. They are made one after the other, so
    that the later ones look through the films of the first, and do not fetch others at the same time."""
    video, groups = await step.video(), dict[str, list[str]]()
    wishes = {shot.shot_id: " ".join(re.findall(r"\w+", shot.wanted.casefold())) for shot in video.shots}
    for shot_id in await shots_to_make(step):
        groups.setdefault(wishes[shot_id], []).append(shot_id)
    return tuple(tuple(group) for group in groups.values())


async def shoot(step: Step, shot_id: str) -> Take:
    video = await step.video()
    laid = _laid(video, await step.takes())
    shot = next(one for one in video.shots if one.shot_id == shot_id)
    seconds, part = seconds_of(laid), shot_part(shot_id)
    if _has_something_else(step, video):
        now = time.monotonic()
        began = step.bench.began.setdefault((step.production_id, step.run_job_id), now)
        step.footage_ends = min(now + _FOOTAGE_SECONDS, began + _ALL_FOOTAGE_SECONDS)
        step.pictures_end = min(now + _PICTURE_SECONDS, began + _ALL_PICTURE_SECONDS)
    crew = _Crew(step, video, shot, seconds)

    async def look_again(takes: Sequence[Take]) -> bool:
        if await crew.films.look_again(takes):
            return True
        if step.a_person_decides and crew.films.waits(takes):
            # Whatever else could be found, this one may be all that is needed.
            raise NotMade(f"{part_name(video, part)} has a clip that waits for a person's word.", asks=True)
        return False

    goes_before = gives_way(video, await step.takes(), seconds).get(part)
    try:
        return await part_made(
            step,
            video,
            part,
            judge_clip,
            crew.attempt,
            made=lambda takes: made_already(video, part, takes, seconds),
            take_up=crew.films.take_up,
            look_again=look_again,
            last_look=crew.films.last_look,
            is_no_try=lambda take: crew.films.is_no_try(take) or crew.is_only_a_find(take),
        )
    except Held as held:
        if str(held) == CHANGED:
            raise
        is_only_this = isinstance(held, NotMade)  # and says nothing of the others
        is_missing = is_only_this and not isinstance(held, WaitsForOthers)
        doubtful = waiting_for_a_word(video, part, await step.takes()) if step.a_person_decides or is_missing else []
        if goes_before is not None and not (isinstance(held, NotMade) and held.asks):
            number = 1 + [shot_part(one.shot_id) for one in video.shots].index(goes_before)
            says = f"{held} Its clip shows the same seconds of a film as shot {number}, so it needs another one."
            held = NotMade(says) if is_only_this else Held(says)
            doubtful = []
        if is_missing and not (doubtful and step.a_person_decides):
            # Where nobody decides nobody may ever answer, so the others are not paid for meanwhile.
            await step.give_up(part)
        if not doubtful:
            left_out = crew.films.left_out_for_a_doubt(await step.takes()) if is_missing and goes_before is None else []
            if step.a_person_decides or not left_out:
                raise held from None
            clips = " and ".join(dict.fromkeys(f"“{_title(take)}”" for take in left_out))
            was, them = ("was", "it") if len({_title(take) for take in left_out}) == 1 else ("were", "them")
            raise NotMade(f"{held} {clips} {was} left out, since harm in {them} could not be ruled out.") from None
        # What held it is told too: it can be a question about money, which no clip answers.
        says = f"{held} {_offers(doubtful)}"
        if not step.a_person_decides:
            raise NotMade(says) if is_only_this else Held(says) from None
        raise NotMade(says, asks=True) if is_only_this else Held(says) from None


def _offers(doubtful: Sequence[Take]) -> str:
    """That a person can take these clips. The run says once for all shots how that is done."""
    why = next(check.says for check in doubtful[0].checks if check.name == NOBODY_IS_HARMED)
    clips = " and ".join(dict.fromkeys(f"“{_title(take)}”" for take in doubtful))
    return f"Nothing is wrong with {clips} but this: {why} Look at it, then take it or have the shot made again."


@dataclass(frozen=True)
class Offer:
    """What became of a shot that was held, after the clips in doubt were looked at to their end."""

    is_made: bool  # one of them turned out right
    says: str = ""  # which one a person can take, if any


async def offer(step: Step, shot_id: str) -> Offer:
    """Where nobody decides: look whether a clip that was left out for a doubt about harm can be offered to a person.
    Without their word it stays out."""
    video = await step.video()
    seconds, part = seconds_of(_laid(video, await step.takes())), shot_part(shot_id)
    shot = next(one for one in video.shots if one.shot_id == shot_id)
    if part in gives_way(video, await step.takes(), seconds):
        return Offer(is_made=False)  # its own clip is right, but another shot shows the same seconds
    if not waiting_for_a_word(video, part, await step.takes()):
        await _Crew(step, video, shot, seconds).films.judge_what_is_in_doubt()
    takes = await step.takes()
    if made_already(video, part, takes, seconds) is not None:
        await step.made_after_all(part)
        return Offer(is_made=True)
    doubtful = waiting_for_a_word(video, part, takes)
    return Offer(is_made=False, says=_offers(doubtful) if doubtful else "")


def may_be_taken(video: Production, takes: Sequence[Take]) -> list[dict[str, Any]]:
    """For each shot without a clip those that a person may take, for whoever shows them."""
    return [
        {
            "take_id": take.take_id,
            "shot": number,
            "title": _title(take),
            "page_url": take.source.page_url if take.source else None,
            "file_sha256": take.file_sha256,
            "start_seconds": take.start_seconds,
            "seconds": take.seconds,
            "why": take.reason,
        }
        for number, shot in enumerate(video.shots, 1)
        if current_take(video, shot_part(shot.shot_id), takes) is None
        for take in waiting_for_a_word(video, shot_part(shot.shot_id), takes)
    ]


def _title(take: Take) -> str:
    return take.source.title[:120] if take.source else f"a clip of {take.tool_name}"


def _laid(video: Production, takes: Sequence[Take]) -> Laid:
    laid = laid_out(video, takes)
    if laid.places.why_not is not None:
        raise Held(laid.places.why_not)
    return laid


def seconds_of(laid: Laid) -> dict[str, float]:
    return {place.shot_id: place.frames / laid.places.fps for place in laid.places.shots}


@dataclass(frozen=True)
class _Pick:
    tool: Tool
    option: Option
    order: ShotOrder
    seen: Seen | None = None  # what the eye said of its small picture


class Words:
    """The words to search footage with for one shot, one set after another.

    When nothing is found at all, the same phrases are tried without their last word. After that, and when what is
    found does not show the shot, the writer is asked for other ones.
    """

    def __init__(self, step: Step, video: Production, shot: Shot, taken: Sequence[Take] = ()) -> None:
        self._step, self._video, self._shot = step, video, shot
        searches = [take.order.search for take in taken if take.order.ability == "shot"]
        self.now = searches[-1] if searches else shot.search
        self._tried = {*shot.search, *(phrase for words in searches for phrase in words)}
        self._is_wider = False
        self._asked = 0
        self.are_used_up = False  # whether there are no others of two words or more

    async def begin(self, folder: Path) -> None:
        """Leave out words of one alone, as old videos hold them, unless a person set them. They find what has nothing
        to do with the wish."""
        await self._name_the_news()
        kept = tuple(phrase for phrase in self.now if " " in phrase.strip())
        if kept == tuple(self.now) or await self._are_a_persons():
            return
        self.now = kept or await search_words(self._step, self._video, self._shot.wanted, (), folder)
        self._tried |= set(self.now)

    async def _name_the_news(self) -> None:
        """What is spoken of comes before any other words, so that the news itself is found where there is something."""
        words = words_over(self._video, self._shot.shot_id)
        for name in names_in(words.text) if words is not None else ():
            # Asked as if a title had it, which tells whether a name will do for this shot at all.
            if await name_of_the_news(self._step, self._video, shot_part(self._shot.shot_id), name):
                self.now = tidy((" ".join(name.split()[:3]), *self.now))
                self._tried |= set(self.now)
                return

    async def _are_a_persons(self) -> bool:
        changes = [one.change for one in await self._step.store.changes(self._video.production_id)]
        mine = [one for one in changes if isinstance(one, SetShot) and one.shot_id == self._shot.shot_id]
        return any(one.search == self._shot.search for one in mine)

    async def turn(self, folder: Path, *, found: bool) -> bool:
        """Go on to the next set. False when there is none."""
        wider = () if found or self._is_wider else without_last_words(self.now, self._tried)
        self._is_wider = bool(wider)
        words = wider
        if not words and self._asked < _NEW_WORDS and _searches(self._step, self._video):
            self._asked += 1
            words = await search_words(self._step, self._video, self._shot.wanted, sorted(self._tried), folder)
            self.are_used_up = not words
        if words:
            self.now, self._tried = words, self._tried | set(words)
        return bool(words)


def _searches(step: Step, video: Production) -> bool:
    """Whether any allowed tool looks for footage. The others have no use for search words."""
    origins = {tool.card.tool_id: tool.card.origin for tool in step.bench.toolbox.with_ability("shot")}
    return any(origins.get(tool_id) == "recorded" for tool_id in allowed_tools(step, video, "shot"))


def _has_something_else(step: Step, video: Production) -> bool:
    """Whether a free picture or graphic can be shown where no footage is found."""
    cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
    allowed = [cards[one] for one in allowed_tools(step, video, "shot") if one in cards]
    return any(card.free and card.origin in ("picture", "graphic") for card in allowed)


class _Crew:
    """Makes the takes of one shot."""

    def __init__(self, step: Step, video: Production, shot: Shot, seconds: dict[str, float]) -> None:
        self._step, self._video, self._shot, self._seconds = step, video, shot, seconds
        self._part = shot_part(shot.shot_id)
        self._number = video.shots.index(shot) + 1
        self._scene = scene_of(video, shot)
        self.films = FilmsHere(step, video, shot, seconds, self._doing)
        self._why_not: dict[str, str] = {}  # by tool, what stood in its way for this shot

    async def attempt(self, takes: Sequence[Take], failed: Sequence[Take]) -> None:
        step, video = self._step, self._video
        if not self._shot.is_graphic and self._scene is None and await self.films.serve(takes):
            return
        reserved = step.bench.picked.setdefault(video.production_id, {})
        async with step.scratch() as folder:
            while True:
                try:
                    pick = await self._pick(takes, failed, folder, reserved)
                except Held:
                    # Another shot can have fetched a film meanwhile that does for this one too.
                    if await self.films.last_look(await step.takes()):
                        return
                    raise
                item = pick.option.source.item if pick.option.source else None
                takes = await step.takes()
                # Choosing takes minutes, so another shot may have picked the same meanwhile. From this look on to the
                # claim nothing can come between in this process.
                if item is None or item not in self._not_again(takes, reserved):
                    break
            if item is not None:
                reserved[item] = self._part
            try:
                await self._doing("making it" if item is None else "fetching a clip")
                why = self._instead_of(pick.tool)
                # The small picture of a film says nothing of its scenes, and that of a still one shows all of it.
                known = pick.seen if pick.tool.card.origin == "picture" else None
                judge = partial(judge_clip, known=known)
                await make_take(step, video, self._part, pick.tool, pick.order, pick.option, judge, instead_of=why)
            except WaitsForOthers:
                # Another shot failed while this one was planned. A free tool may still make it.
                return await self.attempt(await step.takes(), failed)
            finally:
                if item is not None:
                    reserved.pop(item, None)

    def is_only_a_find(self, take: Take) -> bool:
        """Whether a take is of footage or a picture that was found for nothing, while something else may make the shot
        too. Then it is no try of the shot: after a few of them the next tool has its turn."""
        allowed = allowed_tools(self._step, self._video, "shot", self._scene)
        return not take.paid and take.source is not None and any(one != take.tool_id for one in allowed)

    async def _doing(self, what: str) -> None:
        await self._step.pulse.doing(f"Making shot {self._number} of {len(self._video.shots)}: {what}.")

    def _instead_of(self, tool: Tool) -> str | None:
        """Why the tools that the goal names before this one do not make the shot."""
        allowed = allowed_tools(self._step, self._video, "shot", self._scene)
        before = (_ANY, *allowed[: allowed.index(tool.card.tool_id)])
        return " ".join(self._why_not[one] for one in before if one in self._why_not) or None

    # --- Choosing

    async def _pick(
        self, takes: Sequence[Take], failed: Sequence[Take], folder: Path, reserved: dict[str, str]
    ) -> _Pick:
        """The best way to make the next take: what shows it, then other search words, then the next tool."""
        step, video, shot = self._step, self._video, self._shot
        left = await step.left_micros()
        for tool_id, name in put_off(takes).items():
            self._why_not[tool_id] = f"{name}: It asked twice in a row to come back later."
        if failed:
            self._hold_unless_it_can_get_better(failed[-1])
            left -= await still_to_pay(step, video, self._part, self._seconds, folder)
        words = Words(step, video, shot, failed)
        await words.begin(folder)
        lacking: list[int] = []  # what tools would take that could make it, were there money left
        without = set[str]()
        while True:
            without |= await self._not_to_be_asked(takes)
            await self._doing("asking the next tool" if without else "looking for footage")
            takes = await step.takes()  # harm may have been seen in a film since
            order = await shot_order(
                step,
                video,
                shot,
                self._seconds[shot.shot_id],
                search=words.now,
                refused=self._not_again(takes, reserved),
                avoid=_avoid(failed),
            )
            rules = rules_for_shots(step, video, takes, without, self._scene)
            choice = await step.choose(order, rules, folder, left_micros=left)
            self._why_not |= {one.tool_id: f"{one.name}: {one.why}" for one in choice.passed_over}
            lacking += [one.lacks_micros for one in choice.passed_over if one.lacks_micros is not None]
            if choice.tool is not None and choice.plan is not None:
                card = choice.tool.card
                self._why_not[card.tool_id] = f"{card.name}: Nothing that it found clearly shows this."
                pick = await self._best_of(choice.tool, choice.plan.options, order, folder)
                if pick is not None:
                    return pick
            elif any(one.ask_again for one in choice.passed_over):
                raise nobody_can("shot", choice.passed_over)
            if step.may_look_on and await words.turn(folder, found=choice.tool is not None):
                continue
            if choice.tool is not None and len(allowed_tools(step, video, "shot", self._scene)) > len(without) + 1:
                without.add(choice.tool.card.tool_id)
                continue
            why = " ".join(list(self._why_not.values())[:3])
            if words.are_used_up:
                why = f"{why} No search words of two words or more are left for it.".strip()
            # What was approved is only news when a tool that costs money would have made it.
            approved = await step.what_was_approved() if lacking else ""
            says = f"{part_name(video, self._part)} could not be made. {why} {approved}".strip()
            # What is only kept for the other shots is not spent.
            is_spent = bool(lacking) and min(lacking) > await step.left_micros() and await step.can_pay()
            raise Held(says) if is_spent else NotMade(says)

    async def _not_to_be_asked(self, takes: Sequence[Take]) -> set[str]:
        """The sources of footage, when no more pictures of films may be looked at for this shot, any source whose finds
        would not do a few times, and what costs money, when nothing more is paid for. Raises NotMade when no other tool
        is allowed."""
        step = self._step
        tools = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
        allowed = [tools[one] for one in allowed_tools(step, self._video, "shot", self._scene) if one in tools]
        without: dict[str, str] = {}
        if self._scene is not None and not any(card.limits.scenes for card in allowed):
            self._why_not[_ANY] = "No tool that draws scenes may be used here."
            if not allowed:
                raise NotMade(f"{part_name(self._video, self._part)} could not be made. {self._why_not[_ANY]}")
        if self._shot.is_graphic and any(card.origin == "graphic" for card in allowed):
            without |= {card.tool_id: "This shot shows a graphic." for card in allowed if card.origin != "graphic"}
        why = ""
        if are_used_up(step, self._part):
            why = f"{MOST_FOR_A_SHOT} pictures of films were looked at for it, which is the most for one shot."
        elif not step.may_look_on:
            why = "Footage was looked for as long as there was time for it."
        if why:
            without |= {card.tool_id: why for card in allowed if card.origin == "recorded"}
        if not step.may_look_for_pictures:
            why = "Pictures were looked for as long as there was time for them."
            without |= {card.tool_id: why for card in allowed if card.origin == "picture"}
        wanted = recipe(self._video, self._part)
        mine = [take for take in takes if (take.part, take.recipe) == (self._part, wanted) and self.is_only_a_find(take)]
        in_vain = [take for take in mine if take.state in ("refused", "failed") and take.again != "later"]
        for card in allowed:
            count = sum(take.tool_id == card.tool_id and not self.films.is_no_try(take) for take in in_vain)
            if count >= _FINDS_IN_VAIN:
                without.setdefault(card.tool_id, f"{count} of its finds were fetched, and none will do.")
        pays_no_more = await step.pays_no_more(self._part)
        if pays_no_more:
            without |= {card.tool_id: PAYS_NO_MORE for card in allowed if not card.free}
        if without and len(without) == len(allowed):
            why = " ".join(dict.fromkeys(without.values()))
            says = f"{part_name(self._video, self._part)} could not be made. {why}"
            raise WaitsForOthers(says) if pays_no_more else NotMade(says)
        names = {card.tool_id: card.name for card in allowed}
        self._why_not |= {tool_id: f"{names[tool_id]}: {why}" for tool_id, why in without.items()}
        return set(without)

    def _hold_unless_it_can_get_better(self, last: Take) -> None:
        """A paid clip that could not be checked says nothing against the maker, so no other one is bought for it."""
        # What decided is the take's reason, and a clear no comes before anything that is not known.
        decided = next((check for check in last.checks if check.says == last.reason), None)
        if last.paid and last.state == "refused" and decided is not None and decided.status == "not_checked":
            raise NotMade(f"{part_name(self._video, self._part)} was made but could not be checked. {decided.says}")

    def _not_again(self, takes: Sequence[Take], reserved: dict[str, str]) -> tuple[str, ...]:
        """Footage that this shot had already or was looked through for, footage of the other shots, and any with harm
        in it."""
        harmful = [take.source.item for take in takes if take.source is not None and has_harm(take)]
        picked = [item for item, part in reserved.items() if part != self._part]
        mine = (*items_had(takes, self._part), *self.films.looked_through.values(), *self.films.here.values())
        items = (*mine, *harmful, *items_of_others(self._video, self._part, takes), *picked)
        return tuple(dict.fromkeys(items))

    async def _best_of(
        self, tool: Tool, options: Sequence[Option], order: ShotOrder, folder: Path
    ) -> _Pick | None:
        """The first option that shows what is wanted in its small picture."""
        licences = self._video.settings.licences
        allowed = [
            option
            for option in options
            if option.source is None
            # A tool may offer again what it was told to leave out.
            or (option.source.item not in order.already_refused and why_not_usable(option.source, licences) is None)
        ]
        if not allowed:
            self._why_not[tool.card.tool_id] = f"{tool.card.name}: {_why_none(options, licences)}"
            return None
        filmed = [one for one in allowed if one.source is None or not says_it_is_drawn(one.source.title, order)]
        is_found = tool.card.origin in ("recorded", "picture")
        if is_found and not filmed:
            title = allowed[0].source.title[:80] if allowed[0].source else ""
            self._why_not[tool.card.tool_id] = f"{tool.card.name}: “{title}” says itself that it is drawn or computed."
            return None
        if tool.card.origin == "graphic":
            return _Pick(tool, allowed[0], order.model_copy(update={"seconds": order.seconds + SETTLED_SECONDS}))
        if not is_found:
            return _Pick(tool, allowed[0], order)
        return await self._seen_in_previews(tool, filmed, order, folder)

    async def _seen_in_previews(
        self, tool: Tool, options: Sequence[Option], order: ShotOrder, folder: Path
    ) -> _Pick | None:
        """The first find whose small picture shows what is wanted. The middle one of each says most about a film, and
        a few are shown to the eye together. A find with harm in its picture, or somebody's logo or lettering, or one that
        is drawn, is not fetched. A film takes 100 MB and minutes, so neither is one that does not show it."""
        step, is_picture = self._step, tool.card.origin == "picture"
        titles = {one.source.title for one in options if one.source is not None}
        named_by = {title: await name_of_the_news(step, self._video, self._part, title) for title in titles}
        news = {title: name for title, name in named_by.items() if name}
        options = sorted(options, key=lambda one: one.source is None or one.source.title not in news)[:_PREVIEWED]
        await self._doing(f"looking at {len(options)} finds")
        middle = [(option, option.previews[len(option.previews) // 2]) for option in options if option.previews]
        middle = [(option, one) for option, one in middle if not await is_plain(step, one, folder)]
        if not middle:
            return _Pick(tool, options[0], order) if not any(option.previews for option in options) else None
        named = [(option, one) for option, one in middle if option.source is not None and option.source.title in news]
        # Those that name the same thing are looked at together, and the eye is told its name.
        groups: list[tuple[Sequence[tuple[Option, Path]], str]] = []
        names = [news[option.source.title] for option, _ in named if option.source is not None]
        for name in dict.fromkeys(names):  # in the order of the finds
            its = [pair for pair, its_name in zip(named, names, strict=True) if its_name == name]
            groups += [(some, real(name)) for some in batched(its, _TOGETHER)]
        groups += [(some, order.wanted) for some in batched([one for one in middle if one not in named], _TOGETHER)]
        in_doubt: _Pick | None = None  # only where a person decides, and only when nothing else shows it
        for some, wanted in groups:
            best = None
            for option, seen in await self._seen(some, wanted, folder):
                if seen.is_harmful:
                    await note_harm(step, self._video, self._part, option, order, tool, harm_check([seen]))
                is_in_doubt = is_picture and seen.is_doubtful and not step.a_person_decides
                if seen.is_harmful or seen.made == "drawn" or is_in_doubt:
                    continue  # of a film every piece is judged by itself, so a doubt about one picture says nothing
                is_about_it = is_real(wanted) and is_not_the_thing(seen.shows)
                if not seen.shows_it or is_about_it:
                    continue
                if is_picture and seen.is_doubtful:
                    in_doubt = in_doubt or _Pick(tool, option, order, seen)
                elif best is None:
                    best = _Pick(tool, option, order, seen)
            if best is not None:
                return best
        return in_doubt


    async def _seen(
        self, some: Sequence[tuple[Option, Path]], wanted: str, folder: Path
    ) -> list[tuple[Option, Seen]]:
        """What the small pictures show, without those that cannot be opened."""
        try:
            looks = await look_at_all(self._step, self._video, [one for _, one in some], wanted, folder)
        except SaysNo:
            return [] if len(some) == 1 else [one for each in some for one in await self._seen([each], wanted, folder)]
        return [(option, look.seen) for (option, _), look in zip(some, looks, strict=True)]


def _why_none(options: Sequence[Option], licences: Sequence[Licence]) -> str:
    """Why nothing of what a tool offers may be used, with one example."""
    for option in options:
        if option.source is not None and (why := why_not_usable(option.source, licences)) is not None:
            return f"Nothing that it found may be used. “{option.source.title[:80]}” {why}."
    return "It found nothing that this video does not have already."


def _item(option: Option) -> str:
    return option.source.item if option.source else ""


def _avoid(failed: Sequence[Take]) -> str:
    names = [check.name for take in failed for check in take.checks if check.status == "fail"]
    return ", ".join(dict.fromkeys(_AVOID[name] for name in names if name in _AVOID))
