from __future__ import annotations

from array import array
from math import sqrt, sumprod
from pathlib import Path

import pytest

from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.sound import Music, Speech, build_sound, measure_sound
from support.studio_clips import FFMPEG, FFPROBE, ffmpeg, ffprobe, level, loud, needs_ffmpeg, sha256, sound

pytestmark = [needs_ffmpeg, pytest.mark.asyncio]
MEDIA = Media(Path(str(FFMPEG)), Path(str(FFPROBE)))
LOW, HIGH = 200, 3000  # music and speech in these tests, far enough apart to be told from each other


async def build(
    tmp_path: Path,
    speech: tuple[Speech, ...],
    music: Music | None = None,
    *,
    frames: int = 180,
    loudness: float = -14,
    **more: object,
) -> Path:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return await build_sound(
        MEDIA, speech=speech, music=music, frames=frames, fps=30, loudness=loudness, peak=-1, work=work, **more  # type: ignore[arg-type]
    )


def music_at(path: Path, start: float, end: float) -> float:
    return level(path, start, end, below_hz=500)


@pytest.mark.parametrize("frames", [31, 150, 181])
async def test_the_sound_is_exactly_as_long_as_the_picture(tmp_path: Path, frames: int) -> None:
    speech = Speech(sound(tmp_path / "speech.mp3", 0.7, hz=HIGH, rate=22_050), 100)
    music = Music(sound(tmp_path / "music.mp3", 9, hz=LOW, rate=44_100))

    made = await build(tmp_path, (speech,), music, frames=frames)

    entries = "stream=codec_name,sample_rate,channels,duration_ts"
    assert ffprobe(made, entries) == ["aac", "48000", "2", str(frames * 1600)]


async def test_speech_starts_at_its_moment(tmp_path: Path) -> None:
    speech = tuple(Speech(sound(tmp_path / f"{at}.wav", 0.5, hz=HIGH), at) for at in (1000, 2345))

    made = await build(tmp_path, speech)

    assert level(made, 0, 0.998) < -80
    assert level(made, 1.0, 1.01) > -30
    assert level(made, 1.51, 2.343) < -80
    assert level(made, 2.345, 2.355) > -30


async def test_quiet_and_loud_lines_come_out_alike(tmp_path: Path) -> None:
    speech = (
        Speech(sound(tmp_path / "quiet.wav", 1, hz=HIGH, db=-38), 500),
        Speech(sound(tmp_path / "loud.wav", 1, hz=HIGH, db=-8), 2500),
    )

    made = await build(tmp_path, speech)

    assert level(made, 0.6, 1.4) == pytest.approx(level(made, 2.6, 3.4), abs=0.5)


async def test_music_goes_down_12_db_under_speech_and_comes_back(tmp_path: Path) -> None:
    speech = Speech(sound(tmp_path / "speech.wav", 2, hz=HIGH), 2000)
    music = Music(sound(tmp_path / "music.wav", 10, hz=LOW))

    made = await build(tmp_path, (speech,), music)

    before, under, after = music_at(made, 1.0, 1.7), music_at(made, 2.05, 3.9), music_at(made, 4.35, 4.9)
    assert before - under == pytest.approx(12, abs=0.6)
    assert after - under == pytest.approx(12, abs=0.6)
    # Half way down half way through the quarter second before the first word.
    assert before - music_at(made, 1.86, 1.89) == pytest.approx(6, abs=1.5)


async def test_music_does_not_pump_between_two_close_lines(tmp_path: Path) -> None:
    speech = tuple(Speech(sound(tmp_path / f"{at}.wav", 1, hz=HIGH), at) for at in (500, 1900, 4400))
    music = Music(sound(tmp_path / "music.wav", 10, hz=LOW))

    made = await build(tmp_path, speech, music)

    assert music_at(made, 1.6, 1.8) == pytest.approx(music_at(made, 0.6, 1.4), abs=0.6)
    assert music_at(made, 3.3, 4.0) - music_at(made, 0.6, 1.4) == pytest.approx(12, abs=0.8)


