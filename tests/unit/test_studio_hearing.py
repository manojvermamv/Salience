"""What a transcriber writes down is compared with the script by words and not by spelling."""

from __future__ import annotations

from typing import Any

import pytest

from salience.studio.hearing import beyond, compared, spoken_words


def difference(script: str, heard: str) -> float:
    """The share of the script's words that were heard otherwise, left out or added; 0 when all are the same."""
    (whole,) = compared([script], heard)
    words = len(whole.meant.split())
    return whole.wrong / words if words else float(bool(whole.heard))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("It costs $5.", "it costs five dollars"),
        ("It costs $2.5 million now", "It costs 2.5 million dollars now"),
        ("2,000 robots", "two thousand robots"),
        ("Two thousand and twenty five parts", "2025 parts"),
        ("85% of them", "eighty-five percent of them"),
        ("one hundred and twenty arms", "120 arms"),
        ("Bread and two eggs", "bread and 2 eggs"),
        ("It’s Maya's arm", "its mayas arm"),
        ("three, four and five", "3 4 and 5"),
        ("twenty and ten", "20 and 10"),
        ("The fifth arm of May 1st", "the 5th arm of may first"),
        ("Two thirds of them, and one half", "2/3 of them and 1/2"),
        ("It doesn’t stop and cannot rest", "it does not stop and can not rest"),
    ],
)
def test_the_same_words_in_another_spelling(one: str, other: str) -> None:
    assert spoken_words(one) == spoken_words(other)
    assert difference(one, other) == 0


@pytest.mark.parametrize(
    ("line", "heard", "is_same"),
    [
        ("NASA launched the Artemis II mission.", "NASA launched the Artemis 2 mission.", True),
        ("in April 2026: Nasa's rocket", "in April. 2026. NASA's rocket", True),  # a pause within a date
        ("in April 2026: Nasa's rocket", "in April. 2025. NASA's rocket", False),
        ("Apollo XVII and Louis XIV", "Apollo 17 and Louis 14", True),
        ("NASA launched the Artemis III mission.", "NASA launched the Artemis 2 mission.", False),
        ("Malcolm X spoke.", "Malcolm 10 spoke.", False),  # one letter can be anything
    ],
)
def test_a_roman_number_and_a_pause_in_a_date_are_heard_as_what_they_are(line: str, heard: str, is_same: bool) -> None:
    assert (spoken_words(line) == spoken_words(heard)) is is_same


def test_how_much_differs() -> None:
    script = "the robot arm learned to weld in forty hours"
    assert difference(script, "the robot arm learned to weld in fourteen hours") == pytest.approx(1 / 9)
    assert difference(script, "") == 1
    assert difference(script, script + " and then some more words") == pytest.approx(5 / 9)
    assert difference("", "somebody speaks") == 1
    assert difference("", "") == 0
    assert difference(script, "the robot learned to weld") > 0.4


NUMBER, NOT = "another number is heard", "a word like “not” is lost or added"
LINE = "The robot arm learned to weld in forty hours and does not need a person beside it."


@pytest.mark.parametrize(
    ("heard", "fault"),
    [
        ("the robot arm learned to weld in 40 hours and doesn't need a person beside it", None),
        ("the robot arm learnt to weld in 40 hours and does not need a parson beside it", None),
        ("the robot arm learned two weld in 40 hours and does not need a person beside it", None),
        ("the robot arm learned to weld in fourteen hours and does not need a person beside it", NUMBER),
        ("the robot arm learned to weld in hours and does not need a person beside it", NUMBER),
        ("the robot arm learned to weld in 40 hours and does need a person beside it", NOT),
        ("the robot arm never learned to weld in 40 hours and does not need a person", NOT),
        (
            "a red car drives to a town in 40 hours and does not need a person beside it",
            "6 of its 17 words are heard otherwise",
        ),
        ("", NUMBER),
    ],
)
def test_what_makes_a_line_another_one(heard: str, fault: str | None) -> None:
    (line,) = compared([LINE], heard)
    assert line.fault == fault


@pytest.mark.parametrize(
    ("line", "heard", "language"),
    [
        ("Die Arme schweißen vierzig Türen.", "Die Arme schweißen vierzehn Türen.", "de"),
        ("Die Arme schweißen zwölf Türen.", "Die Arme schweißen 20 Türen.", "de"),
        ("Die Arme schweißen 40 Türen.", "Die Arme schweißen vierzehn Türen.", "de"),
        ("El brazo suelda cuarenta puertas.", "El brazo suelda catorce puertas.", "es"),
    ],
)
def test_a_number_that_could_not_be_compared_is_said_to_be_so(line: str, heard: str, language: str) -> None:
    assert not compared([line], heard, language)[0].is_sure and compared([line], line, language)[0].is_sure


@pytest.mark.parametrize(
    ("line", "heard"),
    [
        ("Half of the doors are welded here today.", "All of the doors are welded here today."),
        ("It is twice as fast as it was before.", "It is as fast as it was before."),
        ("Dozens of people work here every single day.", "Hundreds of people work here every single day."),
    ],
)
def test_another_amount_in_words_is_another_number(line: str, heard: str) -> None:
    assert compared([line], heard)[0].fault == NUMBER


def test_what_was_misheard_before_is_told_from_what_is_new() -> None:
    before, again = (compared([LINE], LINE.replace("forty", number))[0] for number in ("fourteen", "fourteen"))
    assert beyond(again, before).fault is None
    assert beyond(compared([LINE], LINE.replace("forty", "ninety"))[0], before).fault == NUMBER
    more = compared([LINE], LINE.replace("forty", "fourteen").replace(" not", ""))[0]
    assert beyond(more, before).fault == NOT


