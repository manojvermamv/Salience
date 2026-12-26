from __future__ import annotations

import random
import re
from dataclasses import replace
from itertools import pairwise

import pytest

from salience.studio.contracts import WordTime
from salience.studio.edit.captions import Cue, SpokenPiece, cues, is_unspaced, webvtt


def said(text: str, start_ms: int = 0, *, ms_per_word: int = 300, gap_ms: int = 0) -> SpokenPiece:
    """A piece spoken at an even pace, each word timed by the voice. Word times count from the piece's own start."""
    words = []
    at = 0
    for word in text.split():
        words.append(WordTime(text=word, start_ms=at, end_ms=at + ms_per_word))
        at += ms_per_word + gap_ms
    return SpokenPiece(text=text, start_ms=start_ms, end_ms=start_ms + at, words=tuple(words))


def shown(made: tuple[Cue, ...]) -> list[str]:
    return [cue.text.replace("\n", " ") for cue in made]


def assert_well_formed(made: tuple[Cue, ...]) -> None:
    for cue in made:
        lines = cue.text.split("\n")
        assert 1 <= len(lines) <= 2
        assert all(0 < len(line) <= 32 for line in lines), cue
        assert 1000 <= cue.end_ms - cue.start_ms <= 6000, cue
    for one, following in pairwise(made):
        assert one.end_ms <= following.start_ms


def test_a_short_line_is_one_cue_at_its_own_time() -> None:
    assert cues([said("Robots check every weld.", 2000)]) == (Cue(2000, 3200, "Robots check every weld."),)


def test_a_piece_without_words_gives_nothing() -> None:
    assert cues([]) == ()
    assert cues([SpokenPiece("  \n ", 0, 1000, ())]) == ()


def test_breaks_come_at_punctuation_first() -> None:
    made = cues([said("When the camera sees a crack, the line stops at once. A person then looks at the part.")])

    assert shown(made) == [
        "When the camera sees a crack, the line stops at once.",
        "A person then looks at the part.",
    ]


def test_a_long_sentence_breaks_at_its_comma_and_not_in_the_middle_of_a_phrase() -> None:
    made = cues([said("Because the chip sits right next to the camera, nothing has to travel to a data centre first.")])

    assert shown(made)[0] == "Because the chip sits right next to the camera,"


def test_lines_break_at_punctuation_too() -> None:
    (made,) = cues([said("It is small, and it runs on a battery.")])

    assert made.text == "It is small,\nand it runs on a battery."


def test_the_words_shown_are_the_scripts_and_the_times_are_the_voices() -> None:
    script = "The $5 chip isn't slow. It checks 30 parts a second, day and night."
    heard = [
        ("the", 0, 200), ("five", 200, 500), ("dollar", 500, 800), ("chip", 800, 1200), ("isnt", 1200, 1600),
        ("SLOW", 1600, 2100), ("it", 2900, 3000), ("checks", 3000, 3300), ("thirty", 3300, 3700),
        ("parts", 3700, 4000), ("a", 4000, 4100), ("second", 4100, 4600), ("day", 4700, 4900), ("and", 4900, 5000),
        ("night", 5000, 5400),
    ]
    words = tuple(WordTime(text=text, start_ms=start, end_ms=end) for text, start, end in heard)

    made = cues([SpokenPiece(script, 10_000, 15_400, words)])

    assert " ".join(shown(made)) == script
    assert [(cue.start_ms, cue.end_ms) for cue in made] == [(10_000, 12_100), (12_900, 15_400)]


def test_a_word_without_a_time_takes_its_share_between_its_neighbours() -> None:
    words = (WordTime(text="First", start_ms=0, end_ms=1000), WordTime(text="last.", start_ms=5000, end_ms=6000))

    made = cues([SpokenPiece("First. Aaaa aaaa. Bbbb bbbb. last.", 0, 6000, words)])

    # The two in the middle are equally long, so they share the four seconds.
    assert [(cue.start_ms, cue.end_ms) for cue in made] == [(0, 1000), (1000, 3000), (3000, 5000), (5000, 6000)]


