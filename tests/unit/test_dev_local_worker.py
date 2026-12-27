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

from salience.config import Settings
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
        "when SALIENCE_DEV_LIVE_RESEARCH=1, or a model has to be connected for it"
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


@pytest.mark.parametrize("connected", [False, True])
def test_a_system_without_checks_of_its_own_needs_a_connected_model(tmp_path, connected):
    for name in ("bash", "dirname", "uname", "tr", "sed", "grep", "cat", "mkdir", "chmod", "cut", "openssl", "rm", "ps", "cmp"):
        found = shutil.which(name)
        (tmp_path / "tools").mkdir(exist_ok=True)
        (tmp_path / "tools" / name).symlink_to(found)
    if connected:
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "connections.json").write_text('{"model": "agent/me"}')
    result = stack_up(tmp_path, PATH=str(tmp_path / "tools"), MODEL_CONNECTIONS_DIR=str(tmp_path / "models"))
    assert ("connect a model" in result.stderr) is not connected
    assert ("topic check: the connected model\nclaim check: the connected model\n" in result.stdout) is connected
    feeds = {"RESEARCH_RSS_SEARCH_URLS": SEARCH, "RESEARCH_ALLOWED_DOMAINS": "www.bing.com", "RELEVANCE_JUDGE_COMMAND": ""}
    assert (live(**feeds, MODEL_CONNECTIONS_DIR=str(tmp_path / "models")) == []) is connected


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

MAC_TOOLS = ["mac-voice", "mac-eye", "mac-ear", "mac-writer", "mac-titles", "mac-graphic", "mac-music"]
# The same on a Mac and on Linux, and before a system's own.
PORTABLE = ["drawn-titles", "drawn-graphic", "composed-music"]
# Only where there is a browser to draw them.
SCENES = ["three-scene", "moving-titles"] if Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").exists() else []
CONNECTED = ["connected-writer", "connected-eye", "connected-artists"]
# Speaks over the internet, so only with the flag. It stands before the Mac's own voice.
VOICE = ["edge-voice"]
FOOTAGE = ["wikimedia-footage", "nasa-footage", "free-pictures", "wikimedia-music"]
FOOTAGE_OFF = (
    "studio: no footage and no pictures, so every shot is a graphic; set SALIENCE_DEV_LIVE_STUDIO=1 to let it fetch real ones\n"
)


@pytest.mark.parametrize("flag", [{}, {"SALIENCE_DEV_LIVE_STUDIO": "0"}])
def test_tools_that_reach_the_internet_need_the_flag(flag):
    own = {"STUDIO_FILES_DIR": "/somewhere", **flag}
    assert problems(**own, STUDIO_TOOLS=f"{sys.executable}, wikimedia-footage") == [
        "STUDIO_TOOLS may name only programs on this computer unless SALIENCE_DEV_LIVE_STUDIO=1 (got wikimedia-footage)"
    ]
    assert problems(**own, STUDIO_TOOLS="three-scene") == []  # it reaches nothing outside this computer
    assert problems(**own, STUDIO_TOOLS=sys.executable) == problems(**own, STUDIO_TOOLS="") == []
    assert problems(STUDIO_FILES_DIR="/s", SALIENCE_DEV_LIVE_STUDIO="1", STUDIO_TOOLS="wikimedia-footage") == []


def test_the_studio_settings_are_checked():
    assert problems(SALIENCE_DEV_LIVE_STUDIO="yes") == ["SALIENCE_DEV_LIVE_STUDIO must be unset, '0' or '1'"]
    assert problems(STUDIO_FILES_DIR="/s", STUDIO_TOOLS="/nowhere/tool") == [
        "STUDIO_TOOLS names /nowhere/tool, which is no program that can be run"
    ]
    assert problems(STUDIO_TOOLS=sys.executable) == ["STUDIO_FILES_DIR must be an absolute path when STUDIO_TOOLS is set"]


def checkout(tmp_path: Path, change: str) -> Path:
    """Another checkout of this program, with other Swift sources. Returns its script."""
    root, here = tmp_path / "other", SCRIPTS.parent
    shutil.copytree(SCRIPTS, root / "scripts")
    shutil.copytree(here / "tools", root / "tools")
    (root / "src").symlink_to(here / "src")
    with (root / "tools" / "studio-mac" / "main.swift").open("a") as source:
        source.write(change)
    return root / "scripts" / "dev-local-stack.sh"


STACK = SCRIPTS / "dev-local-stack.sh"


