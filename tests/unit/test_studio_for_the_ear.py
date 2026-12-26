"""What code can hear in a script without a model."""

from __future__ import annotations

import pytest

from salience.studio.for_the_ear import findings

GOOD = (
    "Can an arm learn to weld?",
    "This one did, in 40 hours.",
    "The plant in Leeds uses twelve of them, and each welds one door after the other.",
    "Nobody helps.",
)


def words(many: int) -> str:
    return " ".join(["word"] * many) + "."


def test_a_script_that_is_easy_to_listen_to_has_no_findings() -> None:
    assert findings(GOOD, "en", 20) == ()
    assert findings((), "en", 20) == ()


def test_the_first_sentence_is_short_enough_to_be_a_hook() -> None:
    (found,) = findings((words(11), words(4)), "en")
    assert found.startswith("Line 1 opens with 11 words")
    assert findings((words(10), words(4)), "en") == ()
    assert findings((f"{words(3)} {words(12)}",), "en") == ()  # what comes after the hook may be longer
    assert findings((words(4), words(11)), "en") == ()


def test_a_sentence_fits_into_one_breath() -> None:
    (found,) = findings((words(4), words(21)), "de")
    assert found.startswith("Line 2 has a sentence of 21 words")
    assert findings((words(4), f"{words(12)} {words(18)}"), "de") == ()


def test_where_a_whole_line_has_a_limit_all_its_words_count() -> None:
    (found,) = findings((words(4), f"{words(10)} {words(6)}"), "en", longest_line=15)
    assert found.startswith("Line 2 has 16 words")


def test_sentences_of_one_length_sound_flat() -> None:
    (found,) = findings((words(6), f"{words(7)} {words(8)}", words(7)), "en")
    assert found.startswith("Lines 1 to 3 have sentences of about the same length")
    assert findings((words(6), words(7), words(8)), "en") == ()  # three can be chance
    assert findings((words(6), words(7), words(3), words(8)), "en") == ()


def test_a_full_stop_in_a_short_form_ends_no_sentence() -> None:
    line = "Dr. Smith of the U.S. Army and Mr. J. Brown of St. Louis met there twice, and after that they never spoke again."
    (found,) = findings((words(4), line), "en")
    assert "a sentence of 23 words" in found


@pytest.mark.parametrize(
    "line",
    ["It is a game-changer.", "Let’s dive in.", "At the end of the day, it welds.", "Don't forget to like and subscribe!"],
)
def test_stock_phrases_are_found_in_english_only(line: str) -> None:
    (found,) = findings((words(4), line), "en-GB")
    assert found.startswith("Line 2 has the stock phrase “")
    assert findings((words(4), line), "fr") == ()


def test_a_word_that_only_holds_a_phrase_is_none() -> None:
    assert findings(("They dive into the lake.",), "en") == ()


def test_too_many_words_for_the_time_are_too_fast() -> None:
    lines = (words(4), words(12), words(14))
    (found,) = findings(lines, "en", 10)
    assert found.startswith("Lines 1 to 3 have 30 words for 10 seconds") and "too fast" in found
    assert findings(lines, "en", 11) == ()


def test_too_few_words_matter_only_while_there_is_more_to_tell() -> None:
    lines = (words(4), words(12))
    (found,) = findings(lines, "en", 10, has_more=True)
    assert found.startswith("Lines 1 to 2 have 16 words for 10 seconds") and "too slow" in found
    assert findings(lines, "en", 10) == ()


def test_hindi_is_written_in_its_own_letters_and_english_words_in_theirs() -> None:
    (found,) = findings(("अरे yaar, सुना तूने?",), "hi")
    assert found.startswith("Line 1 has Hindi in Latin letters (yaar)")
    assert findings(("मेरा phone office में है।",), "hi-IN") == ()
    assert findings(("अरे yaar, सुना तूने?",), "en") == ()


def test_hindi_words_are_counted_whole_and_its_full_stop_ends_a_sentence() -> None:
    ten = "मेरी बहन हर सुबह बड़े बाज़ार में ताज़ी सब्ज़ी खरीदती।"
    assert len(ten.split()) == 10
    assert findings((f"{ten} {ten}",), "hi") == ()


def test_a_line_can_be_left_out_and_the_others_keep_their_numbers() -> None:
    (found,) = findings((words(30), words(25), words(22)), "en", passed_over={1, 2})
    assert found.startswith("Line 3 ")
