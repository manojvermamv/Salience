"""Putting the takes together into the finished file, with captions, lettering and credits."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from salience.studio.bench import Held, Step, Trouble, clear_left_overs
from salience.studio.contracts import Check, TitleCard, TitlesOrder
from salience.studio.edit.captions import Cue, SpokenPiece, cues, webvtt
from salience.studio.edit.editlist import CutShot, EditList, Frame, Lettering, Music, Speech, frame_for
from salience.studio.edit.ffmpeg import EditFailed, reading
from salience.studio.edit.master import clear_unused, render_master
from salience.studio.eyes import forget_old_answers
from salience.studio.files import FileLost, NoRoom
from salience.studio.jobs import part_name
from salience.studio.orders import made_already
from salience.studio.production import MUSIC, Production, Render, Take, current_take, line_part, shot_part
from salience.studio.rights import credits_of, used_takes
from salience.studio.shoot import seconds_of
from salience.studio.voices import Laid, laid_out

NOTE = "edited"  # the name of a check that only tells how something came out otherwise than wished
_JOIN_FRAMES = {"cut": 0, "crossfade": 15, "dip": 16}
_MUSIC_DB = {"quiet": -20.0, "lively": -16.0}
_HEADLINE_MS = 2500
_CARDS_AT_ONCE = 100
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
        """What is said, when. The words come from the script, and only their times from the voice."""
        lines = {line.line_id: line for line in self.video.lines}
        words = {take.take_id: take.words for take in self.laid.takes}
        return tuple(
            SpokenPiece(
                lines[place.line_id].text,
                place.start_ms,
                place.end_ms,
                words[self.takes[line_part(place.line_id)].take_id],
            )
            for place in self.laid.places.lines
        )

    @property
    def captions(self) -> tuple[Cue, ...]:
        return cues(self.pieces, end_ms=self.video.intent.duration_seconds * 1000)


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
    """Make the finished file and keep it, unless it is there already."""
    assembly = assembled(await step.video(), await step.takes())
    there = await current_render(step, assembly)
    if there is not None:
        return there
    video = assembly.video
    await step.pulse.doing("Putting the video together.")
    kept_cuts = _cuts(step)
    async with step.scratch() as folder:
        try:
            plain = await edit_list(step, assembly, folder)
            captions = assembly.captions
            lettering = await _lettering(step, video, captions, plain.frame, folder)
            whole = EditList(plain.frame, plain.shots, plain.speech, plain.music, lettering)
            out = folder / "video.mp4"
            await step.pulse.doing("Putting the video together.")
            made = await render_master(step.media, whole, out, kept_cuts, on_progress=lambda _: step.pulse.moved())
            sha256 = await step.bench.files.keep(out)
            captions_sha256 = None
            if captions:
                file = folder / "captions.vtt"
                file.write_text(webvtt(captions), encoding="utf-8")
                captions_sha256 = await step.bench.files.keep(file)
        except (EditFailed, NoRoom) as error:
            raise Trouble(f"The video could not be put together. {error}") from None
    render = await step.store.add_render(
        video,
        file_sha256=sha256,
        seconds=made.seconds,
        takes=assembly.ids,
        captions_sha256=captions_sha256,
        credits=credits_of(video, assembly.takes),
    )
    notes = [Check(name=NOTE, status="pass", says=note[:400], by="ffmpeg") for note in made.notes]
    return await step.store.render_checked(render.render_id, notes) if notes and not render.checks else render


async def edit_list(step: Step, assembly: Assembly, folder: Path) -> EditList:
    """Everything that decides the finished file, but for its lettering."""
    video, laid = assembly.video, assembly.laid
    joins = {shot.shot_id: shot.join for shot in video.shots}
    shots = []
    for place in laid.places.shots:
        take = assembly.takes[shot_part(place.shot_id)]
        assert take.file_sha256 is not None
        shots.append(
            CutShot(
                clip=await _file_of(step, video, take),
                clip_sha256=take.file_sha256,
                start_seconds=take.start_seconds,
                frames=place.frames,
                focus=take.focus or (0.5, 0.5),
                join=joins[place.shot_id],
                join_frames=_JOIN_FRAMES[joins[place.shot_id]],
            )
        )
    speech = []
    for line in laid.places.lines:
        sound = await _file_of(step, video, assembly.takes[line_part(line.line_id)])
        if laid.speed != 1:
            sound = await _faster(step, sound, laid.speed, folder / f"{line.line_id}.wav")
        speech.append(Speech(sound, line.start_ms))
    tune = assembly.takes.get(MUSIC)
    music = None
    if tune is not None:
        music = Music(await _file_of(step, video, tune), _MUSIC_DB.get(video.settings.music, -20.0))
    return EditList(frame_for(video.settings.aspect), tuple(shots), tuple(speech), music)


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


# --- Lettering


async def _lettering(
    step: Step, video: Production, captions: Sequence[Cue], frame: Frame, folder: Path
) -> tuple[Lettering, ...]:
    shown = [(TitleCard(text=cue.text, role="caption"), cue.start_ms, cue.end_ms) for cue in captions]
    if video.headline:
        end = min(_HEADLINE_MS, video.intent.duration_seconds * 1000)
        shown.insert(0, (TitleCard(text=video.headline, role="headline"), 0, end))
    cards = list(dict.fromkeys(card for card, _, _ in shown))
    pictures: dict[TitleCard, Path] = {}
    for at in range(0, len(cards), _CARDS_AT_ONCE):
        await step.pulse.doing("Lettering the captions.")
        some = tuple(cards[at : at + _CARDS_AT_ONCE])
        order = TitlesOrder(cards=some, width=frame.width, height=frame.height)
        job = await step.ask(order, video.settings, folder)
        if len(job.files) != len(some):
            raise Trouble("The tool that letters captions did not make every one of them.")
        pictures |= {card: file.path for card, file in zip(some, job.files, strict=True)}
    return tuple(Lettering(pictures[card], start, end) for card, start, end in shown)


# --- Kept cuts


def _cuts(step: Step) -> Path:
    """The cuts of all videos. Each is named by what decides it, so a change elsewhere finds the old ones again."""
    folder = step.bench.folder / "cuts"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


async def clear_old_work(step: Step) -> None:
    """At most once a day, remove what no video has used for a month: cuts and the eye's answers, which can be had
    again, and what tools left of takes whose worker was killed."""
    folder = _cuts(step)
    told = folder / ".cleared"
    with suppress(FileNotFoundError):
        if time.time() - told.stat().st_mtime < _CLEAR_EVERY_SECONDS:
            return
    told.touch()
    await asyncio.to_thread(clear_unused, folder)
    await asyncio.to_thread(forget_old_answers, step.bench.folder)
    await asyncio.to_thread(clear_left_overs, step.bench.folder / "takes", _LEFT_TAKES_SECONDS)
