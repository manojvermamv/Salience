from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from salience.studio.contracts import Camera, Check
from salience.studio.production import (
    MUSIC,
    NARRATOR,
    SAYS_THE_WORDS,
    Change,
    ChangeRefused,
    ChooseTake,
    ConfirmCharacters,
    ConfirmWords,
    Line,
    LockShot,
    MoveShot,
    Production,
    RedoShot,
    SetCharacter,
    SetLine,
    SetLook,
    SetMusic,
    SetShot,
    SettleUnknown,
    SetVoice,
    Shot,
    Take,
    VideoSettings,
    apply,
    current_take,
    line_part,
    parts,
    recipe,
    shot_part,
    timeline,
)
from support.studio_productions import intent, production, take

LINES = tuple(line_part(name) for name in ("one", "two", "three", "four"))
ARM, CHECK, STREET = SHOTS = tuple(shot_part(name) for name in ("arm", "check", "street"))


def recipes(video: Production) -> dict[str, str]:
    return {part: recipe(video, part) for part in parts(video)}


def changed(before: Production, after: Production) -> set[str]:
    old, new = recipes(before), recipes(after)
    return {part for part in old | new if old.get(part) != new.get(part)}


def ready(video: Production, part: str, **fields: Any) -> Take:
    return take(video, part, recipe(video, part), **fields)


def refusal(video: Production, change: Change, takes: tuple[Take, ...] = ()) -> str:
    with pytest.raises(ChangeRefused) as raised:
        apply(video, change, takes)
    return str(raised.value)


# --- The production itself


def test_the_parts_are_the_lines_the_shots_and_the_music() -> None:
    assert parts(production()) == (*LINES, *SHOTS, MUSIC)
    assert parts(production(music=None)) == (*LINES, *SHOTS)


def test_a_production_reads_back_from_its_json_as_the_same_production() -> None:
    video = production()
    assert Production.model_validate_json(video.model_dump_json()) == video


def test_a_goal_can_leave_every_video_setting_out() -> None:
    settings = VideoSettings()
    assert (settings.aspect, settings.pace, settings.music) == ("9:16", "steady", "quiet")
    assert settings.item_limit_micros == 0
    # An owner must be able to keep the finished video to themselves, so share-alike is asked for by name.
    assert "cc-by" in settings.licences and "cc-by-sa" not in settings.licences


@pytest.mark.parametrize(
    "broken, says",
    [
        ({"lines": (Line(line_id="one", shot_id="gone", text="Hello."),)}, "shot that is not in the video"),
        ({"lines": (Line(line_id="one", shot_id="arm", text="Hello.", speaker="bob"),)}, "not in the cast"),
        ({"shots": (Shot(shot_id="arm", wanted="x", seconds=4, characters=("bob",)),), "lines": ()}, "not in the cast"),
        ({"shots": (Shot(shot_id="arm", wanted="x", seconds=4),) * 2, "lines": ()}, "Two shots"),
        ({"shots": (Shot(shot_id="arm", wanted="x", seconds=4, action=2),), "lines": ()}, "action"),
        ({"settings": VideoSettings(music="none"), "lines": (), "shots": ()}, "music"),
    ],
)
def test_a_production_that_does_not_hang_together_cannot_exist(broken: dict[str, Any], says: str) -> None:
    with pytest.raises(ValidationError, match=says):
        production(**broken)


# --- What decides how a part turns out


@pytest.mark.parametrize(
    "change, redone",
    [
        (SetShot(shot_id="check", wanted="A welder lifts her mask"), {CHECK}),
        (SetShot(shot_id="check", camera=Camera(framing="close")), {CHECK}),
        (SetShot(shot_id="check", characters=("tom",)), {CHECK}),
        (SetShot(shot_id="check", search=("welder mask",)), {CHECK}),
        (RedoShot(shot_id="check", note="Less shaky."), {CHECK}),
        (RedoShot(shot_id="check"), {CHECK}),
        (SetLine(line_id="two", text="It learns by looking."), {LINES[1]}),
        (SetLook(look="neon night"), set(SHOTS)),
        (SetLook(aspect="16:9"), set(SHOTS)),
        (SetVoice(voices={"mac-voice": "Serena"}), {LINES[0], LINES[1], LINES[3]}),
        (SetVoice(manner="excited"), set(LINES)),
        (SetCharacter(character_id="maya", looks="a welder in a red jacket"), {CHECK}),
        (SetCharacter(character_id="maya", pictures=("a" * 64,)), {CHECK}),
        (SetCharacter(character_id="maya", voices={"mac-voice": "Fiona"}), {LINES[2]}),
        (SetMusic(mood="soft guitar"), {MUSIC}),
        (SetMusic(music="lively"), {MUSIC}),
        (SetMusic(music="none"), {MUSIC}),
        # Where a shot is, how long it is shown and how it joins do not change what is in it.
        (SetShot(shot_id="check", seconds=6), set()),
        (SetShot(shot_id="check", join="crossfade"), set()),
        (SetLook(pace="brisk"), set()),
        (MoveShot(shot_id="street", to=1), set()),
    ],
    ids=str,
)
def test_a_change_makes_only_what_it_is_about_out_of_date(change: Change, redone: set[str]) -> None:
    video = production()
    assert changed(video, apply(video, change)) == redone


