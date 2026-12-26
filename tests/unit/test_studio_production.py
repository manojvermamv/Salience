from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from salience.studio.contracts import Camera, Check, GraphicWords, ShotOrder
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
    captions_of,
    current_take,
    line_part,
    parts,
    recipe,
    shot_part,
    timeline,
    words_of,
    words_over,
)
from salience.studio.voices import laid_out
from support.studio_productions import intent, option, production, take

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


def test_the_claims_under_its_lines_are_each_named_once_in_their_order() -> None:
    first, second, *rest = production().lines
    video = production(lines=(second, first.model_copy(update={"claim_ids": ("c1", "c2")}), *rest))
    assert video.claim_ids == ("c2", "c1") and production(lines=rest).claim_ids == ()


def test_a_production_reads_back_from_its_json_as_the_same_production() -> None:
    video = production()
    assert Production.model_validate_json(video.model_dump_json()) == video


def test_a_goal_can_leave_every_video_setting_out() -> None:
    settings = VideoSettings()
    assert (settings.aspect, settings.pace, settings.music) == ("9:16", "steady", "quiet")
    assert settings.item_limit_micros == 0
    # An owner must be able to keep the finished video to themselves, so share-alike is asked for by name.
    assert "cc-by" in settings.licences and "cc-by-sa" not in settings.licences


def test_a_new_video_lights_each_word_and_one_from_before_stays_as_it_was() -> None:
    """There was a time when captions were lit as a whole and the headline stood still. Such a video says neither."""
    new = production()
    assert (new.settings.captions, new.settings.titles) == ("pop", "moving")
    stored = new.model_dump(mode="json")
    assert Production.model_validate(stored) == new
    del stored["settings"]["captions"], stored["settings"]["titles"]
    before = Production.model_validate(stored)
    assert (before.settings.captions, before.settings.titles) == ("lines", "still")
    assert all(recipe(before, part) == recipe(new, part) for part in parts(new))


def test_how_captions_and_titles_come_can_be_changed_and_makes_no_part_again() -> None:
    before = production()
    after = apply(before, SetLook(captions="lines", titles="still"))
    assert (after.settings.captions, after.settings.titles) == ("lines", "still")
    assert all(recipe(before, part) == recipe(after, part) for part in parts(before))


@pytest.mark.parametrize("gone", [("sound",), ("captions", "titles", "sound")])
def test_a_new_video_has_a_full_sound_and_one_from_before_keeps_its_plain_one(gone: tuple[str, ...]) -> None:
    """Also one that was kept when captions could follow each word already, and nothing was said of its sound."""
    new = production()
    assert new.settings.sound == "full" and Production.model_validate(new.model_dump(mode="json")) == new
    stored = new.model_dump(mode="json")
    for name in gone:
        del stored["settings"][name]
    before = Production.model_validate(stored)
    assert before.settings.sound == "plain"
    assert before.settings.captions == ("lines" if "captions" in gone else "pop")
    assert all(recipe(before, part) == recipe(new, part) for part in parts(new))


@pytest.mark.parametrize(("aspect", "usual"), [("9:16", "pop"), ("4:5", "pop"), ("16:9", "words"), ("1:1", "words")])
def test_the_shape_of_a_new_video_says_which_captions_it_has(aspect: Any, usual: str) -> None:
    open_ = VideoSettings(aspect=aspect)
    assert open_.captions == usual
    # Nobody has said so, which is what a goal tells its owner and what is left open for later.
    assert "captions" not in open_.model_fields_set and "captions" not in open_.model_dump(exclude_unset=True)
    assert VideoSettings(aspect=aspect, captions="words").captions == "words"
    assert VideoSettings.model_validate(open_.model_dump(mode="json")) == open_


def test_a_video_with_lit_words_from_before_there_were_short_captions_keeps_them() -> None:
    stored = apply(production(), SetLook(captions="words")).model_dump(mode="json")
    assert Production.model_validate(stored).settings.captions == "words"


def test_a_goal_that_was_kept_before_captions_had_kinds_is_still_the_same_goal() -> None:
    """All its settings were kept but for those that came later. A permission rests on what differs from the usual, so
    nothing may appear there by itself."""
    kept = VideoSettings(captions="words").model_dump(mode="json")
    for later in ("captions", "titles", "sound", "first"):
        del kept[later]
    read = VideoSettings.model_validate(kept)
    assert read.captions == "words" and read.model_dump(exclude_defaults=True) == {}


