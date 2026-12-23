"""What a site may be called aloud: its own name only when its address says the same."""

import pytest

from salience.research.site_name import name_to_say


@pytest.mark.parametrize(
    ("called", "address", "said"),
    [
        ("The Verge", "https://www.theverge.com/a", "The Verge"),
        ("Reuters", "https://www.reuters.com/a", "Reuters"),
        ("BBC News", "https://bbcnews.example/a", "BBC News"),
        ("BBC", "https://www.bbc.co.uk/a", "BBC"),
        ("CXOToday.com", "https://cxotoday.com/a", "CXOToday.com"),
        ("Ars Technica", "https://ars-technica.com/a", "Ars Technica"),
        ("Sky", "https://news.sky.com/a", "Sky"),
        # Plainer than the name, but true.
        ("The New York Times", "https://www.nytimes.com/a", "nytimes.com"),
        ("BBC News", "https://www.bbc.co.uk/a", "bbc.co.uk"),
        # Another's name, also in the part that anybody can put before an address of his own.
        ("Reuters", "https://voltnews.example/a", "voltnews.example"),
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
