"""scripts/service.sh keeps the local stack running. Nothing here starts a real stack or touches launchd or systemd.

The stack, uname, launchctl, systemctl, the clock and PostgreSQL's programs are small stand-ins, found before the real ones on PATH.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SERVICE = SCRIPTS / "service.sh"
STACK = SCRIPTS / "dev-local-stack.sh"
SEARCH = "https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}"


def program(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


# A stack whose parts are the lines of the file "dead": up starts them unless "stuck" is there.
FAKE_STACK = """
cd "$(dirname "$0")"
echo "$1 ${MOCK_PORT:-} ${RESEARCH_RSS_SEARCH_URLS:-}" >>calls
case "$1" in
  missing) cat dead ;;
  up)
    [ ! -f slow ] || sleep 2
    if [ -f stuck ]; then cat stuck; exit 1; fi
    if [ ! -f dies ]; then : >dead; fi
    ;;
esac
"""


class Service:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.state = root / "state"
        self.fake = root / "stack"
        self.tools = root / "tools"
        self.fake.mkdir()
        (self.fake / "dead").write_text("")
        program(self.fake / "stack.sh", FAKE_STACK)
        self.runs_on("Darwin")
        program(self.tools / "launchctl", f'echo "$@" >>{root}/launchctl.calls; [ "$1" != print ]')
        program(self.tools / "systemctl", f'echo "$@" >>{root}/systemctl.calls; case "$*" in *is-*) exit 3 ;; esac')
        program(self.tools / "pg_dump", 'while [ "$1" != -f ]; do shift; done; echo dumped >"$2"')
        program(self.tools / "pg_restore", f"cat {root}/data 2>/dev/null || true")
        program(self.tools / "psql", f'echo "$*" >>{root}/psql.calls; case "$*" in *count*) echo 2 ;; esac')
        self.script = SERVICE
        self.app = self.state / "app"
        self.environ = {
            "HOME": str(root),
            "PATH": f"{self.tools}:/usr/bin:/bin:/usr/sbin:/sbin",
            "PG_BIN": str(self.tools),
            "SERVICE_STATE_DIR": str(self.state),
            "SERVICE_STACK": str(self.fake / "stack.sh"),
            "SERVICE_EVERY": "1",
        }

    def runs_on(self, system: str) -> None:
        program(self.tools / "uname", f"echo {system}")

    def __call__(self, *arguments: str, **settings: str) -> subprocess.CompletedProcess[str]:
        named = {"PG_BIN": ""} | settings if arguments[0] == "save-settings" else settings
        return subprocess.run(
            ["/bin/bash", str(self.script), *arguments],
            env=self.environ | named, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        )

    def from_a_checkout(self) -> Path:
        """Call the script of a small checkout from now on, since install copies the code."""
        checkout = self.root / "a checkout"
        shutil.copytree(SCRIPTS, checkout / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for folder in ("src/salience/__pycache__", "tools", "migrations"):
            (checkout / folder).mkdir(parents=True)
        (checkout / "src" / "salience" / "one.py").write_text("ONE = 1\n")
        (checkout / "alembic.ini").write_text("[alembic]\n")
        program(checkout / ".venv" / "bin" / "python", "exit 0")
        self.script = checkout / "scripts" / "service.sh"
        return checkout

    def start(self, **settings: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["/bin/bash", str(SERVICE), "run"],
            env=self.environ | settings, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, start_new_session=True,
        )

    @property
    def settings(self) -> Path:
        return self.state / "settings"

    def calls(self, name: str) -> list[str]:
        log = self.fake / "calls"
        return [line for line in (log.read_text() if log.exists() else "").splitlines() if line.split()[0] == name]

    def log(self) -> str:
        log = self.state / "logs" / "service.log"
        return log.read_text() if log.exists() else ""

    def dumps(self) -> list[Path]:
        return sorted((self.state / "backups").glob("salience-*.dump"))


def wait(until: Callable[[], object], seconds: float = 15) -> None:
    end = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.05)


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return Service(tmp_path)


@pytest.fixture
def running(service: Service) -> Iterator[Callable[..., subprocess.Popen[str]]]:
    started: list[subprocess.Popen[str]] = []

    def run(**settings: str) -> subprocess.Popen[str]:
        started.append(service.start(**settings))
        return started[-1]

    yield run
    for process in started:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=30)


# --- Settings


def test_settings_are_saved_for_the_owner_only_and_come_back_as_they_were(service, running):
    odd = "/tmp/$(touch pwned) `id` 'a' \"b\" \\n"
    saved = service("save-settings", MOCK_PORT="18091", RESEARCH_RSS_SEARCH_URLS=SEARCH, OWN_PAGE_DIR=odd)
    assert saved.returncode == 0, saved.stderr
    assert service.settings.stat().st_mode & 0o777 == 0o600
    assert f"OWN_PAGE_DIR={odd}" in service.settings.read_text().splitlines()
    running()
    wait(lambda: service.calls("missing"))
    assert service.calls("missing")[0] == f"missing 18091 {SEARCH}"
    assert not (service.fake / "pwned").exists()


def test_a_second_save_keeps_what_it_does_not_name_and_forgets_what_is_empty(service):
    service("save-settings", MOCK_PORT="18091", API_PORT="18000")
    service("save-settings", API_PORT="", POSTING_PLACES="none")
    assert sorted(service.settings.read_text().splitlines()) == ["MOCK_PORT=18091", "POSTING_PLACES=none"]


def test_other_variables_are_not_saved(service):
    service("save-settings", MOCK_PORT="18091", CONTROL_PLANE_TOKEN="t0p", MASTODON_TOKEN="t0p", SOMETHING="t0p")
    assert service.settings.read_text() == "MOCK_PORT=18091\n"


@pytest.mark.parametrize(
    "value",
    [
        "https://me:t0p@example.com/feed",
        "https://t0p@example.com/feed",
        "https://example.com/feed,https://example.com/other?q=1&api_key=t0p",
        "https://example.com/feed?Access-Token=t0p",
        "https://example.com/feed?sig=t0p",
        "https://example.com/feed\nMOCK_PORT=1",
    ],
)
def test_a_value_that_carries_a_secret_or_a_line_break_is_refused_and_not_repeated(service, value):
    service("save-settings", MOCK_PORT="18091")
    refused = service("save-settings", MOCK_PORT="18092", RESEARCH_RSS_FEED_URLS=value)
    assert refused.returncode == 1 and "RESEARCH_RSS_FEED_URLS" in refused.stderr
    assert "t0p" not in refused.stdout + refused.stderr
    assert service.settings.read_text() == "MOCK_PORT=18091\n"  # nothing of it is written


def test_a_place_that_needs_keys_is_told(service):
    assert "keys" in service("save-settings", POSTING_PLACES="own-page,youtube").stderr
    assert "keys" not in service("save-settings", POSTING_PLACES="own-page").stderr


def test_a_line_that_does_not_belong_in_the_file_is_left_out(service, running):
    service.state.mkdir()
    service.settings.write_text("PATH=/nowhere\nMASTODON_TOKEN=t0p\nrubbish\nMOCK_PORT=18091")
    running()
    wait(lambda: service.calls("missing"))
    assert service.calls("missing")[0].split()[1] == "18091"
    wait(lambda: "MASTODON_TOKEN" in service.log())
    assert "t0p" not in service.log()


def test_without_a_saved_port_the_mock_stays_off_8081(service, running):
    running()
    wait(lambda: service.calls("missing"))
    assert service.calls("missing")[0].split()[1] == "8091"


# --- The LaunchAgent


def test_the_plist_is_right_also_with_odd_folder_names(service, tmp_path):
    odd = tmp_path / "a & b <c>"
    printed = service("print-service", SERVICE_STATE_DIR=str(odd))
    plist = plistlib.loads(printed.stdout.encode())
    assert plist["Label"] == "local.salience.stack"
    assert plist["ProgramArguments"] == ["/bin/bash", str(odd / "app/scripts/service.sh"), "run"]
    assert plist["KeepAlive"] is plist["RunAtLoad"] is plist["AbandonProcessGroup"] is True
    assert plist["EnvironmentVariables"]["SERVICE_STATE_DIR"] == str(odd)
    assert "/opt/homebrew/bin" in plist["EnvironmentVariables"]["PATH"].split(":")
    assert plist["ExitTimeOut"] >= 90


needs_plutil = pytest.mark.skipif(shutil.which("plutil") is None, reason="plutil is only on a Mac")

# Does with the supervisor what launchd would, and answers before a stop is done, as launchd does.
FAKE_LAUNCHCTL = """
cd {root}; echo "$@" >>launchctl.calls
case "$1" in
  bootstrap) nohup /bin/bash {service} run >/dev/null 2>&1 & echo $! >agent ;;
  bootout) kill "$(cat agent)" ;;
  print) kill -0 "$(cat agent)" ;;
