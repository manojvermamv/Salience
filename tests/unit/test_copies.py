from __future__ import annotations

import time

from salience.research.articles import Article
from salience.research.copies import groups

RELEASE = (
    "Acme Corp today announced the A5, a chip that runs language models on a phone without a connection. "
    "The chip draws 3.5 watts and reaches 48 trillion operations a second, twice as many as the A4. "
    "“Our customers asked for models that work on a plane, and this chip gives them that,” said Ana Ruiz, "
    "chief executive of Acme. Phones with the chip go on sale in Japan in March and in Europe in May. "
    "Acme expects to ship 5 million units in the first year and is building a second plant in Ohio."
)
OTHER = (
    "Analysts were cool on the new phone processor that Acme showed in Tokyo. Beta Research said rivals already sell "
    "parts that are faster at the same price, and that phone makers rarely switch supplier in the middle of a year. "
    "Shares fell 3 percent in late trading. A person who tested an early phone said that it became hot after ten "
    "minutes and that the battery lasted four hours. Acme did not answer questions about heat."
)
QUOTATION = (
    "“Our customers asked for models that work on a plane, and this chip gives them that,” said Ana Ruiz, "
    "chief executive of Acme."
)


def article(text: str, *, title: str = "A title", credit: str = "") -> Article:
    return Article(
        address="https://news.example/a", title=title, publisher="News", published_at=None,
        state="read" if text else "not_read", text=text, sha256="", reason="", credit=credit,
    )


def test_one_release_under_two_headlines_is_one_group() -> None:
    assert groups([article(RELEASE, title="Acme unveils A5"), article(RELEASE, title="A chip for planes")]) == (0, 0)


def test_a_release_with_a_new_beginning_and_other_marks_is_still_a_copy() -> None:
    changed = RELEASE.replace("“", '"').replace("”", '"').replace("Acme Corp today announced", "ACME has unveiled")
    assert groups([article(RELEASE), article(OTHER), article("By our staff. " + changed)]) == (0, 1, 0)


def test_a_short_part_of_a_long_article_is_a_copy_of_it() -> None:
    assert groups([article(RELEASE + " " + OTHER), article(RELEASE[:200])]) == (0, 0)


def test_two_articles_that_share_a_long_quotation_are_not_copies() -> None:
    assert groups([article(RELEASE), article(OTHER + " " + QUOTATION)]) == (0, 1)


def numbered(start: int, count: int) -> str:
    return " ".join(f"w{number}" for number in range(start, start + count))


def test_copies_share_60_percent_of_the_smaller_ones_word_groups() -> None:
    # 104 words are 100 groups of 5 words. A shared run of n words is n - 4 groups.
    first = article(numbered(0, 104))
    assert groups([first, article(numbered(0, 64) + " " + numbered(1000, 40))]) == (0, 0)
    assert groups([first, article(numbered(0, 63) + " " + numbered(1000, 41))]) == (0, 1)


def test_with_the_same_credit_30_percent_is_enough() -> None:
    first, second = numbered(0, 104), numbered(0, 34) + " " + numbered(1000, 70)
    assert groups([article(first, credit="Reuters"), article(second, credit="REUTERS ")]) == (0, 0)
    assert groups([article(first, credit="Reuters"), article(second, credit="Associated Press")]) == (0, 1)
    assert groups([article(first), article(second)]) == (0, 1)
    fewer = numbered(0, 33) + " " + numbered(1000, 71)
    assert groups([article(first, credit="Reuters"), article(fewer, credit="Reuters")]) == (0, 1)


def test_a_copy_of_a_copy_is_in_the_same_group() -> None:
    first = article(numbered(0, 104))
    middle = article(numbered(35, 104))
    last = article(numbered(70, 104))
    assert groups([first, last]) == (0, 1)
    assert groups([first, article(OTHER), last, middle]) == (0, 1, 0, 0)


def test_articles_without_text_are_never_copies() -> None:
    assert groups([article(""), article(""), article("Too short.", credit="Reuters")]) == (0, 1, 2)
    assert groups([]) == ()


def test_the_same_few_words_are_copies() -> None:
    assert groups([article("Acme sold chips."), article("ACME sold  chips")]) == (0, 0)


def test_large_articles_are_compared_quickly() -> None:
    started = time.monotonic()
    assert groups([article(numbered(n, 100_000)) for n in range(8)]) == (0,) * 8
    assert time.monotonic() - started < 10
