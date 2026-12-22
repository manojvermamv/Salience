"""The local dev worker refuses live research unless a person turns it on, and never without a topic check."""
import importlib.util
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from salience.research.relevance import _PASSED_ENVIRONMENT

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SCRIPT = SCRIPTS / "dev_local_worker.py"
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
    # Any program will do for the judge: the guard checks that it can be run, not what it answers.
    settings = {"RELEVANCE_JUDGE_COMMAND": sys.executable} | settings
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


@pytest.mark.parametrize("name", FEED_SETTINGS)
def test_live_feeds_need_a_topic_check(name):
    assert live(
        **{name: SEARCH, "RESEARCH_ALLOWED_DOMAINS": "www.bing.com", "RELEVANCE_JUDGE_COMMAND": ""}
    ) == [
        "RELEVANCE_JUDGE_COMMAND must name the program that checks sources are about the topic "
        "when SALIENCE_DEV_LIVE_RESEARCH=1"
    ]


def test_no_topic_check_is_needed_without_live_feeds():
    assert live(RELEVANCE_JUDGE_COMMAND="") == []


@pytest.mark.parametrize("command", ["relative", "missing", "directory", "not executable", "blank"])
def test_topic_check_must_be_an_absolute_executable_file(command, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name, mode in (("judge", 0o755), ("notes.txt", 0o644)):
        (tmp_path / name).write_text("#!/bin/sh\n")
        (tmp_path / name).chmod(mode)
    value = {
        "relative": "judge",
        "missing": str(tmp_path / "gone"),
        "directory": str(tmp_path),
        "not executable": str(tmp_path / "notes.txt"),
        "blank": " ",
    }[command]
    assert live(
        RESEARCH_RSS_SEARCH_URLS=SEARCH,
        RESEARCH_ALLOWED_DOMAINS="www.bing.com",
        RELEVANCE_JUDGE_COMMAND=value,
    ) == ["RELEVANCE_JUDGE_COMMAND must be an absolute path to an executable file"]


def program(path: Path, body: str) -> Path:
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def compiler(tmp_path: Path, body: str) -> None:
    """Put a stand-in Swift compiler first on the PATH that `stack_up` uses."""
    program(tmp_path / "tools" / "swiftc", f"echo called >>{tmp_path}/swiftc-calls\n{body}")


def stack_up(tmp_path: Path, typed: str = "", **settings: str) -> subprocess.CompletedProcess[str]:
    """Run `up`. It cannot get past PostgreSQL, whose binaries are missing."""
    environ = {
        "HOME": str(tmp_path),
        "PATH": f"{tmp_path / 'tools'}:{os.environ['PATH']}",
        "PG_BIN": str(tmp_path / "no-postgres"),
        "PG_PORT": "55598",
        "SALIENCE_DEV_LIVE_RESEARCH": "1",
        "RESEARCH_RSS_SEARCH_URLS": SEARCH,
        "RESEARCH_ALLOWED_DOMAINS": "www.bing.com",
    }
    return subprocess.run(
        ["bash", str(SCRIPTS / "dev-local-stack.sh"), "up", str(tmp_path / "state")],
        env=environ | settings,
        input=typed,
        capture_output=True,
        text=True,
        timeout=60,
    )


def built(check: str) -> str:
    """A compiler that writes a judge whose --check runs the given shell line."""
    return (
        'while [ "$1" != -o ]; do shift; done\n'
        f"printf '#!/bin/sh\\n[ \"$1\" = --check ] || exit 9\\n{check}\\n' >\"$2\"\n"
        'chmod 755 "$2"'
    )


READY = built("echo ready")
CANNOT = "the topic check cannot run here, so live research cannot start: "


def test_up_builds_the_topic_check_once(tmp_path):
    judge = tmp_path / "state" / "bin" / "relevance-judge"
    compiler(tmp_path, READY)
    assert f"topic check: {judge}\n" in stack_up(tmp_path).stdout
    os.utime(judge, (0, 0))  # Its age says nothing about what it was built from.
    assert f"topic check: {judge}\n" in stack_up(tmp_path).stdout
    assert (tmp_path / "swiftc-calls").read_text() == "called\n"


def test_up_rebuilds_a_topic_check_built_from_other_source(tmp_path):
    compiler(tmp_path, READY)
    stack_up(tmp_path)
    (tmp_path / "state" / "bin" / "relevance-judge.swift").write_text("// from another checkout\n")
    for _ in range(2):
        stack_up(tmp_path)
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"


def test_two_ups_at_once_both_build_the_topic_check(tmp_path):
    compiler(tmp_path, f"sleep 1\n{READY}")
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda _: stack_up(tmp_path), range(2)))
    assert ["topic check: " in result.stdout for result in results] == [True, True]
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"
    assert sorted(path.name for path in (tmp_path / "state" / "bin").iterdir()) == [
        "relevance-judge",
        "relevance-judge.swift",
    ]