def test_asking_for_another_take_twice_is_two_wishes() -> None:
    once = apply(production(), RedoShot(shot_id="arm", note="Closer."))
    assert changed(once, apply(once, RedoShot(shot_id="arm", note="Closer."))) == {ARM}


def test_a_recipe_does_not_depend_on_which_production_or_revision_it_is_in() -> None:
    assert recipes(production(revision=1)) == recipes(production(revision=9))


def test_language_style_and_who_speaks_are_part_of_what_decides() -> None:
    video = production()
    assert changed(video, production(intent=intent(language="de"))) == set(LINES)
    assert changed(video, production(intent=intent(visual_style="animation"))) == set(SHOTS)
    # Without a voice of their own, two speakers may still be given different ones.
    silent = production(settings=VideoSettings(cast=video.settings.cast))
    assert changed(silent, apply(silent, SetLine(line_id="one", speaker="tom"))) == {LINES[0]}


def test_there_is_no_recipe_for_a_part_the_video_does_not_have() -> None:
    for part in ("shot:gone", "line:gone", "titles"):
        with pytest.raises(KeyError):
            recipe(production(), part)
    with pytest.raises(KeyError):
        recipe(production(music=None), MUSIC)


# --- Which take counts


def test_the_newest_finished_take_of_the_same_recipe_counts() -> None:
    video = production()
    older, newer = ready(video, ARM, minutes=1), ready(video, ARM, minutes=2)
    unfinished = ready(video, ARM, state="working", minutes=3)
    refused = ready(video, ARM, state="refused", minutes=4, file_sha256="d" * 64)

    assert current_take(video, ARM, ()) is None
    assert current_take(video, ARM, (unfinished, refused)) is None
    assert current_take(video, ARM, (newer, older, unfinished, refused)) == newer
    assert current_take(video, CHECK, (older, newer)) is None


def test_a_take_that_is_too_short_for_what_is_needed_does_not_count() -> None:
    video = production()
    long, short = ready(video, ARM, minutes=1, seconds=6), ready(video, ARM, minutes=2, seconds=3)

    assert current_take(video, ARM, (long, short)) == short
    assert current_take(video, ARM, (long, short), at_least=4) == long
    assert current_take(video, ARM, (short,), at_least=4) is None


def test_a_late_result_does_not_replace_a_newer_choice() -> None:
    video = production()
    early = ready(video, ARM, minutes=1)
    video = apply(video, ChooseTake(take_id=early.take_id), (early,))
    late = ready(video, ARM, minutes=2)

    assert current_take(video, ARM, (early, late)) == early


def test_a_late_result_for_an_old_wish_does_not_count_for_the_new_one() -> None:
    video = production()
    started = ready(video, ARM, state="working")
    after = apply(video, SetShot(shot_id="arm", wanted="A robot arm paints a door"))
    ended = started.model_copy(update={"state": "ready", "charged_micros": 0, "file_sha256": "e" * 64})

    assert current_take(after, ARM, (ended,)) is None


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize(
    "later",
    [
        SetLook(look="neon night", aspect="16:9"),
        SetCharacter(character_id="maya", looks="a welder in a red jacket"),
    ],
    ids=["look", "character"],
)
def test_a_chosen_or_locked_take_survives_a_change_of_style(locked: bool, later: Change) -> None:
    video = production()
    kept = ready(video, CHECK)
    choice = LockShot(shot_id="check") if locked else ChooseTake(take_id=kept.take_id)

    after = apply(apply(video, choice, (kept,)), later)

    assert recipe(after, CHECK) != kept.recipe
    assert current_take(after, CHECK, (kept,)) == kept