esac
"""


@needs_plutil
def test_install_loads_it_and_again_loads_it_anew_and_uninstall_stops_it(service, tmp_path):
    service.from_a_checkout()
    program(service.tools / "launchctl", FAKE_LAUNCHCTL.format(root=tmp_path, service=service.app / "scripts/service.sh"))
    path = tmp_path / "Library" / "LaunchAgents" / "local.salience.stack.plist"
    service("save-settings", MOCK_PORT="18091")
    try:
        done = service("install")
        assert done.returncode == 0, done.stderr
        assert plistlib.loads(path.read_bytes())["Label"] == "local.salience.stack"
        first = (tmp_path / "agent").read_text()
        assert "supervisor: running" in service("status").stdout
        service("save-settings", MOCK_PORT="18092")
        assert service("install").returncode == 0
        assert (tmp_path / "agent").read_text() != first
        wait(lambda: service.calls("missing")[-1].split()[1] == "18092")
    finally:
        assert service("uninstall").returncode == 0
    gui = f"gui/{os.getuid()}"
    calls = [line for line in (tmp_path / "launchctl.calls").read_text().splitlines() if "print" not in line]
    load, unload = f"bootstrap {gui} {path}", f"bootout {gui}/local.salience.stack"
    assert calls == [load, unload, load, unload]
    assert not path.exists() and service.calls("down")


@needs_plutil
def test_install_says_when_there_are_no_settings_or_nothing_starts(service, tmp_path):
    none = service("install")
    assert none.returncode == 1 and "save-settings" in none.stderr
    assert not (tmp_path / "launchctl.calls").exists()
    service("save-settings", MOCK_PORT="18091")
    service.from_a_checkout()
    program(service.tools / "launchctl", FAKE_LAUNCHCTL.format(root=tmp_path, service="/nowhere"))
    denied = service("install")
    assert denied.returncode == 1 and "Operation not permitted" in denied.stderr
    # It is not left there to fail again each minute.
    assert "bootout" in (tmp_path / "launchctl.calls").read_text()
    assert not (tmp_path / "Library" / "LaunchAgents" / "local.salience.stack.plist").exists()


# --- The systemd unit, on Linux


def unquoted(value: str) -> str:
    """As systemd reads a quoted word of a unit file."""
    assert value[0] == value[-1] == '"'
    return re.sub(r"\\(.)", r"\1", value[1:-1]).replace("%%", "%")


def test_the_unit_is_right_also_with_odd_folder_names(service, tmp_path):
    service.runs_on("Linux")
    odd = tmp_path / 'a "b" 100% $HOME \\ c'
    printed = service("print-service", SERVICE_STATE_DIR=str(odd))
    assert printed.returncode == 0, printed.stderr
    unit = [line.split("=", 1) for line in printed.stdout.splitlines() if "=" in line]
    lines = dict(unit)
    state = next(value for name, value in unit if name == "Environment" and "SERVICE_STATE_DIR" in value)
    assert unquoted(state) == f"SERVICE_STATE_DIR={odd}"
    start = lines["ExecStart"].removeprefix("/bin/bash ").removesuffix(" run")
    assert unquoted(start).replace("$$", "$") == f"{odd}/app/scripts/service.sh"
    assert lines["Restart"] == "always" and int(lines["TimeoutStopSec"]) >= 90
    # A supervisor that dies does not take the stack with it, as on a Mac.
    assert lines["KillMode"] == "process"
    assert lines["StartLimitIntervalSec"] == "0"  # else systemd gives up after a few quick ends
    assert lines["WantedBy"] == "default.target"


# Does with the supervisor what systemd would.
FAKE_SYSTEMCTL = """
cd {root}; echo "$@" >>systemctl.calls
stop() {{ [ -f agent ] || return 0; kill "$(cat agent)"; while kill -0 "$(cat agent)" 2>/dev/null; do sleep 0.1; done; rm agent; }}
case "$*" in
  *" start "*) nohup /bin/bash {service} run >/dev/null 2>&1 & echo $! >agent ;;
  *" stop "* | *"disable --now "*) stop ;;
  *is-active*) [ -f agent ] ;;
