"""The video's sound, built by itself: speech at its moments, and music that steps back while someone speaks.

A full sound also has clearer voices, a quiet room under all of it, so that no gap is dead, and the effects of `effects.py`. All of it is made by FFmpeg's own filters, so it is the same on every system.

It is made as plain samples, exactly as many as the picture needs, so sound and picture cannot drift apart however
long the files are that it is made from. It is also coded here, because coding changes its peaks, and only the coded
sound is what people hear.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from salience.studio.edit.editlist import Music, Speech
from salience.studio.edit.effects import MADE, Effect
from salience.studio.edit.ffmpeg import EditFailed, FileRefused, Media, reading

RATE = 48_000
DUCK_DB = 12.0
RAMP_SECONDS = 0.25
_FADE_OUT_SECONDS = 1.0
_LATE_SECONDS = 0.1  # how far speech may run past the end of the video: the breath after the last word
_SILENT_DB = -60.0
_NEAR_ENOUGH = 0.2  # LU
_ROUNDS = 8
# Coding the sound can raise a peak, so peaks are held this much lower before it. Hard beats rise by more. Then the
# sound is coded again with what they rose too far taken off as well, and a little more.
_PEAK_ROOM_DB = 1.0
_MORE_ROOM_DB = 0.3
_CODED_AGAIN = 2
# How far the loudest point of an effect lies below the voice, and how much further while somebody speaks. Nobody has
# published a tested distance: 12 dB is where to start, and with 6 more an effect is as loud as the music under the words.
_EFFECT_DB = 12.0
_EFFECT_DUCK_DB = 6.0
# What FFmpeg says when a sound is too quiet or too short for its loudness to be measured.
_UNMEASURED = -69.9

# What makes a voice clearer. It is brought to one level first, since the last two filters work from a level on, and a quiet
# recording would pass them untouched. The settings are milder ones than video makers use for voices: see section 4 of
# docs/research/2026-12-26-voices-and-sound.md. Many voices of services have been treated once already.
_VOICE_LUFS = -18.0
VOICE_TONE = (
    "highpass=f=80,"  # no voice is lower, only rumble and knocks on the table
    "equalizer=f=300:t=q:w=1:g=-2,"  # where voices sound as if they came out of a box
    "equalizer=f=3500:t=q:w=1:g=1.5"  # and where the consonants are that tell words apart
)
# At -20 dB, which takes 3 to 4 dB from the loud words of a voice at the level above.
_VOICE_EVEN = "acompressor=threshold=0.1:ratio=3:attack=8:release=120"
# After the others, since both make an "s" sharper beside the rest. On lines of a Mac's voice at the level above, 0.5 left
# an "s" as strong beside the vowels as it was spoken, 0.35 did nearly nothing and 0.6 dulled it by more than 6 dB.
_VOICE_SOFT = "deesser=i=0.5"

# The room: how loud it is, in dB below the loudest that a file can hold. That is 34 dB below the voice, where it is not
# noticed until it is gone. Of a room's noise the lowest and the highest tones are left out, which small speakers turn into
# rattle and hiss.
_ROOM_DB = -50.0
# What comes out of the filters below without a change of level, measured over 2, 8 and 60 seconds alike.
_ROOM_AS_MADE_DB = -49.3
_ROOM = "anoisesrc=c=brown:r={rate}:a=0.02:seed={seed},highpass=f=60,lowpass=f=6000,atrim=end_sample={samples}"
# One for each ear, since the same noise in both seems to come from inside the head. They are fixed, so that the same video
# always has the same sound.
_ROOM_SEEDS = (7, 8)

_STEREO = f"aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=N/SR/TB"
_SAMPLES = ["-c:a", "pcm_f32le"]
_LOUDNESS = re.compile(r"^\s+I: +(\S+) LUFS")
_PEAK = re.compile(r"^\s+Peak: +(\S+) dBFS")


@dataclass(frozen=True)
class Heard:
    """A sound as it will be in the video. `loudness` is in LUFS and `peak` in dB; None means it is silent."""

    seconds: float
    loudness: float | None
    peak: float | None


async def measure_sound(media: Media, path: Path, *, seconds: float | None = None, strict: bool = False) -> Heard:
    """Measure a sound, or only its first `seconds`. When `strict`, any fault in the file is a refusal."""
    part = ["-xerror"] if strict else []
    if seconds is not None:
        part += ["-t", f"{seconds:.6f}"]
    look = ["-map", "0:a:0", "-af", f"{_STEREO},ebur128=peak=true:framelog=quiet", "-f", "null", "-"]
    ran = await media.run([*part, *reading(path), *look], hard_seconds=300)
    loudness, peak = _last(_LOUDNESS, ran.said), _last(_PEAK, ran.said)
    if peak is None or peak < _SILENT_DB:
        return Heard(ran.seconds, None, None)
    if loudness is None or loudness <= _UNMEASURED:
        # Loudness needs almost half a second. A single short word has it when it is heard over and over.
        again = await media.run(["-stream_loop", "20", *reading(path), *look], hard_seconds=300)
        loudness = _last(_LOUDNESS, again.said)
    if loudness is None or loudness <= _UNMEASURED:
        return Heard(ran.seconds, None, None)
    return Heard(ran.seconds, loudness, peak)


async def one_after_the_other(
    media: Media, sounds: Sequence[tuple[Path, float]], seconds: float, out: Path
) -> Path:
    """Sounds at their moments on one track of exactly this length, as plain samples. The same ones give the same file."""
    inputs = [part for path, _ in sounds for part in reading(path)]
    plain = f"aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=mono,asetpts=N/SR/TB"
    chains = [f"[{at}:a:0]{plain},adelay={round(start * RATE)}S:all=1[part{at}]" for at, (_, start) in enumerate(sounds)]
    samples = round(seconds * RATE)
    chains.append(f"anullsrc=r={RATE}:cl=mono,aformat=sample_fmts=fltp,atrim=end_sample={samples}[quiet]")
    parts = "".join(f"[part{at}]" for at in range(len(sounds)))
    mix = f"[quiet]{parts}amix=inputs={len(sounds) + 1}:normalize=0:duration=first,atrim=end_sample={samples}[mixed]"
    save = ["-map", "[mixed]", "-c:a", "pcm_s16le", "-map_metadata", "-1", "-bitexact"]
    await media.run([*inputs, "-filter_complex", ";".join([*chains, mix]), *save, out], hard_seconds=120)
    return out


async def sound_of(media: Media, clip: Path, start: float, seconds: float, out: Path) -> Path:
    """The sound of a stretch of a clip, as plain samples of exactly that length."""
    samples = round(seconds * RATE)
    look = f"[0:a:0]{_STEREO},atrim=start_sample={round(start * RATE)},asetpts=N/SR/TB,apad,atrim=end_sample={samples}[sound]"
    save = ["-map", "[sound]", *_SAMPLES, "-map_metadata", "-1", "-bitexact"]
    await media.run([*reading(clip), "-filter_complex", look, *save, out], hard_seconds=120)
    return out


async def build_sound(
    media: Media,
    *,
    speech: Sequence[Speech],
    music: Music | None,
    frames: int,
    fps: int,
    loudness: float,
    peak: float,
    work: Path,
    full: bool = False,
    effects: Sequence[Effect] = (),
) -> Path:
    """Write the whole sound into `work`, coded as it will be in the video and exactly as long as `frames` pictures.

    With `full`, voices are made clearer, a quiet room lies under the whole, and `effects` are heard. No word moves by that, and the loudness is
    the same. A video in which nothing is to be heard stays silent, since it has no gap that would need a room.

    Its peaks can still be above `peak` when holding them down has not helped. The check of the video says so.
    """
    samples = round(frames * RATE / fps)
    mixed = await _mix(media, speech, music, samples, loudness, work, full=full, effects=effects)
    if not speech and music is None:
        return await _code(media, mixed, work)
    ceiling = peak - _PEAK_ROOM_DB
    for _ in range(1 + _CODED_AGAIN):
        coded = await _code(media, await _bring_to(media, mixed, samples, loudness, ceiling, work), work)
        heard = await measure_sound(media, coded, strict=True)
        if heard.peak is None or heard.peak <= peak:
            break
        ceiling -= heard.peak - peak + _MORE_ROOM_DB
    return coded


async def _code(media: Media, sound: Path, work: Path) -> Path:
    out = work / "sound.m4a"
    save = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "256k", "-map_metadata", "-1", "-bitexact"]
    # The file counts its length in samples, or it would be rounded to thousandths of a second.
    save += ["-movie_timescale", str(RATE)]
    await media.run([*reading(sound), *save, out], hard_seconds=300)
    return out


async def _mix(
    media: Media,
    speech: Sequence[Speech],
    music: Music | None,
    samples: int,
    loudness: float,
    work: Path,
    *,
    full: bool,
    effects: Sequence[Effect],
) -> Path:
    length = samples / RATE
    inputs: list[str | Path] = []
    chains: list[str] = []
    spoken: list[tuple[float, float]] = []
    for at, piece in enumerate(speech):
        start = piece.start_ms / 1000
        what = f"The speech at {start:.1f} seconds"
        heard, sound = await _measured(media, piece.sound, what), piece.sound
        if full:
            sound = await _made_clearer(media, piece, heard, work / f"voice-{at}.wav")
            heard = await _measured(media, sound, what)
        late = start + heard.seconds - length
        if late > _LATE_SECONDS:
            raise EditFailed(f"{what} goes on {late:.1f} seconds after the video has ended.")
        inputs += reading(sound)
        # Each line is levelled by itself, because one voice can speak every line at another level.
        gain = loudness - (heard.loudness or 0)
        delay = f"adelay={round(piece.start_ms * RATE / 1000)}S:all=1"
        chains.append(f"[{at}:a:0]{_STEREO},volume={gain:.2f}dB,{delay}[part{at}]")
        spoken.append((start, start + heard.seconds))
    if music is not None:
        heard = await _measured(media, music.sound, "The music", seconds=length)
        inputs += ["-stream_loop", "-1", *reading(music.sound)]
        gain = music.level_db - (heard.loudness or 0)
        fade = min(_FADE_OUT_SECONDS, length)
        chains.append(
            f"[{len(speech)}:a:0]{_STEREO},atrim=end_sample={samples},volume={gain:.2f}dB,{_ducking(spoken)}"
            f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}[part{len(speech)}]"
        )
    if full and chains:
        # All of it is made louder in the end when there is only music, which is lower than speech by itself.
        later = 0.0 if speech or music is None else loudness - music.level_db
        chains.append(_room(samples, _ROOM_DB - later, f"part{len(chains)}"))
        if effects:
            chains.append(_effects(effects, loudness - later - _EFFECT_DB, spoken, f"part{len(chains)}"))
    # The silence decides the length and keeps the graph the same when there is nothing else.
    chains.append(f"anullsrc=r={RATE}:cl=stereo,aformat=sample_fmts=fltp,atrim=end_sample={samples}[quiet]")
    parts = "".join(f"[part{at}]" for at in range(len(chains) - 1))
    mix = f"[quiet]{parts}amix=inputs={len(chains)}:normalize=0:duration=first,atrim=end_sample={samples}[mixed]"
    out = work / "mixed.wav"
    graph = ["-filter_complex", ";".join([*chains, mix]), "-map", "[mixed]"]
    await media.run([*inputs, *graph, *_SAMPLES, out], hard_seconds=120 + 5 * length)
    return out


async def _made_clearer(media: Media, piece: Speech, heard: Heard, out: Path) -> Path:
    """A voice as it is heard in a full sound: as long as before, with every word where it was.

    A clip's own sound gets the same tone, so that a voice in the picture and one that is only heard sound like one video.
    But its loud words are not held down: whatever else is in that sound, such as a street or a room, would come up between
    the words and go down again under them.
    """
    level = f"volume={_VOICE_LUFS - (heard.loudness or 0):.2f}dB"
    chain = [_STEREO, level, VOICE_TONE, *([] if piece.in_clip else [_VOICE_EVEN]), _VOICE_SOFT]
    save = ["-map", "0:a:0", "-af", ",".join(chain), *_SAMPLES, "-map_metadata", "-1", "-bitexact"]
    await media.run([*reading(piece.sound), *save, out], hard_seconds=120)
    return out


def _room(samples: int, level: float, name: str) -> str:
    """The filters that make the noise of a quiet room, without a break from the first moment to the last."""
    ears = [_ROOM.format(rate=RATE, seed=seed, samples=samples) for seed in _ROOM_SEEDS]
    both = f"join=inputs=2:channel_layout=stereo,volume={level - _ROOM_AS_MADE_DB:.2f}dB,aformat=sample_fmts=fltp"
    return f"{ears[0]}[left];{ears[1]}[right];[left][right]{both}[{name}]"


def _effects(effects: Sequence[Effect], loudness: float, spoken: Sequence[tuple[float, float]], name: str) -> str:
    """The filters that make every effect, put its loudest point on its moment, and lower it while someone speaks."""
    chains = []
    for at, effect in enumerate(effects):
        made = MADE[effect.kind]
        starts = round((effect.at - made.peak) * RATE)
        # One that would begin before the video does is only heard from there on.
        cut = f"atrim=start_sample={-starts},asetpts=N/SR/TB," if starts < 0 else ""
        level = f"volume={loudness - made.loudness:.2f}dB"
        chains.append(f"{made.source},{cut}{_STEREO},{level},adelay={max(0, starts)}S:all=1[effect{at}]")
    all_of_them = "".join(f"[effect{at}]" for at in range(len(effects)))
    mix = f"amix=inputs={len(effects)}:normalize=0,asetpts=N/SR/TB"
    chains.append(f"{all_of_them}{mix},{_ducking(spoken, _EFFECT_DUCK_DB)}aformat=sample_fmts=fltp[{name}]")
    return ";".join(chains)


async def _measured(media: Media, path: Path, what: str, *, seconds: float | None = None) -> Heard:
    try:
        heard = await measure_sound(media, path, seconds=seconds)
    except FileRefused:
        raise EditFailed(f"{what} could not be read as sound.") from None
    if heard.loudness is None:
        raise EditFailed(f"{what} is silent.")
    return heard


def _ducking(spoken: Sequence[tuple[float, float]], by: float = DUCK_DB) -> str:
    """Filters that lower the music while someone speaks, and have it down when the first word comes."""
    joined: list[tuple[float, float]] = []
    for start, end in sorted(spoken):
        # Where the music has no time to come up and go down again, it stays down.
        if joined and start - joined[-1][1] < 2 * RAMP_SECONDS:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    if not joined:
        return ""
    down = "+".join(
        f"clip(min(t-{start - RAMP_SECONDS:.3f},{end + RAMP_SECONDS:.3f}-t)/{RAMP_SECONDS},0,1)"
        for start, end in joined
    )
    # The level is worked out once for each piece of sound, so the pieces are made too short to hear the steps.
    return f"asetnsamples=n=240,volume=volume='pow(10,-{by / 20}*({down}))':eval=frame,"


async def _bring_to(media: Media, mixed: Path, samples: int, loudness: float, ceiling: float, work: Path) -> Path:
    """Measure, change the level, and measure again, so that the result is known and not hoped for.

    One gain for the whole sound is enough, unless that would push its peaks too high. Then they are held down,
    which takes a little loudness away, and the next round puts it back.
    """
    out = work / "level.wav"
    before = await measure_sound(media, mixed)
    if before.loudness is None or before.peak is None:
        raise EditFailed("The sound of the video came out silent.")
    gain = loudness - before.loudness
    for _ in range(_ROUNDS):
        change = f"volume={gain:.2f}dB"
        if before.peak + gain > ceiling:
            # Peaks between two samples count as well, so they are looked for at four times the rate.
            limit = f"alimiter=limit={10 ** (ceiling / 20):.5f}:attack=1:release=60:level=0:latency=1"
            change += f",aresample={4 * RATE},{limit},aresample={RATE}"
        exact = f"apad,atrim=end_sample={samples}"
        hard = 120 + 5 * samples / RATE
        await media.run([*reading(mixed), "-af", f"{change},{exact}", *_SAMPLES, out], hard_seconds=hard)
        after = await measure_sound(media, out)
        missing = loudness - (after.loudness if after.loudness is not None else before.loudness)
        if abs(missing) <= _NEAR_ENOUGH:
            break
        gain += missing
    return out


def _last(pattern: re.Pattern[str], said: Sequence[str]) -> float | None:
    found = [match[1] for line in said if (match := pattern.match(line))]
    return float(found[-1]) if found else None