async def test_a_quiet_and_a_loud_recording_of_music_give_the_same_level(tmp_path: Path) -> None:
    speech = (Speech(sound(tmp_path / "speech.wav", 1, hz=HIGH), 3000),)

    levels = []
    for db in (-40, -6):
        made = await build(tmp_path, speech, Music(sound(tmp_path / f"{db}.wav", 10, hz=LOW, db=db)))
        levels.append(music_at(made, 0.5, 2.5))

    assert levels[0] == pytest.approx(levels[1], abs=0.5)


async def test_the_music_level_can_be_chosen(tmp_path: Path) -> None:
    speech = (Speech(sound(tmp_path / "speech.wav", 3, hz=HIGH), 2500),)
    tune = sound(tmp_path / "music.wav", 10, hz=LOW)

    levels = [music_at(await build(tmp_path, speech, Music(tune, level)), 0.5, 2.1) for level in (-20, -30)]

    assert levels[0] - levels[1] == pytest.approx(10, abs=1.5)


@pytest.mark.parametrize("kind", ["mp3", "opus", "flac", "m4a", "wav"])
async def test_music_that_is_too_short_goes_on(tmp_path: Path, kind: str) -> None:
    made = await build(tmp_path, (), Music(sound(tmp_path / f"music.{kind}", 1.3, hz=LOW)))

    assert min(level(made, at / 2, at / 2 + 0.5) for at in range(9)) > -30


async def test_music_does_not_stop_dead_at_the_end(tmp_path: Path) -> None:
    made = await build(tmp_path, (), Music(sound(tmp_path / "music.wav", 10, hz=LOW)))

    assert level(made, 5.9, 6.0) < level(made, 4, 4.5) - 15


async def test_loudness_and_peaks_are_right_even_for_sound_with_sharp_peaks(tmp_path: Path) -> None:
    # Quiet noise with a loud click each half second: raising it as a whole would break the limit for peaks.
    clicks = "0.03*random(0)+0.9*lt(mod(t,0.5),0.002)"
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='{clicks}':d=5:s=48000", tmp_path / "sharp.wav")

    made = await build(tmp_path, (Speech(tmp_path / "sharp.wav", 200),))

    loudness, peak = loud(made)
    assert loudness == pytest.approx(-14, abs=1)
    assert peak <= -1


@pytest.mark.parametrize("target", [-14, -20])
async def test_loudness_is_brought_to_what_was_asked(tmp_path: Path, target: float) -> None:
    speech = (Speech(sound(tmp_path / "speech.wav", 2, hz=HIGH), 1000),)
    music = Music(sound(tmp_path / "music.wav", 10, hz=LOW))

    assert loud(await build(tmp_path, speech, music, loudness=target))[0] == pytest.approx(target, abs=0.3)


async def test_the_sound_is_coded_again_at_most_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    too_loud = tmp_path / "loud.wav"
    ffmpeg("-f", "lavfi", "-i", "aevalsrc='sin(2*PI*1000*t)|sin(2*PI*1000*t)':d=1:s=48000", too_loud)
    coded: list[Path] = []

    async def stubborn(media: Media, level: Path, work: Path) -> Path:
        coded.append(level)
        return too_loud

    monkeypatch.setattr("salience.studio.edit.sound._code", stubborn)
    made = await build(tmp_path, (Speech(sound(tmp_path / "speech.wav", 1, hz=HIGH), 0),))

    # It is given back as it is: the check of the finished video measures it and says what is wrong.
    assert made == too_loud
    assert len(coded) == 3