esac
"""


def test_on_linux_systemd_runs_it_and_again_runs_it_anew_and_uninstall_stops_it(service, tmp_path):
    service.runs_on("Linux")
    service.from_a_checkout()
    program(service.tools / "systemctl", FAKE_SYSTEMCTL.format(root=tmp_path, service=f"'{service.app}/scripts/service.sh'"))
    program(service.tools / "loginctl", "echo Linger=no")
    unit = tmp_path / ".config" / "systemd" / "user" / "salience-stack.service"
    service("save-settings", MOCK_PORT="18091")
    try:
        done = service("install")
        assert done.returncode == 0, done.stderr
        assert "loginctl enable-linger" in done.stdout  # said, and left to the owner
        assert "ExecStart=" in unit.read_text()
        first = (tmp_path / "agent").read_text()
        said = service("status").stdout
        assert "systemd service: running" in said and "supervisor: running" in said
        service("save-settings", MOCK_PORT="18092")
        assert service("install").returncode == 0
        assert (tmp_path / "agent").read_text() != first
        wait(lambda: service.calls("missing")[-1].split()[1] == "18092")
    finally:
        assert service("uninstall").returncode == 0
    calls = [line for line in (tmp_path / "systemctl.calls").read_text().splitlines() if "is-active" not in line]
    ask, stop, reload, *load = [f"--user {what}" for what in (
        "show-environment", "stop salience-stack.service", "daemon-reload",
        "enable salience-stack.service", "start salience-stack.service",
    )]
    assert calls == [ask, stop, reload, *load, ask, stop, reload, *load, "--user disable --now salience-stack.service", reload]
    assert not unit.exists() and service.calls("down")
    assert not (tmp_path / "launchctl.calls").exists()


def test_a_linux_without_a_systemd_of_the_user_is_told_what_to_do(service, tmp_path):
    service.runs_on("Linux")
    program(service.tools / "systemctl", "echo Failed to connect to bus >&2; exit 1")
    service("save-settings", MOCK_PORT="18091")
    result = service("install")
    assert result.returncode == 1 and "service.sh run" in result.stderr
    assert not (tmp_path / ".config").exists() and not service.app.exists()


def test_another_system_is_told_to_run_it_by_itself(service):
    service.runs_on("FreeBSD")
    service("save-settings", MOCK_PORT="18091")
    result = service("install")
    assert result.returncode == 1 and "service.sh run" in result.stderr


def test_the_service_runs_a_copy_so_that_work_on_the_checkout_does_not_reach_it(service, tmp_path):
    """And macOS lets nothing that launchd starts read the Desktop, where a checkout often is."""
    service.runs_on("Linux")
    checkout = service.from_a_checkout()
    program(service.tools / "systemctl", FAKE_SYSTEMCTL.format(root=tmp_path, service=f"'{service.app}/scripts/service.sh'"))
    service("save-settings", MOCK_PORT="18091")
    one = service.app / "src" / "salience" / "one.py"
    try:
        assert service("install").returncode == 0
        for path in ("migrations", "tools", "alembic.ini", ".venv/bin/python", "scripts/dev-local-stack.sh"):
            assert (service.app / path).exists(), path
        assert not (service.app / "src" / "salience" / "__pycache__").exists()
        (checkout / "src" / "salience" / "one.py").write_text("ONE = 2\n")
        (checkout / "src" / "salience" / "two.py").write_text("")
        assert one.read_text() == "ONE = 1\n"
        assert f"code: {service.app}, copied " in service("status").stdout
        assert service("install").returncode == 0
        assert one.read_text() == "ONE = 2\n" and one.with_name("two.py").exists()
        # From the copy itself there is nothing to copy.
        service.script = service.app / "scripts" / "service.sh"
        again = service("install")
        assert again.returncode == 0 and one.read_text() == "ONE = 2\n", again.stderr
        assert [path.name for path in service.state.glob("app*")] == ["app"]
    finally:
        service("uninstall")


def test_a_setting_that_names_a_program_of_the_checkout_is_refused(service):
    service.runs_on("Linux")
    checkout = service.from_a_checkout()
    service("save-settings", STUDIO_TOOLS=f"three-scene,{checkout}/scripts/own-tool")
    result = service("install")
    assert result.returncode == 1 and "STUDIO_TOOLS" in result.stderr and str(service.app) in result.stderr
    assert not service.app.exists()


def test_a_checkout_without_its_python_is_not_installed(service):
    service.runs_on("Linux")
    checkout = service.from_a_checkout()
    shutil.rmtree(checkout / ".venv")
    service("save-settings", MOCK_PORT="18091")
    result = service("install")
    assert result.returncode == 1 and ".venv" in result.stderr
    assert service.calls("down") == []


@pytest.mark.parametrize("with_flock", [True, False])
def test_only_one_supervisor_holds_the_lock_with_flock_or_with_perl(service, running, tmp_path, with_flock):
    if with_flock:  # as util-linux has it
        program(service.tools / "flock", f"""echo "$@" >>{tmp_path}/flock.calls