def test_a_newer_wish_for_the_same_part_ends_an_older_choice() -> None:
    video = production()
    clip, tune = ready(video, ARM), ready(video, MUSIC)
    says, hers = ready(video, LINES[0]), ready(video, LINES[2])
    kept = (clip, tune, says, hers)
    for choice in kept:
        video = apply(video, ChooseTake(take_id=choice.take_id), kept)

    def left(change: Change) -> set[str]:
        after = apply(video, change)
        return {take.part for take in kept if current_take(after, take.part, kept) is not None}

    everything = {ARM, MUSIC, LINES[0], LINES[2]}
    assert left(SetShot(shot_id="arm", wanted="Sparks fly")) == everything - {ARM}
    assert left(RedoShot(shot_id="arm")) == everything - {ARM}
    assert left(SetShot(shot_id="arm", seconds=5, join="dip")) == everything
    assert left(SetMusic(mood="drums")) == everything - {MUSIC}
    assert left(SetLine(line_id="one", text="This arm is new.")) == everything - {LINES[0]}
    # One video has one voice for each speaker, so a line kept from the voice before would stand out.
    assert left(SetVoice(voices={"mac-voice": "Serena"})) == everything - {LINES[0]}
    assert left(SetCharacter(character_id="maya", voices={"mac-voice": "Fiona"})) == everything - {LINES[2]}
    assert left(SetVoice(manner="excited")) == everything - {LINES[0], LINES[2]}


@pytest.mark.parametrize(
    "same",
    [
        SetShot(shot_id="arm", wanted="A robot arm welds a car door", search=("robot welding",), seconds=4, join="cut"),
        SetShot(shot_id="arm", wanted="A robot arm welds a car door"),
        SetLine(line_id="one", text="This arm has never welded before.", speaker=NARRATOR),
        SetLook(look="calm daylight", aspect="9:16", pace="steady"),
        SetVoice(voices={"mac-voice": "Daniel"}, manner=""),
        SetCharacter(character_id="maya", looks="a welder in a blue jacket", voices={"mac-voice": "Moira"}),
        SetMusic(music="quiet", mood="calm piano"),
    ],
    ids=lambda change: change.kind,
)
def test_saying_again_what_is_already_so_changes_nothing(same: Change) -> None:
    """A client may send back everything it was shown. That is no reason to pay for anything again."""
    video = production()
    kept = tuple(ready(video, part) for part in parts(video))
    for take in kept:
        video = apply(video, ChooseTake(take_id=take.take_id), kept)
    video = apply(video, LockShot(shot_id="arm"), kept)
    assert apply(video, same) == video


# --- What a change may do


def test_a_change_of_what_is_shown_drops_the_old_search_words() -> None:
    video = production()
    after = apply(video, SetShot(shot_id="arm", wanted="A robot arm paints a door"))
    assert after.shots[0].search == ()
    after = apply(video, SetShot(shot_id="arm", wanted="A robot arm paints a door", search=("robot painting",)))
    assert after.shots[0].search == ("robot painting",)


def test_a_change_of_what_is_shown_drops_the_note_about_the_old_wish() -> None:
    video = apply(production(), RedoShot(shot_id="street", note="Make the car red."))
    beach = "Waves on an empty beach"
    assert apply(video, SetShot(shot_id="street", wanted=beach)).shots[2].note == ""
    noted = apply(video, SetShot(shot_id="street", wanted=beach, note="At dawn."))
    assert (noted.shots[2].wanted, noted.shots[2].note) == (beach, "At dawn.")
    # Any other change leaves it, and so does saying the same wish again.
    assert apply(video, SetShot(shot_id="street", camera=Camera(framing="wide"))).shots[2].note == "Make the car red."
    assert apply(video, SetShot(shot_id="street", wanted=video.shots[2].wanted)) == video
    # A note alone is a wish of its own.
    assert changed(video, apply(video, SetShot(shot_id="street", note="Make it blue."))) == {STREET}


def test_a_moved_shot_takes_its_place_and_its_lines_along() -> None:
    video = apply(production(), MoveShot(shot_id="street", to=1))
    assert [shot.shot_id for shot in video.shots] == ["street", "arm", "check"]
    assert timeline(video, ()).lines[0].line_id == "four"


def test_music_can_be_turned_off_and_on_again() -> None:
    silent = apply(production(), SetMusic(music="none"))
    assert (silent.settings.music, silent.music) == ("none", None)
    lively = apply(silent, SetMusic(music="lively", mood="fast drums"))
    assert lively.music is not None and (lively.settings.music, lively.music.mood) == ("lively", "fast drums")


def test_music_of_another_kind_does_not_keep_the_old_mood() -> None:
    lively = apply(production(), SetMusic(music="lively"))
    assert lively.music is not None and lively.music.mood == ""


def test_an_unlocked_shot_keeps_its_take_until_it_is_changed() -> None:
    video = production()
    kept = ready(video, ARM)
    video = apply(apply(video, LockShot(shot_id="arm"), (kept,)), LockShot(shot_id="arm", locked=False))
    assert current_take(video, ARM, (kept,)) == kept
    assert current_take(apply(video, RedoShot(shot_id="arm")), ARM, (kept,)) is None


