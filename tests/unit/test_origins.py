from __future__ import annotations

import time

import pytest

from salience.research.origins import names_of_publisher, outlets_named


@pytest.mark.parametrize(
    ("text", "outlet"),
    [
        # Well-known agencies and wires, however they are named.
        ("Acme won three orders, Reuters reported on Tuesday.", "reuters"),
        ("According to Reuters, Acme won three orders.", "reuters"),
        ("Acme won three orders, one person told Reuters.", "reuters"),
        ("In a report by the news agency Reuters, three buyers are named.", "reuters"),
        ("Reuters cited three people familiar with the matter.", "reuters"),
        ("Reuters news agency says Acme has stopped its shipments.", "reuters"),
        ("UBS estimates cited by Reuters show the same.", "reuters"),
        ("Acme declined to comment in a statement to Reuters.", "reuters"),
        ("Acme did not respond to a Reuters request for comment.", "reuters"),
        ("Shares rose, Reuters data showed.", "reuters"),
        ("TOKYO, Dec 23 (Reuters) - Acme won three orders.", "reuters"),
        ("A person told a Reuters reporter that the deal was done.", "reuters"),
        ("The deal was announced, according to Bloomberg News.", "bloomberg"),
        ("The Associated Press reported the deal on Monday.", "associatedpress"),
        ("The deal was done, the AP reported.", "associatedpress"),
        ("A minister told AP that the deal was done.", "associatedpress"),
        ("PARIS (AFP) – Acme won three orders.", "afp"),
        ("Acme won three orders. (With inputs from PTI)", "pti"),
        ("TOKYO, Dec. 23, 2026 /PRNewswire/ -- Acme won three orders.", "prnewswire"),
        ("TOKYO--(BUSINESS WIRE)--Acme won three orders.", "businesswire"),
        # Outlets that no list names, by what is said of them.
        ("The deal was first reported by The Information.", "information"),
        ("Semafor first reported the deal on Monday.", "semafor"),
        ("As reported by Semafor, the deal is done.", "semafor"),
        ("Semafor reported on Monday, citing people familiar with the matter, that the deal was done.", "semafor"),
        ("The deal was done, according to a report in Nikkei Asia.", "nikkeiasia"),
        ("The deal is done, Ruiz told Semafor in an interview.", "semafor"),
        ("“It is done,” Ruiz told Semafor.", "semafor"),
        ("Prices will rise, he told CNBC's \"Morning Bell\" on Monday.", "cnbc"),
        ("A memo seen by Semafor names three buyers.", "semafor"),
        ("(via 9to5Chips)", "9to5chips"),
        # Named more than once.
        ("Semafor reported on Monday that it was done. According to Semafor, three people know.", "semafor"),
        ("People told Semafor that the deal was done. The Semafor report names them.", "semafor"),
        ("The deal was first reported by Semafor. Semafor has offices in New York.", "semafor"),
        # "The" is part of the name.
        ("The deal is done, according to The Information. The Information Commissioner did not comment.", "information"),
        ("Via The Verge", "verge"),
        # By a name that only a newspaper or a broadcaster has.
        ("Acme spoke to the Financial Times about its plans.", "financialtimes"),
        ("According to The Financial Times, the deal is done.", "financialtimes"),
        ("The Financial Times revealed the deal.", "financialtimes"),
        ("Yet The New York Times reports that nobody has signed.", "newyorktimes"),
        ("The Times of India said the deal was done.", "timesofindia"),
        ("According to the BBC, the deal is done.", "bbc"),
        ("The FT said the deal was done.", "financialtimes"),
    ],
)  # fmt: skip
def test_an_outlet_that_a_report_rests_on_is_found(text: str, outlet: str) -> None:
    assert outlets_named(text) == {outlet}