@pytest.mark.parametrize(
    ("line", "heard", "fault"),
    [
        ("Die zwei Arme schweißen vierzig Türen am Tag.", "Die 2 Arme schweißen 40 Türen am Tag.", None),
        ("Die Arme schweißen 40 Türen am Tag.", "Die Arme schweißen 14 Türen am Tag.", NUMBER),
        ("Die Arme schweißen 40 Türen am Tag.", "Die Arme schweißen Türen am Tag.", NUMBER),
    ],
)
def test_number_words_that_cannot_be_read_are_not_called_other_numbers(line: str, heard: str, fault: Any) -> None:
    """They are only read in English. A transcriber writes figures in any language."""
    assert compared([line], heard, "de-DE")[0].fault == fault


def test_every_line_is_compared_by_itself() -> None:
    """In a long script one whole line is a small share of all words."""
    lines = [LINE, "The plant in Leeds uses twelve arms.", "It never stops.", LINE]
    heard = f"{LINE} The people of Leeds like their old town. It never stops, never. {LINE} And more."
    assert difference(" ".join(lines), heard) < 0.35
    one, two, three, four = compared(lines, heard)
    assert [line.fault for line in (one, four)] == [None, None]
    assert (two.meant, two.heard) == ("the plant in leeds uses 12 arms", "the people of leeds like their old town")
    assert two.fault == NUMBER and three.fault == NOT
    assert compared([], "somebody speaks") == [] and compared(["Hello."], "")[0].heard == ""


def test_scripts_without_spaces_are_compared_letter_by_letter() -> None:
    assert difference("机器人焊接车门", "机器人焊接车") == pytest.approx(1 / 7)


@pytest.mark.parametrize(
    ("line", "heard"),
    [
        ("Der Roboter braucht keine Pause.", "Der Roboter braucht eine Pause."),
        ("Le robot ne s'arrête pas.", "Le robot s'arrête."),
        ("El robot no para.", "El robot para."),
        ("Il robot non si ferma.", "Il robot si ferma."),
        ("O robô não para.", "O robô para."),
    ],
)
def test_a_lost_not_is_found_in_every_language_of_a_video(line: str, heard: str) -> None:
    assert compared([line], heard)[0].fault == NOT
    assert compared([line], line)[0].fault is None


# --- Scripts whose vowels are signs


def test_a_word_keeps_its_vowel_signs() -> None:
    assert spoken_words("पिंकी की शादी पक्की हो गई!") == ["पिंकी", "की", "शादी", "पक्की", "हो", "गई"]
    assert spoken_words("আমি বাংলায় গান গাই") == ["আমি", "বাংলায়", "গান", "গাই"]
    assert spoken_words("أَهْلًا بِكُم") == ["أَهْلًا", "بِكُم"]
    assert spoken_words("Zoë's café") == ["zoës", "café"]


HINDI = "पिंकी की शादी पक्की नहीं हुई और दो लोग आए"


@pytest.mark.parametrize(
    ("heard", "fault"),
    [
        (HINDI, None),
        ("पिंकी की शादी पक्की हुई और दो लोग आए", NOT),
        ("पिंकी की शादी पक्की नही हुई और दो लोग आए", None),  # as it is often spelt
        ("पिंकी की सादी पक्की नहीं हुई और दो लोग आए", None),  # one word misheard says nothing
        ("पिंकी की शादी कभी पक्की नहीं हुई और दो लोग आए", None),
        ("पिंकी की शादी बिना पक्की नहीं हुई और दो लोग आए", NOT),
    ],
)
def test_a_lost_not_is_caught_in_hindi(heard: str, fault: str | None) -> None:
    (whole,) = compared([HINDI], heard, "hi")
    assert whole.fault == fault


def test_a_lost_not_is_caught_in_hindi_written_in_latin_letters() -> None:
    (whole,) = compared(["shaadi pakki nahi hui"], "shaadi pakki hui", "hi")
    assert whole.fault == NOT
    (same,) = compared(["shaadi pakki nahin hui"], "shaadi pakki nahi hui", "hi")
    assert same.fault is None


@pytest.mark.parametrize("heard", ["पिंकी की शादी पक्की नहीं हुई और तीन लोग आए", "पिंकी की शादी पक्की नहीं हुई और 3 लोग आए"])
def test_another_number_in_hindi_is_never_taken_for_the_same(heard: str) -> None:
    (whole,) = compared([HINDI], heard, "hi")
    assert whole.fault is not None or not whole.is_sure


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        ("to last five and a half years", "to last 5.5 years"),
        ("to last five and a half years", "to last 5 and a half years"),
        ("to last five and a half years", "to last 5½ years"),
        ("to last five and a half years", "to last 5 1/2 years"),
        ("it took one and a half hours", "it took 1.5 hours"),
        ("it grew two and a quarter percent", "it grew 2.25 percent"),
    ],
)
def test_a_number_and_a_half_is_the_same_in_figures(said: str, heard: str) -> None:
    """As in the first video with the new writer: the Mac's ear wrote "5.5", and the line was dropped for it."""
    (line,) = compared([f"The mission was designed {said}, and more."], f"The mission was designed {heard}, and more.")
    assert line.fault is None and line.wrong == 0


@pytest.mark.parametrize("heard", ["to last 5 years", "to last 6.5 years", "to last 5 and a half decades"])
def test_another_number_beside_a_half_is_still_another_number(heard: str) -> None:
    (line,) = compared(["Designed to last five and a half years."], f"Designed {heard}.")
    assert line.wrong > 0
    assert line.fault == "another number is heard" or "decades" in heard


def test_a_line_that_ends_on_and_a_is_read_without_trouble() -> None:
    assert spoken_words("It took 5 and a")[-3:] == ["5", "and", "a"]
