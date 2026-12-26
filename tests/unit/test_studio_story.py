"""A story: the owner's own script, and people who are seen speaking, from the script to the finished file."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from salience.minds.mind import MindAway, NoAnswer
from salience.studio.accepting import can_be_accepted
from salience.studio.approval import Approval
from salience.studio.bench import NotMade, Step
from salience.studio.contracts import Character, Charge, Job, Limits, MadeFile, Option, Order, Plan, ShotOrder, Spoken, ToolCard
from salience.studio.finish import assembled, edit_list
from salience.studio.inspect import notes, why_not_ready
from salience.studio.maker import Maker
from salience.studio.orders import shot_order
from salience.studio.production import (
    HARM_IN_DOUBT,
    IS_SPOKEN,
    NARRATOR,
    Production,
    SetLine,
    apply,
    for_an_eye,
    recipe,
    speaks_itself,
    waiting_for_a_word,
)
from salience.studio.story import EXAMPLE, Story, intent_of, parts_of, read_story, settings_of
from salience.studio.story_writer import write_story
from salience.studio.tools.filming import in_words
from salience.told import Refused
from support.studio_bench import bench
from support.studio_clips import ffmpeg, ffprobe, needs_ffmpeg
from support.studio_standins import Footage
from support.studio_whole import Studio, make_all, moving_clips, wanted

SCRIPT = """
# Two friends
language: en
shape: 1:1
look: Photorealistic, warm morning light

Priya (voice Ann): an Indian woman of 28 with a long black plait
Katya (katya.png, voice Bea): a Russian woman of 29 with long blonde hair

> wide, push in: Priya walks beside Katya down a market street
Priya: Did you hear about my neighbour?
Katya: Tell me all of it now!