def test_without_any_word_times_the_piece_is_shared_out() -> None:
    made = cues([SpokenPiece("One two three four. Five six seven eight.", 1000, 5000, ())])

    assert (made[0].start_ms, made[-1].end_ms) == (1000, 5000)
    assert_well_formed(made)


def test_word_times_that_go_backwards_or_past_the_piece_are_not_believed() -> None:
    words = (
        WordTime(text="one", start_ms=900, end_ms=1500),
        WordTime(text="two", start_ms=300, end_ms=400),
        WordTime(text="three.", start_ms=9000, end_ms=9900),
    )

    made = cues([SpokenPiece("one two three.", 0, 3000, words)])

    assert made == (Cue(900, 3000, "one two three."),)


def test_a_gap_too_short_to_see_is_closed() -> None:
    made = cues([said("The camera sees a crack.", 0), said("The line stops at once.", 1700)])

    assert [(cue.start_ms, cue.end_ms) for cue in made] == [(0, 1700), (1700, 3200)]


def test_a_very_short_piece_stays_long_enough_to_read() -> None:
    made = cues([said("Yes.", 1000, ms_per_word=300), said("It works without a network.", 6000)])

    assert made[0] == Cue(1000, 2000, "Yes.")
    assert made[1].start_ms == 6000


def test_short_pieces_in_a_row_are_shown_together() -> None:
    made = cues([said("Fast.", 0), said("Small.", 300), said("Private.", 600)])

    assert shown(made) == ["Fast. Small. Private."]


def test_a_long_pause_starts_a_new_cue() -> None:
    made = cues([said("One thing", 0), said("and another.", 4000)])

    assert [cue.start_ms for cue in made] == [0, 4000]


def test_slow_speech_never_stays_longer_than_six_seconds() -> None:
    made = cues([said("These words are spoken very slowly indeed", ms_per_word=1700)])

    assert_well_formed(made)
    assert " ".join(shown(made)) == "These words are spoken very slowly indeed"


def test_captions_can_be_kept_inside_the_video() -> None:
    pieces = [said("The line stops at once.", 1000, ms_per_word=200), said("Done.", 2700, ms_per_word=250)]

    assert cues(pieces)[-1].end_ms > 3000
    made = cues(pieces, end_ms=3000)

    # The last one comes a little sooner instead, as it still has to be read.
    assert (made[-1].start_ms, made[-1].end_ms) == (2000, 3000)
    assert_well_formed(made)


def test_captions_that_cannot_all_be_read_in_time_still_do_not_overlap() -> None:
    made = cues([said("One. Two. Three. Four.", ms_per_word=900)], end_ms=2500)

    assert made[-1].end_ms <= 2500
    assert all(one.end_ms <= other.start_ms and one.start_ms < one.end_ms for one, other in pairwise(made))
    assert " ".join(shown(made)) == "One. Two. Three. Four."


def test_one_word_held_for_ten_seconds() -> None:
    assert_well_formed(cues([said("Ooooh", ms_per_word=10_000)]))


@pytest.mark.parametrize(
    "text",
    [
        """"Don't," she said, "it's <b>live</b> & running!" """,
        "🤖 Roboter 👩🏽‍🔧 prüfen jede Naht 🇪🇺 sofort",
        "المصنع يفحص كل قطعة، ثم يتوقف الخط فورا. بعد ذلك ينظر شخص إلى القطعة ويقرر ما يجب عمله",
        "הרובוט בודק כל חלק, ואז אדם מחליט מה לעשות עם החלק הזה.",
        "工場のカメラはすべての部品を確認し、問題があればすぐにラインを止めます。その後、人が部品を見て判断します。",
        "x" * 200,
        "https://example.org/a/very/long/address/that/nobody/would/ever/read/aloud?but=here&it=is",
        "Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft hilft.",
    ],
)
def test_any_text_fits_and_nothing_is_lost(text: str) -> None:
    made = cues([said(text, ms_per_word=700), said(text, 60_000, ms_per_word=700)])

    assert_well_formed(made)
    assert "".join("".join(shown(made)).split()) == "".join(text.split()) * 2


def test_an_emoji_built_of_parts_is_never_cut() -> None:
    family = "👩🏽‍🔧"
    made = cues([said(family * 20, ms_per_word=4000)])

    assert_well_formed(made)
    assert all(set(line.split(family)) == {""} for cue in made for line in cue.text.split("\n"))


