"""Putting the takes together into the finished file, with captions, lettering and credits."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import combinations
from pathlib import Path
from types import MappingProxyType

from salience.shared.wording import listed
from salience.studio.accepting import accepted, as_taken
from salience.studio.bench import Held, Step, Trouble, clear_left_overs, within
from salience.studio.clips import origin_of
from salience.studio.contracts import Check, GraphicWords, TitleCard, TitlesOrder, Tool, WordTime
from salience.studio.edit.captions import Cue, SpokenPiece, cues, webvtt
from salience.studio.edit.editlist import CutShot, EditList, Frame, Join, Lettering, Music, Speech, frame_for
from salience.studio.edit.ffmpeg import EditFailed, reading
from salience.studio.edit.master import clear_unused, render_master
from salience.studio.edit.shots import file_sha256
from salience.studio.edit.sound import sound_of
from salience.studio.eyes import forget_old_answers
from salience.studio.files import FileLost, NoRoom
from salience.studio.jobs import part_name
from salience.studio.lettering import DRAWN, Graphic, Shown, drawn_in, letter
from salience.studio.moving import STAYS, in_motion
from salience.studio.orders import SETTLED_SECONDS, made_already, shot_order
from salience.studio.pieces import shared_out
from salience.studio.placing import arranged
from salience.studio.production import (
    MUSIC,
    Captions,
    ChangeRecord,
    Production,
    Render,
    Shot,
    Take,
    captions_of,
    current_take,
    line_part,
    says_shorter,
    shot_part,
    show_the_same,
    speaks_itself,
    words_over,
)
from salience.studio.rights import credits_of, used_takes
from salience.studio.shoot import seconds_of
from salience.studio.voices import Laid, laid_out

_PREVIEW = "Preview, not checked yet"
NOTE = "edited"  # the name of a check that only tells how something came out otherwise than wished
# When the label and the words of a scene can be read, in stage/stage.js. What it shows has only begun to move then.
_SCENE_BEGINS_SECONDS = 0.6
_JOIN_FRAMES: dict[Join, int] = {"cut": 0, "crossfade": 15, "dip": 16, "slide": 14, "wipe": 14, "zoom": 14}
_MUSIC_DB = {"quiet": -20.0, "lively": -16.0}
_CLEAR_EVERY_SECONDS = 86_400
_LEFT_TAKES_SECONDS = 30 * 86_400


@dataclass(frozen=True)
class Assembly:
    """A video with a take for every part: where everything is, and which take it is."""

    video: Production
    laid: Laid
    takes: Mapping[str, Take]  # as they were made, by part

    @property
    def ids(self) -> dict[str, str]:
        return {part: take.take_id for part, take in self.takes.items()}

    @property
    def pieces(self) -> tuple[SpokenPiece, ...]:
        """What is said, when. The words come from the script, and only their times from the voice, or from the clip
        itself where its people speak and an ear told when."""
        lines = {line.line_id: line for line in self.video.lines}
        words = {take.take_id: take.words for take in self.laid.takes}
        in_clips = self._said_in_clips()
        own_pace = {part for part, take in self.takes.items() if speaks_itself(take) and not _by_recording(take)}
        found = []
        for place in self.laid.places.lines:
            line = lines[place.line_id]
            if place.line_id in in_clips:
                start, said = in_clips[place.line_id]
                first, last = said[0].start_ms, said[-1].end_ms
                timed = tuple(
                    word.model_copy(update={"start_ms": word.start_ms - first, "end_ms": word.end_ms - first})
                    for word in said
                )
                found.append(SpokenPiece(line.text, start + first, start + last, timed, speaker=line.speaker))
                continue
            found.append(
                SpokenPiece(
                    line.text,
                    place.start_ms,
                    place.end_ms,
                    words[self.takes[line_part(place.line_id)].take_id],
                    speaker=line.speaker,
                    is_heard_so=not (line.in_picture and shot_part(line.shot_id) in own_pace),
                )
            )
        return tuple(found)

    def _said_in_clips(self) -> dict[str, tuple[int, tuple[WordTime, ...]]]:
        """For each line that people say in a clip whose words an ear has timed: where its shot begins in the video, and
        when each of its words is said from there."""
        fps, found = self.laid.places.fps, dict[str, tuple[int, tuple[WordTime, ...]]]()
        for place in self.laid.places.shots:
            take = self.takes.get(shot_part(place.shot_id))
            said = [line for line in self.video.lines if line.shot_id == place.shot_id and line.in_picture]
            if take is None or not speaks_itself(take) or not take.words or not said:
                continue
            counts = [len(line.text.split()) for line in said]
            if sum(counts) != len(take.words) or 0 in counts:
                continue  # these are the times of other words than the lines have now
            at = 0
            for line, count in zip(said, counts, strict=True):
                found[line.line_id] = (place.start_frame * 1000 // fps, take.words[at : at + count])
                at += count
        return found

    @property
    def captions(self) -> tuple[Cue, ...]:
        """As they are seen in the picture."""
        return self._cues(captions_of(self.video))

    @property
    def captions_beside(self) -> tuple[Cue, ...]:
        """As a player shows them, and whoever cannot hear reads them: in whole lines, however short they are lettered."""
        return self._cues("lines")

    def _cues(self, kind: Captions) -> tuple[Cue, ...]:
        return cues(self.pieces, kind=kind, end_ms=round(self.laid.places.seconds * 1000))


def _by_recording(take: Take) -> bool:
    """Whether the people in a clip were filmed to a recording, and so say each word when it does."""
    return take.order.ability == "shot" and take.order.speech_sound is not None


def assembled(video: Production, takes: Sequence[Take]) -> Assembly:
    """Raises Held when a part is missing. Music is the only one that may be."""
    laid = laid_out(video, takes)
    if laid.places.why_not is not None:
        raise Held(laid.places.why_not)
    parts = [
        *(shot_part(shot.shot_id) for shot in video.shots),
        *(line_part(line.line_id) for line in video.lines),
    ]
    used = {part: made_already(video, part, takes, seconds_of(laid)) for part in parts}
    missing = next((part for part, take in used.items() if take is None), None)
    if missing is not None:
        raise Held(f"{part_name(video, missing)} has no take that can be used yet.")
    if video.music is not None:
        used[MUSIC] = current_take(video, MUSIC, takes)
    return Assembly(video, laid, used_takes(video, used))


async def current_render(step: Step, assembly: Assembly) -> Render | None:
    """The file that was already made of exactly these takes, when it is still there."""
    for render in reversed(await step.store.renders(step.production_id)):
        if render.revision == assembly.video.revision and render.takes == assembly.ids:
            with suppress(FileLost):
                await step.kept_file(render.file_sha256)
                return render
    return None


async def edit(step: Step) -> Render:
    """Make the finished file and keep it, unless it is there already, and look whether its lettering is in it."""
    assembly = assembled(await step.video(), await step.takes())
    taken = await accepted(step)
    if taken is not None and taken[0].takes == assembly.ids:
        return await _the_same_file(step, assembly.video, *taken)
    render = await current_render(step, assembly)
    if render is not None and any(check.name == DRAWN for check in render.checks):
        return render
    async with step.scratch() as folder:
        try:
            await step.pulse.doing("Putting the video together.")
            whole, shown = await laid_over(step, assembly, folder)
            whole, shown, notes = await in_motion(step, assembly.video, whole, shown, folder)
            if render is not None and not _is_lettered_as(render, notes):
                render = None
            render = render or await _made(step, assembly, whole, notes, folder)
            await step.pulse.doing("Looking whether the lettering is in the video.")
            drawn = await drawn_in(step, await step.kept_file(render.file_sha256), shown, folder)
        except (EditFailed, NoRoom) as error:
            raise Trouble(f"The video could not be put together. {error}") from None
    return await step.store.render_checked(render.render_id, (*render.checks, drawn))


def _is_lettered_as(render: Render, notes: Sequence[str]) -> bool:
    """Whether the lettering in a file that is there stands still where these notes say so, and nowhere else. A tool
    can fail once and not the next time, and nothing can be measured with lettering that is not in the file."""
    says = [check.says for check in render.checks if check.name == NOTE]
    return all(any(one.startswith(stays) for one in says) == any(one.startswith(stays) for one in notes)
               for stays in STAYS.values())  # fmt: skip


async def _the_same_file(step: Step, video: Production, before: Render, record: ChangeRecord) -> Render:
    """The file that a person took, as the one of the video as it is now, with what was found in it. Nothing in it is
    looked at or listened to again."""
    render = await step.store.add_render(
        video,
        file_sha256=before.file_sha256,
        seconds=before.seconds,
        takes=before.takes,
        captions_sha256=before.captions_sha256,
        credits=before.credits,
    )
    return await step.store.render_checked(render.render_id, as_taken(before, record))


async def laid_over(step: Step, assembly: Assembly, folder: Path) -> tuple[EditList, tuple[Shown, ...]]:
    """The whole edit, with its lettering and every picture that is shown whole in their places."""
    graphics = graphics_in(step, assembly)
    shown = await letter(step, assembly.video, assembly.captions, _frame(assembly.video), folder, graphics)
    return await arranged(step.media, await edit_list(step, assembly, folder), shown, folder)


def graphics_in(step: Step, assembly: Assembly, stand_ins: Collection[str] = ()) -> tuple[Graphic, ...]:
    """Where a graphic is seen, and what stands on it. `stand_ins` are the shots that a preview shows as one."""
    found, frame = [], 0
    for place in assembly.laid.places.shots:
        start, frame = frame, frame + place.frames
        words = None
        if place.shot_id in stand_ins:
            words = words_over(assembly.video, place.shot_id)
        elif (take := assembly.takes.get(shot_part(place.shot_id))) is not None:
            is_drawn = take.order.ability == "shot" and origin_of(step, take) == "graphic"
            words = take.order.words if take.order.ability == "shot" and is_drawn else None
        if words is not None:
            begin, end = (round(at * 1000 / assembly.laid.places.fps) for at in (start, frame))
            found.append(Graphic(place.shot_id, begin, end, words))
    return tuple(found)


async def _made(step: Step, assembly: Assembly, whole: EditList, lettered: Sequence[str], folder: Path) -> Render:
    """The finished file. `lettered` are the notes on its lettering."""
    video = assembly.video
    out = folder / "video.mp4"
    await step.pulse.doing("Putting the video together.")
    made = await render_master(step.media, whole, out, cuts_folder(step), on_progress=lambda _: step.pulse.moved())
    captions_sha256 = None
    if assembly.captions:
        file = folder / "captions.vtt"
        file.write_text(webvtt(assembly.captions_beside), encoding="utf-8")
        captions_sha256 = await step.bench.files.keep(file)
    render = await step.store.add_render(
        video,
        file_sha256=await step.bench.files.keep(out),
        seconds=made.seconds,
        takes=assembly.ids,
        captions_sha256=captions_sha256,
        credits=credits_of(video, assembly.takes),
    )
    notes = [Check(name=NOTE, status="pass", says=note[:400], by="ffmpeg") for note in made.notes]
    shared = [*lettered, *notes_on_films(video, assembly.takes)]
    short = says_shorter(video.intent.duration_seconds, made.seconds) if not video.is_story else None  # its script decides
    shared += [short] if short is not None else []
    notes += [Check(name=NOTE, status="pass", says=note[:400], by="studio") for note in shared]
    return await step.store.render_checked(render.render_id, notes) if notes and not render.checks else render


def notes_on_films(video: Production, takes: Mapping[str, Take]) -> list[str]:
    """What to tell whoever approves the video about films that more than one shot shows."""
    notes = []
    films: dict[str, list[tuple[int, Take]]] = {}
    for number, shot in enumerate(video.shots, 1):
        take = takes[shot_part(shot.shot_id)]
        if take.source is not None:
            films.setdefault(take.source.item, []).append((number, take))
    for shown in films.values():
        title = shown[0][1].source.title[:120] if shown[0][1].source else ""
        same = [(a, b) for (a, one), (b, other) in combinations(shown, 2) if show_the_same(one, other)]
        notes += [f"Shots {a} and {b} show the same seconds of “{title}”. A person chose both." for a, b in same]
        if len(shown) > 1 and not same:
            told = listed([str(number) for number, _ in shown])
            notes.append(f"Shots {told} show different parts of one film, “{title}”.")
    return notes


def _frame(video: Production) -> Frame:
    return frame_for(video.settings.aspect)


async def preview(step: Step) -> str | None:
    """A first look at the video, small and marked as such: with every shot that is there by now, and the words as a
    graphic where one is not. The hash of its file, or None where no tool draws graphics. It is never posted, and nobody
    is asked to say yes to it."""
    video, takes = await step.video(), await step.takes()
    laid = laid_out(video, takes)
    draws = [tool for tool in step.bench.toolbox.with_ability("shot")]
    draws = [tool for tool in draws if tool.card.origin == "graphic" and tool.card.free]  # nobody said yes to paying
    draws = [tool for tool in draws if not tool.card.limits.scenes]  # a first look has the words, which takes less time
    if laid.places.why_not is not None or not draws:
        return None
    await step.pulse.doing("Making a preview.")
    parts = [shot_part(shot.shot_id) for shot in video.shots]
    there = {part: made_already(video, part, takes, seconds_of(laid)) for part in parts}
    there |= {line_part(line.line_id): current_take(video, line_part(line.line_id), takes) for line in video.lines}
    assembly = Assembly(video, laid, used_takes(video, there))
    whole = _frame(video)
    small = Frame(2 * round(whole.width / 4), 2 * round(whole.height / 4), whole.fps)
    async with step.scratch() as folder:
        stand_ins = {
            shot.shot_id: await _drawn_words(step, video, shot, seconds_of(laid)[shot.shot_id], draws[0], folder)
            for shot in video.shots
            if there[shot_part(shot.shot_id)] is None
        }
        silent = video.model_copy(update={"headline": ""})
        graphics = graphics_in(step, assembly, stand_ins)
        cards = await letter(step, silent, assembly.captions, small, folder, graphics)
        order = TitlesOrder(cards=(TitleCard(text=_PREVIEW, role="credit"),), width=small.width, height=small.height)
        mark = (await step.ask(order, video.settings, folder)).files[0].path
        # A first look shows soon what is said over what. How it will sound in the end takes longer, and is not judged by it.
        edits = replace(await edit_list(step, assembly, folder, stand_ins), frame=small, sound="plain")
        lettering = (*(one.piece for one in cards), Lettering(mark, 0, round(laid.places.seconds * 1000)))
        out = folder / "preview.mp4"
        try:
            await render_master(step.media, replace(edits, lettering=lettering), out, cuts_folder(step))
        except EditFailed as error:
            raise Trouble(f"The preview could not be put together. {error}") from None
        sha256 = await step.bench.files.keep(out)
    await step.video()  # raises when somebody changed it meanwhile, and then this shows what nobody wants any more
    await step.store.keep_preview(step.production_id, video.revision, sha256)
    return sha256


async def _drawn_words(
    step: Step, video: Production, shot: Shot, seconds: float, tool: Tool, folder: Path
) -> tuple[Path, str]:
    """What is said over a shot as a graphic, and the hash of its file."""
    order = await shot_order(step, video, shot, seconds + SETTLED_SECONDS)
    out = folder / f"words-{shot.shot_id}"
    out.mkdir(mode=0o700)
    plan = await tool.plan(order, out)
    if not plan.options:
        raise Trouble(plan.why_not or "The preview has nothing to show for one of its shots.")
    job = await within(tool.card, tool.start(order, plan.options[0], out.name, out))
    if job.state != "done" or not job.files:
        raise Trouble(job.reason or "A graphic for the preview could not be drawn.")
    return job.files[0].path, await asyncio.to_thread(file_sha256, job.files[0].path)


async def edit_list(
    step: Step, assembly: Assembly, folder: Path, stand_ins: Mapping[str, tuple[Path, str]] = MappingProxyType({})
) -> EditList:
    """Everything that decides the finished file, but for its lettering. `stand_ins` are the clips and their hashes for
    shots that have no take, as only a preview may have."""
    video, laid = assembly.video, assembly.laid
    joins = {shot.shot_id: shot.join for shot in video.shots}
    shots = []
    orders = {part: take.order for part, take in assembly.takes.items()}
    moving = {part for part, order in orders.items() if order.ability == "shot" and order.scene is not None}
    words = {
        graphic.shot_id: graphic.words
        for graphic in graphics_in(step, assembly, stand_ins)
        if shot_part(graphic.shot_id) not in moving  # a scene is another picture, and is seen from its beginning
    }
    before: GraphicWords | None = None
    for number, place in enumerate(laid.places.shots, 1):
        # The same words again just stay, and do not come up a second time.
        stays = words.get(place.shot_id) is not None and words.get(place.shot_id) == before
        before = words.get(place.shot_id)
        # Nor may a video open on the empty ground on which they come up.
        begins = SETTLED_SECONDS if stays or (number == 1 and before is not None) else 0.0
        if number == 1 and shot_part(place.shot_id) in moving:
            begins = _SCENE_BEGINS_SECONDS
        if place.shot_id in stand_ins:
            clip, sha256 = stand_ins[place.shot_id]
            shots.append(
                CutShot(clip=clip, clip_sha256=sha256, start_seconds=begins, frames=place.frames, number=number)
            )
            continue
        take = assembly.takes[shot_part(place.shot_id)]
        assert take.file_sha256 is not None
        clip = await _file_of(step, video, take)
        if begins and (take.seconds or 0) >= begins + place.frames / laid.places.fps:
            joins[place.shot_id] = "cut" if stays else joins[place.shot_id]
        else:
            begins = 0.0
        for at, (piece, frames) in enumerate(shared_out(take, place.frames, laid.places.fps)):
            # The shot's own join leads into its first piece. Within a shot one follows the other with a plain cut.
            join: Join = "cut" if at else joins[place.shot_id]
            shots.append(
                CutShot(
                    clip=clip,
                    clip_sha256=take.file_sha256,
                    start_seconds=piece.start_seconds + begins,
                    frames=frames,
                    focus=piece.focus,
                    framing=piece.framing,
                    join=join,
                    join_frames=_JOIN_FRAMES[join],
                    proved=(piece.start_seconds, piece.start_seconds + piece.seconds),
                    number=number,
                )
            )
    speech = []
    talking = {shot.shot_id for shot in video.shots if (one := assembly.takes.get(shot_part(shot.shot_id))) and speaks_itself(one)}
    for place in laid.places.shots:
        if place.shot_id in talking:
            # Lips and voice belong together, so what is heard there is the clip's own sound.
            take, fps = assembly.takes[shot_part(place.shot_id)], laid.places.fps
            clip, out = await _file_of(step, video, take), folder / f"said-{place.shot_id}.wav"
            begins = take.stretches[0].start_seconds
            sound = await sound_of(step.media, clip, begins, place.frames / fps, out)
            speech.append(Speech(sound, place.start_frame * 1000 // fps, in_clip=True))
    in_clips = {line.line_id for line in video.lines if line.in_picture and line.shot_id in talking}
    for line in laid.places.lines:
        if line.line_id in in_clips:
            continue
        sound = await _file_of(step, video, assembly.takes[line_part(line.line_id)])
        if laid.speed != 1:
            sound = await _faster(step, sound, laid.speed, folder / f"{line.line_id}.wav")
        speech.append(Speech(sound, line.start_ms))
    tune = assembly.takes.get(MUSIC)
    music = None
    if tune is not None:
        music = Music(await _file_of(step, video, tune), _MUSIC_DB.get(video.settings.music, -20.0))
    return EditList(_frame(video), tuple(shots), tuple(speech), music, sound=video.settings.sound)


async def _file_of(step: Step, video: Production, take: Take) -> Path:
    assert take.file_sha256 is not None
    try:
        return await step.kept_file(take.file_sha256)
    except FileLost as lost:
        raise Held(f"{part_name(video, take.part)} has to be made again. {lost}") from None


async def _faster(step: Step, sound: Path, speed: float, out: Path) -> Path:
    """The same speech in less time, at the same pitch."""
    look = ["-map", "0:a:0", "-af", f"atempo={speed:.4f}", "-c:a", "pcm_s16le"]
    await step.media.run([*reading(sound), *look, out], hard_seconds=300)
    return out


# --- Kept cuts


def cuts_folder(step: Step) -> Path:
    """The cuts of all videos. Each is named by what decides it, so a change elsewhere finds the old ones again."""
    folder = step.bench.folder / "cuts"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


async def clear_old_work(step: Step) -> None:
    """At most once a day, remove what no video has used for a month: cuts and the eye's answers, which can be had
    again, and what tools left of takes whose worker was killed."""
    folder = cuts_folder(step)
    told = folder / ".cleared"
    with suppress(FileNotFoundError):
        if time.time() - told.stat().st_mtime < _CLEAR_EVERY_SECONDS:
            return
    told.touch()
    await asyncio.to_thread(clear_unused, folder)
    await asyncio.to_thread(forget_old_answers, step.bench.folder)
    await asyncio.to_thread(clear_left_overs, step.bench.folder / "takes", _LEFT_TAKES_SECONDS)
