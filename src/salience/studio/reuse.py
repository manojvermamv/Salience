"""Films that are here already, from this video or an earlier one, looked through for a shot before any is fetched."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from salience.studio.bench import Step, Trouble
from salience.studio.clips import judge_film, overlaps, shown_elsewhere
from salience.studio.contracts import ShotOrder, Tool
from salience.studio.eyes import LOOKED_AT_BY, NoMoreLooks, are_used_up, looked_at_by
from salience.studio.files import FileLost
from salience.studio.film import may_be_shown, notes_on
from salience.studio.orders import TOLERANCE_SECONDS, allowed_tools, items_had, name_of_the_news, shot_order
from salience.studio.production import (
    FROM_HERE,
    NOBODY_IS_HARMED,
    Production,
    Shot,
    Take,
    current_take,
    harm_was_seen,
    has_doubt,
    has_harm,
    is_a_clear_no,
    is_a_doubt,
    recipe,
    shot_part,
    waiting_for_a_word,
    was_turned_down,
)
from salience.studio.rights import why_not_usable
from salience.studio.search import pick, shared
from salience.studio.store import Ending
from salience.studio.takes import Verdict, end_from_here, take_from_here
from salience.studio.tools.recorded import says_it_is_drawn

_LAST = datetime.max.replace(tzinfo=UTC)
MOST_FOR_AN_OFFER = 16  # new pictures of clips in doubt that are looked at for one shot
_LOOKED_THROUGH = 2  # films, for one shot
_ONLY_TOLD = ("pieces", LOOKED_AT_BY)  # findings about a whole take, and not about a piece of it


class FilmsHere:
    """The films that are here, for one shot."""

    def __init__(
        self,
        step: Step,
        video: Production,
        shot: Shot,
        seconds: dict[str, float],
        doing: Callable[[str], Awaitable[None]],
    ) -> None:
        self._step, self._video, self._shot, self._seconds, self._doing = step, video, shot, seconds, doing
        self._part = shot_part(shot.shot_id)
        self.looked_through: dict[str, str] = {}  # by their files, with what they are called
        self.here: dict[str, str] = {}  # every other film that is here and was looked through, by its file
        self._shown_again: set[str] = set()  # the files of clips that were only in doubt

    async def last_look(self, takes: Sequence[Take]) -> bool:
        """Before the shot is given up: `serve` with every film that is here by now, as other shots fetch some too."""
        return await self.serve(takes, at_most=2 * _LOOKED_THROUGH)

    async def serve(self, takes: Sequence[Take], at_most: int = _LOOKED_THROUGH) -> bool:
        """Whether a film that is here made a take: the shot's own when it has become too short, and then those with
        scenes that are described as what is wanted. It costs no download. Only what no other shot shows is used."""
        step, video = self._step, self._video
        if are_used_up(step, self._part):
            return False
        order = await shot_order(step, video, self._shot, self._seconds[self._shot.shot_id])
        for film, tool in await self._likely(takes, order):
            assert film.source is not None and film.file_sha256 is not None
            if len(self.looked_through) >= at_most or not step.may_look_on:
                break
            self.looked_through[film.file_sha256] = film.source.item
            # As if it were later than every other take, so it yields to all that is shown already.
            mine = film.model_copy(update={"part": self._part, "order": order, "made_at": _LAST})
            try:
                path = await step.kept_file(film.file_sha256)
            except FileLost:
                self.here.pop(film.file_sha256, None)  # it can be fetched again
                self.looked_through.pop(film.file_sha256)
                continue
            found = await self._looked_at(mine, path, takes)
            is_no = _is_clearly_wrong(found) and self._was_in_doubt(film, takes)
            if not self._is_kept(found) and not is_no:
                continue
            async with step.bench.locks.setdefault(f"films:{video.production_id}", asyncio.Lock()):
                # Another shot may have looked through it at the same time.
                now = await step.takes()
                if not found.good and is_no:
                    await take_from_here(step, video, self._part, film, order, tool, found)
                    return True
                if found.seconds is None or not (
                    overlaps(found, await shown_elsewhere(step, video, mine)) or film.source.item in _harmful(now)
                ):
                    await take_from_here(step, video, self._part, film, order, tool, found)
                    return True
            del self.looked_through[film.file_sha256]
            return await self.serve(await step.takes(), at_most)
        return False

    async def look_again(self, takes: Sequence[Take]) -> bool:
        """Show the clips of this very wish that only another eye was in doubt about to the one of today. Whether that
        made a take: one that can be used now, or one that says what is wrong. Free films are looked through by
        `serve`, which looks at more of them than what this shot was to show."""
        step, video, part = self._step, self._video, self._part
        allowed = allowed_tools(step, video, "shot")
        tools = {tool.card.tool_id: tool for tool in step.bench.toolbox.with_ability("shot")}
        mine = [take for take in reversed(takes) if (take.part, take.recipe) == (part, recipe(video, part))]
        known = {take.file_sha256 for take in mine if looked_at_by(step, video) in take.checks} | self._shown_again
        order = await shot_order(step, video, self._shot, self._seconds[self._shot.shot_id])
        for clip in mine:
            tool = tools.get(clip.tool_id) if clip.tool_id in allowed else None
            if tool is None or clip.file_sha256 is None or clip.file_sha256 in known:
                continue
            if _is_a_free_film(tool) or not self._is_of_another_eye(clip):
                continue
            self._shown_again.add(clip.file_sha256)
            known.add(clip.file_sha256)
            try:
                path = await step.kept_file(clip.file_sha256)
            except FileLost:
                continue
            await self._doing("looking at a clip that is here already")
            found = await judge_film(step, video, clip.model_copy(update={"order": order, "made_at": _LAST}), path)
            # What is in doubt for this eye too is no news. The clip can be offered to a person as it is.
            if found.good or _is_clearly_wrong(found):
                await take_from_here(step, video, part, clip, order, tool, found)
                return True
        return False

    def left_out_for_a_doubt(self, takes: Sequence[Take]) -> list[Take]:
        """The clips that are here and were left out since harm in them could not be ruled out: those of this very wish
        first, and then the films of other shots, which can have more in them. A film that a person turned down for this
        shot does not come back that way."""
        sources = {tool.card.tool_id for tool in self._step.bench.toolbox.with_ability("shot") if _is_a_free_film(tool)}
        wanted = recipe(self._video, self._part)
        turned_down = items_had([take for take in takes if self._is_of_an_older_try(take)], self._part)
        found: dict[str, Take] = {}
        for is_own in (True, False):
            for take in reversed(takes):
                fits = take.recipe == wanted if take.part == self._part else take.tool_id in sources and not is_own
                if (take.part == self._part) is not is_own or not fits or take.file_sha256 is None:
                    continue
                if not is_own and take.source is not None and take.source.item in turned_down:
                    continue
                if has_doubt(take) and not harm_was_seen(take, takes) and not was_turned_down(take, takes):
                    found.setdefault(take.file_sha256, take)
        return list(found.values())

    async def judge_what_is_in_doubt(self) -> None:
        """Where nobody decides, a clip is looked at no further once harm in it cannot be ruled out. Here those are
        looked at to the end, so that whoever reads the hold can take one. The first that is right but for the doubt is
        enough, and so is one that turns out right. Nothing is fetched, and what the eye has said is not asked again."""
        step, video, part = self._step, self._video, self._part
        takes = await step.takes()
        asks = replace(step, a_person_decides=True, looked={}, may_ask_anew=MOST_FOR_AN_OFFER)
        tools = {tool.card.tool_id: tool for tool in step.bench.toolbox.with_ability("shot")}
        order = await shot_order(step, video, self._shot, self._seconds[self._shot.shot_id])
        for clip in self.left_out_for_a_doubt(takes):
            tool = tools.get(clip.tool_id)
            if tool is None or clip.file_sha256 is None:
                continue
            await self._doing("looking whether a clip that is in doubt can be offered")
            mine = clip.model_copy(update={"part": part, "order": order, "made_at": _LAST})
            try:
                found = await judge_film(asks, video, mine, await step.kept_file(clip.file_sha256))
            except (FileLost, Trouble, NoMoreLooks):
                continue  # it is only an offer, and the shot is held for its own reason
            is_offer = found.seconds is not None and (found.good or is_a_doubt(found.checks, found.reason))
            if is_offer or (clip.part == part and _is_clearly_wrong(found)):
                await take_from_here(step, video, part, clip, order, tool, found)
            if is_offer:
                return

    def waits(self, takes: Sequence[Take]) -> bool:
        """Whether a clip is there that only a person can allow, and that is long enough. One that another eye than
        today's was in doubt about is shown to today's first."""
        least = self._seconds[self._shot.shot_id] - TOLERANCE_SECONDS
        mine = waiting_for_a_word(self._video, self._part, takes)
        return any((take.seconds or 0) >= least and not self._is_of_another_eye(take) for take in mine)

    async def take_up(self, take: Take, takes: Sequence[Take]) -> bool:
        """Bring a take to its end that a worker before began and whose film is here. False when a tool has to."""
        if take.paid or take.state == "unknown":
            return False
        if take.job_id is not None and not take.job_id.startswith(FROM_HERE):
            return False
        film = next((one for one in reversed(takes) if _is_its_film(one, take)), None)
        if film is None or film.file_sha256 is None:
            return False
        try:
            path = await self._step.kept_file(film.file_sha256)
        except FileLost:
            return False
        found = None
        if take.source is None or take.source.item not in _harmful(takes):
            found = await self._looked_at(take.model_copy(update={"made_at": _LAST}), path, takes)
        is_no = found is not None and _is_clearly_wrong(found)
        if take.source is not None:
            is_no = is_no and self._was_in_doubt(film, takes)
        if found is not None and (found.good or is_no or (take.source is not None and self._is_kept(found))):
            await end_from_here(self._step, take, film.file_sha256, found)
        else:
            if take.source is not None:
                self.looked_through[film.file_sha256] = take.source.item
            ending = Ending(state="cancelled", charged_micros=0, reason="Its film does not do for this shot any more.")
            await self._step.store.take_ended(take.take_id, ending, job_id=take.job_id)
        return True

    def is_no_try(self, take: Take) -> bool:
        """Whether a take says nothing about how well the wish can be met: it only keeps the no to a film that was here,
        or another eye than today's was in doubt about it. What was paid for always counts."""
        is_from_here = take.job_id is not None and take.job_id.startswith(FROM_HERE)
        if is_from_here and take.state == "refused" and is_a_doubt(take.checks, take.reason):
            return True  # a clip that was tried already, looked at once more so that a person can take it
        if take.paid or take.source is None:
            return False
        is_no = take.state == "refused" and not is_a_doubt(take.checks, take.reason)
        return (is_from_here and (is_no or has_harm(take))) or self._is_of_another_eye(take)

    def _was_in_doubt(self, film: Take, takes: Sequence[Take]) -> bool:
        """Whether this shot, for this very wish, has a take of a film that was refused for nothing but a doubt. Then a
        clear no is news, since a person could still take it."""
        wish = (self._part, recipe(self._video, self._part), film.file_sha256)
        mine = [take for take in takes if (take.part, take.recipe, take.file_sha256) == wish]
        return any(take.state == "refused" and is_a_doubt(take.checks, take.reason) for take in mine)

    def _is_of_another_eye(self, take: Take) -> bool:
        return has_doubt(take) and looked_at_by(self._step, self._video) not in take.checks

    def _is_of_an_older_try(self, take: Take) -> bool:
        """Whether a person had the same shot made again since. `take` is one of this shot."""
        was = take.order
        is_same = was.ability == "shot" and was.wanted == self._shot.wanted
        return is_same and take.recipe != recipe(self._video, self._part)

    async def _likely(self, takes: Sequence[Take], order: ShotOrder) -> list[tuple[Take, Tool]]:
        """The films that have a scene with what is wanted, as their notes say, the likeliest first. Before them come the
        shot's own film, those of this video that have no notes yet, those that name what is spoken of, and one of an
        earlier video without notes whose title speaks for it."""
        step, video = self._step, self._video
        others, own = await step.store.films(), current_take(video, self._part, takes)
        films = self._to_look_through(takes, others, order)
        here = {take.file_sha256 for take in takes}
        # One without notes may be found by a search, which is the only way to know that it fits.
        self.here = {
            take.file_sha256: take.source.item
            for take in (*takes, *others)
            if take is not own and take.source is not None and take.file_sha256 is not None
            if take.file_sha256 in here or notes_on(step, video, take.file_sha256) is not None
        }
        first, scenes = list[int](), list[tuple[int, str]]()
        named: list[int] = []
        is_one_more = True
        for at, (film, _) in enumerate(films):
            assert film.file_sha256 is not None
            notes = notes_on(step, video, film.file_sha256)
            if film is own or (notes is None and film.file_sha256 in here):
                first.append(at)
            elif film.source and await name_of_the_news(step, video, self._part, film.source.title):
                # It is of the news itself, whatever its scenes are described as. One with a cleared scene is surest.
                is_sure = any(place.cleared is not None for place in notes or ())
                named.insert(0 if is_sure else len(named), at)
            elif notes is None and is_one_more and film.source and shared(film.source.title, order.wanted):
                first.append(at)
                is_one_more = False
            if any(place.is_harmful for place in notes or ()):
                continue
            for place in notes or ():
                if may_be_shown(place, a_person_decides=step.a_person_decides):
                    scenes.append((at, place.seen.shows))
        picked = await pick(step, video, order.wanted, [shows for _, shows in scenes]) if scenes else []
        return [films[at] for at in dict.fromkeys((*first, *named[:_LOOKED_THROUGH], *(scenes[one][0] for one in picked)))]

    def _to_look_through(
        self, takes: Sequence[Take], others: Sequence[Take], order: ShotOrder
    ) -> list[tuple[Take, Tool]]:
        step, video = self._step, self._video
        tools = {tool.card.tool_id: tool for tool in step.bench.toolbox.with_ability("shot")}
        allowed = [tools[one] for one in allowed_tools(step, video, "shot") if one in tools]
        sources = {tool.card.tool_id: tool for tool in allowed if _is_a_free_film(tool)}
        own, harmful = current_take(video, self._part, takes), _harmful(takes)
        # Another eye may say otherwise, but not of what a person turned down.
        kept_out = [take for take in takes if self._is_of_an_older_try(take) or not self._is_of_another_eye(take)]
        had = set(items_had(kept_out, self._part))
        films: dict[str, tuple[Take, Tool]] = {}
        for film in (*([own] if own is not None else []), *reversed(takes), *others):
            tool, source = sources.get(film.tool_id), film.source
            if tool is None or source is None or film.file_sha256 is None or film.file_sha256 in self.looked_through:
                continue
            if source.item in harmful or (film is not own and source.item in had):
                continue
            if says_it_is_drawn(source.title, order) or why_not_usable(source, video.settings.licences) is not None:
                continue
            films.setdefault(film.file_sha256, (film, tool))
        return list(films.values())

    async def _looked_at(self, take: Take, path: Path, takes: Sequence[Take]) -> Verdict:
        await self._doing("looking through a film that is here already")
        shown = await shown_elsewhere(self._step, self._video, take)
        return await judge_film(self._step, self._video, take, path, kept=self._kept(take, takes, shown or ()))

    def _kept(self, take: Take, takes: Sequence[Take], shown: Sequence[tuple[float, float]]) -> list[Verdict]:
        """The pieces that the shot shows of this film already, for this very wish, without what another shot shows."""
        own = current_take(self._video, self._part, takes)
        if own is None or own.source is None or take.source is None or own.source.item != take.source.item:
            return []
        checks = tuple(check for check in own.checks if check.name not in _ONLY_TOLD)
        pieces = [
            Verdict(True, "", piece.seconds, piece.start_seconds, piece.focus, piece.framing, checks=checks)
            for piece in own.stretches
        ]
        return [piece for piece in pieces if not overlaps(piece, shown)]

    def _is_kept(self, found: Verdict) -> bool:
        """Looking is no try. Only what can be used, or a person can take, is kept, and that harm was seen."""
        if any(check.name == NOBODY_IS_HARMED and check.status == "fail" for check in found.checks):
            return True
        is_a_question = self._step.a_person_decides and is_a_doubt(found.checks, found.reason)
        return found.seconds is not None and (found.good or is_a_question)


def _is_a_free_film(tool: Tool) -> bool:
    return tool.card.origin == "recorded" and tool.card.free


def _is_clearly_wrong(found: Verdict) -> bool:
    return any(is_a_clear_no(check) and check.says == found.reason for check in found.checks)


def _is_its_film(film: Take, take: Take) -> bool:
    """Whether an unfinished take was to use the file of this one again. A clip that a tool made is only used again by
    its own shot, once it was paid for."""
    if film.file_sha256 is None or film.tool_id != take.tool_id:
        return False
    if take.source is not None:
        return film.source is not None and film.source.item == take.source.item
    is_same_wish = (film.part, film.recipe, film.option.settings) == (take.part, take.recipe, take.option.settings)
    return is_same_wish and (film.paid or (take.job_id or "").startswith(FROM_HERE))


def _harmful(takes: Sequence[Take]) -> set[str]:
    """The films in which harm was seen, for whichever shot. No take of the same film without it undoes that."""
    return {take.source.item for take in takes if take.source is not None and has_harm(take)}