REFUSALS: list[tuple[Change, str]] = [
    (SetLine(line_id="gone", text="Hello."), "There is no such line in this video."),
    (SetLine(line_id="one", text="Hello.", speaker="bob"), "Line 1 is spoken by someone who is not in the cast."),
    (SetLine(line_id="one"), "This change does not say what to change."),
    (SetShot(shot_id="gone", seconds=2), "There is no such shot in this video."),
    (SetShot(shot_id="check"), "This change does not say what to change."),
    (SetShot(shot_id="check", characters=("bob",)), "Shot 2 shows someone who is not in the cast."),
    (SetShot(shot_id="check", seconds=1.2), "A shot lasts at least 1.5 seconds."),
    (SetShot(shot_id="check", seconds=13), "The video lasts 12 seconds, so one shot cannot last 13."),
    (RedoShot(shot_id="gone"), "There is no such shot in this video."),
    (ChooseTake(take_id="gone"), "There is no such take of this video."),
    (LockShot(shot_id="check"), "Shot 2 has no finished take yet, so there is nothing to lock."),
    (MoveShot(shot_id="arm", to=4), "This video has 3 shots, so a shot can only move to a place from 1 to 3."),
    (MoveShot(shot_id="check", to=1), "The goal's actions must be seen in order, and shot 2 would show one too early."),
    (SetLook(), "This change does not say what to change."),
    (SetVoice(), "This change does not say what to change."),
    (SetCharacter(character_id="maya"), "This change does not say what to change."),
    (SetCharacter(character_id="bob", looks="tall"), "There is no such character in this video."),
    (SetMusic(), "This change does not say what to change."),
    (SetMusic(music="none", mood="calm"), "A video without music has no mood or search words for it."),
    (SettleUnknown(take_id="gone", charged_micros=None), "There is no such take of this video."),
]


@pytest.mark.parametrize("change, sentence", REFUSALS, ids=[str(change) for change, _ in REFUSALS])
def test_a_change_that_makes_no_sense_is_refused_with_a_sentence(change: Change, sentence: str) -> None:
    assert refusal(production(), change) == sentence


def test_a_mood_for_a_video_without_music_is_refused() -> None:
    silent = apply(production(), SetMusic(music="none"))
    assert refusal(silent, SetMusic(mood="calm")) == (
        "This video has no music. Say first whether it should be quiet or lively."
    )


def test_a_locked_shot_refuses_what_would_change_its_picture_and_nothing_else() -> None:
    video = production()
    kept, other = ready(video, ARM, minutes=1), ready(video, ARM)
    video = apply(video, LockShot(shot_id="arm"), (kept, other))
    locked = "Shot 1 is locked. Unlock it before you change it."

    assert refusal(video, SetShot(shot_id="arm", wanted="Sparks fly")) == locked
    assert refusal(video, RedoShot(shot_id="arm")) == locked
    assert refusal(video, ChooseTake(take_id=other.take_id), (kept, other)) == locked
    assert apply(video, SetShot(shot_id="arm", seconds=3, join="dip")).shots[0].seconds == 3
    assert apply(video, MoveShot(shot_id="street", to=1)).shots[1].locked


@pytest.mark.parametrize("state", ["starting", "working", "refused", "failed", "cancelled", "unknown"])
def test_only_a_finished_and_checked_take_can_be_chosen(state: Any) -> None:
    video = production()
    chosen = ready(video, ARM, state=state)
    says = refusal(video, ChooseTake(take_id=chosen.take_id), (chosen,))
    assert says == (
        "That take did not pass its checks, so it cannot be chosen."
        if state == "refused"
        else "That take has no finished file, so it cannot be chosen."
    )


def test_a_take_that_says_other_words_than_its_line_cannot_be_chosen() -> None:
    video = production()
    older = ready(video, "line:one")
    video = apply(video, SetLine(line_id="one", text="This arm welds now."))
    assert refusal(video, ChooseTake(take_id=older.take_id), (older,)) == (
        "That take says other words than the line does now, so it cannot be chosen."
    )


def test_a_person_may_choose_a_line_that_was_only_misheard() -> None:
    video = production()
    heard = {"name": SAYS_THE_WORDS, "status": "fail", "says": "It was heard otherwise.", "by": "ear"}
    misheard = ready(video, "line:one", state="refused", file_sha256="c" * 64, checks=(heard,))
    assert apply(video, ChooseTake(take_id=misheard.take_id), (misheard,)).lines[0].chosen == misheard.take_id
    silent = misheard.model_copy(update={"checks": (*misheard.checks, _failed("is_heard"))})
    assert "did not pass its checks" in refusal(video, ChooseTake(take_id=silent.take_id), (silent,))