@pytest.mark.parametrize(
    ("captions", "text", "drawn"),
    [("pop", "This arm learned to weld.", "pop"), ("pop", "小さなカメラがすべての部品を確認しています。", "words"),
     ("words", "This arm learned to weld.", "words"), ("lines", "This arm learned to weld.", "lines")],
)  # fmt: skip
def test_a_script_without_spaces_keeps_its_usual_captions(captions: Any, text: str, drawn: str) -> None:
    video = apply(production(lines=(Line(line_id="a", shot_id="arm", text=text),)), SetLook(captions=captions))
    assert captions_of(video) == drawn


def test_the_sound_can_be_changed_and_makes_no_part_again() -> None:
    before = production()
    after = apply(before, SetLook(sound="plain"))
    assert after.settings == before.settings.model_copy(update={"sound": "plain"})
    assert all(recipe(before, part) == recipe(after, part) for part in parts(before))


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
    assert sum(lengths) <= video.intent.duration_seconds * fps
    if not video.lines:
        assert sum(lengths) == video.intent.duration_seconds * fps
    return lengths


def with_seconds(*seconds: float, **changes: Any) -> Production:
    video = production(**changes)
    return video.model_copy(
        update={"shots": tuple(shot.model_copy(update={"seconds": s}) for shot, s in zip(video.shots, seconds))}
    )


def test_shots_get_the_seconds_they_want_when_these_add_up() -> None:
    assert frames(silent(3, 5, 4, seconds=12), ()) == [90, 150, 120]


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_the_total_is_exact_however_the_wishes_divide(fps: int) -> None:
    lengths = frames(silent(7, 11, 13, seconds=12), (), fps)
    total = 12 * fps
    for length, wish in zip(lengths, (7, 11, 13)):
        assert abs(length - total * wish / 31) < 1


def test_no_shot_is_shorter_than_what_is_said_over_it_or_than_a_second_and_a_half() -> None:
    video = with_seconds(2, 10, 1.5)
    lengths = frames(video, spoken(video, one=3, two=3, three=1, four=0.2))
    # Two lines of 3 seconds, each with the usual pause after it.
    assert lengths[0] == 198
    assert lengths[1] == 45
    # The last one has the 1.5 seconds that it needs, and those after the last word.
    assert lengths[2] == 45 + 36