async def test_limiting_does_not_move_the_sound_in_time(tmp_path: Path) -> None:
    clicks = "0.01*sin(2*PI*300*t)+0.9*between(t,1,1.002)"
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='{clicks}':d=3:s=48000", tmp_path / "click.wav")

    made = await build(tmp_path, (Speech(tmp_path / "click.wav", 0),))

    click = level(made, 1.0, 1.002)
    assert click > level(made, 0.99, 0.998) + 6
    assert click > level(made, 1.004, 1.012) + 6


async def test_a_very_short_word_is_as_loud_as_the_rest(tmp_path: Path) -> None:
    speech = (
        Speech(sound(tmp_path / "long.wav", 2, hz=HIGH), 0),
        Speech(sound(tmp_path / "short.wav", 0.25, hz=HIGH, db=-30), 3000),
    )

    made = await build(tmp_path, speech)

    assert level(made, 3.05, 3.2) == pytest.approx(level(made, 0.5, 1.5), abs=1)


async def test_nothing_planned_is_silence_of_the_right_length(tmp_path: Path) -> None:
    made = await build(tmp_path, ())

    assert ffprobe(made, "stream=duration_ts") == ["288000"]
    assert level(made, 0, 6) < -80


@pytest.mark.parametrize(
    ("part", "sentence"),
    [("speech", "The speech at 1.5 seconds is silent."), ("music", "The music is silent.")],
)
async def test_silence_in_place_of_sound_is_refused(tmp_path: Path, part: str, sentence: str) -> None:
    ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:d=2", "-t", "2", tmp_path / "silent.wav")
    silent = tmp_path / "silent.wav"

    with pytest.raises(EditFailed) as refused:
        if part == "speech":
            await build(tmp_path, (Speech(silent, 1500),))
        else:
            await build(tmp_path, (), Music(silent))

    assert str(refused.value) == sentence


async def test_speech_is_never_cut_off_at_the_end(tmp_path: Path) -> None:
    speech = Speech(sound(tmp_path / "speech.wav", 2, hz=HIGH), 5000)

    with pytest.raises(EditFailed) as refused:
        await build(tmp_path, (speech,))

    assert str(refused.value) == "The speech at 5.0 seconds goes on 1.0 seconds after the video has ended."


async def test_a_file_without_sound_is_refused(tmp_path: Path) -> None:
    (tmp_path / "speech.wav").write_text("Not found")

    with pytest.raises(EditFailed, match="The speech at 0.0 seconds could not be read as sound."):
        await build(tmp_path, (Speech(tmp_path / "speech.wav", 0),))


async def test_odd_names_work_for_sound(tmp_path: Path) -> None:
    speech = Speech(sound(tmp_path / "-it's 100% %d.wav", 1, hz=HIGH), 0)
    music = Music(sound(tmp_path / 'the "best" tune: [1], 🎵.mp3', 2, hz=LOW))

    assert (await build(tmp_path, (speech,), music)).is_file()


async def test_measuring_a_sound(tmp_path: Path) -> None:
    tone = tmp_path / "tone.wav"
    ffmpeg("-f", "lavfi", "-i", "aevalsrc='0.1*sin(2*PI*1000*t)|0.1*sin(2*PI*1000*t)':d=2:s=48000", tone)

    found = await measure_sound(MEDIA, tone)

    assert found.seconds == pytest.approx(2, abs=0.05)
    assert found.peak == pytest.approx(-20, abs=0.2)
    assert found.loudness == pytest.approx(-20, abs=0.5)


# --- The full sound: voices


def made_by(path: Path, formula: str, seconds: float) -> Path:
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='{formula}':d={seconds}:s=48000", "-c:a", "pcm_f32le", path)
    return path


def samples(path: Path, start: float, seconds: float) -> list[float]:
    """The sound from a moment on, 48,000 numbers a second."""
    raw = path.with_name(f"{path.name}.raw")
    cut = f"atrim={start}:{start + seconds}"
    ffmpeg("-i", path, "-map", "0:a:0", "-af", cut, "-ac", "1", "-ar", "48000", "-f", "f32le", raw)
    read = array("f")
    read.frombytes(raw.read_bytes())
    return read.tolist()