def test_up_stops_when_the_topic_check_cannot_be_built(tmp_path):
    compiler(tmp_path, "echo no such module >&2; exit 1")
    result = stack_up(tmp_path)
    log = tmp_path / "state" / "logs" / "relevance-judge.log"
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == (
        f"the topic check could not be built, so live research cannot start; see {log}\n"
    )
    assert log.read_text() == "no such module\n"
    assert list((tmp_path / "state" / "bin").iterdir()) == []


def test_up_stops_when_the_topic_check_cannot_judge(tmp_path):
    compiler(tmp_path, built("echo the model is not ready; exit 1"))
    result = stack_up(tmp_path)
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"{CANNOT}the model is not ready\n"


def test_up_replaces_a_broken_topic_check_the_next_time(tmp_path):
    judge = tmp_path / "state" / "bin" / "relevance-judge"
    compiler(tmp_path, READY)
    stack_up(tmp_path)
    judge.write_text("")  # An empty file runs, as an empty script, and exits 0.
    result = stack_up(tmp_path)
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"{CANNOT}it gave no answer\n"
    assert f"topic check: {judge}\n" in stack_up(tmp_path).stdout
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"


def test_up_checks_the_judge_it_is_given_and_builds_none(tmp_path):
    compiler(tmp_path, READY)
    # It is asked with nothing on its stdin, whatever is typed at the script.
    judge = program(tmp_path / "judge", '[ "$1" = --check ] && ! read -r line && echo ready')
    result = stack_up(tmp_path, typed="typed\n", RELEVANCE_JUDGE_COMMAND=str(judge))
    assert f"topic check: {judge}\n" in result.stdout
    assert not (tmp_path / "swiftc-calls").exists()


def test_up_checks_a_judge_with_only_what_the_worker_will_give_it(tmp_path):
    judge = program(tmp_path / "judge", f"/usr/bin/env >{tmp_path}/seen; echo ready")
    settings = {"TMPDIR": str(tmp_path), "LANG": "en_US.UTF-8", "JUDGE_KEY": "only in this shell"}
    stack_up(tmp_path, RELEVANCE_JUDGE_COMMAND=str(judge), **settings)
    seen = dict(line.split("=", 1) for line in (tmp_path / "seen").read_text().splitlines())
    set_by_the_shell = {"PWD", "OLDPWD", "SHLVL", "_"}
    assert set(seen) - set_by_the_shell == set(_PASSED_ENVIRONMENT)
    assert (seen["HOME"], seen["TMPDIR"], seen["LANG"]) == (str(tmp_path), str(tmp_path), "en_US.UTF-8")


@pytest.mark.parametrize(
    "body, reason",
    [
        ("echo no key is set; exit 1", "no key is set"),
        ("echo no key is set >&2; echo more >&2; exit 1", "no key is set"),
        ("exit 1", "it gave no answer"),
        ("exit 0", "it gave no answer"),
        ("echo ' '", "it gave no answer"),
    ],
)
def test_up_stops_when_the_judge_it_is_given_says_no(tmp_path, body, reason):
    judge = program(tmp_path / "judge", body)
    result = stack_up(tmp_path, RELEVANCE_JUDGE_COMMAND=str(judge))
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"{CANNOT}{reason}\n"
    assert judge.exists()


@pytest.mark.parametrize("command", ["/nowhere/judge", "judge", "/bin"])
def test_up_stops_when_the_judge_it_is_given_is_no_program(tmp_path, command):
    program(tmp_path / "tools" / "judge", "echo ready")  # On the PATH, which is not enough.
    result = stack_up(tmp_path, RELEVANCE_JUDGE_COMMAND=command)
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == "RELEVANCE_JUDGE_COMMAND must be an absolute path to an executable file\n"


@pytest.mark.parametrize(
    "offline", [{"SALIENCE_DEV_LIVE_RESEARCH": "0"}, {"RESEARCH_RSS_SEARCH_URLS": " , "}]
)
def test_up_checks_and_builds_nothing_offline(tmp_path, offline):
    compiler(tmp_path, READY)
    for judge in ("", "/nowhere/judge"):
        result = stack_up(tmp_path, **offline, RELEVANCE_JUDGE_COMMAND=judge)
        assert "topic check" not in result.stdout + result.stderr
        assert "RELEVANCE_JUDGE_COMMAND" not in result.stderr
    assert not (tmp_path / "swiftc-calls").exists()