@pytest.mark.parametrize(
    "text",
    [
        # Mentioned, but nothing rests on it.
        "A Reuters journalist was arrested in Tokyo on Monday.",
        "Police freed two Reuters reporters after a week.",
        "Shares of Thomson Reuters rose 3 percent.",
        "The study is by the Reuters Institute for the Study of Journalism.",
        "Michael Bloomberg gave 5 million dollars to the school.",
        "The former mayor, Mr. Bloomberg, was there.",
        "The AP government will build a second plant.",
        "Acme will start in AP, Kerala and Goa.",
        "The party, Pakistan Tehreek-e-Insaf (PTI), won three seats.",
        "People paid by UPI at most shops.",
        # Companies, people and offices that speak or are spoken to.
        "Nvidia said the chip was ready.",
        "Nvidia reported revenue of 57 billion dollars.",
        "Acme reported a profit on Tuesday.",
        "The fault was reported by OpenAI.",
        "According to Nvidia, the chip is ready.",
        "According to Krueger, the chip is ready.",
        "According to UBS estimates, sales will double.",
        "Ruiz told reporters that the chip was ready.",
        "Ruiz told Congress that the chip was ready.",
        "Ruiz told the US Senate that the chip was ready.",
        "The minister told Intel to stop. Intel said it would.",
        "“Stop it,” Ruiz told Musk. Elon Musk did not answer.",
        "In an interview with Jensen Huang, the chip was shown. Huang said it was ready.",
        "According to White House Press Secretary Jo Doe, the bill was signed.",
        "Acme's plant was seen by Ruiz on Monday.",
        "Ruiz said on Tuesday, citing officials, that the deal was done. Ana Ruiz then left.",
        "Ruiz cited three people. Ana Ruiz then left.",
        "The judges, according to The Hague, will decide.",
        "The chip was sold via Amazon and in shops.",
        "",
    ],
)
def test_a_name_in_passing_or_of_someone_quoted_is_not_an_origin(text: str) -> None:
    assert outlets_named(text) == frozenset()


def test_a_title_and_a_credit_name_an_origin_too() -> None:
    assert outlets_named("Acme won.", title="Reuters: Acme wins three orders") == {"reuters"}
    assert outlets_named("Acme won.", title="Acme Wins Three Orders, Bloomberg Says") == {"bloomberg"}
    assert outlets_named("Acme won.", title="Reuters Journalist Told To Leave") == frozenset()
    assert outlets_named("Acme won.", credit="Associated Press") == {"associatedpress"}
    assert outlets_named("Acme won.", credit="AFP, Associated Press, dpa") == {"afp", "associatedpress", "dpa"}
    # A company is who a release is from, not an outlet.
    assert outlets_named("Acme won.", credit="Acme Corp") == frozenset()


def test_a_name_counts_as_an_outlet_when_it_publishes_one_of_the_articles() -> None:
    text = "According to Chipworld, the deal is done. Chipworld is a small firm in Leeds."
    assert outlets_named(text) == frozenset()
    assert outlets_named(text, publishers=frozenset({"chipworld"})) == {"chipworld"}
    assert outlets_named("Chipworld opened an office.", publishers=frozenset({"chipworld"})) == frozenset()


@pytest.mark.parametrize(
    ("publisher", "address", "names"),
    [
        ("Reuters", "https://www.reuters.com/a", {"reuters"}),
        ("BBC News", "https://www.bbc.co.uk/news/a", {"bbc"}),
        ("AP News", "https://apnews.com/article/a", {"associatedpress"}),
        ("Financial Times", "https://www.ft.com/content/a", {"financialtimes"}),
        ("The Verge", "https://www.theverge.com/a", {"verge", "theverge"}),
        ("Fox Business", "https://www.foxnews.com/a", {"foxbusiness", "foxnews", "fox"}),
        ("TNW | Semiconductors", "https://thenextweb.com/a", {"tnw", "thenextweb", "nextweb"}),
        ("", "https://finance.yahoo.com/a", {"yahoo"}),
        ("", "", set()),
        ("", "https://93.184.216.34/a", {"93.184.216.34"}),
    ],
)
def test_a_publisher_is_known_by_its_name_and_its_site(publisher: str, address: str, names: set[str]) -> None:
    assert names_of_publisher(publisher, address) == names


@pytest.mark.parametrize("piece", ["A", "A.", "Reuters ", "told A ", "A & ", "a report by A ", "(via ", "Reuters A "])
def test_a_huge_text_is_searched_quickly(piece: str) -> None:
    started = time.monotonic()
    outlets_named(piece * (200_000 // len(piece)))
    assert time.monotonic() - started < 10