exec /usr/bin/perl -e 'use Fcntl ":flock"; open(my $f, ">>&=", $ARGV[1]); exit(flock($f, LOCK_EX | LOCK_NB) ? 0 : 1)' -- "$@" """)
    running()
    wait(lambda: service.calls("missing"))
    assert "already" in service("run").stderr
    assert (tmp_path / "flock.calls").exists() is with_flock


# --- Keeping the stack running


def test_only_when_something_is_missing_the_stack_is_started(service, running):
    running()
    wait(lambda: len(service.calls("missing")) >= 3)
    assert service.calls("up") == []
    (service.fake / "dead").write_text("worker\n")
    wait(lambda: service.calls("up"))
    wait(lambda: "not running: worker" in service.log())
    assert (service.fake / "dead").read_text() == ""


def test_the_pauses_grow_when_a_part_keeps_dying(service, running):
    (service.fake / "dead").write_text("api\n")
    (service.fake / "dies").touch()
    running()
    wait(lambda: len(service.calls("missing")) >= 9, 20)
    assert 3 <= len(service.calls("up")) <= 4  # after 0, 1, 3 and 7 rounds, and not each time


def test_a_port_of_another_program_is_told_and_tried_again_later(service, running):
    (service.fake / "dead").write_text("mock\n")
    (service.fake / "stuck").write_text("port 8091 (mock provider) is already in use by a process this script did not start\n")
    running()
    wait(lambda: "already in use" in service.log())
    (service.fake / "stuck").unlink()
    wait(lambda: not (service.fake / "dead").read_text())


def test_a_check_that_fails_starts_nothing(service, running):
    program(service.fake / "stack.sh", 'echo "$1" >>"$(dirname "$0")/calls"; echo broken >&2; exit 2')
    running()
    wait(lambda: len(service.calls("missing")) >= 3)
    assert service.calls("up") == []
    assert service.log().count("cannot check") == 1


def test_after_a_long_sleep_the_parts_get_a_round_to_wake_and_the_pauses_start_anew(service, running, tmp_path):
    ahead = tmp_path / "ahead"
    ahead.write_text("0")
    program(service.tools / "date", f"""
