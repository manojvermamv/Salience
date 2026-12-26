"""What is asked of a tool for each part of a video, and what one more take of it could cost."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from salience.research.blame import names_a_wrong
from salience.studio.bench import Step
from salience.studio.contracts import (
    Ability,
    Check,
    Licence,
    MusicOrder,
    Order,
    PictureFile,
    ShotOrder,
    SoundFile,
    Spoken,
    VoiceOrder,
)
from salience.studio.edit.sound import one_after_the_other
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.names import NAMED, name_in
from salience.studio.production import (
    MUSIC,
    NARRATOR,
    Line,
    Production,
    SetShot,
    Shot,
    Take,
    VideoSettings,
    current_take,
    line_part,
    parts,
    said_in_picture,
    scene_of,
    shot_part,
    show_the_same,
    timeline,
    words_over,
)
from salience.studio.router import ToolRules
from salience.studio.scenes import Scene

# Asked for beyond a shot's place, since a clip often comes back a little shorter than ordered.
SPARE_SECONDS = 0.25
# A take may be so much shorter than its place, which is less than the last picture is held for.
TOLERANCE_SECONDS = 0.1
# A graphic is made so much longer than its shot. By then all its words are there, so where it follows another one with the
# same words it begins here, and the two look like one that stays.
SETTLED_SECONDS = 1.6
_FOR_A_CHANGE = 0.5  # in which a shot is still seen while the next one slides or fades in
_LATER_AT_MOST = 2
_BY_ORIGIN = {"recorded": 0, "picture": 1, "graphic": 2, "generated": 3}
DEFAULT_VOICE = "default"  # kept in the place of a voice whose tool names none
_MOODS = {
    "quiet": ("calm, quiet background music", ("calm piano", "ambient", "soft guitar")),
    "lively": ("lively, bright background music", ("upbeat", "happy", "energetic")),
}
_MUSIC_LICENCES: tuple[Licence, ...] = ("public-domain", "cc0", "cc-by", "cc-by-sa")


def rules_of(settings: VideoSettings) -> ToolRules:
    return ToolRules(settings.tools, settings.item_limit_micros, settings.first)


def allowed_tools(step: Step, video: Production, ability: Ability, scene: Scene | None = None) -> tuple[str, ...]:
    """The tools that may do this, in the goal's order. When it names none, every free one may: for a shot footage first,
    then a still picture, then a graphic. Those two only where the goal does not ask for footage alone. The one that the
    goal wants first comes before them.

    A shot with a `scene` is for the tools that draw it, and then for other graphics, so that the video gets done where
    these cannot work. No other shot is for them."""
    every = [tool.card for tool in step.bench.toolbox.with_ability(ability)]
    cards = [card for card in every if not card.limits.scenes]
    if scene is not None:
        draw = [card for card in every if scene.scene in card.limits.scenes]
        cards = [*draw, *(card for card in cards if card.origin == "graphic")]
        named = video.settings.tools.get(ability)
        return tuple(card.tool_id for card in cards if (card.free if named is None else card.tool_id in named))
    listed = video.settings.tools.get(ability)
    if listed is None:
        free = [card for card in cards if card.free]
        listed = tuple(card.tool_id for card in sorted(free, key=lambda card: _BY_ORIGIN.get(card.origin or "", 0)))
        first = video.settings.first.get(ability)
        listed = (first, *(one for one in listed if one != first)) if first is not None else listed
    only_scenes = {card.tool_id for card in every if card.limits.scenes}
    listed = tuple(tool_id for tool_id in listed if tool_id not in only_scenes)
    if ability != "shot" or video.intent.allow_still_fallback:
        return listed
    still = {card.tool_id for card in cards if card.origin in ("picture", "graphic")}
    return tuple(tool_id for tool_id in listed if tool_id not in still)


def put_off(takes: Sequence[Take]) -> dict[str, str]:
    """The tools for shots that asked twice in a row to come back later, with their names.

    A source that turns a program away does so for every file, however good its finds are. So for the rest of this
    video the others go first.
    """
    in_a_row: dict[str, int] = {}
    found: dict[str, str] = {}
    for take in takes:
        if take.part.startswith("shot:") and not take.unfinished:
            in_a_row[take.tool_id] = in_a_row.get(take.tool_id, 0) + 1 if take.again == "later" else 0
            if in_a_row[take.tool_id] == _LATER_AT_MOST:
                found[take.tool_id] = take.tool_name
    return found


def rules_for_shots(
    step: Step, video: Production, takes: Sequence[Take], without: Collection[str] = (), scene: Scene | None = None
) -> ToolRules:
    """The goal's rules, with the tools that were put off at the end and without those that cannot help here."""
    rules, late = rules_of(video.settings), put_off(takes)
    tools = [tool_id for tool_id in allowed_tools(step, video, "shot", scene) if tool_id not in without]
    in_order = sorted(tools, key=late.__contains__)  # keeps the order otherwise
    return ToolRules({**rules.allowed, "shot": tuple(in_order)}, rules.item_limit_micros)