def _failed(name: str) -> Check:
    return Check(name=name, status="fail", says="Nothing can be heard in it.", by="ffmpeg")


def test_only_the_words_that_are_there_can_be_answered_for() -> None:
    video = production()
    assert apply(video, ConfirmWords(line_id="one", text=video.lines[0].text)) == video
    assert refusal(video, ConfirmWords(line_id="one", text="Other words.")).startswith("These are not the words")


def test_a_take_of_a_part_that_is_gone_cannot_be_chosen() -> None:
    video = production()
    tune = ready(video, MUSIC)
    assert "no longer part" in refusal(apply(video, SetMusic(music="none")), ChooseTake(take_id=tune.take_id), (tune,))


def test_only_an_unknown_outcome_can_be_told() -> None:
    video = production()
    lost, running = ready(video, ARM, state="unknown"), ready(video, CHECK, state="working")

    assert apply(video, SettleUnknown(take_id=lost.take_id, charged_micros=5), (lost, running)) == video
    assert refusal(video, SettleUnknown(take_id=running.take_id, charged_micros=5), (lost, running)) == (
        "What became of that take is already known."
    )


def test_a_line_can_be_given_back_to_the_narrator() -> None:
    video = apply(production(), SetLine(line_id="three", speaker=NARRATOR))
    assert (video.lines[2].speaker, video.lines[2].text) == ("narrator", "I check every seam.")
    assert changed(production(), video) == {LINES[2]}


def test_no_refusal_shows_an_id() -> None:
    for _, sentence in REFUSALS:
        assert not {"arm", "check", "street", "maya", "bob", "gone"} & set(sentence.rstrip(".").split())


def test_a_change_is_read_by_its_kind() -> None:
    read: Callable[[Any], Change] = TypeAdapter[Change](Change).validate_python
    assert read({"kind": "lock_shot", "shot_id": "arm"}) == LockShot(shot_id="arm")
    # Whether it ran is the whole point, so leaving it out is not the same as "it did not run".
    with pytest.raises(ValidationError):
        read({"kind": "settle_unknown", "take_id": "x"})
    with pytest.raises(ValidationError):
        read({"kind": "delete_shot", "shot_id": "arm"})


# --- Where everything is in time


def spoken(video: Production, **seconds: float) -> tuple[Take, ...]:
    return tuple(ready(video, line_part(name), seconds=length) for name, length in seconds.items())


def frames(video: Production, takes: tuple[Take, ...], fps: int = 30) -> list[int]:
    placed = timeline(video, takes, fps=fps)
    assert placed.why_not is None
    starts = [shot.start_frame for shot in placed.shots]
    lengths = [shot.frames for shot in placed.shots]
    assert starts == [sum(lengths[:number]) for number in range(len(lengths))]
    assert sum(lengths) == video.intent.duration_seconds * fps
    return lengths


def with_seconds(*seconds: float, **changes: Any) -> Production:
    video = production(**changes)
    return video.model_copy(
        update={"shots": tuple(shot.model_copy(update={"seconds": s}) for shot, s in zip(video.shots, seconds))}
    )


def test_shots_get_the_seconds_they_want_when_these_add_up() -> None:
    video = with_seconds(3, 5, 4)
    assert frames(video, spoken(video, one=1, two=1, three=1, four=1)) == [90, 150, 120]


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_the_total_is_exact_however_the_wishes_divide(fps: int) -> None:
    video = with_seconds(7, 11, 13)
    lengths = frames(video, spoken(video, one=0.31, two=0.77, three=1.13, four=0.99), fps)
    total = 12 * fps
    for length, wish in zip(lengths, (7, 11, 13)):
        assert abs(length - total * wish / 31) < 1


def test_no_shot_is_shorter_than_what_is_said_over_it_or_than_a_second_and_a_half() -> None:
    video = with_seconds(2, 10, 1.5)
    lengths = frames(video, spoken(video, one=3, two=3, three=1, four=0.2))
    # Two lines of 3 seconds, each with the usual pause after it.
    assert lengths[0] == 198
    assert lengths[2] == 45
    assert lengths[1] == 360 - 198 - 45


def test_lines_are_spoken_over_their_shot_one_after_another() -> None:
    video = production()
    placed = timeline(video, spoken(video, one=1.5, two=1, three=2, four=1))
    assert [(line.line_id, line.start_ms, line.end_ms) for line in placed.lines] == [
        ("one", 0, 1500),
        ("two", 1800, 2800),
        ("three", 4000, 6000),
        ("four", 8000, 9000),
    ]
    assert all(line.measured for line in placed.lines)


