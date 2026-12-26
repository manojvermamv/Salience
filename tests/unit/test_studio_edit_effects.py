"""The effects of a full sound: which events have one, and where and how loud it is in the finished sound."""

from __future__ import annotations

from dataclasses import replace
from itertools import accumulate
from pathlib import Path

import pytest

from salience.studio.edit.effects import MOST_WHOOSHES, Effect, cue_sheet
from salience.studio.edit.ffmpeg import Media
from salience.studio.edit.master import CutShot, EditList, Frame, Lettering, Music, Speech, render_master
from salience.studio.edit.sound import build_sound, measure_sound
from support.studio_clips import FFMPEG, FFPROBE, ffmpeg, level, loud, needs_ffmpeg, numbered, sha256, sound
from test_studio_edit_sound import samples

MEDIA = Media(Path(str(FFMPEG)), Path(str(FFPROBE)))
EDIT = EditList(Frame(108, 192), (CutShot(Path("clip.mp4"), "0" * 64, 0, 900),), sound="full")
CARD, MOVES = Path("card.png"), Path("moves.nut")


def whooshes(*at: float) -> list[float]:
    return [one.at for one in cue_sheet(EDIT, [("slide", moment) for moment in at])]


# --- What is on the cue sheet


def test_only_what_moves_across_the_picture_is_heard() -> None:
    kinds = ("cut", "crossfade", "dip", "slide", "wipe", "zoom")
    changes = [(kind, 2.0 * number) for number, kind in enumerate(kinds, 1)]
    assert cue_sheet(EDIT, changes) == (Effect("whoosh", 8), Effect("whoosh", 10), Effect("whoosh", 12))


def test_of_two_whooshes_that_are_too_close_the_later_one_is_left_out() -> None:
    assert whooshes(2, 3.1, 3.3, 4.4, 4.6) == [2, 3.3, 4.6]


def test_there_are_few_of_them_and_they_are_spread_over_the_whole_video() -> None:
    kept = whooshes(*range(2, 28, 2))
    assert len(kept) == MOST_WHOOSHES and (kept[0], kept[-1]) == (2, 26)
    assert min(later - before for before, later in zip(kept, kept[1:])) >= 4


def test_a_headline_pops_once_and_only_when_it_moves() -> None:
    def pops(*lettering: Lettering) -> list[Effect]:
        return list(cue_sheet(replace(EDIT, lettering=lettering), []))

    caption = Lettering(CARD, 0, 900, MOVES)
    assert pops(caption, Lettering(CARD, 0, 2500, role="headline")) == []
    (pop,) = pops(caption, Lettering(CARD, 1000, 2500, MOVES, role="headline"))
    # When its letters are half there, which is on the second picture.
    assert pop.kind == "pop" and 1.03 <= pop.at <= 1.07
    # At a cut to a shot that is shown whole it goes on in another place, and that is not a second headline.
    parts = [Lettering(CARD, *span, MOVES, role="headline") for span in ((0, 1500), (1500, 2500))]
    assert len(pops(*parts)) == 1


# --- What is heard of it


async def built(folder: Path, *effects: Effect, line: tuple[int, float] = (4000, 1.5), music: Music | None = None) -> Path:
    """Six seconds in which somebody, here a tone, speaks from a moment on."""
    folder.mkdir(exist_ok=True)
    start, seconds = line
    speech = (Speech(sound(folder / "speech.wav", seconds, hz=1000), start),)
    return await build_sound(
        MEDIA, speech=speech, music=music, frames=180, fps=30, loudness=-14, peak=-1, work=folder, full=True,
        effects=effects,
    )  # fmt: skip


def loudest(path: Path, start: float, end: float, *, seconds: float = 0.01) -> float:
    """The middle of the loudest hundredth of a second between two moments."""
    heard, width = samples(path, start, end - start), round(seconds * 48_000)
    power = [0.0, *accumulate(one * one for one in heard)]
    first = max(range(len(heard) - width), key=lambda at: power[at + width] - power[at])
    return start + (first + width / 2) / 48_000


