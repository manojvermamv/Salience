import pytest

from salience.posting.letters import unseen


@pytest.mark.parametrize(
    "text",
    [
        "Bees dance.\n\n\tThey do.", "👩‍🚀 and 🏳️‍🌈 and ❤️", "می‌خواهم", "शक्‍ति", "שלום\u200f!", "Ünïcödé “quotes” – 日本語",
        "https://bees.example/a_b?c=d#e",
    ],
)
def test_what_people_write_is_left_alone(text: str) -> None:
    assert unseen(text) is None


@pytest.mark.parametrize(
    ("text", "letter"),
    [
        ("a\x00b", "U+0000"), ("a\x1b[2Jb", "U+001B"), ("a\u200bb", "U+200B"), ("pay \u202e001", "U+202E"),
        ("a\u2066b\u2069", "U+2066"), ("a\U000e0041b", "U+E0041"), ("a\U000e0101b", "U+E0101"), ("a\ufeffb", "U+FEFF"),
        ("a\u00adb", "U+00AD"), ("a\u3164b", "U+3164"), ("a\u200d\u200db", "U+200D"), ("a\ud800b", "U+D800"),
        ("a\u2028b", "U+2028"),
    ],
)
def test_what_nobody_can_see_is_named(text: str, letter: str) -> None:
    assert unseen(text) == letter