case "$1" in +%s) echo $(($(/bin/date +%s) + $(cat {ahead}))) ;; *) exec /bin/date "$@" ;; esac""")
    running()
    wait(lambda: len(service.calls("missing")) >= 2)
    for hours in range(10, 100, 10):  # one that falls between two naps is not seen, and does no harm
        ahead.write_text(str(hours * 3600))
        time.sleep(1.5)
        if "slept" in service.log():
            break
    assert "slept" in service.log()
    assert service.calls("up") == []
    assert "not running" not in service.log()


def test_a_second_supervisor_does_nothing(service, running):
    first = running()
    wait(lambda: service.calls("missing"))
    second = service("run")
    assert second.returncode == 1 and "already" in second.stderr
    assert first.poll() is None and service.calls("down") == []
    first.kill()  # and one that is gone does not keep the next one out
    first.wait()
    running()
    wait(lambda: service.log().count("watching") == 2)


def test_what_the_stack_started_does_not_hold_the_lock(service, running):
    program(service.fake / "stack.sh", """
cd "$(dirname "$0")"; echo "$1" >>calls
case "$1" in missing) [ -f up ] || echo api ;; up) touch up; nohup sleep 20 >/dev/null 2>&1 & echo $! >pid ;; esac""")
    first = running()
    wait(lambda: (service.fake / "pid").exists() and (service.fake / "pid").read_text())
    try:
        first.kill()
        first.wait()
        running()
        wait(lambda: service.log().count("watching") == 2)
    finally:
        os.kill(int((service.fake / "pid").read_text()), signal.SIGTERM)


def test_a_clean_stop_stops_the_stack_once_what_it_was_doing_is_done(service, running):
    (service.fake / "dead").write_text("api\n")
    (service.fake / "slow").touch()
    process = running()
    wait(lambda: service.calls("up"))
    process.terminate()
    assert process.wait(timeout=20) == 0
    assert len(service.calls("down")) == 1
    assert (service.fake / "dead").read_text() == ""  # up was not cut off half way


# --- Logs and disk


def test_a_big_log_is_turned_over_while_its_writer_keeps_it(service, running):
    logs = service.state / "logs"
    logs.mkdir(parents=True)
    (logs / "api.log.1").write_text("older")
    (logs / "api.log.3").write_text("oldest")
    (logs / "mock.log").write_text("small")
    with (logs / "api.log").open("a") as writer:
        writer.write("x" * 3000)
        writer.flush()
        running(SERVICE_LOG_LIMIT="2000")
        wait(lambda: (logs / "api.log.2").exists() and (logs / "api.log").stat().st_size == 0)
        writer.write("after")
        writer.flush()
    assert (logs / "api.log").read_text() == "after"
    assert (logs / "api.log.1").read_text() == "x" * 3000
    assert (logs / "api.log.2").read_text() == "older"
    assert (logs / "mock.log").read_text() == "small" and not (logs / "mock.log.1").exists()
    assert not (logs / "api.log.4").exists()


def test_little_free_space_is_told_once(service, running):
    program(service.tools / "df", "echo head; echo /dev/x 100 1 7000000 99% /")
    running()
    wait(lambda: len(service.calls("missing")) >= 4)
    assert service.log().count("GB are free") == 1


# --- Backups


def test_a_backup_is_made_when_there_is_none_of_today(service, running):
    running()
    wait(service.dumps)
    wait(lambda: len(service.calls("missing")) >= 4)
    assert len(service.dumps()) == 1
    assert service.dumps()[0].stat().st_mode & 0o777 == 0o600


def test_no_backup_is_tried_while_the_database_is_away(service, running):
    (service.fake / "dead").write_text("postgres\n")
    (service.fake / "dies").touch()
    running()
    wait(lambda: len(service.calls("missing")) >= 3)
    assert service.dumps() == [] and "backup failed" not in service.log()


@pytest.mark.parametrize("broken", ["pg_dump", "pg_restore"])
def test_a_backup_that_fails_leaves_nothing_and_keeps_the_old_ones(service, broken):
    folder = service.state / "backups"
    folder.mkdir(parents=True)
    for day in range(1, 9):
        (folder / f"salience-2026010{day}-000000.dump").write_text("old")
    program(service.tools / broken, 'while [ $# -gt 1 ] && [ "$1" != -f ]; do shift; done; echo half >"${2:-/dev/null}"; exit 1')
    result = service("backup")
    assert result.returncode == 1 and "backup failed" in result.stderr
    assert len(list(folder.iterdir())) == 8


def test_the_newest_seven_are_kept_and_other_files_left_alone(service, tmp_path):
    folder = tmp_path / "else where"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine")
    for day in range(1, 9):
        (folder / f"salience-2026010{day}-000000.dump").write_text("old")
    assert service("backup", str(folder)).returncode == 0
    kept = sorted(path.name for path in folder.glob("*.dump"))
    assert len(kept) == 7 and kept[0] == "salience-20260103-000000.dump" and "2026010" not in kept[-1]
    assert (folder / "notes.txt").exists()


DATA = """COPY public.base_goals (id, name) FROM stdin;
1\tone
2\tCOPY public.base_posts (id) FROM stdin;
\\.
COPY public.jobs (id) FROM stdin;
1
\\.
COPY public.base_posts (id) FROM stdin;
{posts}\\.
"""


@pytest.mark.parametrize(("posts", "same"), [("1\n2\n", True), ("1\n", False)])
def test_a_restore_is_tried_in_a_database_of_its_own_and_compared(service, tmp_path, posts, same):
    service("backup")
    (tmp_path / "data").write_text(DATA.format(posts=posts))
    result = service("restore-test")
    assert (result.returncode == 0) is same, result.stderr
    assert ("base_posts: 1 in the backup, 2 restored" in result.stderr) is not same
    calls = (tmp_path / "psql.calls").read_text().splitlines()
    made = [line for line in calls if "CREATE DATABASE" in line]
    assert len(made) == 1 and "salience_restore_test_" in made[0]
    assert "DROP DATABASE" in calls[-1] and "salience_restore_test_" in calls[-1]
    assert not [line for line in calls if "-d salience " in line]


def test_a_restore_without_a_backup_or_base_tables_fails(service, tmp_path):
    assert "no backup" in service("restore-test").stderr
    service("backup")
    (tmp_path / "data").write_text("")
    assert service("restore-test").returncode == 1


def test_status_tells_settings_and_backups_and_starts_nothing(service):
    service("save-settings", MOCK_PORT="18091")
    result = service("status")
    assert result.returncode == 0, result.stderr
    assert "supervisor: not running" in result.stdout and "MOCK_PORT=18091" in result.stdout
    assert "newest backup: none" in result.stdout
    assert service.calls("up") == []


# --- What dev-local-stack.sh gained for this


def stack(tmp_path: Path, line: str) -> subprocess.CompletedProcess[str]:
    program(tmp_path / "bin" / "pg_ctl", f'echo "$*" >>{tmp_path}/pg_ctl.calls')
    program(tmp_path / "bin" / "pg_isready", "exit 1")
    return subprocess.run(
        ["/bin/bash", "-c", f'source "$0" functions "$1"\nmkdir -p "$PIDS" "$LOGS" "$PGDATA"\n{line}',
         str(STACK), str(tmp_path / "state")],
        env=os.environ | {"PG_BIN": str(tmp_path / "bin"), "STACK_PYTHON": sys.executable},
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
    )


def test_missing_names_the_parts_that_do_not_run(tmp_path):
    result = stack(tmp_path, 'start_proc mock sleep 20; bash "$0" missing "$1"; stop_proc mock >/dev/null')
    assert (result.returncode, result.stdout.split()) == (0, ["postgres", "temporal", "worker", "api"]), result.stderr


def test_a_log_goes_on_after_a_restart_and_after_it_was_emptied(tmp_path):
    result = stack(tmp_path, """
