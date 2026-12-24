"""The local dev worker refuses live research unless a person turns it on, and never without a topic check. The stack
builds that check and the claim check, and reads articles when it built the second."""
import importlib.util
import os
import shutil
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


def test_live_feeds_can_go_without_a_claim_check():
    settings = {"RESEARCH_RSS_SEARCH_URLS": SEARCH, "RESEARCH_ALLOWED_DOMAINS": "www.bing.com"}
    for reads in ("", "0", "1"):
        assert live(**settings, CLAIM_JUDGE_COMMAND="", RESEARCH_READ_ARTICLES=reads) == []


@pytest.mark.parametrize("flag", [{}, {"SALIENCE_DEV_LIVE_RESEARCH": "0"}])
def test_articles_are_not_read_without_the_flag(flag):
    assert problems(**flag, RESEARCH_READ_ARTICLES="1") == [
        "RESEARCH_READ_ARTICLES must be empty or 0 unless SALIENCE_DEV_LIVE_RESEARCH=1"
    ]
    assert problems(**flag, RESEARCH_READ_ARTICLES="0") == problems(**flag, RESEARCH_READ_ARTICLES="") == []


@pytest.mark.parametrize("name", ["RELEVANCE_JUDGE_COMMAND", "CLAIM_JUDGE_COMMAND"])
@pytest.mark.parametrize("command", ["relative", "missing", "directory", "not executable", "blank"])
def test_a_check_must_be_an_absolute_executable_file(command, name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for file, mode in (("judge", 0o755), ("notes.txt", 0o644)):
        (tmp_path / file).write_text("#!/bin/sh\n")
        (tmp_path / file).chmod(mode)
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
        **{name: value},
    ) == [f"{name} must be an absolute path to an executable file"]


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
# What each check is called, the setting that names its program, and the program the stack builds when that is empty.
TOPIC = ("topic check", "RELEVANCE_JUDGE_COMMAND", "relevance-judge")
CLAIMS = ("claim check", "CLAIM_JUDGE_COMMAND", "claim-judge")
CHECKS = pytest.mark.parametrize("what, setting, name", [TOPIC, CLAIMS], ids=["topic", "claims"])
CANNOT = "the {} cannot run here, so live research cannot start: "


def ready(tmp_path: Path, but: str) -> dict[str, str]:
    """The other check's setting, with a program that is ready, so that only the one named is built or fails."""
    other = CLAIMS if but == TOPIC[1] else TOPIC
    return {other[1]: str(program(tmp_path / "other" / "judge", "echo ready"))}


@CHECKS
def test_up_builds_a_check_once(tmp_path, what, setting, name):
    judge = tmp_path / "state" / "bin" / name
    compiler(tmp_path, READY)
    assert f"{what}: {judge}\n" in stack_up(tmp_path, **ready(tmp_path, setting)).stdout
    os.utime(judge, (0, 0))  # Its age says nothing about what it was built from.
    assert f"{what}: {judge}\n" in stack_up(tmp_path, **ready(tmp_path, setting)).stdout
    assert (tmp_path / "swiftc-calls").read_text() == "called\n"


def test_up_builds_each_check_from_its_own_source(tmp_path):
    compiler(tmp_path, READY)
    stack_up(tmp_path)
    for _, _, name in (TOPIC, CLAIMS):
        source = SCRIPTS.parent / "tools" / name / "main.swift"
        assert (tmp_path / "state" / "bin" / f"{name}.swift").read_bytes() == source.read_bytes()


@CHECKS
def test_up_rebuilds_a_check_built_from_other_source(tmp_path, what, setting, name):
    compiler(tmp_path, READY)
    stack_up(tmp_path, **ready(tmp_path, setting))
    (tmp_path / "state" / "bin" / f"{name}.swift").write_text("// from another checkout\n")
    for _ in range(2):
        stack_up(tmp_path, **ready(tmp_path, setting))
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"