def test_random_speech_always_gives_well_formed_cues() -> None:
    chance = random.Random(7)
    for _ in range(300):
        pieces = []
        at = 0
        for _ in range(chance.randint(1, 6)):
            text = " ".join(
                "w" * chance.choice([1, 2, 4, 6, 9, 14, 40]) + chance.choice(["", "", "", ",", ".", "?"])
                for _ in range(chance.randint(1, 30))
            )
            words = said(text, ms_per_word=chance.choice([60, 200, 350, 900])).words
            kept = tuple(word for word in words if chance.random() > 0.2)
            pieces.append(SpokenPiece(text, at, at + words[-1].end_ms, kept))
            at += words[-1].end_ms + chance.choice([0, 0, 200, 1500])

        made = cues(pieces)

        assert_well_formed(made)
        assert "".join("".join(shown(made)).split()) == "".join("".join(piece.text.split()) for piece in pieces)


def test_a_thousand_words_are_quick() -> None:
    made = cues([said("word " * 999 + "end.")])

    assert_well_formed(made)


def test_webvtt() -> None:
    text = webvtt([Cue(0, 1500, "Fast & small\n<now>"), Cue(3_661_001, 3_662_000, "a --> b")])

    assert text == (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:01.500\nFast &amp; small\n&lt;now&gt;\n\n"
        "01:01:01.001 --> 01:01:02.000\na --&gt; b\n"
    )


def test_control_characters_do_not_reach_the_captions() -> None:
    (made,) = cues([said("Fast\0 and\x1b[31m small\u2028 now.")])

    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]", made.text)


# --- When each word of a caption is said


def spoken(cue: Cue) -> list[tuple[str, int, int]]:
    return [(word.text, word.start_ms, word.end_ms) for word in cue.words]


def test_each_word_of_a_caption_knows_when_it_is_said() -> None:
    script = "The $5 chip isn't slow."
    heard = [("the", 0, 200), ("five", 200, 500), ("dollar", 500, 800), ("chip", 800, 1200), ("isnt", 1200, 1600),
             ("SLOW", 1600, 2100)]  # fmt: skip
    words = tuple(WordTime(text=text, start_ms=start, end_ms=end) for text, start, end in heard)

    (made,) = cues([SpokenPiece(script, 10_000, 12_100, words)])

    # In the script's own spelling, at the voice's times, in the video.
    assert spoken(made) == [
        ("The", 10_000, 10_200),
        ("$5", 10_200, 10_800),
        ("chip", 10_800, 11_200),
        ("isn't", 11_200, 11_600),
        ("slow.", 11_600, 12_100),
    ]


def test_the_words_of_a_caption_are_all_that_stands_in_it_in_order() -> None:
    texts = ["Because the chip sits right next to the camera, nothing has to travel far.",
             "छोटा कैमरा हर एक पुर्ज़े को ध्यान से देखता है।", "小さなカメラがすべての部品を確認しています。", "See " + "x" * 70 + " now."]
    for text in texts:
        for cue in cues([said(text)]):
            assert "".join(word.text for word in cue.words) == "".join(cue.text.split())
            assert all(one.end_ms <= other.start_ms for one, other in pairwise(cue.words))


def test_a_script_without_spaces_is_followed_letter_by_letter() -> None:
    (made,) = cues([SpokenPiece("部品を確認。", 0, 2500, ())])

    # A mark that nobody says stays with the letter before it.
    assert spoken(made) == [("部", 0, 500), ("品", 500, 1000), ("を", 1000, 1500), ("確", 1500, 2000), ("認。", 2000, 2500)]


def test_a_caption_that_comes_sooner_keeps_the_times_of_its_words() -> None:
    (made,) = cues([said("Yes, it does.", 5000, ms_per_word=100)], end_ms=5400)

    assert (made.start_ms, made.end_ms) == (4400, 5400)
    assert spoken(made) == [("Yes,", 5000, 5100), ("it", 5100, 5200), ("does.", 5200, 5300)]


