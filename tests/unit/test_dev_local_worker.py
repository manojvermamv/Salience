"""The local dev worker refuses live research unless a person turns it on."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_local_worker.py"
_spec = importlib.util.spec_from_file_location("dev_local_worker", SCRIPT)
dev_local_worker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dev_local_worker)

FEED_SETTINGS = ("RESEARCH_RSS_FEED_URLS", "RESEARCH_RSS_SEARCH_URLS")
SEARCH = "https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}"
BASE = {
    "SALIENCE_DEPLOYMENT_MODE": "fixture",
    "DATABASE_URL": "postgresql://salience:salience@127.0.0.1:55432/salience",
    "TEMPORAL_TARGET": "127.0.0.1:7233",
    "MOCK_EFFECT_PROVIDER_URL": "http://127.0.0.1:8091",
}


def problems(**settings: str) -> list[str]:
    return dev_local_worker.check_environment(BASE | settings)


def live(**settings: str) -> list[str]:
    return problems(SALIENCE_DEV_LIVE_RESEARCH="1", **settings)


@pytest.mark.parametrize("name", FEED_SETTINGS)
@pytest.mark.parametrize("flag", [{}, {"SALIENCE_DEV_LIVE_RESEARCH": "0"}])
def test_feeds_are_refused_without_the_flag(name, flag):
    assert problems(**flag, **{name: SEARCH, "RESEARCH_ALLOWED_DOMAINS": "www.bing.com"}) == [
        f"{name} must be empty unless SALIENCE_DEV_LIVE_RESEARCH=1 "
        "(no live research feeds by default)"
    ]


@pytest.mark.parametrize("value", ["yes", "true", ""])
def test_flag_takes_only_0_or_1(value):
    assert problems(SALIENCE_DEV_LIVE_RESEARCH=value) == [
        "SALIENCE_DEV_LIVE_RESEARCH must be unset, '0' or '1'"
    ]


@pytest.mark.parametrize("flag", [{}, {"SALIENCE_DEV_LIVE_RESEARCH": "0"}])
def test_offline_stack_has_no_problems(flag):
    assert problems(**flag) == []


@pytest.mark.parametrize("domains", [{}, {"RESEARCH_ALLOWED_DOMAINS": " , "}])
def test_live_feeds_need_a_host_list(domains):
    assert live(RESEARCH_RSS_SEARCH_URLS=SEARCH, **domains) == [
        "RESEARCH_ALLOWED_DOMAINS must list the feed hosts when SALIENCE_DEV_LIVE_RESEARCH=1"
    ]


@pytest.mark.parametrize("name", FEED_SETTINGS)
def test_every_feed_host_must_be_listed(name):
    urls = "https://news.example.com/rss, " + SEARCH
    assert live(**{name: urls, "RESEARCH_ALLOWED_DOMAINS": "news.example.com"}) == [
        f"{name} host www.bing.com is not in RESEARCH_ALLOWED_DOMAINS"
    ]


def test_listed_hosts_are_accepted():
    assert live(
        RESEARCH_RSS_FEED_URLS="https://News.Example.com/rss",
        RESEARCH_RSS_SEARCH_URLS=SEARCH,
        RESEARCH_ALLOWED_DOMAINS=" www.bing.com , news.example.com ",
    ) == []


def test_live_research_keeps_the_other_loopback_rules():
    assert live(
        RESEARCH_RSS_SEARCH_URLS=SEARCH,
        RESEARCH_ALLOWED_DOMAINS="www.bing.com",
        TEMPORAL_TARGET="temporal.example.com:7233",
    ) == ["TEMPORAL_TARGET must point at a loopback host (host is 'temporal.example.com')"]


def test_host_list_is_matched_as_written_like_the_fetcher():
    assert live(
        RESEARCH_RSS_SEARCH_URLS=SEARCH, RESEARCH_ALLOWED_DOMAINS="WWW.Bing.com"
    ) == ["RESEARCH_RSS_SEARCH_URLS host www.bing.com is not in RESEARCH_ALLOWED_DOMAINS"]


@pytest.mark.parametrize("name", FEED_SETTINGS)
@pytest.mark.parametrize(
    "netloc, host",
    [("127.0.0.1", "127.0.0.1"), ("10.0.0.5", "10.0.0.5"), ("[::1]", "::1")],
)
def test_listed_private_addresses_are_refused(name, netloc, host):
    url = f"https://{netloc}/rss?q={{topic}}"
    assert live(**{name: url, "RESEARCH_ALLOWED_DOMAINS": host}) == [
        f"{name} host {host} is a private network address"
    ]