def test_pauses_close_only_as_far_as_they_must() -> None:
    video = production()
    # 11 seconds of speech and four pauses of 300 ms do not fit into 12 seconds; four of 250 ms do.
    placed = timeline(video, spoken(video, one=4, two=2, three=3, four=2))
    assert placed.why_not is None
    assert placed.lines[1].start_ms - placed.lines[0].end_ms in range(230, 251)
    assert sum(shot.frames for shot in placed.shots) == 360


def test_speech_that_does_not_fit_is_said_with_both_lengths_and_how_much_faster_it_would_have_to_be() -> None:
    video = production()
    placed = timeline(video, spoken(video, one=5, two=2, three=3, four=3))
    assert placed.why_not == (
        "With at least 1.5 seconds for each shot, what is said needs 13.0 seconds, but the video lasts 12 seconds."
    )
    assert (placed.shots, placed.lines) == ((), ())
    assert placed.speed_to_fit == 1.09  # 13 / 12, rounded up

    hopeless = timeline(video, spoken(video, one=30, two=2, three=3, four=3))
    assert hopeless.why_not is not None and hopeless.speed_to_fit is None


def test_a_short_shot_does_not_speed_up_with_the_speech() -> None:
    video = production()
    # The last shot is held open by its shortest length and not by what is said, so the others must make up for it.
    placed = timeline(video, spoken(video, one=8, two=1, three=2, four=0.2))
    assert placed.why_not == (
        "With at least 1.5 seconds for each shot, what is said needs 12.5 seconds, but the video lasts 12 seconds."
    )
    assert placed.speed_to_fit == 1.06  # 11 seconds into 10.5, each shot in whole frames


def test_any_video_that_fits_is_placed_without_a_gap_an_overlap_or_a_needless_new_take() -> None:
    dice = random.Random(7)
    placed_videos = capped = 0
    for _ in range(400):
        seconds, fps = dice.randint(5, 40), dice.choice((24, 25, 30))
        shots = tuple(
            Shot(shot_id=f"s{n}", wanted="x", seconds=dice.uniform(1.5, 12)) for n in range(dice.randint(1, 8))
        )
        lines = tuple(
            Line(line_id=f"l{n}", shot_id=dice.choice(shots).shot_id, text="x") for n in range(dice.randint(0, 8))
        )
        video = production(intent=intent(duration_seconds=seconds), shots=shots, lines=lines)
        speech = spoken(video, **{line.line_id: dice.uniform(0.2, 4) for line in lines})
        # Some videos have clips of about the right length, so that they are too short together.
        longest = 20 if dice.random() < 0.5 else 1.5 * seconds / len(shots)
        clips = tuple(
            ready(video, shot_part(shot.shot_id), seconds=dice.uniform(1, max(2, longest))) for shot in shots
        )
        chosen = [clip for clip in clips if dice.random() < 0.2]
        for clip in chosen:
            video = apply(video, ChooseTake(take_id=clip.take_id), clips)
        placed = timeline(video, (*speech, *clips), fps=fps)
        if placed.why_not is not None:
            continue
        kept = {shot_part(shot.shot_id): shot.frames for shot in placed.shots}
        assert all(kept[clip.part] <= (clip.seconds or 0) * fps for clip in chosen)
        placed_videos += 1
        assert sum(shot.frames for shot in placed.shots) == seconds * fps
        ends = {shot.shot_id: (shot.start_frame + shot.frames) * 1000 / fps for shot in placed.shots}
        before = 0
        for line in placed.lines:
            shot_id = next(other.shot_id for other in lines if other.line_id == line.line_id)
            assert before <= line.start_ms and line.end_ms <= ends[shot_id]
            before = line.end_ms
        assert all(shot.frames >= 1.5 * fps for shot in placed.shots)
        words = {shot.shot_id: 0.0 for shot in shots}
        for text, said in zip(lines, speech, strict=True):
            words[text.shot_id] += said.seconds or 0
        # A clip that cannot hold what is said over it has to be made again in any case.
        holds = {
            shot.shot_id: int((clip.seconds or 0) * fps)
            for shot, clip in zip(shots, clips, strict=True)
            if (clip.seconds or 0) >= max(1.5, words[shot.shot_id]) + 0.1
        }
        overrun = [shot for shot in placed.shots if shot.frames > holds.get(shot.shot_id, shot.frames)]
        assert len(overrun) <= 1
        if overrun:
            capped += 1
            full = [shot.frames >= holds.get(shot.shot_id, 0) for shot in placed.shots if shot not in overrun]
            assert all(full)
    assert placed_videos > 200 and capped > 10