def test_two_people_never_share_a_caption() -> None:
    said = [SpokenPiece("Snacks!", 0, 500, speaker="priya"), SpokenPiece("Enough!", 600, 1100, speaker="katya")]
    assert [cue.text for cue in cues(said)] == ["Snacks!", "Enough!"]
    alone = [replace(one, speaker="priya") for one in said]
    assert [" ".join(cue.text.split()) for cue in cues(alone)] == ["Snacks! Enough!"]


# --- Short groups for upright videos


def short(*pieces: SpokenPiece, **more: int) -> tuple[Cue, ...]:
    return cues(pieces, kind="pop", **more)


def test_short_captions_are_groups_of_two_to_five_words() -> None:
    text = (
        "When the camera sees a crack, the line stops at once. A person then looks at the part, "
        "and decides whether it can be repaired. Nobody has to walk along the line any more."
    )
    made = short(said(text))

    counts = [len(cue.text.split()) for cue in made]
    assert " ".join(shown(made)) == text and all(2 <= count <= 5 for count in counts), counts
    assert all(len(cue.text.split("\n")) <= 2 and max(map(len, cue.text.split("\n"))) <= 12 for cue in made)
    assert [word.text for cue in made for word in cue.words] == text.split()


def test_a_short_group_does_not_run_over_the_end_of_a_sentence_or_into_somebody_elses_words() -> None:
    made = short(said("It is small. It runs on a battery. Nobody hears it."))
    assert all(not re.search(r"[.!?] ", text) for text in shown(made)), shown(made)

    one, other = said("They found a crack"), replace(said("in the door?", 1200), speaker="tom")
    assert shown(short(one, other)) == ["They found a crack", "in the door?"]


def test_a_word_that_is_too_short_to_be_read_alone_goes_with_the_next_sentence() -> None:
    made = short(said("No. It is small.", ms_per_word=250))
    assert shown(made)[0].startswith("No. It")
    assert shown(short(said("No. It is small.", ms_per_word=700)))[0] == "No."


def test_a_short_group_stays_long_enough_to_be_read_and_never_lies_over_the_next() -> None:
    chosen = random.Random(5)
    for _ in range(40):
        words = [chosen.choice(["a", "part", "robot", "manufacturing", "it", "checks.", "well,"]) for _ in range(30)]
        made = short(said(" ".join(words), ms_per_word=chosen.randint(180, 500), gap_ms=chosen.choice([0, 0, 200])))
        assert " ".join(shown(made)).split() == words
        assert all(cue.end_ms - cue.start_ms >= 660 for cue in made)
        assert all(one.end_ms <= after.start_ms for one, after in pairwise(made))
        assert all(len(cue.words) <= 5 for cue in made)


def test_a_breath_parts_two_short_groups() -> None:
    words = said("They look at every weld").words
    late = tuple(word.model_copy(update={"start_ms": word.start_ms + 200, "end_ms": word.end_ms + 200}) for word in words[3:])
    made = short(SpokenPiece("They look at every weld", 0, 1700, (*words[:3], *late)))
    assert shown(made) == ["They look at", "every weld"]


def test_a_long_word_stays_whole_in_a_short_group() -> None:
    text = "The Donaudampfschifffahrt is old"
    made = short(said(text, ms_per_word=500))
    assert " ".join(shown(made)) == text and all(cue.text.strip() for cue in made)


def test_hindi_words_stay_whole_in_short_groups() -> None:
    """Their vowels are signs of their own, and not letters, for whoever only looks for letters."""
    text = "छोटा कैमरा हर एक पुर्ज़े को ध्यान से देखता है। फिर इंसान फ़ैसला करता है।"
    made = short(said(text))
    assert [word.text for cue in made for word in cue.words] == text.split()
    assert " ".join(shown(made)) == text and all(2 <= len(cue.words) <= 5 for cue in made)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("小さなカメラがすべての部品を確認しています。", True),
        ("กล้องตัวเล็กตรวจทุกชิ้นส่วน", True),
        ("The 新华社 agency reported it", False),
        ("छोटा कैमरा हर एक", False),
        ("", False),
    ],
)
def test_a_script_without_spaces_is_told_from_one_with_words(text: str, expected: bool) -> None:
    assert is_unspaced(text) == expected
