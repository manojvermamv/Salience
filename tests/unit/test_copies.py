from __future__ import annotations

import time
from itertools import count

import pytest

from salience.research.articles import Article, feed_article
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


_numbers = count()


def article(text: str, *, title: str = "A title", credit: str = "", publisher: str = "", site: str = "") -> Article:
    """An article; without a publisher or a site, one of its own."""
    number = next(_numbers)
    return Article(
        address=f"https://{site or f'site{number}.example'}/a", title=title, publisher=publisher or f"Paper {number}x",
        published_at=None, state="read" if text else "not_read", text=text, sha256="", reason="", credit=credit,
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
    assert groups([article(first, credit="Acme Corp"), article(second, credit="ACME Corp. ")]) == (0, 0)
    assert groups([article(first, credit="Acme Corp"), article(second, credit="Beta Inc")]) == (0, 1)
    assert groups([article(first), article(second)]) == (0, 1)
    fewer = numbered(0, 33) + " " + numbered(1000, 71)
    assert groups([article(first, credit="Acme Corp"), article(fewer, credit="Acme Corp")]) == (0, 1)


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
    # As long as the longest text that is taken for an article.
    started = time.process_time()
    assert groups([article(numbered(n, 28_000)) for n in range(8)]) == (0,) * 8
    assert time.process_time() - started < 30


# Six short retellings, each in its own words, of what one agency reported.
RETELLINGS = [
    article("Beta has won orders from three carmakers, its first in the country this year.", credit="Reuters"),
    article("Three carmakers will buy chips from Beta, Reuters reported on Tuesday, citing people who know the plans."),
    article("According to Reuters, Beta beat a larger rival. The orders could be worth 2 billion dollars."),
    article("In a report by the news agency Reuters, the buyers are said to want the chips by summer."),
    article("No contract has been signed yet, one person told Reuters. Beta gave no answer to our questions."),
    article("A smaller chip maker is doing well abroad, according to Reuters, which cited three people."),
]
MINISTRY = (
    "Three carmakers have ordered chips from Beta, the trade ministry said on Tuesday. The minister told reporters that "
    "the first ones arrive in June. Nvidia said it would go on selling there. According to UBS, sales could double."
)
FACTORY = (
    "At the gate of Beta's plant in Leeds, workers said they had been asked to do extra shifts. Ana Ruiz, who runs the "
    "plant, showed our reporter the orders of three carmakers. She told Congress in May that they were near. Nvidia "
    "said it had lost nothing. Analysts expect more orders."
)


def test_retellings_of_one_agencys_report_are_one_source() -> None:
    assert groups(RETELLINGS) == (0,) * 6
    assert groups([article(MINISTRY), *RETELLINGS]) == (0, 1, 1, 1, 1, 1, 1)


def test_the_agencys_own_article_is_the_same_source_as_those_that_retell_it() -> None:
    own = article("Beta has beaten its rival in three contests.", publisher="Reuters", site="www.reuters.com")
    assert groups([own, article(MINISTRY), RETELLINGS[2]]) == (0, 1, 0)
    unlisted = article("Beta has beaten its rival in three contests.", publisher="Semafor", site="www.semafor.com")
    retold = article("Beta has beaten its rival, according to Semafor. Semafor has offices in New York.")
    assert groups([unlisted, retold]) == (0, 0)


def test_two_independent_reports_of_one_event_are_two_sources() -> None:
    assert groups([article(MINISTRY), article(FACTORY)]) == (0, 1)


def test_an_agency_mentioned_in_passing_is_not_an_origin() -> None:
    passing = article(FACTORY + " A Reuters journalist was arrested near the plant last year.")
    assert groups([RETELLINGS[1], passing]) == (0, 1)


def test_an_outlet_that_no_list_names_is_an_origin_by_what_is_said_of_it() -> None:
    first = article("The deal was first reported by The Information. Beta did not comment.")
    second = article("Beta is near a deal, two people told The Information.")
    assert groups([first, article(MINISTRY), second]) == (0, 1, 0)


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (("BBC News", "www.bbc.co.uk"), ("BBC", "www.bbc.com"), (0, 0)),
        (("Tech Today", "tech.today.example"), ("Money Today", "money.today.example"), (0, 0)),
        (("The Example Post", "one.test"), ("Example Post", "two.test"), (0, 0)),
        (("One", "one.co.uk"), ("Two", "two.co.uk"), (0, 1)),
        (("One", "one.example"), ("Two", "two.example"), (0, 1)),
    ],
)
def test_two_pages_of_one_publisher_are_one_source(
    first: tuple[str, str], second: tuple[str, str], expected: tuple[int, int]
) -> None:
    one = article(MINISTRY, publisher=first[0], site=first[1])
    other = article(FACTORY, publisher=second[0], site=second[1])
    assert groups([one, other]) == expected