echo before >"$LOGS/api.log"
start_proc api bash -c 'echo one; sleep 1; echo two'
sleep 0.5; cat "$LOGS/api.log"; : >"$LOGS/api.log"; sleep 1; wc -c <"$LOGS/api.log"
""")
    assert result.stdout.split() == ["before", "one", "4"], result.stderr


def test_a_leftover_postgres_pid_that_is_now_another_program_is_not_signalled(tmp_path):
    calls = tmp_path / "pg_ctl.calls"
    assert stack(tmp_path, 'echo $$ >"$PGDATA/postmaster.pid"; down').returncode == 0
    assert not calls.exists()
    # One that is PostgreSQL on this folder is stopped.
    own = """bash -c 'sleep 5; :' postgres -D "$PGDATA" & echo $! >"$PGDATA/postmaster.pid"; down; kill $!"""
    assert "stopped postgres" in stack(tmp_path, own).stdout and " stop" in calls.read_text()


def test_a_leftover_postgres_pid_that_is_now_another_program_does_not_stop_a_start(tmp_path):
    result = stack(tmp_path, """
echo $$ >"$PGDATA/postmaster.pid"; drop_stale_postgres; ls "$PGDATA"
echo 999999 >"$PGDATA/postmaster.pid"; drop_stale_postgres; ls "$PGDATA"
""")
    # PostgreSQL sees for itself that a process is gone, and then also looks for what it left behind.
    assert result.stdout.splitlines()[-1] == "postmaster.pid" and result.stdout.count("postmaster.pid\n") == 1


def test_a_port_is_busy_only_when_somebody_listens_on_it(tmp_path):
    """Without lsof or nc, which a small Linux does not have."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert stack(tmp_path, f"port_busy {port}").returncode == 0
    assert stack(tmp_path, f"port_busy {port}").returncode == 1
    text = STACK.read_text()
    assert "lsof" not in text and "nc -z" not in text