async def loudness_at(path: Path, moment: float) -> float:
    """How loud 50 thousandths of a second are around a moment, on the scale on which voices are measured."""
    piece = path.with_name("piece.wav")
    cut = f"atrim={max(0, moment - 0.025)}:{moment + 0.025},asetpts=N/SR/TB"
    ffmpeg("-i", path, "-af", cut, "-c:a", "pcm_f32le", piece)
    heard = await measure_sound(MEDIA, piece)
    assert heard.loudness is not None
    return heard.loudness


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "at"), [("whoosh", 1.0), ("whoosh", 2.345), ("pop", 0.05), ("pop", 2.5)])
async def test_the_loudest_point_of_an_effect_lies_on_its_moment(tmp_path: Path, kind: str, at: float) -> None:
    made = await built(tmp_path, Effect(kind, at))  # type: ignore[arg-type]
    assert loudest(made, max(0, at - 0.5), at + 0.5) == pytest.approx(at, abs=0.005)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_whoosh_before_there_was_time_for_all_of_it_still_peaks_on_its_moment(tmp_path: Path) -> None:
    assert loudest(await built(tmp_path, Effect("whoosh", 0.1)), 0, 1) == pytest.approx(0.1, abs=0.005)


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["whoosh", "pop"])
async def test_an_effect_is_clearly_quieter_than_the_voice_and_more_so_under_it(tmp_path: Path, kind: str) -> None:
    alone = await built(tmp_path / "alone", Effect(kind, 2))  # type: ignore[arg-type]
    assert await loudness_at(alone, 2) == pytest.approx(-14 - 12, abs=1)
    assert loud(alone)[0] == pytest.approx(-14, abs=0.3) and loud(alone)[1] <= -1

    # Under a tone it is what is there beside the tone.
    under = await built(tmp_path / "under", Effect(kind, 2), line=(1000, 2))  # type: ignore[arg-type]
    without = await built(tmp_path / "without", line=(1000, 2))
    beside = tmp_path / "beside.wav"
    ffmpeg("-i", under, "-i", without, "-filter_complex", "[1]volume=-1[minus];[0][minus]amix=normalize=0",
           "-c:a", "pcm_f32le", beside)  # fmt: skip
    assert await loudness_at(beside, 2) == pytest.approx(-14 - 18, abs=1.5)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_whoosh_changes_neither_the_music_nor_the_words(tmp_path: Path) -> None:
    """The level of the whole is found by the voice, and an effect does not take part in that."""
    music = Music(sound(tmp_path / "music.wav", 6, hz=200))
    without = await built(tmp_path / "without", music=music)
    made = await built(tmp_path / "with", Effect("whoosh", 2), music=music)
    for start, end in ((0.5, 1.5), (4.1, 5.4)):
        assert level(made, start, end) == pytest.approx(level(without, start, end), abs=0.2)


# --- In a whole video


async def film(folder: Path, join: str, *, start: float = 1.0, **more: object) -> Path:
    clip = numbered(folder / "clip.mp4", frames=120)
    shots = (
        CutShot(clip, sha256(clip), 0, 60),
        CutShot(clip, sha256(clip), start, 60, join=join, join_frames=14),  # type: ignore[arg-type]
    )
    speech = (Speech(sound(folder / "speech.wav", 1.1, hz=1000), 2800),)
    edit = EditList(Frame(108, 192), shots, speech, **({"sound": "full"} | more))  # type: ignore[arg-type]
    await render_master(MEDIA, edit, folder / "out.mp4", folder / "cache")
    return folder / "out.mp4"


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize("join", ["slide", "wipe", "zoom"])
async def test_a_join_that_moves_is_heard_in_the_middle_of_its_movement(tmp_path: Path, join: str) -> None:
    assert loudest(await film(tmp_path, join), 1, 2.7) == pytest.approx(2, abs=0.005)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_join_that_could_only_begin_at_the_change_is_heard_later(tmp_path: Path) -> None:
    # The new clip has no picture before its start, so all 14 of the movement come after the change.
    assert loudest(await film(tmp_path, "slide", start=0), 1, 2.7) == pytest.approx(2 + 7 / 30, abs=0.005)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_slide_that_became_a_plain_cut_is_not_heard(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "short.mp4", frames=60)
    shots = (CutShot(clip, sha256(clip), 0, 60), CutShot(clip, sha256(clip), 0, 60, join="slide", join_frames=14))
    speech = (Speech(sound(tmp_path / "speech.wav", 1.1, hz=1000), 2800),)
    edit = EditList(Frame(108, 192), shots, speech, sound="full")
    made = await render_master(MEDIA, edit, tmp_path / "out.mp4", tmp_path / "cache")
    assert "plain cut" in made.notes[0]
    assert level(tmp_path / "out.mp4", 1.9, 2.3) == pytest.approx(-50, abs=1.5)


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize("quiet", [{"sound": "plain"}, {"join": "cut"}, {"join": "crossfade"}, {"join": "dip"}])
async def test_a_plain_sound_and_a_quiet_join_have_no_whoosh(tmp_path: Path, quiet: dict[str, str]) -> None:
    made = await film(tmp_path, quiet.get("join", "slide"), sound=quiet.get("sound", "full"))
    assert level(made, 1.9, 2.1) < -48