def test_two_ups_at_once_both_build_the_checks(tmp_path):
    compiler(tmp_path, f"sleep 1\n{READY}")
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda _: stack_up(tmp_path), range(2)))
    assert ["topic check: " in result.stdout for result in results] == [True, True]
    assert ["claim check: " in result.stdout for result in results] == [True, True]
    assert (tmp_path / "swiftc-calls").read_text() == "called\n" * 4
    assert sorted(path.name for path in (tmp_path / "state" / "bin").iterdir()) == [
        "claim-judge",
        "claim-judge.swift",
        "relevance-judge",
        "relevance-judge.swift",
    ]


@CHECKS
def test_up_stops_when_a_check_cannot_be_built(tmp_path, what, setting, name):
    compiler(tmp_path, "echo no such module >&2; exit 1")
    result = stack_up(tmp_path, **ready(tmp_path, setting))
    log = tmp_path / "state" / "logs" / f"{name}.log"
    assert result.returncode == 1 and f"{what}: " not in result.stdout
    assert result.stderr == f"the {what} could not be built, so live research cannot start; see {log}\n"
    assert log.read_text() == "no such module\n"
    assert list((tmp_path / "state" / "bin").iterdir()) == []


@CHECKS
def test_up_stops_when_a_check_cannot_judge(tmp_path, what, setting, name):
    compiler(tmp_path, built("echo the model is not ready; exit 1"))
    result = stack_up(tmp_path, **ready(tmp_path, setting))
    assert result.returncode == 1 and f"{what}: " not in result.stdout
    assert result.stderr == f"{CANNOT.format(what)}the model is not ready\n"


@CHECKS
def test_up_replaces_a_broken_check_the_next_time(tmp_path, what, setting, name):
    judge = tmp_path / "state" / "bin" / name
    compiler(tmp_path, READY)
    stack_up(tmp_path, **ready(tmp_path, setting))
    judge.write_text("")  # An empty file runs, as an empty script, and exits 0.
    result = stack_up(tmp_path, **ready(tmp_path, setting))
    assert result.returncode == 1
    assert result.stderr == f"{CANNOT.format(what)}it gave no answer\n"
    assert f"{what}: {judge}\n" in stack_up(tmp_path, **ready(tmp_path, setting)).stdout
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"


@CHECKS
def test_up_checks_the_judge_it_is_given_and_builds_none(tmp_path, what, setting, name):
    compiler(tmp_path, READY)
    # It is asked with nothing on its stdin, whatever is typed at the script.
    judge = program(tmp_path / "judge", '[ "$1" = --check ] && ! read -r line && echo ready')
    result = stack_up(tmp_path, typed="typed\n", **ready(tmp_path, setting), **{setting: str(judge)})
    assert f"{what}: {judge}\n" in result.stdout
    assert not (tmp_path / "swiftc-calls").exists()


@CHECKS
def test_up_checks_a_judge_with_only_what_the_worker_will_give_it(tmp_path, what, setting, name):
    judge = program(tmp_path / "judge", f"/usr/bin/env >{tmp_path}/seen; echo ready")
    settings = {"TMPDIR": str(tmp_path), "LANG": "en_US.UTF-8", "JUDGE_KEY": "only in this shell"}
    stack_up(tmp_path, **ready(tmp_path, setting), **{setting: str(judge)}, **settings)
    seen = dict(line.split("=", 1) for line in (tmp_path / "seen").read_text().splitlines())
    set_by_the_shell = {"PWD", "OLDPWD", "SHLVL", "_"}
    assert set(seen) - set_by_the_shell == set(_PASSED_ENVIRONMENT)
    assert (seen["HOME"], seen["TMPDIR"], seen["LANG"]) == (str(tmp_path), str(tmp_path), "en_US.UTF-8")


@CHECKS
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
def test_up_stops_when_the_judge_it_is_given_says_no(tmp_path, body, reason, what, setting, name):
    judge = program(tmp_path / "judge", body)
    result = stack_up(tmp_path, **ready(tmp_path, setting), **{setting: str(judge)})
    assert result.returncode == 1 and f"{what}: " not in result.stdout
    assert result.stderr == f"{CANNOT.format(what)}{reason}\n"
    assert judge.exists()