# --- One order for each kind of part


def voices_of(video: Production, speaker: str) -> dict[str, str]:
    """A speaker's voices by tool id."""
    if speaker == NARRATOR:
        return video.settings.voices
    return next(one.voices for one in video.settings.cast if one.character_id == speaker)


def voice_order(video: Production, line: Line, voice: str | None) -> VoiceOrder:
    """What is said before and after is left out: it would decide how the line sounds, but not whether it is current."""
    return VoiceOrder(
        text=line.text,
        language=video.intent.language,
        voice=None if voice == DEFAULT_VOICE else voice,
        manner=video.settings.voice_manner,
    )


async def name_of_the_news(step: Step, video: Production, part: str, title: str) -> str | None:
    """What is spoken of over a shot, when the title of a film or picture names it. Not where the goal or a person says
    what the shot has to show, and not beside a word of blame: a picture of somebody would then accuse them."""
    shot = next((shot for shot in video.shots if shot_part(shot.shot_id) == part), None)
    words = words_over(video, shot.shot_id) if shot is not None and shot.action is None else None
    if shot is None or words is None or names_a_wrong(words.text, video.intent.language):
        return None
    changes = [record.change for record in await step.store.changes(video.production_id)]
    if any(isinstance(one, SetShot) and one.shot_id == shot.shot_id and one.wanted is not None for one in changes):
        return None
    return name_in(title, words.text)


def named_check(name: str, title: str) -> Check:
    says = f"Its source calls it “{title}”, so it shows {name}, which is spoken of here."
    return Check(name=NAMED, status="pass", says=cut_to_a_sentence(says), by="source")


async def shot_order(
    step: Step,
    video: Production,
    shot: Shot,
    seconds: float,
    *,
    search: Sequence[str] = (),
    refused: Sequence[str] = (),
    avoid: str = "",
) -> ShotOrder:
    """`seconds` is how long the shot's place is."""
    if video.is_story and _is_followed_by_a_change(video, shot):
        seconds += _FOR_A_CHANGE  # a clip that was ordered has no more than was asked for
    cast = {character.character_id: character for character in video.settings.cast}
    characters = tuple(cast[name] for name in shot.characters)
    pictures = [
        PictureFile(sha256=sha256, path=await step.kept_file(sha256))
        for character in characters
        for sha256 in character.pictures
    ]
    style = filter(None, [video.intent.visual_style.replace("_", " "), video.settings.look, shot.note])
    return ShotOrder(
        wanted=shot.wanted,
        avoid=avoid[:400],
        search=tuple(search or shot.search),
        # What a person asked for comes last, and is what must not be cut off.
        style=". ".join(style)[-400:],
        seconds=round(seconds + SPARE_SECONDS, 3),
        aspect=video.settings.aspect,
        camera=shot.camera,
        characters=characters,
        pictures=tuple(pictures),
        licences=video.settings.licences,
        already_refused=tuple(refused),
        words=words_over(video, shot.shot_id),
        scene=scene_of(video, shot),
        **await _said_in(step, video, shot, seconds),
    )