def shell(tmp_path: Path, line: str, stack: Path = STACK, **settings: str) -> subprocess.CompletedProcess[str]:
    """Run bash with the script's functions, which starts nothing by itself."""
    for name in ("ffmpeg", "ffprobe"):
        program(tmp_path / "tools" / name, "exit 0")
    program(tmp_path / "tools" / "uname", "echo Darwin")  # whatever these tests run on
    environ = {
        "HOME": str(tmp_path),
        "PATH": f"{tmp_path / 'tools'}:{os.environ['PATH']}",
        "STACK_PYTHON": sys.executable,
        "API_PORT": "55597",
    }
    return subprocess.run(
        ["bash", "-c", f'source "$0" functions "$1"\n{line}', str(stack), str(tmp_path / "state")],
        env=environ | settings,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )


def studio(tmp_path: Path, stack: Path = STACK, **settings: str) -> subprocess.CompletedProcess[str]:
    """What `up` does for the studio, by itself. It starts nothing."""
    return shell(tmp_path, 'bash "$0" studio "$1"', stack, **settings)


SAYS_ITS_CARD = """#!/bin/sh
cat >/dev/null
cat <<END
{"tool_id": "$(basename "$0")", "version": "1", "name": "A tool", "ability": "voice", "charge": {"kind": "free"},
 "cancel": "never", "same_key_same_job": true}
END
"""


def tool_compiler(tmp_path: Path, tool: str = SAYS_ITS_CARD) -> None:
    (tmp_path / "tool.sh").write_text(tool)
    compiler(tmp_path, f'while [ "$1" != -o ]; do shift; done\ncp {tmp_path}/tool.sh "$2"\nchmod 755 "$2"')


def builds(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "state" / "bin").iterdir())


def test_the_mac_tools_are_built_once_and_listed_without_footage(tmp_path):
    tool_compiler(tmp_path)
    for _ in range(2):
        result = studio(tmp_path)
        assert result.stdout == f"studio: {', '.join(PORTABLE + MAC_TOOLS + SCENES)}\n{FOOTAGE_OFF}", result.stderr
    assert (tmp_path / "swiftc-calls").read_text() == "called\n"
    (folder,) = builds(tmp_path)
    assert folder.name.startswith("studio-") and {path.name for path in folder.iterdir()} == {"studio-mac", *MAC_TOOLS}


def test_another_checkout_builds_beside_the_tools_that_are_in_use(tmp_path):
    tool_compiler(tmp_path)
    studio(tmp_path)
    (before,) = builds(tmp_path)
    inode = (before / "mac-eye").stat().st_ino
    assert studio(tmp_path, checkout(tmp_path, "// another source\n")).stdout.startswith("studio: drawn-titles, drawn-graphic, composed-music, mac-voice")
    assert len(builds(tmp_path)) == 2 and (before / "mac-eye").stat().st_ino == inode
    # Its own are still there for the first one.
    studio(tmp_path)
    assert (tmp_path / "swiftc-calls").read_text() == "called\ncalled\n"


def test_linux_uses_the_connected_model_and_the_browser(tmp_path):
    tool_compiler(tmp_path)
    on_linux = f'echo "echo Linux" >{tmp_path}/tools/uname; bash "$0" studio "$1"'
    # Without anything set it has the tools that are the same everywhere, and none of a Mac.
    assert shell(tmp_path, on_linux).stdout == f"studio: {', '.join(PORTABLE + SCENES)}\n{FOOTAGE_OFF}"
    said = shell(tmp_path, on_linux, SALIENCE_DEV_LIVE_STUDIO="1").stdout
    tools = [*CONNECTED, *PORTABLE, *VOICE, *SCENES, *FOOTAGE]
    assert said == f"studio: {', '.join(tools)}\n"
    assert not (tmp_path / "swiftc-calls").exists()
    named = shell(tmp_path, on_linux, STUDIO_TOOLS="drawn-titles,drawn-graphic,three-scene,moving-titles").stdout
    assert named == f"studio: drawn-titles, drawn-graphic, three-scene, moving-titles\n{FOOTAGE_OFF}"


def test_two_ups_at_once_build_the_tools_whole(tmp_path):
    tool_compiler(tmp_path)
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda _: studio(tmp_path), range(2)))
    assert all(result.stdout.startswith("studio: drawn-titles, drawn-graphic, composed-music, mac-voice") for result in results)
    assert len(builds(tmp_path)) == 1, builds(tmp_path)
    assert {path.name for path in builds(tmp_path)[0].iterdir()} == {"studio-mac", *MAC_TOOLS}


def test_footage_comes_with_the_flag_only(tmp_path):
    tool_compiler(tmp_path)
    said = studio(tmp_path, SALIENCE_DEV_LIVE_STUDIO="1").stdout
    # A model that the owner connects comes first, then what is the same everywhere, then the Mac's own.
    assert said == f"studio: {', '.join(CONNECTED + PORTABLE + VOICE + MAC_TOOLS + SCENES + FOOTAGE)}\n"