def how_late(one: list[float], other: list[float], *, most: int = 240) -> tuple[float, float]:
    """By how many milliseconds the second sound follows the first where both are most alike, and how much they are."""
    middle = one[most:-most]
    length = len(middle)
    like = {shift: sumprod(middle, other[most + shift : most + shift + length]) for shift in range(-most, most + 1)}
    best = max(like, key=lambda shift: like[shift])
    there = other[most + best : most + best + length]
    return best / 48, like[best] / sqrt(sumprod(middle, middle) * sumprod(there, there))


def band(path: Path, start: float, end: float, hz: int) -> float:
    """The level of one tone among others, in dB."""
    only = f"atrim={start}:{end},bandpass=f={hz}:t=q:w=8,bandpass=f={hz}:t=q:w=8,volumedetect"
    said = ffmpeg("-i", path, "-map", "0:a:0", "-af", only, "-f", "null", "-")
    return float(said.split("mean_volume: ")[1].split(" dB")[0])


# Something like a voice: a buzz of 130 a second with its overtones, in syllables, that begins and ends in words.
VOICE = "+".join(f"{0.12 / n:.3f}*sin(2*PI*{130 * n}*t+{n * n})" for n in range(1, 24))
SYLLABLES = f"({VOICE})*pow(sin(PI*mod(t,0.31)/0.31),2)*(0.4+0.6*lt(mod(t,1.2),0.6))"


@pytest.mark.parametrize("in_clip", [False, True])
async def test_a_clearer_voice_has_every_word_where_it_was(tmp_path: Path, in_clip: bool) -> None:
    line = made_by(tmp_path / "line.wav", SYLLABLES, 2.4)
    speech = (Speech(line, 1234, in_clip=in_clip),)

    plain, full = tmp_path / "plain", tmp_path / "full"
    plain.mkdir(), full.mkdir()
    before, after = await build(plain, speech), await build(full, speech, full=True)

    assert ffprobe(before, "stream=duration_ts") == ffprobe(after, "stream=duration_ts") == ["288000"]
    for word in (1.3, 2.4):  # near the beginning and near the end, so nothing is stretched between them
        late, alike = how_late(samples(before, word, 1), samples(after, word, 1))
        assert abs(late) <= 0.5 and alike > 0.7
    assert loud(after)[0] == pytest.approx(-14, abs=0.3) and loud(after)[1] <= -1


async def test_a_clearer_voice_has_less_rumble_less_mud_and_a_little_more_presence(tmp_path: Path) -> None:
    tones = "+".join(f"0.05*sin(2*PI*{hz}*t)" for hz in (40, 300, 1000, 3500))
    speech = (Speech(made_by(tmp_path / "tones.wav", tones, 3), 0),)
    plain, full = tmp_path / "plain", tmp_path / "full"
    plain.mkdir(), full.mkdir()
    before, after = await build(plain, speech, frames=90), await build(full, speech, frames=90, full=True)

    def beside_the_middle(path: Path, hz: int) -> float:
        return band(path, 1, 2.5, hz) - band(path, 1, 2.5, 1000)

    changed = {hz: beside_the_middle(after, hz) - beside_the_middle(before, hz) for hz in (40, 300, 3500)}
    assert changed[40] < -8
    assert changed[300] == pytest.approx(-2, abs=0.7) and changed[3500] == pytest.approx(1.5, abs=0.7)


async def test_soft_words_come_nearer_to_loud_ones_but_not_in_the_sound_of_a_clip(tmp_path: Path) -> None:
    """In a clip the rest of what is heard there would come up between the words as well."""
    line = made_by(tmp_path / "line.wav", "sin(2*PI*1000*t)*if(lt(t,0.6),0.3,0.1)", 3)

    async def apart(**how: object) -> float:
        in_clip = bool(how.pop("in_clip", False))
        made = await build(tmp_path, (Speech(line, 0, in_clip=in_clip),), frames=90, **how)
        return level(made, 0.2, 0.55) - level(made, 1.5, 2.9)

    assert await apart() == pytest.approx(9.5, abs=0.3)
    assert 4 < await apart(full=True) < 7.5
    assert await apart(full=True, in_clip=True) == pytest.approx(9.5, abs=0.3)