def test_lines_are_spoken_over_their_shot_one_after_another() -> None:
    video = production()
    placed = timeline(video, spoken(video, one=1.5, two=1, three=2, four=1))
    assert [(line.line_id, line.start_ms, line.end_ms) for line in placed.lines] == [
        ("one", 0, 1500),
        ("two", 1800, 2800),
        ("three", 3100, 5100),
        ("four", 5400, 6400),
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


def test_nothing_is_said_faster_when_people_speak_in_the_picture() -> None:
    video = production()
    assert laid_out(video, spoken(video, one=5, two=2, three=3, four=3)).speed > 1
    lines = tuple(line.model_copy(update={"in_picture": line.line_id == "one"}) for line in video.lines)
    seen = video.model_copy(update={"lines": lines})
    laid = laid_out(seen, spoken(seen, one=5, two=2, three=3, four=3))
    assert laid.speed == 1 and laid.places.why_not is not None  # their lips move at the pace that was filmed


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
        lasts = sum(shot.frames for shot in placed.shots)
        assert lasts <= seconds * fps and (lines or lasts == seconds * fps)
        before = 0
        for line in placed.lines:
            assert before <= line.start_ms
            before = line.end_ms
        assert before <= lasts * 1000 / fps
        assert all(shot.frames >= 1.5 * fps for shot in placed.shots)
        words = dict[str, float]()
        for text, said in zip(lines, speech, strict=True):
            words[text.shot_id] = words.get(text.shot_id, 0) + (said.seconds or 0)
        # What is said over a shot is shared by those after it without a line of their own.
        shares = list[list[str]]()
        for shot in shots:
            if shot.shot_id in words or not shares or shares[-1][0] not in words:
                shares.append([])
            shares[-1].append(shot.shot_id)
        words = {one: words.get(group[0], 0) / len(group) for group in shares for one in group}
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
    video = silent(4, 4, 4, seconds=12)
    assert frames(video, clips_of(video, 3, None, None)) == [90, 135, 135]
    # When all kept takes together are too short, one of the unlocked shots is made again, and only one.
    all_short = clips_of(video, 3, 3, 3)
    assert frames(video, all_short) == [180, 90, 90]
    assert frames(apply(video, LockShot(shot_id="s0"), all_short), all_short) == [90, 180, 90]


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

    video = silent(4, 4, 4, seconds=12)
    clips = clips_of(video, 3, 3, 3)
    for clip in clips:
        video = apply(video, ChooseTake(take_id=clip.take_id), clips)
    assert timeline(video, clips).why_not == "The chosen takes last 9.0 seconds together, but the video lasts 12 seconds."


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

    video = silent(4, 4, 4, seconds=12)
    clips = clips_of(video, 4, 4, 3.97)
    for clip in clips:
        video = apply(video, ChooseTake(take_id=clip.take_id), clips)
    assert timeline(video, clips).why_not == (
        "The chosen takes last 11.9 seconds together, but the video lasts 12 seconds."
    )


# --- A video that lasts as long as its words


def told(*over: float | None, seconds: int = 30, **changes: Any) -> tuple[Production, tuple[Take, ...]]:
    """A video with a shot for each of these, and over it a line that takes so long to say, or none."""
    shots = tuple(Shot(shot_id=f"s{at}", wanted="x", seconds=4) for at in range(len(over)))
    lines = tuple(Line(line_id=f"l{at}", shot_id=f"s{at}", text="x") for at, one in enumerate(over) if one)
    fields = {"intent": intent(duration_seconds=seconds), "shots": shots, "lines": lines, "music": None}
    video = production(**fields | changes)
    return video, spoken(video, **{f"l{at}": one for at, one in enumerate(over) if one})


def test_a_video_ends_soon_after_its_last_word() -> None:
    video, speech = told(5, 5)
    placed = timeline(video, speech)
    # Both lines, each with its pause of 0.3 seconds, and 1.2 seconds more.
    assert placed.seconds == pytest.approx(11.8) and placed.lines[-1].end_ms < 11_800
    # While one of them was not spoken yet nobody knows, so it lasts as long as was asked for.
    assert timeline(video, speech[:1]).seconds == 30


def test_the_last_picture_stays_a_moment_after_the_last_word() -> None:
    placed = timeline(*told(2, 7))
    assert placed.seconds - placed.lines[-1].end_ms / 1000 >= 1


def test_it_is_never_longer_than_was_asked_for() -> None:
    assert timeline(*told(8, 9, seconds=18)).seconds == 18
    assert timeline(*told(2, None, 14, seconds=17)).seconds == 17


def test_a_line_runs_on_over_the_shots_after_it() -> None:
    placed = timeline(*told(9, None, None, 3))
    assert placed.why_not is None
    fourth = placed.shots[3].start_frame * 1000 // 30
    assert placed.lines[0].start_ms == 0 and placed.lines[0].end_ms <= fourth == placed.lines[1].start_ms
    assert all(shot.frames >= 90 for shot in placed.shots[:3])  # they share it


def test_shots_before_the_first_word_have_their_own_time() -> None:
    placed = timeline(*told(None, 4))
    assert placed.lines[0].start_ms == placed.shots[1].start_frame * 1000 // 30 >= 1500


def test_a_video_with_more_shots_than_its_words_fill_still_fits() -> None:
    """As after a person made a line shorter over which three shots are shown."""
    placed = timeline(*told(15, None, None, 2, None, None))
    assert (placed.why_not, placed.speed_to_fit) == (None, None) and placed.seconds < 23
    assert all(shot.frames >= 45 for shot in placed.shots)


def test_whoever_is_seen_speaking_ends_before_the_next_shot() -> None:
    video, takes = told(9, None)
    seen = video.model_copy(update={"lines": tuple(line.model_copy(update={"in_picture": True}) for line in video.lines)})
    for one, runs_on in ((video, True), (seen, False)):
        placed = timeline(one, takes)
        assert placed.why_not is None
        assert (placed.lines[0].end_ms > placed.shots[1].start_frame * 1000 // 30) is runs_on


def test_no_line_is_ever_spoken_into_the_next_one_or_cut_off() -> None:
    dice = random.Random(11)
    many = 0
    for _ in range(600):
        shots = tuple(Shot(shot_id=f"s{at}", wanted="x", seconds=dice.uniform(1.5, 8)) for at in range(dice.randint(1, 8)))
        at_shot = sorted(dice.randrange(len(shots)) for _ in range(dice.randint(1, 6)))
        lines = tuple(Line(line_id=f"l{at}", shot_id=f"s{shot}", text="x") for at, shot in enumerate(at_shot))
        video = production(intent=intent(duration_seconds=30), shots=shots, lines=lines)
        speech = spoken(video, **{line.line_id: dice.choice((0.4, 0.8, 1.5, 2.5, 4, 7)) for line in lines})
        clips = clips_of(video, *(dice.choice((None, 1.5, 2, 3, 5.5, 8)) for _ in shots))
        placed = timeline(video, (*speech, *clips))
        if sum(take.seconds or 0 for take in speech) + 1.5 * len(shots) <= 30:
            assert placed.why_not is None
        if placed.why_not is None:
            many += 1
            ends = [0, *(line.end_ms for line in placed.lines)]
            assert all(end <= line.start_ms for end, line in zip(ends, placed.lines, strict=False))
            assert ends[-1] <= placed.seconds * 1000 and placed.seconds <= 30
    assert many > 500


# --- Graphics


def graphic_video(**changes: Any) -> Production:
    shots = (
        Shot(shot_id="opens", wanted="A hall", seconds=3),
        Shot(shot_id="arm", wanted="A robot arm", seconds=4),
        Shot(shot_id="words", wanted="It learned.", seconds=4, is_graphic=True),
        Shot(shot_id="car", wanted="A car", seconds=4),
    )
    lines = (
        Line(line_id="one", shot_id="arm", text="According to CIO in May 2026: It learned to weld in 40 hours."),
        Line(line_id="two", shot_id="car", text="Acme spent $3.5 million on it."),
    )
    fields = {"intent": intent(duration_seconds=20), "shots": shots, "lines": lines, "headline": "Robots that weld"}
    return production(**fields | changes)


def test_a_graphic_shows_the_line_that_is_heard_over_it() -> None:
    video = graphic_video()
    first = words_over(video, "arm")
    assert (first.text, first.source) == ("It learned to weld in 40 hours.", "According to CIO in May 2026")
    assert words_over(video, "words") == first  # the line runs on over it
    assert words_over(video, "opens") == first  # nothing is said yet, so it shows what comes first
    assert words_over(video.model_copy(update={"lines": ()}), "opens") == GraphicWords(text="Robots that weld")


def test_a_colon_in_a_sentence_does_not_make_its_beginning_a_source() -> None:
    text = "The rover has three new tools: a drill, a laser and an arm."
    assert words_of(text).source == "" and words_of(text).text == text


def test_a_graphic_is_out_of_date_when_its_line_changes_and_a_picture_is_not() -> None:
    video = graphic_video()
    new = apply(video, SetLine(line_id="one", text="It learned to weld in 14 hours."))
    assert changed(video, new) == {line_part("one"), shot_part("words")}
    assert changed(video, apply(video, SetLine(line_id="two", text="It was cheap."))) == {line_part("two")}


def test_a_graphic_that_stands_in_for_a_picture_goes_with_its_line() -> None:
    video = graphic_video()
    order = ShotOrder(wanted="A car", seconds=4, aspect="9:16", words=words_over(video, "car"))
    drawn = ready(video, shot_part("car"), order=order, option=option().model_copy(update={"settings": {"graphic": True}}))
    assert current_take(video, shot_part("car"), (drawn,)) == drawn
    assert current_take(apply(video, SetLine(line_id="one", text="Another.")), shot_part("car"), (drawn,)) == drawn
    new = apply(video, SetLine(line_id="two", text="Acme spent $4 million on it."))
    assert current_take(new, shot_part("car"), (drawn,)) is None
    # Footage shows a car whatever is said.
    filmed = ready(video, shot_part("car"), order=order)
    assert current_take(new, shot_part("car"), (filmed,)) == filmed


def test_a_person_who_says_what_to_show_gets_that_and_no_graphic() -> None:
    video = apply(graphic_video(), SetShot(shot_id="words", wanted="Sparks fly from a car door"))
    assert not next(shot for shot in video.shots if shot.shot_id == "words").is_graphic


def test_takes_from_before_there_were_graphics_still_count() -> None:
    before = "19db8fc3f34ef9568552c70deb00c2bb731c6ad640843fbbe8a80fa31e9f0d93"
    assert recipe(production(), ARM) == before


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