def test_a_mac_whose_own_tools_cannot_be_built_goes_on_with_what_is_the_same_everywhere(tmp_path):
    compiler(tmp_path, "echo no such module >&2; exit 1")
    result = studio(tmp_path)
    assert result.stdout == f"studio: {', '.join(PORTABLE + SCENES)}\n{FOOTAGE_OFF}"
    assert result.stderr == f"the Mac's own tools could not be built, so it goes on without them; see {tmp_path}/state/logs/studio-mac.log\n"


@pytest.mark.parametrize("lacks", ["ffprobe", "flag", "card", "off", "named", "folder", "folder off"])
def test_the_stack_goes_on_without_a_studio_and_says_why(tmp_path, lacks):
    tool_compiler(tmp_path, "#!/bin/sh\nexit 1\n" if lacks == "card" else SAYS_ITS_CARD)
    settings, why = {
        "ffprobe": ({"STUDIO_FFPROBE": "/nowhere/ffprobe"}, "FFmpeg or FFprobe was not found"),
        "flag": ({"SALIENCE_DEV_LIVE_STUDIO": "yes"}, "SALIENCE_DEV_LIVE_STUDIO must be unset, '0' or '1'"),
        "card": ({}, "The program mac-voice stopped with an error."),
        "off": ({"STUDIO_TOOLS": "none"}, "STUDIO_TOOLS is none"),
        "folder": (
            {"STUDIO_FILES_DIR": "videos"}, "STUDIO_FILES_DIR must be an absolute path when STUDIO_TOOLS is set"
        ),
        "folder off": ({"STUDIO_FILES_DIR": "videos", "STUDIO_TOOLS": "none"}, "STUDIO_TOOLS is none"),
        "named": (
            {"STUDIO_TOOLS": "/nowhere/tool"}, "STUDIO_TOOLS names /nowhere/tool, which is no program that can be run"
        ),
    }[lacks]
    result = studio(tmp_path, **settings)
    expected = f"studio: none, so no videos are made ({why})\n"
    assert (result.returncode, result.stdout) == (0, expected), result.stderr
    # What the worker is then given is no reason for it to refuse.
    given = shell(tmp_path, 'prepare_studio; echo "$STUDIO_TOOLS|${SALIENCE_DEV_LIVE_STUDIO:-0}|$STUDIO_FILES_DIR"', **settings).stdout
    tools, flag, folder = given.strip().split("|")
    assert problems(STUDIO_TOOLS=tools, STUDIO_FILES_DIR=folder, SALIENCE_DEV_LIVE_STUDIO=flag) == []
    given = {"STUDIO_TOOLS": tools, "STUDIO_FILES_DIR": folder, "CONTROL_PLANE_TOKEN": "t"}
    assert Settings.from_mapping(given).studio_tools == ()


def test_tools_that_are_named_are_used_as_they_are(tmp_path):
    tool_compiler(tmp_path)
    own = tmp_path / "my-voice"
    own.write_text(SAYS_ITS_CARD)
    own.chmod(0o755)
    named = studio(tmp_path, STUDIO_TOOLS=f"{own}, wikimedia-footage", SALIENCE_DEV_LIVE_STUDIO="1")
    assert named.stdout == "studio: my-voice, wikimedia-footage\n", named.stderr
    assert not (tmp_path / "swiftc-calls").exists()


# As `up` does it, with a process that only sleeps for the API.
API_STEP = """
mkdir -p "$PIDS" "$LOGS"
eval "$(declare -f start_proc | sed '1s/start_proc/really_start/')"
start_proc() { echo "started $1 with ${STUDIO_TOOLS:-nothing}"; really_start "$1" sleep 30; }
app_env() { "$@"; }
wait_for() { :; }
trap 'stop_proc api >/dev/null' EXIT
tell() { printf '%s\\n' "$1" /files "$2" >"$WORKER_STUDIO"; api_up; }
"""


def test_the_api_is_started_again_when_the_worker_has_another_studio(tmp_path):
    steps = """
tell "" "FFmpeg was not found"
tell "" "another reason"
tell /t/mac-voice ""
tell /t/mac-voice ""
tell "" ""
"""
    result = shell(tmp_path, API_STEP + steps)
    again = "the api had another studio than the worker, so it is started again"
    ready = "api ready on 55597"
    assert result.stdout.splitlines() == [
        "started api with nothing", ready,
        "api already running",
        again, "stopped api", "started api with /t/mac-voice", ready,
        "api already running",
        again, "stopped api", "started api with nothing", ready,
    ], result.stderr


# --- Where the stack posts

PLACES_STEP = """
refuse_if_foreign() { :; }
wait_for() { :; }
start_proc() { shift; echo "started with ${POSTING_PLACES:-nothing} in $OWN_PAGE_DIR at $OWN_PAGE_ADDRESS"; }
mkdir -p "$PIDS" "$LOGS"
echo t >"$TOKEN_FILE"
"""