def test_joining_goes_on_through_others() -> None:
    both = article("Reuters reported the orders first. Bloomberg reported their price.")
    bloomberg = article("The price is 2 billion dollars, according to Bloomberg.")
    assert groups([RETELLINGS[1], bloomberg]) == (0, 1)
    assert groups([RETELLINGS[1], bloomberg, article(MINISTRY), both]) == (0, 0, 1, 0)


@pytest.mark.parametrize(
    "phrase",
    [
        "according to Axios", "per Nikkei", "reports DigiTimes", "TechCrunch has learned", "according to the Information",
        "according to Chipworld", "Semafor said on Monday", "the minister told news agency AFP", "das sagte sie der dpa",
        "a-t-il déclaré à l'AFP", "según informó EFE",
    ],
)  # fmt: skip
def test_two_articles_that_name_the_same_source_of_news_are_one_source(phrase: str) -> None:
    assert groups([article(f"{MINISTRY} So it goes, {phrase}."), article(f"{FACTORY} It is so, {phrase}.")]) == (0, 0)


QUOTING = [
    article("A court in Leeds fined Acme 5 million dollars on Monday. Nvidia said it would sell more chips."),
    article("We tested four phones in the rain. None broke. Nvidia said it had made the chip in two of them."),
    article("The old cinema is for sale. Nvidia said it would not buy it. The town waits for an answer."),
]


def test_a_companys_own_post_is_one_source_and_joins_only_those_that_rest_on_it() -> None:
    post = article("Our new chip runs models on a phone.", publisher="NVIDIA Blog", site="blogs.nvidia.com")
    assert groups([*QUOTING, post]) == (0, 1, 2, 3)
    credited = article("The chip is ready, Nvidia said in a press release on Monday. Nvidia sells it in May.")
    released = article("The chip runs models on a phone, its maker says.", credit="NVIDIA Corp")
    assert groups([*QUOTING, post, credited, released]) == (0, 1, 2, 3, 3, 3)


@pytest.mark.parametrize(
    ("publisher", "site", "retold"),
    [
        ("ETNews", "www.etnews.com", "Beta will build, according to ETNews. ETNews said it would open in May."),
        ("Electrek", "electrek.co", "Beta will close it, Electrek reported on Monday. Electrek's Jo Doe saw it."),
        ("Rest of World", "restofworld.org", "It sold data, according to Rest of World. Rest of World met nine men."),
        ("404 Media", "www.404media.co", "It sold data, according to 404 Media. 404 Media spoke to nine men."),
        ("Tom's Hardware", "www.tomshardware.com", "The card is loud, according to Tom's Hardware."),
        ("Carl's Blog", "carlsblog.example", "The card is loud, according to Carl's Blog. Carl's Blog is new."),
    ],
)
def test_an_outlets_own_article_and_one_that_names_it_twice_are_one_source(
    publisher: str, site: str, retold: str
) -> None:
    own = article("Beta has beaten its rival in three contests.", publisher=publisher, site=site)
    assert groups([own, article(MINISTRY), article(retold)]) == (0, 1, 0)


def test_two_retellings_with_the_outlet_in_quotation_marks_are_one_source() -> None:
    retellings = [
        article("Das berichtet das „Handelsblatt“."), article("Laut »Handelsblatt« soll das Werk schließen."),
        article("Selon « Les Echos », l'usine va fermer."), article("L'usine ferme, rapporte « Les Echos »."),
    ]
    assert groups(retellings) == (0, 0, 1, 1)


def test_an_article_whose_publisher_is_hidden_or_that_was_not_read_joins_nothing() -> None:
    hidden = feed_article("https://news.google.com/rss/articles/CBMi", title="Google sells phones", feed_text="")
    said = [article(f"{text} Google said it would sell phones.") for text in (MINISTRY, FACTORY)]
    assert groups([*said, hidden]) == (0, 1, 2)
    unread = article("", publisher="Reuters", site="www.reuters.com")
    assert groups([RETELLINGS[1], unread]) == (0, 1)