def test_too_many_shots_for_the_length_is_said_as_that() -> None:
    video = production(intent=intent(duration_seconds=4), lines=())
    placed = timeline(video, ())
    assert placed.why_not == "3 shots of at least 1.5 seconds each do not fit into 4 seconds."
    assert placed.speed_to_fit is None


def test_a_video_without_shots_has_no_timeline() -> None:
    assert timeline(production(lines=(), shots=()), ()).why_not == "The video has no shots yet."


def test_a_line_that_was_not_spoken_yet_is_estimated_and_marked_so() -> None:
    video = production()
    placed = timeline(video, spoken(video, one=2))
    assert [line.measured for line in placed.lines] == [True, False, False, False]
    # Four words at 2.4 words a second.
    assert placed.lines[1].end_ms - placed.lines[1].start_ms == 1667


def test_an_estimate_counts_writing_without_spaces_too() -> None:
    text = "ロボットは見て溶接を学びます"
    video = production(lines=(Line(line_id="one", shot_id="arm", text=text),), intent=intent(language="ja"))
    line = timeline(video, ()).lines[0]
    assert 2000 <= line.end_ms <= 4000


def test_a_kept_take_is_not_stretched_past_its_end_while_other_shots_have_room() -> None:
    video = with_seconds(4, 4, 4)
    short = ready(video, ARM, seconds=3)
    speech = spoken(video, one=1, two=1, three=1, four=1)
    assert frames(video, (*speech, short)) == [90, 135, 135]
    # When all kept takes together are too short, one of the unlocked shots is made again, and only one.
    all_short = tuple(ready(video, part, seconds=3) for part in SHOTS)
    assert frames(video, (*speech, *all_short)) == [180, 90, 90]
    locked = apply(video, LockShot(shot_id="arm"), all_short)
    assert frames(locked, (*speech, *all_short)) == [90, 180, 90]


def silent(*wishes: float, seconds: int) -> Production:
    """A video in which nothing is said, with a shot called s0, s1 and so on for each wish."""
    shots = tuple(Shot(shot_id=f"s{number}", wanted="x", seconds=wish) for number, wish in enumerate(wishes))
    return production(intent=intent(duration_seconds=seconds), shots=shots, lines=())


def clips_of(video: Production, *seconds: float | None, **fields: Any) -> tuple[Take, ...]:
    return tuple(
        ready(video, shot_part(shot.shot_id), seconds=length, **fields)
        for shot, length in zip(video.shots, seconds)
        if length is not None
    )


def test_choosing_one_shorter_take_asks_for_one_new_take_at_most() -> None:
    video = silent(5, 5, 5, 5, 5, 5, seconds=30)
    clips = clips_of(video, *[5.1] * 6, minutes=1)
    earlier = ready(video, shot_part("s0"), seconds=4)
    assert frames(video, (earlier, *clips)) == [150] * 6

    video = apply(video, ChooseTake(take_id=earlier.take_id), (earlier, *clips))

    # The other five have half a second of room together, and a whole one is missing.
    assert frames(video, (earlier, *clips)) == [120, 168, 153, 153, 153, 153]


def test_no_clip_is_overrun_while_another_has_room() -> None:
    video = silent(5, 5, 5, 5, seconds=20)
    assert frames(video, clips_of(video, 4, 4, 4, 8)) == [120, 120, 120, 240]
    assert frames(video, clips_of(video, 4, 4, 4, 7.9)) == [123, 120, 120, 237]


def test_missing_time_goes_to_clips_with_room_first_and_then_to_shots_without_one() -> None:
    video = silent(5, 5, 5, seconds=15)
    assert frames(video, clips_of(video, 4, 8, None)) == [120, 180, 150]
    assert frames(video, clips_of(video, 4, 5.5, None)) == [120, 165, 165]
    # Those with room share it by what they wish for.
    video = silent(4, 4, 8, seconds=16)
    assert frames(video, clips_of(video, 1.5, 20, 20)) == [45, 145, 290]


def test_the_shot_that_is_made_again_is_the_one_that_was_cheapest_to_make() -> None:
    video = silent(4, 4, 4, seconds=12)
    dear, cheap, middle = (
        ready(video, shot_part(f"s{number}"), seconds=3, price_micros=1000, charged_micros=price)
        for number, price in enumerate((900, 100, 500))
    )
    assert frames(video, (dear, cheap, middle)) == [90, 180, 90]
    chosen = apply(video, ChooseTake(take_id=cheap.take_id), (cheap,))
    assert frames(chosen, (dear, cheap, middle)) == [90, 90, 180]