def test_the_stack_posts_to_the_own_page_and_nowhere_else_by_itself(tmp_path):
    result = shell(tmp_path, PLACES_STEP + "check_places; api_up; places_line")
    page = tmp_path / "state" / "page"
    assert result.stdout.splitlines() == [
        f"started with own-page in {page} at http://127.0.0.1:55597", "api ready on 55597",
        "posting: own-page (http://127.0.0.1:55597/watch)",
    ], result.stderr


def test_posting_can_be_turned_off_or_named(tmp_path):
    off = shell(tmp_path, PLACES_STEP + "check_places; api_up; places_line", POSTING_PLACES="none")
    assert off.stdout.splitlines()[-1] == "posting: none, so finished videos stay in the studio"
    more = shell(tmp_path, PLACES_STEP + "check_places; api_up; places_line", POSTING_PLACES="own-page, youtube")
    assert more.stdout.splitlines()[-1] == (
        "posting: own-page, youtube (http://127.0.0.1:55597/watch); outside this computer: youtube"
    )
    assert more.returncode == off.returncode == 0


def test_a_place_that_is_not_known_stops_the_stack_before_it_starts(tmp_path):
    result = shell(tmp_path, PLACES_STEP + "check_places; echo went on", POSTING_PLACES="own-page,carrier-pigeon")
    assert result.returncode == 1 and "went on" not in result.stdout
    assert "POSTING_PLACES names carrier-pigeon, which is no place that can be used here" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    ("setting", "value", "why"),
    [
        ("OWN_PAGE_DIR", "page", "OWN_PAGE_DIR must be an absolute path"),
        ("OWN_PAGE_ADDRESS", "localhost:8000", "OWN_PAGE_ADDRESS must begin with http"),
    ],
)
def test_a_wrong_folder_or_address_stops_the_stack_before_it_starts(tmp_path, setting, value, why):
    for places in ({}, {"POSTING_PLACES": "none"}):
        result = shell(tmp_path, PLACES_STEP + "check_places; echo went on", **{setting: value}, **places)
        assert result.returncode == 1 and "went on" not in result.stdout and why in result.stderr


def test_an_api_that_is_started_again_keeps_its_places(tmp_path):
    named = {"POSTING_PLACES": "own-page,youtube", "OWN_PAGE_DIR": str(tmp_path / "mine")}
    first = shell(tmp_path, PLACES_STEP + "check_places; api_up", **named)
    assert first.returncode == 0, first.stderr
    # A later shell that names nothing, as when the worker has other tools.
    again = shell(tmp_path, PLACES_STEP + "check_places; api_up; places_line")
    assert again.stdout.splitlines()[0].startswith(f"started with own-page,youtube in {tmp_path / 'mine'} at ")
    assert "other places" not in again.stdout
    changed = shell(tmp_path, PLACES_STEP + "check_places; api_up", POSTING_PLACES="own-page")
    assert changed.stdout.splitlines()[0] == (
        "the api posts to other places now: own-page (before: own-page,youtube)"
    )


def test_an_address_that_nobody_chose_follows_the_port(tmp_path):
    line = PLACES_STEP + "check_places; api_up"
    shell(tmp_path, line)
    moved = shell(tmp_path, line, API_PORT="55598")
    assert moved.stdout.splitlines()[0].endswith(" at http://127.0.0.1:55598")
    shell(tmp_path, line, OWN_PAGE_ADDRESS="https://videos.example.com")
    for port in ("55597", "55598"):  # one that somebody chose stays, however often it starts
        kept = shell(tmp_path, line, API_PORT=port)
        assert kept.stdout.splitlines()[0].endswith(" at https://videos.example.com")


def test_an_own_page_at_another_address_is_said_to_be_outside(tmp_path):
    line = PLACES_STEP + "check_places; api_up; places_line"
    result = shell(tmp_path, line, OWN_PAGE_ADDRESS="https://videos.example.com")
    assert result.stdout.splitlines()[-1].endswith("; outside this computer: own-page")
    near = shell(tmp_path, line, OWN_PAGE_ADDRESS="http://127.0.0.1.example.com")
    assert near.stdout.splitlines()[-1].endswith("; outside this computer: own-page")


def test_an_encyclopedia_needs_live_research_and_news_beside_it() -> None:
    assert problems(RESEARCH_ENCYCLOPEDIAS="wikipedia") == [
        "RESEARCH_ENCYCLOPEDIAS must be empty unless SALIENCE_DEV_LIVE_RESEARCH=1"
    ]
    alone = problems(SALIENCE_DEV_LIVE_RESEARCH="1", RESEARCH_ENCYCLOPEDIAS="wikipedia", RESEARCH_ALLOWED_DOMAINS="en.wikipedia.org")
    assert "RESEARCH_ENCYCLOPEDIAS needs a feed or a search beside it" in alone
