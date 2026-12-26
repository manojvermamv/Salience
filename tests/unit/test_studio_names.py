"""A source says which spacecraft it is. No eye can see that."""

import pytest

from salience.studio.names import is_not_the_thing, name_in, names_in
from salience.studio.production import words_of

LINE = "NASA’s Europa Clipper is about to make a close pass by Earth that will send it racing toward Jupiter."


@pytest.mark.parametrize(
    ("text", "names"),
    [
        (LINE, ("Europa Clipper",)),
        ("The Europa Clipper team met Lisa Su in May.", ("Europa Clipper", "Lisa Su")),
        ("Edge AI runs models on the device itself.", ("Edge AI",)),
        ("Prices rose. China sells more phones than Apple.", ()),
        ("It flew past Mars. Jupiter comes next.", ()),
        ("Artemis 2 flew around the Moon.", ("Artemis 2",)),
        # An amount is no name. A photo "about 16 miles north" was once taken for one of these turtles.
        ("About 16,000 sea turtles die each year.", ()),
        ("Nearly 400 bees and Only 3 of 10 hives.", ()),
        ("Falcon 9 carried 1,200 kilograms.", ("Falcon 9",)),
        ("", ()),
    ],
)
def test_the_names_in_a_sentence(text: str, names: tuple[str, ...]) -> None:
    assert names_in(text) == names


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("Keeping Europa Clipper Clean", "Europa Clipper"),
        ("Spacecraft Makers: Sewing Blankets for NASA’s Europa Clipper", "Europa Clipper"),
        ("Europa Clipper's Trajectory to Jupiter", None),  # a drawing of its way
        ("Artist's illustration of Europa Clipper", None),
        ("A clipper ship near Europa Point", None),
        ("Europa Clippers football team", None),
        ("Jupiter", None),
    ],
)
def test_a_title_names_what_is_spoken_of_word_for_word(title: str, name: str | None) -> None:
    assert name_in(title, LINE) == name


def test_what_is_only_about_the_thing_is_not_the_thing() -> None:
    assert is_not_the_thing("A diagram with concentric circles") and is_not_the_thing("orbits and labels: EARTH")
    assert not is_not_the_thing("two people in white suits touching a metallic object")


def test_the_month_alone_is_no_part_of_what_a_graphic_says() -> None:
    words = words_of("As reported in December 2026: " + LINE)
    assert (words.text, words.source) == (LINE, "As reported in December 2026")


@pytest.mark.parametrize(
    "title",
    [
        "Christmas in a home. Washington, D.C. December 25, 1941.",
        "Titan - False Color - December 25 2006",
        "Harvest festival, December 2026",
        "Market on Monday 3 March",
    ],
)
def test_a_date_is_no_name_of_a_thing(title: str) -> None:
    """As in the first video with the new writer: a dinner of 1941 and a moon stood for a telescope's launch day."""
    words = (
        "According to the website universemagazine.com in December 2026: Five years ago, on December 25, 2021, the "
        "James Webb Space Telescope was launched into space. It was a Monday 3 March kind of day."
    )
    assert name_in(title, words) is None
    assert names_in(words) == ("James Webb Space Telescope",)


def test_a_name_with_a_month_in_it_is_still_a_name() -> None:
    assert names_in("They met at the March Hare Inn and at October Sky Farm.") == ("March Hare Inn", "October Sky Farm")