@CHECKS
@pytest.mark.parametrize("command", ["/nowhere/judge", "judge", "/bin"])
def test_up_stops_when_the_judge_it_is_given_is_no_program(tmp_path, command, what, setting, name):
    program(tmp_path / "tools" / "judge", "echo ready")  # On the PATH, which is not enough.
    result = stack_up(tmp_path, **ready(tmp_path, setting), **{setting: command})
    assert result.returncode == 1 and f"{what}: " not in result.stdout
    assert result.stderr == f"{setting} must be an absolute path to an executable file\n"


NO_CLAIM_CHECK = "claim check: none, so a person has to check every claim\n"
READS = "reading articles: on (the public pages that sources link to)\n"
READS_NOT = "reading articles: off\n"


def test_up_goes_on_without_a_claim_check_where_none_can_be_built(tmp_path):
    # As on a machine without Xcode, where a person brings a topic check of their own.
    without_swift = tmp_path / "path"
    without_swift.mkdir()
    for tool in ("bash", "dirname", "mkdir", "chmod", "openssl", "sed", "ps", "tr", "grep", "env", "cat", "paste"):
        found = shutil.which(tool)
        assert found
        (without_swift / tool).symlink_to(found)
    result = stack_up(tmp_path, **ready(tmp_path, CLAIMS[1]), PATH=str(without_swift))
    assert NO_CLAIM_CHECK in result.stdout and READS_NOT in result.stdout


@pytest.mark.parametrize(
    "given, line",
    [
        ({}, READS),
        ({"RESEARCH_READ_ARTICLES": "0"}, READS_NOT),
        ({"CLAIM_JUDGE_COMMAND": "own"}, READS_NOT),
        ({"CLAIM_JUDGE_COMMAND": "own", "RESEARCH_READ_ARTICLES": "1"}, READS),
    ],
    ids=["built", "built but turned off", "own program", "own program and turned on"],
)
def test_up_turns_reading_on_only_with_the_claim_check_it_built(tmp_path, given, line):
    compiler(tmp_path, READY)
    if "CLAIM_JUDGE_COMMAND" in given:
        given = given | {"CLAIM_JUDGE_COMMAND": str(program(tmp_path / "judge", "echo ready"))}
    assert line in stack_up(tmp_path, **ready(tmp_path, CLAIMS[1]), **given).stdout


@pytest.mark.parametrize(
    "offline", [{"SALIENCE_DEV_LIVE_RESEARCH": "0"}, {"RESEARCH_RSS_SEARCH_URLS": " , "}]
)
def test_up_checks_and_builds_nothing_offline(tmp_path, offline):
    compiler(tmp_path, READY)
    for judge in ("", "/nowhere/judge"):
        result = stack_up(tmp_path, **offline, RELEVANCE_JUDGE_COMMAND=judge, CLAIM_JUDGE_COMMAND=judge)
        said = result.stdout + result.stderr
        assert not any(word in said for word in ("topic check", "claim check", "reading articles", "JUDGE_COMMAND"))
    assert not (tmp_path / "swiftc-calls").exists()


# --- The studio

MAC_TOOLS = ["mac-voice", "mac-eye", "mac-ear", "mac-writer", "mac-titles"]
FOOTAGE = ["wikimedia-footage", "nasa-footage", "wikimedia-music"]
FOOTAGE_OFF = (
    "studio: no footage, so it can make no shot; set SALIENCE_DEV_LIVE_STUDIO=1 to let it fetch real footage and music\n"
)