> close, 4s: The street with nobody in it
Narrator: And so it began.
"""


# --- Reading


def test_a_script_is_read_as_people_write_one() -> None:
    story = read_story(SCRIPT)
    assert (story.title, story.language, story.shape, story.music) == ("Two friends", "en", "1:1", False)
    priya, katya = story.cast
    assert (priya.character_id, priya.voice, priya.picture) == ("priya", "Ann", "")
    assert (katya.picture, katya.voice) == ("katya.png", "Bea")
    first, second = story.shots
    assert (first.camera.framing, first.camera.move, first.seconds) == ("wide", "push_in", None)
    assert [(line.speaker, line.in_picture) for line in first.lines] == [("priya", True), ("katya", True)]
    assert (second.seconds, second.lines[0].speaker, second.lines[0].in_picture) == (4, NARRATOR, False)


def test_the_example_that_is_shown_can_be_read() -> None:
    story = read_story(EXAMPLE)
    assert [person.name for person in story.cast] == ["Priya", "Katya"] and story.speaks and story.seconds < 30


def test_a_shot_can_say_how_it_comes_in() -> None:
    story = read_story(SCRIPT.replace("> close, 4s:", "> close, slide, 4s:"))
    assert [shot.join for shot in story.shots] == ["cut", "slide"]
    assert [shot.join for shot in video_of(story).shots] == ["cut", "slide"]


def test_names_in_any_script_and_words_with_colons_are_read() -> None:
    story = read_story("# गपशप\nlanguage: hi\nप्रिया: लंबी काली चोटी\n> close: प्रिया मुस्कुराती है\nप्रिया: सुनो: कल शादी है!")
    assert story.cast[0].character_id == "person-1"
    assert story.shots[0].lines[0].text == "सुनो: कल शादी है!"
    assert parts_of(story)["shots"][0].characters == ("person-1",)


@pytest.mark.parametrize(
    ("script", "says"),
    [
        ("language: en\n> a street", "The script has no title."),
        ("# A\n> a street", "The script does not say its language."),
        ("# A\nlanguage: en", "The script shows nothing."),
        ("# A\nlanguage: en\n> a street\nBob: Hello.", "Line 4 of the script cannot be read: nobody in the cast is called Bob."),
        ("# A\nlanguage: en\nshape: round\n> x", "Line 3 of the script cannot be read: a shape is one of 9:16, 16:9, 1:1, 4:5."),
        ("# A\nlanguage: en\n> x\njust words", "Line 4 of the script cannot be read: it has no name with a colon after it."),
        ("# A\nlanguage: en\n" + "> a street\n" * 40 + ("Narrator: " + "word " * 100 + "\n") * 2, "The story would last more than 180 seconds."),
    ],
)
def test_what_cannot_be_read_says_where_and_what_to_do(script: str, says: str) -> None:
    with pytest.raises(Refused) as refused:
        read_story(script)
    assert str(refused.value).startswith(says)


def video_of(story: Story) -> Production:
    settings = settings_of(story, "speaking-artist", 0, speaks="stand-in-voice")
    return wanted(settings=settings, intent=intent_of(story), topic=story.title, **parts_of(story))


def test_only_what_somebody_is_seen_saying_makes_another_clip() -> None:
    video = video_of(read_story(SCRIPT))
    before = recipe(video, "shot:shot-1"), recipe(video, "shot:shot-2")
    other = tuple(line.model_copy(update={"text": "Something else."}) for line in video.lines)
    after = video.model_copy(update={"lines": other})
    assert recipe(after, "shot:shot-1") != before[0] and recipe(after, "shot:shot-2") == before[1]


def test_an_eye_is_told_who_is_meant_and_no_names_that_it_cannot_know() -> None:
    video = video_of(read_story(SCRIPT))
    asked = for_an_eye(video.shots[0].wanted, video.settings.cast)
    assert asked == "an Indian woman of 28 with a long black plait walks beside a Russian woman of 29 with long blonde hair down a market street"
    assert for_an_eye("Anna sees Ann. Ann waves.", [person("Ann", "a tall girl, green coat")]) == "Anna sees a tall girl. a tall girl waves."
    assert for_an_eye("A dog", ()) == "A dog"


def person(name: str, looks: str) -> Character:
    return Character(character_id=name.lower(), name=name, looks=looks)


def test_nobody_speaks_in_a_picture_that_does_not_show_them() -> None:
    video = video_of(read_story(SCRIPT))
    shots = tuple(shot.model_copy(update={"characters": ()}) for shot in video.shots)
    with pytest.raises(ValueError, match="Line 1 is spoken in the picture by someone whom its shot does not show."):
        Production.model_validate(video.model_dump() | {"shots": [shot.model_dump() for shot in shots]})


# --- Making


class Artist(Footage):
    """Films people who speak: it lays the recording that it is given into its clip, as a good artist would."""

    def __init__(self, clips: list[Path], price: int = 0) -> None:
        super().__init__(
            clips, "speaking-artist", name="Speaking artist", origin="generated",
            limits=Limits(max_seconds=30, reference_images=9, speech="sound"),
            charge=Charge(kind="asked" if price else "free"),
        )  # fmt: skip
        self.asked: list[ShotOrder] = []
        self.is_mute, self.price = False, price

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=self.price),))

    async def make(self, order: ShotOrder, option: Option, key: str, out_dir: Path) -> Job:
        self.asked.append(order)
        clip, to = self.clips[len(self.asked) % 2], out_dir / "clip.mp4"
        # Without a recording it speaks at a pace of its own, here as a hum.
        own = "sine=frequency=220:sample_rate=48000" if order.speech and not self.is_mute else "anullsrc=r=48000:cl=mono"
        sound = ["-i", order.speech_sound.path] if order.speech_sound and not self.is_mute else ["-f", "lavfi", "-i", own]
        length = ["-t", order.seconds, "-shortest", "-c:v", "copy", "-c:a", "aac"]
        await asyncio.to_thread(ffmpeg, "-i", clip, *sound, "-map", "0:v:0", "-map", "1:a:0", *length, to)
        return Job(job_id=key, state="done", files=(MadeFile(path=to, media_type="video/mp4"),))


class Stage:
    def __init__(self, folder: Path, *, price: int = 0) -> None:
        (folder / "clips").mkdir()
        self.studio = Studio(moving_clips(folder / "clips"))
        self.artist = Artist(self.studio.footage.clips, price)
        self.studio.footage = self.artist
        self.studio.ear.hears = "did you hear about my neighbour tell me all of it now"
        self.maker = Maker(bench(folder, self.studio.tools))
        self.production_id = ""

    async def order(self, script: str = SCRIPT) -> Step:
        """Planned and spoken, so that the next thing is to film it."""
        video, most = video_of(read_story(script)), 100 * self.artist.price
        if most:
            self.maker.bench.store.money.limits["b"] = most
            settings = video.settings.model_copy(update={"item_limit_micros": most})
            video = video.model_copy(update={"settings": settings, "budget_id": "b"})
        self.production_id = (await self.maker.bench.store.create(video)).production_id
        step = self.maker.step(self.production_id, run_job_id="run")
        await self.maker.write(step)
        self.plan = await self.maker.price(step)
        step.approval = Approval.of(self.plan)
        await self.maker.speak(step)
        return step


@pytest.mark.asyncio
@needs_ffmpeg
async def test_a_story_is_filmed_with_its_people_speaking_and_their_own_sound_is_heard(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    step = await stage.order()
    assert stage.plan["notes"][-1].startswith("This is a story of your own. Nothing that is said in it was checked")
    video = await step.video()
    for shot_id in await stage.maker.shots_to_make(step):
        await stage.maker.shoot(step, shot_id)

    first, second = sorted(stage.artist.asked, key=lambda order: not order.speech)
    assert [one.speaker for one in first.speech] == ["priya", "katya"] and first.language == "en"
    assert first.speech[0].start_seconds == 0 < first.speech[0].seconds < first.speech[1].start_seconds
    assert first.speech_sound is not None
    (seconds,) = ffprobe(first.speech_sound.path, "format=duration")
    assert float(seconds) == pytest.approx(first.seconds, abs=0.01)
    assert second.speech == () and second.speech_sound is None

    takes = {take.part: take for take in await step.takes()}
    assert speaks_itself(takes["shot:shot-1"]) and not speaks_itself(takes["shot:shot-2"])
    assert {check.name: check.status for check in takes["shot:shot-1"].checks}[IS_SPOKEN] == "pass"

    stage.studio.ear.hears += " and so it began"
    await stage.maker.edit(step)
    await stage.maker.inspect(step)
    render = (await step.store.renders(stage.production_id))[-1]
    assert why_not_ready(video, render.checks) is None, [one for one in render.checks if one.status != "pass"]
    captions = (await step.kept_file(render.captions_sha256 or "")).read_text("utf-8")
    assert "Did you hear" in captions and "And so it began." in captions
    assembly = assembled(await step.video(), await step.takes())
    assert len(assembly.pieces) == 3
    # What is heard in the clip is told apart from what was spoken by itself.
    edit = await edit_list(step, assembly, tmp_path)
    assert (edit.sound, [one.in_clip for one in edit.speech]) == ("full", [True, False])


@pytest.mark.asyncio
@needs_ffmpeg
async def test_other_words_than_the_script_never_come_out_of_somebodys_mouth(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    step = await stage.order()
    stage.studio.ear.hears = "buy this phone for 20 dollars"
    with pytest.raises(NotMade):
        await stage.maker.shoot(step, "shot-1")
    refused = [take for take in await step.takes() if take.part == "shot:shot-1"]
    assert refused and all(take.state == "refused" and "heard" in (take.reason or "") for take in refused)


@pytest.mark.asyncio
@needs_ffmpeg
async def test_what_an_artist_was_paid_for_is_kept_for_a_person_to_judge_when_only_the_eye_doubts_it(tmp_path: Path) -> None:
    stage = Stage(tmp_path, price=1000)
    step = await stage.order()
    stage.studio.eye.sees = lambda wanted, picture: False
    for shot_id in await stage.maker.shots_to_make(step):
        assert (await stage.maker.shoot(step, shot_id)).state == "ready"
    assert len(stage.artist.asked) == 2  # one clip for each shot, and none bought twice
    # What an eye said of a clip stands: looked at once more it could only be in doubt of what it had passed.
    stage.studio.eye.harm = lambda _: "unclear"
    stage.studio.ear.hears += " and so it began"
    await stage.maker.edit(step)
    await stage.maker.inspect(step)
    video, render = await step.video(), (await step.store.renders(stage.production_id))[-1]
    assert "This is not clearly seen in it" in (why_not_ready(video, render.checks) or "")
    assert can_be_accepted(video, render.checks)


@pytest.mark.asyncio
@needs_ffmpeg
@pytest.mark.parametrize("wrong", ["harm", "overlay"])
async def test_harm_and_lettering_laid_over_it_refuse_a_paid_clip_too(tmp_path: Path, wrong: str) -> None:
    stage = Stage(tmp_path, price=1000)
    step = await stage.order()
    stage.studio.eye.sees = lambda wanted, picture: False
    setattr(stage.studio.eye, wrong, lambda _: "seen")
    with pytest.raises(NotMade):
        await stage.maker.shoot(step, "shot-1")


@pytest.mark.asyncio
@needs_ffmpeg
async def test_a_paid_clip_in_which_harm_cannot_be_ruled_out_waits_for_a_person_and_no_other_is_bought(tmp_path: Path) -> None:
    stage = Stage(tmp_path, price=1000)
    step = await stage.order()
    step.a_person_decides = True
    stage.studio.eye.sees, stage.studio.eye.harm = lambda wanted, picture: False, lambda _: "unclear"
    with pytest.raises(NotMade):
        await stage.maker.shoot(step, "shot-1")
    assert len(stage.artist.asked) == 1
    (take,) = waiting_for_a_word(await step.video(), "shot:shot-1", await step.takes())
    assert take.reason == HARM_IN_DOUBT


@pytest.mark.asyncio
@needs_ffmpeg
async def test_a_free_clip_that_shows_something_else_is_made_again(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    step = await stage.order()
    stage.studio.eye.sees = lambda wanted, picture: False
    with pytest.raises(NotMade):
        await stage.maker.shoot(step, "shot-1")


@pytest.mark.asyncio
@needs_ffmpeg
async def test_a_clip_in_which_nobody_is_heard_is_refused(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    step = await stage.order()
    stage.artist.is_mute = True
    with pytest.raises(NotMade):
        await stage.maker.shoot(step, "shot-1")
    assert {take.reason for take in await step.takes() if take.part == "shot:shot-1"} == {"Nobody is heard in it."}


@pytest.mark.asyncio
@needs_ffmpeg
async def test_people_with_the_same_voice_get_the_words_alone(tmp_path: Path) -> None:
    step = await Stage(tmp_path).order(SCRIPT.replace("voice Bea", "voice Ann"))
    video = await step.video()
    order = await shot_order(step, video, video.shots[0], 6)
    assert len(order.speech) == 2 and order.speech_sound is None


@pytest.mark.asyncio
@needs_ffmpeg
@pytest.mark.parametrize("voice", ["voice Bea", "voice Ann"])
async def test_a_caption_lights_words_only_where_it_is_known_when_the_lips_say_them(tmp_path: Path, voice: str) -> None:
    stage = Stage(tmp_path)
    step = await stage.order(SCRIPT.replace("voice Bea", voice))
    for shot_id in await stage.maker.shots_to_make(step):
        await stage.maker.shoot(step, shot_id)
    captions = assembled(await step.video(), await step.takes()).captions
    # With one voice for both the artist had no recording to go by, so its people speak at a pace of their own.
    has_recording = voice == "voice Bea"
    assert bool(captions[0].words) is has_recording and "Did you hear" in captions[0].text
    assert captions[-1].words  # the narrator is heard as recorded, always


@pytest.mark.asyncio
@needs_ffmpeg
async def test_words_are_lit_when_the_people_in_the_clip_say_them_where_an_ear_tells_when(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    stage.studio.ear.word_ms = 400  # it hears "did you hear about my neighbour tell me all of it now", a word in 0.4 s
    step = await stage.order(SCRIPT.replace("voice Bea", "voice Ann"))  # one voice for both: the artist sets the pace
    for shot_id in await stage.maker.shots_to_make(step):
        await stage.maker.shoot(step, shot_id)
    captions = assembled(await step.video(), await step.takes()).captions
    said = {word.text: word.start_ms for cue in captions for word in cue.words}
    assert (said["Did"], said["neighbour?"], said["Tell"], said["now!"]) == (0, 2000, 2400, 4400)
    # A caption is there while its words are said, and not when the voice said them for the recording.
    katya = next(cue for cue in captions if "Tell" in cue.text)
    assert katya.start_ms == 2400


@pytest.mark.asyncio
@needs_ffmpeg
async def test_where_nobody_can_listen_in_its_language_the_owner_is_told_before_paying_and_does_it(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    stage.studio.voice.card = _that_knows(stage.studio.voice.card, "en", "hi")
    stage.studio.ear.card = _that_knows(stage.studio.ear.card, "en")
    step = await stage.order(SCRIPT.replace("language: en", "language: hi"))
    assert "Nobody here can listen in Hindi, so listen to it yourself before you say yes to it." in stage.plan["notes"]
    for shot_id in await stage.maker.shots_to_make(step):
        await stage.maker.shoot(step, shot_id)
    await stage.maker.edit(step)
    await stage.maker.inspect(step)
    video, render = await step.video(), (await step.store.renders(stage.production_id))[-1]
    assert why_not_ready(video, render.checks) is None
    assert any("listen to it yourself" in note for note in notes(video, render.checks))


def _that_knows(card: ToolCard, *languages: str) -> ToolCard:
    return card.model_copy(update={"limits": card.limits.model_copy(update={"languages": languages})})


@pytest.mark.asyncio
@needs_ffmpeg
async def test_a_clip_is_ordered_long_enough_for_the_next_one_to_slide_over_it(tmp_path: Path) -> None:
    lasts = {}
    for name, script in (("cut", SCRIPT), ("slide", SCRIPT.replace("> close, 4s:", "> close, slide, 4s:"))):
        (tmp_path / name).mkdir()
        step = await Stage(tmp_path / name).order(script)
        video = await step.video()
        orders = [await shot_order(step, video, shot, 6) for shot in video.shots]
        lasts[name] = [order.seconds for order in orders]
    assert lasts["cut"] == [6.25, 6.25] and lasts["slide"] == [6.75, 6.25]


def test_an_order_says_who_says_what_and_when() -> None:
    video = video_of(read_story(SCRIPT))
    order = ShotOrder(
        wanted="Priya walks", seconds=5, aspect="9:16", characters=video.settings.cast, language="hi",
        speech=(Spoken(speaker="priya", text="अरे कात्या!", start_seconds=0.5, seconds=1.2),),
    )  # fmt: skip
    said = in_words(order, "text")
    assert "At second 0.5 Priya says in Hindi: “अरे कात्या!”" in said
    assert "Nobody says anything else. No music, no captions." in said
    # Below the middle stand the captions, and below them what a phone app lays over the picture.
    assert "Their faces stay in the upper half of the picture" in said
    assert "upper half" not in in_words(order.model_copy(update={"aspect": "16:9"}), "text")


def test_a_persons_change_of_a_line_is_theirs_and_needs_no_claim() -> None:
    video = video_of(read_story(SCRIPT))
    assert apply(video, SetLine(line_id="line-1", text="Guess what!")).lines[0].text == "Guess what!"


# --- Written by the model


class Writes:
    """A model that gives these scripts, one after the other."""

    def __init__(self, *scripts: str) -> None:
        self.scripts, self.asked = list(scripts), list[str]()

    def name(self, role: str) -> str:
        return "a/model"

    async def ask(self, role: str, instructions: str, question: str, shape: Any, **_: Any) -> Any:
        self.asked.append(question)
        return shape(script=self.scripts.pop(0))


@pytest.mark.asyncio
async def test_a_model_writes_a_script_and_hears_what_was_wrong_with_it() -> None:
    model = Writes("Priya: Hello!", EXAMPLE, SCRIPT)
    script, story = await write_story(model, "two friends gossip", language="en", seconds=20)
    assert story.title == "Two friends" and read_story(script) == story
    assert "The script has no title." in model.asked[1] and "another language than en" in model.asked[2]


@pytest.mark.asyncio
async def test_a_model_that_cannot_write_one_is_not_asked_for_ever() -> None:
    model = Writes(*["nonsense"] * 9)
    with pytest.raises(NoAnswer):
        await write_story(model, "two friends gossip", language="en", seconds=20)
    assert len(model.asked) == 3


SLOW_START = SCRIPT.replace(
    "Did you hear about my neighbour?", "Did you hear what my neighbour from the third floor did last night again?"
)


@pytest.mark.asyncio
async def test_a_story_that_is_hard_to_listen_to_is_written_once_more() -> None:
    model = Writes(SLOW_START, SCRIPT)
    script, _ = await write_story(model, "two friends gossip", language="en", seconds=20)
    assert script == SCRIPT.strip() + "\n"
    assert "Line 1 opens with 14 words" in model.asked[1] and SLOW_START.strip() in model.asked[1]


@pytest.mark.asyncio
async def test_a_story_that_can_be_used_is_never_lost_for_an_easier_one() -> None:
    model = Writes(SLOW_START, SLOW_START, SCRIPT)
    script, _ = await write_story(model, "two friends gossip", language="en", seconds=20)
    assert script == SLOW_START.strip() + "\n" and len(model.asked) == 2  # only once for how it sounds
    model = Writes(SLOW_START, "nonsense")
    script, _ = await write_story(model, "two friends gossip", language="en", seconds=20)
    assert script == SLOW_START.strip() + "\n" and len(model.asked) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [MindAway("It is away."), NoAnswer("It said nothing.")])
async def test_nor_when_the_model_goes_away_meanwhile(error: Exception) -> None:
    class GoesAway(Writes):
        async def ask(self, *args: Any, **more: Any) -> Any:
            if self.asked:
                raise error
            return await super().ask(*args, **more)

    script, _ = await write_story(GoesAway(SLOW_START), "two friends gossip", language="en", seconds=20)
    assert script == SLOW_START.strip() + "\n"
    with pytest.raises(type(error)):
        await write_story(GoesAway("nonsense"), "two friends gossip", language="en", seconds=20)


@pytest.mark.asyncio
async def test_a_line_of_a_story_has_at_most_fifteen_words() -> None:
    long = SCRIPT.replace("Tell me all of it now!", "Tell me all of it now! I want to hear every word that he said to you.")
    model = Writes(long, SCRIPT)
    await write_story(model, "two friends gossip", language="en", seconds=20)
    assert "Line 2 has 17 words: use at most 15." in model.asked[1]
