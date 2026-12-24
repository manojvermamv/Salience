"""Getting one shot right: the footage or the clip that shows what is wanted, within three takes."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from salience.studio.bench import CHANGED, Held, NotMade, SaysNo, Step, WaitsForOthers, nobody_can
from salience.studio.clips import judge_clip
from salience.studio.contracts import Licence, Option, ShotOrder, Tool
from salience.studio.eyes import MOST_FOR_A_SHOT, are_used_up, harm_check, is_plain, look_at
from salience.studio.jobs import part_name
from salience.studio.money import PAYS_NO_MORE
from salience.studio.orders import (
    allowed_tools,
    gives_way,
    items_had,
    items_of_others,
    made_already,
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
    shot_part,
    waiting_for_a_word,
)
from salience.studio.reuse import FilmsHere
from salience.studio.rights import why_not_usable
from salience.studio.search import names_the_wish, search_words, without_last_words
from salience.studio.takes import make_take, note_harm, part_made
from salience.studio.tools.recorded import says_it_is_drawn
from salience.studio.voices import Laid, laid_out

_PREVIEWED = 6  # finds whose small pictures are looked at
_NEW_WORDS = 2  # further sets of search words for one take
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
            is_no_try=crew.films.is_no_try,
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
    # Whether the eye saw it in a small picture, or there was none that it could judge. Otherwise it is only fetched
    # when its title names the wish, since a film takes 100 MB and many minutes.
    shows_it: bool
    is_named: bool = False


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
        kept = tuple(phrase for phrase in self.now if " " in phrase.strip())
        if kept == tuple(self.now) or await self._are_a_persons():
            return
        self.now = kept or await search_words(self._step, self._video, self._shot.wanted, (), folder)
        self._tried |= set(self.now)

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


class _Crew:
    """Makes the takes of one shot."""

    def __init__(self, step: Step, video: Production, shot: Shot, seconds: dict[str, float]) -> None:
        self._step, self._video, self._shot, self._seconds = step, video, shot, seconds
        self._part = shot_part(shot.shot_id)
        self._number = video.shots.index(shot) + 1
        self.films = FilmsHere(step, video, shot, seconds, self._doing)
        self._why_not: dict[str, str] = {}  # by tool, what stood in its way for this shot

    async def attempt(self, takes: Sequence[Take], failed: Sequence[Take]) -> None:
        step, video = self._step, self._video
        if await self.films.serve(takes):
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
                await make_take(
                    step, video, self._part, pick.tool, pick.order, pick.option, judge_clip, instead_of=why
                )
            except WaitsForOthers:
                # Another shot failed while this one was planned. A free tool may still make it.
                return await self.attempt(await step.takes(), failed)
            finally:
                if item is not None:
                    reserved.pop(item, None)

    async def _doing(self, what: str) -> None:
        await self._step.pulse.doing(f"Making shot {self._number} of {len(self._video.shots)}: {what}.")

    def _instead_of(self, tool: Tool) -> str | None:
        """Why the tools that the goal names before this one do not make the shot."""
        allowed = allowed_tools(self._step, self._video, "shot")
        before = allowed[: allowed.index(tool.card.tool_id)]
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
        without = await self._not_to_be_asked()
        named: _Pick | None = None  # a find that only its title speaks for
        while True:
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
            choice = await step.choose(order, rules_for_shots(step, video, takes, without), folder, left_micros=left)
            self._why_not |= {one.tool_id: f"{one.name}: {one.why}" for one in choice.passed_over}
            lacking += [one.lacks_micros for one in choice.passed_over if one.lacks_micros is not None]
            pick = None
            if choice.tool is not None and choice.plan is not None:
                pick = await self._best_of(choice.tool, choice.plan.options, order, folder)
                if pick is not None and pick.shows_it:
                    return pick
                named = named or (pick if pick is not None and pick.is_named else None)
            elif named is None and any(one.ask_again for one in choice.passed_over):
                raise nobody_can("shot", choice.passed_over)
            if await words.turn(folder, found=pick is not None):
                continue
            if named is not None and not self._has_another_free_source(without, named.tool):
                return named
            if choice.tool is not None and pick is not None:
                card = choice.tool.card
                self._why_not[card.tool_id] = f"{card.name}: Nothing that it found clearly shows this."
            if choice.tool is not None and len(allowed_tools(step, video, "shot")) > len(without) + 1:
                without.add(choice.tool.card.tool_id)
                continue
            if named is not None:
                return named
            why = " ".join(list(self._why_not.values())[:3])
            if words.are_used_up:
                why = f"{why} No search words of two words or more are left for it.".strip()
            # What was approved is only news when a tool that costs money would have made it.
            approved = await step.what_was_approved() if lacking else ""
            says = f"{part_name(video, self._part)} could not be made. {why} {approved}".strip()
            # What is only kept for the other shots is not spent.
            is_spent = bool(lacking) and min(lacking) > await step.left_micros() and await step.can_pay()
            raise Held(says) if is_spent else NotMade(says)

    def _has_another_free_source(self, without: Collection[str], asked: Tool) -> bool:
        """Whether free footage can still be looked for elsewhere. A paid clip comes after a film that is likely."""
        free = {
            tool.card.tool_id
            for tool in self._step.bench.toolbox.with_ability("shot")
            if tool.card.free and tool.card.origin == "recorded"
        }
        allowed = set(allowed_tools(self._step, self._video, "shot"))
        return bool((free & allowed) - {*without, asked.card.tool_id})

    async def _not_to_be_asked(self) -> set[str]:
        """The sources of footage, when no more pictures of films may be looked at for this shot, and what costs money,
        when nothing more is paid for. Raises NotMade when no other tool is allowed."""
        step = self._step
        tools = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
        allowed = [tools[one] for one in allowed_tools(step, self._video, "shot") if one in tools]
        without: dict[str, str] = {}
        if are_used_up(step, self._part):
            why = f"{MOST_FOR_A_SHOT} pictures of films were looked at for it, which is the most for one shot."
            without |= {card.tool_id: why for card in allowed if card.origin == "recorded"}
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
        mine = (*items_had(takes, self._part), *self.films.looked_through.values())
        items = (*mine, *harmful, *items_of_others(self._video, self._part, takes), *picked)
        return tuple(dict.fromkeys(items))

    async def _best_of(
        self, tool: Tool, options: Sequence[Option], order: ShotOrder, folder: Path
    ) -> _Pick | None:
        """The first option that shows what is wanted in its small picture, or else the first that may be used."""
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
        if tool.card.origin == "recorded" and not filmed:
            title = allowed[0].source.title[:80] if allowed[0].source else ""
            self._why_not[tool.card.tool_id] = f"{tool.card.name}: “{title}” says itself that it is drawn or computed."
            return None
        if tool.card.origin != "recorded":
            return _Pick(tool, allowed[0], order, True)
        return await self._seen_in_previews(tool, filmed[:_PREVIEWED], order, folder)

    async def _seen_in_previews(
        self, tool: Tool, options: Sequence[Option], order: ShotOrder, folder: Path
    ) -> _Pick | None:
        """Ask the eye about small pictures until one shows it: first the middle one of each find, which says most
        about a clip, then the others. A find with harm in a picture, or somebody's logo or lettering, or one
        that is drawn, is not fetched."""
        await self._doing(f"looking at {len(options)} finds")
        unfit: set[str] = set()
        judged: set[str] = set()
        middle = [(option, option.previews[len(option.previews) // 2]) for option in options if option.previews]
        asked = {picture for _, picture in middle}
        others = [(option, one) for option in options for one in option.previews[:3] if one not in asked]
        for option, picture in (*middle, *others):
            if _item(option) in unfit or await is_plain(self._step, picture, folder):
                continue
            with suppress(SaysNo):  # a picture that cannot be opened says nothing
                seen = (await look_at(self._step, self._video, picture, order.wanted, folder)).seen
                # A small picture is never in the video, and every piece that is used is judged by itself. So a doubt
                # about harm in it says nothing.
                if seen.is_harmful or seen.overlay == "seen" or seen.made == "drawn":
                    unfit.add(_item(option))
                    if seen.is_harmful:
                        check = harm_check([seen])
                        await note_harm(self._step, self._video, self._part, option, order, tool, check)
                elif seen.shows_it:
                    return _Pick(tool, option, order, True)
                elif seen.judged:
                    judged.add(_item(option))
        left = [option for option in options if _item(option) not in unfit]
        if not left:
            why = "Every find has something in it that must not be shown, has lettering of somebody else, or is drawn"
            self._why_not[tool.card.tool_id] = f"{tool.card.name}: {why}."
            return None
        named = [one for one in left if one.source is not None and names_the_wish(one.source.title, self._shot.wanted)]
        if named:
            return _Pick(tool, named[0], order, False, is_named=True)
        unseen = [option for option in left if _item(option) not in judged]
        # With none of these it only stands for the finds that there were.
        return _Pick(tool, (unseen or left)[0], order, bool(unseen))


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