def test_on_linux_a_process_is_known_by_its_boot_and_its_ticks(tmp_path):
    """ps works its start time out from the clock there, so it can move by a second and a live part would look dead."""
    proc = tmp_path / "proc"
    (proc / "sys" / "kernel" / "random").mkdir(parents=True)
    (proc / "sys" / "kernel" / "random" / "boot_id").write_text("boot-1\n")
    (proc / "77").mkdir()
    fields = " ".join(str(number) for number in range(3, 53))
    (proc / "77" / "stat").write_text(f"77 (odd ) (name) {fields}\n")
    result = stack(tmp_path, f'PROC={proc}; proc_start 77; proc_start 78; proc_start $$ | wc -w')
    assert result.stdout.split() == ["boot-1", "22", "0"], result.stderr


@pytest.mark.parametrize("place", ["usr/lib/postgresql/17/bin", "usr/pgsql-17/bin"])
def test_postgres_is_found_where_linux_puts_it(tmp_path, place):
    program(tmp_path / place / "initdb", "exit 0")
    result = stack(tmp_path, f'PG_BIN=""; find_postgres {tmp_path}/usr/lib/postgresql/17/bin {tmp_path}/usr/pgsql-17/bin; echo "$PG_BIN"')
    assert result.stdout.strip() == str(tmp_path / place), result.stderr