async def test_a_sharp_s_is_softened_and_the_voice_beside_it_is_not(tmp_path: Path) -> None:
    hiss = "0.25*sin(2*PI*7000*t)*between(mod(t,1),0.6,0.8)+0.25*sin(2*PI*500*t)*lt(mod(t,1),0.5)"
    speech = (Speech(made_by(tmp_path / "hiss.wav", hiss, 3), 0),)

    async def sharpness(**how: object) -> float:
        made = await build(tmp_path, speech, frames=90, **how)
        return level(made, 1.65, 1.78) - level(made, 1.1, 1.4)

    assert await sharpness(full=True) < await sharpness() - 3


@pytest.mark.parametrize("db", [-40, -6])
async def test_a_quiet_and_a_loud_recording_of_a_voice_are_treated_alike(tmp_path: Path, db: float) -> None:
    """What evens out a voice works from a level on, so the level it gets must not depend on the recording."""
    usual = made_by(tmp_path / "usual.wav", f"0.5*({SYLLABLES})", 2)
    other = tmp_path / "other.wav"
    ffmpeg("-i", usual, "-af", f"volume={db + 12}dB", "-c:a", "pcm_f32le", other)
    made = [await build(tmp_path / name, (Speech(line, 0),), frames=60, full=True) for name, line in
            (("a", usual), ("b", other)) if (tmp_path / name).mkdir() is None]  # fmt: skip

    late, alike = how_late(samples(made[0], 0.2, 1.5), samples(made[1], 0.2, 1.5))
    assert late == 0 and alike > 0.999


# --- The full sound: the room


async def test_between_two_lines_there_is_a_quiet_room_and_never_dead_silence(tmp_path: Path) -> None:
    line = made_by(tmp_path / "line.wav", SYLLABLES, 1.5)
    speech = (Speech(line, 500), Speech(line, 3000))

    made = await build(tmp_path, speech, full=True)
    for start, end in ((0, 0.45), (2.1, 2.95), (4.6, 5.9)):  # before, between and after them, to the very end
        assert level(made, start, end) == pytest.approx(-50, abs=1.5)
    # No moment of it is empty, not even one that nobody would notice.
    assert min(level(made, 2.1 + at / 50, 2.12 + at / 50) for at in range(40)) > -60
    assert loud(made)[0] == pytest.approx(-14, abs=0.3)

    assert level(await build(tmp_path, speech), 2.1, 2.95) < -80


async def test_the_room_stays_as_quiet_when_there_is_only_music(tmp_path: Path) -> None:
    """Without speech the whole is made louder, since music is laid under words that are not there."""
    tune = made_by(tmp_path / "music.wav", "0.3*sin(2*PI*200*t)*lt(mod(t,3),2)", 6)

    made = await build(tmp_path, (), Music(tune), full=True)

    assert level(made, 2.2, 2.9) == pytest.approx(-50, abs=1.5)


async def test_a_video_in_which_nothing_is_to_be_heard_stays_silent(tmp_path: Path) -> None:
    assert level(await build(tmp_path, (), full=True), 0, 6) < -80


async def test_the_same_video_has_the_same_sound_each_time(tmp_path: Path) -> None:
    speech = (Speech(made_by(tmp_path / "line.wav", SYLLABLES, 1), 500),)
    music = Music(sound(tmp_path / "music.mp3", 3, hz=LOW))

    made = [sha256(await build(tmp_path, speech, music, frames=90, full=True)) for _ in range(2)]

    assert made[0] == made[1]