def _is_followed_by_a_change(video: Production, shot: Shot) -> bool:
    """Whether the shot after this one comes in while this one is still seen."""
    at = next(number for number, one in enumerate(video.shots) if one.shot_id == shot.shot_id)
    return at + 1 < len(video.shots) and video.shots[at + 1].join not in ("cut", "dip")


async def _said_in(step: Step, video: Production, shot: Shot, seconds: float) -> dict[str, Any]:
    """What the people of a shot say while they are seen, each line at its moment, with all of it as one sound once every
    line was spoken. So the voices, the language and the time are settled before a clip is paid for."""
    said = said_in_picture(video, shot.shot_id)
    if not said:
        return {}
    takes = await step.takes()
    places = timeline(video, takes)
    if places.why_not is not None:
        return {}
    begins = next(one.start_frame for one in places.shots if one.shot_id == shot.shot_id) * 1000 // places.fps
    when = {one.line_id: one for one in places.lines}
    speech, sounds = [], list[tuple[Path, float]]()
    for line in said:
        place = when[line.line_id]
        start = (place.start_ms - begins) / 1000
        speech.append(Spoken(speaker=line.speaker, text=line.text, start_seconds=start, seconds=(place.end_ms - place.start_ms) / 1000))
        take = current_take(video, line_part(line.line_id), takes)
        if take is not None and take.file_sha256 is not None:
            sounds.append((await step.kept_file(take.file_sha256), start))
    given: dict[str, Any] = {"speech": tuple(speech), "language": video.intent.language}
    if len(sounds) == len(said) and _have_voices_of_their_own(video):
        async with step.scratch() as folder:
            whole = await one_after_the_other(step.media, sounds, max(2.0, seconds + SPARE_SECONDS), folder / "speech.wav")
            sha256 = await step.bench.files.keep(whole)
        given["speech_sound"] = SoundFile(sha256=sha256, path=await step.kept_file(sha256))
    return given


def _have_voices_of_their_own(video: Production) -> bool:
    """Whether everybody who is seen speaking has another voice. Where two share one, the recordings would give two people
    the same voice, so an artist is rather given the words alone and finds a voice for each."""
    speakers = {line.speaker for line in video.lines if line.in_picture}
    voices = {tuple(sorted(voices_of(video, speaker).items())) for speaker in speakers}
    return len(voices) == len(speakers)


def items_had(takes: Sequence[Take], part: str) -> tuple[str, ...]:
    """What was already found for a part. One can be taken again when its take was only stopped, or its source was
    busy."""
    mine = [take for take in takes if take.part == part and take.state != "cancelled" and take.again != "later"]
    return tuple(dict.fromkeys(take.source.item for take in mine if take.source is not None))


def items_of_others(video: Production, part: str, takes: Sequence[Take]) -> tuple[str, ...]:
    """The recorded footage that other shots have or are getting, which this one must not show again."""
    items = []
    for shot in video.shots:
        other = shot_part(shot.shot_id)
        if other != part:
            there = current_take(video, other, takes)
            items += [
                take.source.item
                for take in takes
                if take.part == other and take.source is not None and (take == there or take.unfinished)
            ]
    return tuple(dict.fromkeys(items))


def music_order(video: Production, refused: Sequence[str] = ()) -> MusicOrder:
    music = video.music
    assert music is not None
    mood, search = _MOODS["lively" if video.settings.music == "lively" else "quiet"]
    return MusicOrder(
        mood=music.mood or mood,
        search=music.search or (() if music.mood else search),
        seconds=video.intent.duration_seconds if video.intent.duration_seconds <= 600 else 600,
        licences=tuple(licence for licence in _MUSIC_LICENCES if licence in video.settings.licences),
        already_refused=tuple(refused),
    )