@pytest.mark.parametrize("flag", [{}, {"SALIENCE_DEV_LIVE_STUDIO": "0"}])
def test_tools_that_reach_the_internet_need_the_flag(flag):
    own = {"STUDIO_FILES_DIR": "/somewhere", **flag}
    assert problems(**own, STUDIO_TOOLS=f"{sys.executable}, wikimedia-footage") == [
        "STUDIO_TOOLS may name only programs on this Mac unless SALIENCE_DEV_LIVE_STUDIO=1 (got wikimedia-footage)"
    ]
    assert problems(**own, STUDIO_TOOLS=sys.executable) == problems(**own, STUDIO_TOOLS="") == []
    assert problems(STUDIO_FILES_DIR="/s", SALIENCE_DEV_LIVE_STUDIO="1", STUDIO_TOOLS="wikimedia-footage") == []


def test_the_studio_settings_are_checked():
    assert problems(SALIENCE_DEV_LIVE_STUDIO="yes") == ["SALIENCE_DEV_LIVE_STUDIO must be unset, '0' or '1'"]
    assert problems(STUDIO_FILES_DIR="/s", STUDIO_TOOLS="/nowhere/tool") == [
        "STUDIO_TOOLS names /nowhere/tool, which is no program that can be run"
    ]
    assert problems(STUDIO_TOOLS=sys.executable) == ["STUDIO_FILES_DIR must be an absolute path when STUDIO_TOOLS is set"]


def studio(tmp_path: Path, **settings: str) -> subprocess.CompletedProcess[str]:
    """What `up` does for the studio, by itself. It starts nothing."""
    for name in ("ffmpeg", "ffprobe"):
        program(tmp_path / "tools" / name, "exit 0")
    environ = {"HOME": str(tmp_path), "PATH": f"{tmp_path / 'tools'}:{os.environ['PATH']}"}
    return subprocess.run(
        ["bash", str(SCRIPTS / "dev-local-stack.sh"), "studio", str(tmp_path / "state")],
        env=environ | settings,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )


MAKES_A_FILE = 'while [ "$1" != -o ]; do shift; done\necho made >"$2"'


def test_the_mac_tools_are_built_once_and_listed_without_footage(tmp_path):
    compiler(tmp_path, MAKES_A_FILE)
    for _ in range(2):
        result = studio(tmp_path)
        assert result.stdout == f"studio: {', '.join(MAC_TOOLS)}\n{FOOTAGE_OFF}", result.stderr
    assert (tmp_path / "swiftc-calls").read_text() == "called\n"
    assert all((tmp_path / "state" / "bin" / "studio" / name).is_file() for name in MAC_TOOLS)
    (tmp_path / "state" / "bin" / "studio.sources").write_text("// from another checkout\n")
    studio(tmp_path)
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"
    assert sorted(path.name for path in (tmp_path / "state" / "bin").iterdir()) == ["studio", "studio.sources"]


def test_footage_comes_with_the_flag_only(tmp_path):
    compiler(tmp_path, MAKES_A_FILE)
    assert studio(tmp_path, SALIENCE_DEV_LIVE_STUDIO="1").stdout == f"studio: {', '.join(MAC_TOOLS + FOOTAGE)}\n"


@pytest.mark.parametrize("lacks", ["build", "ffprobe"])
def test_the_stack_goes_on_without_a_studio_and_says_why(tmp_path, lacks):
    compiler(tmp_path, MAKES_A_FILE if lacks == "ffprobe" else "echo no such module >&2; exit 1")
    settings = {"STUDIO_FFPROBE": "/nowhere/ffprobe"} if lacks == "ffprobe" else {}
    result = studio(tmp_path, **settings)
    why = (
        "FFmpeg or FFprobe was not found"
        if lacks == "ffprobe"
        else f"the Mac's tools could not be built; see {tmp_path}/state/logs/studio-mac.log"
    )
    assert (result.returncode, result.stdout) == (0, f"studio: none, so no videos are made ({why})\n")
    assert not (tmp_path / "state" / "bin" / "studio").exists()


def test_tools_that_are_named_are_used_as_they_are(tmp_path):
    compiler(tmp_path, MAKES_A_FILE)
    assert studio(tmp_path, STUDIO_TOOLS="/opt/tools/my-voice, wikimedia-footage").stdout == (
        "studio: my-voice, wikimedia-footage\n"
    )
    assert not (tmp_path / "swiftc-calls").exists()