def test_a_chosen_take_that_cannot_cover_its_shot_is_for_a_person_to_decide() -> None:
    video = production()
    speech = spoken(video, one=2, two=2, three=1, four=1)
    short = ready(video, ARM, seconds=3)
    placed = timeline(apply(video, ChooseTake(take_id=short.take_id), (short,)), (*speech, short))
    assert placed.why_not == (
        "The take chosen for shot 1 lasts 3.0 seconds, but what is said over it needs 4.0 seconds."
    )

    clips = tuple(ready(video, part, seconds=3) for part in SHOTS)
    for clip in clips:
        video = apply(video, ChooseTake(take_id=clip.take_id), clips)
    placed = timeline(video, (*spoken(video, one=1, two=1, three=1, four=1), *clips))
    assert placed.why_not == "The chosen takes last 9.0 seconds together, but the video lasts 12 seconds."


def test_pauses_give_way_to_a_chosen_take_that_is_long_enough_for_the_words() -> None:
    video = production()
    short = ready(video, ARM, seconds=3)
    video = apply(video, ChooseTake(take_id=short.take_id), (short,))
    # 2.8 seconds of words and two pauses of 300 ms would need 3.4 seconds.
    placed = timeline(video, (*spoken(video, one=1.4, two=1.4, three=1, four=1), short))
    assert placed.why_not is None
    assert placed.shots[0].frames <= 90
    assert 0 < placed.lines[1].start_ms - placed.lines[0].end_ms <= 100


def test_a_kept_clip_that_is_long_enough_for_the_words_is_not_made_again_for_a_pause() -> None:
    video = production(
        lines=tuple(
            Line(line_id=f"{shot}-{number}", shot_id=shot, text="x") for shot in ("arm", "check") for number in (1, 2)
        )
    )
    speech = spoken(video, **{line.line_id: 1.4 for line in video.lines})
    clips = (ready(video, ARM, seconds=3), ready(video, CHECK, seconds=6), ready(video, STREET, seconds=6))
    placed = timeline(video, (*speech, *clips))
    assert placed.shots[0].frames <= 90
    pauses = [placed.lines[number + 1].start_ms - placed.lines[number].end_ms for number in (0, 2)]
    # Only the shot with the short clip is spoken more tightly.
    assert 0 < pauses[0] <= 100 and pauses[1] == 300


def test_a_chosen_take_too_short_for_any_shot_is_told_as_that() -> None:
    video = production(lines=())
    short = ready(video, ARM, seconds=1.2)
    video = apply(video, ChooseTake(take_id=short.take_id), (short,))
    assert timeline(video, (short,)).why_not == (
        "The take chosen for shot 1 lasts 1.2 seconds, but a shot lasts at least 1.5 seconds."
    )


def test_a_refusal_never_says_the_same_length_twice() -> None:
    video = production()
    chosen = ready(video, ARM, seconds=3.04)
    chose = apply(video, ChooseTake(take_id=chosen.take_id), (chosen,))
    speech = spoken(video, one=1.54, two=1.54, three=1, four=1)
    assert timeline(chose, (*speech, chosen)).why_not == (
        "The take chosen for shot 1 lasts 3.0 seconds, but what is said over it needs 3.1 seconds."
    )

    clips = [ready(video, part, seconds=length) for part, length in zip(SHOTS, (4, 4, 3.97))]
    for clip in clips:
        video = apply(video, ChooseTake(take_id=clip.take_id), clips)
    assert timeline(video, (*speech, *clips)).why_not == (
        "The chosen takes last 11.9 seconds together, but the video lasts 12 seconds."
    )


# --- Takes


def test_a_take_says_whether_it_cost_more_than_was_held() -> None:
    video = production()
    assert ready(video, ARM, price_micros=100, charged_micros=100).above_hold_micros == 0
    assert ready(video, ARM, price_micros=100, charged_micros=130).above_hold_micros == 30
    assert ready(video, ARM, state="unknown", price_micros=100).above_hold_micros == 0


def test_a_take_says_how_it_ended() -> None:
    with pytest.raises(ValidationError, match="file"):
        ready(production(), ARM, file_sha256=None)
    for state, charged in (("ready", None), ("failed", None), ("working", 5), ("unknown", 0)):
        with pytest.raises(ValidationError, match="charge"):
            ready(production(), ARM, state=state, charged_micros=charged)


def test_confirming_the_cast_changes_nothing_that_is_wanted() -> None:
    video = production()
    assert apply(video, ConfirmCharacters(file_sha256="f" * 64)) == video
    alone = production(shots=(), lines=(), settings=VideoSettings())
    assert refusal(alone, ConfirmCharacters(file_sha256="f" * 64)) == (
        "This video has no cast, so there is nobody to confirm."
    )
