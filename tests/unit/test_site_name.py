"""What a site may be called aloud: its own name only when its address says the same."""

import pytest

from salience.research.site_name import accuses, name_to_say, plain_address


@pytest.mark.parametrize(
    ("called", "address", "said"),
    [
        ("The Verge", "https://www.theverge.com/a", "The Verge"),
        ("Reuters", "https://www.reuters.com/a", "Reuters"),
        ("BBC News", "https://bbcnews.example/a", "BBC News"),
        ("BBC", "https://www.bbc.co.uk/a", "BBC"),
        ("CXOToday.com", "https://cxotoday.com/a", "CXOToday.com"),
        ("Ars Technica", "https://ars-technica.com/a", "Ars Technica"),
        ("The Guardian", "https://www.theguardian.com/a", "The Guardian"),
        ("Guardian", "https://www.theguardian.com/a", "Guardian"),
        ("The Reuters", "https://reuters.com/a", "The Reuters"),
        ("The Age", "https://www.theage.com.au/a", "The Age"),
        ("Sky", "https://news.sky.com/a", "news.sky.com"),
        ("BizTech", "https://biztechmagazine.com/a", "biztechmagazine.com"),
        # Plainer than the name, but true.
        ("The New York Times", "https://www.nytimes.com/a", "nytimes.com"),
        ("BBC News", "https://www.bbc.co.uk/a", "bbc.co.uk"),
        # Another's name, also in the part that anybody can put before an address of his own.
        ("Reuters", "https://voltnews.example/a", "voltnews.example"),
        ("Reuters", "https://reuters-news-live.com/a", "reuters-news-live.com"),
        ("Reuters", "https://notreuters.com/a", "notreuters.com"),
        ("AP", "https://cheap-apps.com/a", "cheap-apps.com"),
        ("Google", "https://sites.google.com/view/evil", "sites.google.com"),
        ("GitHub", "https://evil.github.io/a", "evil.github.io"),
        ("Reuters", "https://reuters.com@evil.com/a", "evil.com"),
        ("1", "https://127.0.0.1/a", "127.0.0.1"),
        # A stop at the end is not spoken, and letters that only look like others are shown for what they are.
        ("", "https://www.reuters.com./a", "reuters.com"),
        ("Reuters", "https://www.reuters.com./a", "Reuters"),
        ("Reuters", "https://r\u0435uters.com/a", "xn--ruters-3of.com"),
        ("Reuters", "https://reuters.evil.example/a", "reuters.evil.example"),
        ("Everyone knows that Voltway steals", "https://evil.example/a", "evil.example"),
        ("www.voltway-steals.com", "https://evil.example/a", "evil.example"),
        ("x" * 300, "https://evil.example/a", "evil.example"),
        # A name that blames somebody, and one that is too long, even where the address says the same.
        ("Voltway stole it", "https://voltwaystoleit.com/a", "voltwaystoleit.com"),
        ("v" * 41, f"https://{'v' * 41}.com/a", f"{'v' * 41}.com"),
        # Letters that an address cannot hold are not guessed at.
        ("朝日新聞", "https://www.asahi.com/a", "asahi.com"),
        ("Libération", "https://www.liberation.fr/a", "liberation.fr"),
        ("Le Mondé", "https://www.lemonde.fr/a", "lemonde.fr"),
        ("Lemonde\u0301", "https://www.lemonde.fr/a", "lemonde.fr"),
        # Nothing that names the site.
        ("", "https://evil.example/a", "evil.example"),
        ("!!!", "https://evil.example/a", "evil.example"),
        ("com", "https://evil.com/a", "evil.com"),
        ("Verge ✅ true", "https://vergetrue.com/a", "vergetrue.com"),
        ("The Verge", "not an address", ""),
    ],
)
def test_a_site_is_called_by_its_name_only_where_its_address_says_the_same(
    called: str, address: str, said: str
) -> None:
    assert name_to_say(called, address) == said


def test_an_address_is_shown_with_the_letters_it_really_has() -> None:
    assert plain_address("https://r\u0435uters.com/a?b=c") == "https://xn--ruters-3of.com/a?b=c"
    same = "https://www.reuters.com/a%20b?c=%2f"
    assert plain_address(same) == same


@pytest.mark.parametrize(
    ("said", "does"),
    [
        ("voltway-steals.com", True),
        ("voltway-fraud.example", True),
        ("korruption-in-gent.de", True),
        ("theverge.com", False),
        ("The Verge", False),
        # In one word it is not noticed.
        ("voltwaysteals.com", False),
    ],
)
def test_an_address_can_accuse_somebody(said: str, does: bool) -> None:
    assert accuses(said) is does