# --- What is still to be paid for


def made_already(video: Production, part: str, takes: Sequence[Take], seconds: Mapping[str, float]) -> Take | None:
    """The take that counts for a part and, for a shot, lasts long enough and shows nothing that another shot shows.
    `seconds` are the places of the shots."""
    if not part.startswith("shot:"):
        return current_take(video, part, takes)
    return None if part in gives_way(video, takes, seconds) else _long_enough(video, part, takes, seconds)


def gives_way(video: Production, takes: Sequence[Take], seconds: Mapping[str, float]) -> dict[str, str]:
    """The shots that show the same seconds of a film as another one, which goes before them, with that one. A wish
    that is changed back brings an old take back, whose film another shot may have used meanwhile. The later take gives
    way, but none that a person chose."""
    chosen = {shot_part(shot.shot_id) for shot in video.shots if shot.chosen is not None}
    parts_ = [shot_part(shot.shot_id) for shot in video.shots]
    there = [take for part in parts_ if (take := _long_enough(video, part, takes, seconds)) is not None]
    there.sort(key=lambda take: (take.part not in chosen, take.made_at, take.take_id))
    stay: list[Take] = []
    late: dict[str, str] = {}
    for take in there:
        other = next((one for one in stay if show_the_same(one, take)), None)
        if other is None or take.part in chosen:
            stay.append(take)
        else:
            late[take.part] = other.part
    return late


def _long_enough(video: Production, part: str, takes: Sequence[Take], seconds: Mapping[str, float]) -> Take | None:
    place = seconds.get(part.partition(":")[2], 0.0)
    return current_take(video, part, takes, at_least=place - TOLERANCE_SECONDS)


async def still_to_pay(step: Step, video: Production, but_for: str, seconds: Mapping[str, float], folder: Path) -> int:
    """The most that one take of every other part could cost, of the parts that have none yet.

    A part that is being made is left out, since its price is held already.
    """
    takes = await step.takes()
    under_way = {take.part for take in takes if take.unfinished}
    needed = 0
    for part in parts(video):
        if part != but_for and part not in under_way and made_already(video, part, takes, seconds) is None:
            needed += await _paid_price(step, video, part, seconds, folder)
    return needed


async def _paid_price(step: Step, video: Production, part: str, seconds: Mapping[str, float], folder: Path) -> int:
    """What a paid tool of the goal would take for a part, or 0 when only free ones may make it. Free tools are not
    asked: whether they find something is not known before, and looking takes them minutes."""
    order = await _any_order(step, video, part, seconds)
    paid = _paid_tools(step, video.settings, order.ability)
    if not paid:
        return 0
    limit = video.settings.item_limit_micros
    choice = await step.choose(order, ToolRules({order.ability: paid}, limit), folder, left_micros=limit)
    prices = [option.price_micros for option in choice.plan.options] if choice.plan else []
    return max((price for price in prices[:1] if price is not None), default=limit)


def _paid_tools(step: Step, settings: VideoSettings, ability: Ability) -> tuple[str, ...]:
    paid = {tool.card.tool_id for tool in step.bench.toolbox.with_ability(ability) if not tool.card.free}
    first = settings.first.get(ability)
    named = settings.tools.get(ability, () if first is None else (first,))
    return tuple(tool_id for tool_id in named if tool_id in paid)


async def _any_order(step: Step, video: Production, part: str, seconds: Mapping[str, float]) -> Order:
    if part == MUSIC:
        return music_order(video)
    for line in video.lines:
        if line_part(line.line_id) == part:
            voices = voices_of(video, line.speaker)
            return voice_order(video, line, next(iter(voices.values()), None))
    shot = next(shot for shot in video.shots if shot_part(shot.shot_id) == part)
    return await shot_order(step, video, shot, seconds.get(shot.shot_id, shot.seconds))
