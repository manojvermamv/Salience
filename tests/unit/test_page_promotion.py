"""An article that says itself that it is a press release, or paid for, is known as such."""

from __future__ import annotations

import pytest

from salience.research.articles import feed_article
from salience.research.page_promotion import promotion_of_address
from salience.research.page_text import read_page

ONE = "Acme opened a chip plant in Ghent on Monday, and 300 people from the town found work there."
MORE = "".join(
    f"<p>Line {n} of the report tells how the town council of Ghent dealt with roads, schools and the river.</p>"
    for n in range(20)
)

PLAIN = f"<article><h1>Acme opens</h1><p>{ONE}</p>{MORE}</article>"


def kind(body: str, head: str = "<title>Acme opened a chip plant in Ghent</title>") -> str:
    page = read_page(f"<html><head>{head}</head><body>{body}</body></html>".encode(), "text/html; charset=utf-8")
    assert page.text
    return page.promotion


@pytest.mark.parametrize(
    "body",
    [
        f"<article><p>GHENT, Dec. 11, 2026 (GLOBE NEWSWIRE) -- {ONE}</p>{MORE}</article>",
        f"<article><p>GHENT, Dec. 11, 2026 /PRNewswire/ -- {ONE}</p>{MORE}<p>SOURCE Acme Corp.</p></article>",
        f"<article><p>GHENT--(BUSINESS WIRE)--{ONE}</p>{MORE}</article>",
        f"<article><p>GHENT, Dec. 11, 2026 /EINPresswire.com/ -- {ONE}</p>{MORE}</article>",
        f"<article><h1>Acme opens</h1><div>Business Wire</div><p>{ONE}</p>{MORE}</article>",
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE Acme Corp.</p></article>",
        f"<article><div>Press Release</div><h1>Acme opens</h1><p>{ONE}</p>{MORE}</article>",
        f"<article><div>Pressemitteilung</div><h1>Acme opens</h1><p>{ONE}</p>{MORE}</article>",
    ],
)
def test_a_press_release_is_known_by_its_mark(body: str) -> None:
    assert kind(body) == "release"


@pytest.mark.parametrize(
    "label",
    [
        "Sponsored", "Sponsored content", "SPONSORED BY ACME", "Paid Content", "Paid Post", "Advertorial",
        "Paid for by Acme", "This article is sponsored by Acme.", "Bezahlter Inhalt", "Contenu sponsorisé",
        "Contenido patrocinado", "Conteúdo patrocinado", "Contenuto sponsorizzato",
    ],
)
def test_a_paid_piece_is_known_by_its_label(label: str) -> None:
    assert kind(f"<article><div>{label}</div><h1>Acme opens</h1><p>{ONE}</p>{MORE}</article>") == "paid"
    # Paid for is what counts, also when it is a release.
    wire = f"<p>GHENT (GLOBE NEWSWIRE) -- {ONE}</p>"
    assert kind(f"<article><div>{label}</div>{wire}{MORE}</article>") == "paid"


@pytest.mark.parametrize("around", ["article", "main"])
@pytest.mark.parametrize(("label", "expected"), [("Press Release", "release"), ("Sponsored", "paid")])
def test_a_label_in_the_articles_own_header_counts(around: str, label: str, expected: str) -> None:
    header = f"<header><div>{label}</div><h1>Acme opens</h1></header>"
    # The head of the page itself says nothing of the article.
    page_header = "<header><div>Partner Content</div></header>" if expected == "release" else ""
    assert kind(f"{page_header}<{around}>{header}<p>{ONE}</p>{MORE}</{around}>") == expected


def test_the_pages_own_data_can_say_that_it_is_paid_for() -> None:
    data = '<script type="application/ld+json">{"@type": "AdvertiserContentArticle"}</script>'
    assert kind(f"<article><p>{ONE}</p>{MORE}</article>", data) == "paid"


@pytest.mark.parametrize(
    "body",
    [
        f"<article><p>{ONE}</p>{MORE}</article>",
        f"<article><p>GHENT (Reuters) - {ONE}</p>{MORE}</article>",
        f"<article><p>{ONE}</p><p>Acme said in a press release that it paid for sponsored content.</p>{MORE}</article>",
        f"<article><div>Advertisement</div><p>{ONE}</p>{MORE}</article>",
        # The label of an advertisement between the paragraphs, as on a real page.
        f"<article><p>{ONE}</p><div>Sponsored .</div>{MORE}</article>",
        # The site's menu and the head of its page.
        f"<nav><ul><li><a href=/a>News</a></li><li><a href=/p>Press Release</a></li></ul></nav>{PLAIN}",
        f"<nav><ul><li><a href=/a>News</a></li><li><a href=/p>Partner Content</a></li></ul></nav>{PLAIN}",
        f"<div><ul><li><a href=/a>News</a></li><li><a href=/p>Press Release</a></li></ul></div>{PLAIN}",
        f"<header><div>Sponsored</div></header>{PLAIN}",
        f"<header><article><div>Sponsored</div></article></header>{PLAIN}",
        f"<article><header><nav><a href=/p>Press Release</a></nav></header><p>{ONE}</p>{MORE}</article>",
        f"{PLAIN}<footer><p>SOURCE Acme Corp</p></footer>",
        # Who a report or a picture is from.
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE: Reuters</p></article>",
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE Reuters</p></article>",
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE Getty Images</p></article>",
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE AFP/Getty Images</p></article>",
        f"<article><p>{ONE}</p>{MORE}<p>SOURCE: Ministry of Trade</p></article>",
        # The label of a box with other stories, after the article.
        f"<article><p>{ONE}</p>{MORE}</article><aside><div>Sponsored</div><p>Buy shoes</p></aside>",
    ],
)
def test_an_ordinary_article_is_neither(body: str) -> None:
    assert kind(body) == ""


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("https://www.prnewswire.com/news/acme-opens.html", "release"),
        ("https://markets.news.example/news-release/2026/12/11/acme", "release"),
        ("https://news.example/sponsored/acme-opens?x=1", "paid"),
        ("https://news.example/2026/acme-press-release-says", ""),
        ("https://news.example/a?from=/sponsored/", ""),
        ("https://prnewswire.com.evil.example/a", ""),
    ],
)
def test_the_address_can_say_it(address: str, expected: str) -> None:
    assert promotion_of_address(address) == expected
    article = feed_article(address, title="Acme opened a plant", feed_text=f"<p>{ONE}</p>{MORE}")
    assert (article.state, article.promotion) == ("read", expected)
