from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from contextlib import suppress
from pathlib import Path

import pytest

from salience.programs import ProgramFailed, run_program
from support.studio_tools import write_program


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def gone(pid: int) -> bool:
    """Waits briefly: a killed grandchild is reaped by the system, not by us."""
    for _ in range(200):
        if not alive(pid):
            return True
        await asyncio.sleep(0.01)
    return False


async def pid_from(path: Path) -> int:
    for _ in range(500):
        if path.exists() and path.read_text():
            return int(path.read_text())
        await asyncio.sleep(0.01)
    raise AssertionError(f"{path.name} was never written")


@pytest.mark.asyncio
async def test_gives_the_request_and_arguments_and_returns_what_was_printed(tmp_path: Path) -> None:
    command = write_program(tmp_path, "print(sys.argv[1:], sys.stdin.read())")

    assert await run_program(command, ["plan", "a b"], b"request", seconds=5) == b"['plan', 'a b'] request\n"


@pytest.mark.asyncio
async def test_only_the_named_environment_is_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("VOICE_KEY", "the worker's own")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    command = write_program(tmp_path, "json.dump(dict(os.environ), sys.stdout)")

    seen = json.loads(await run_program(command, [], b"", seconds=5, extra_environment={"MAKER_KEY": "given"}))

    assert seen["MAKER_KEY"] == "given"
    assert seen["LANG"] == "en_US.UTF-8"
    assert seen["PATH"] == os.environ["PATH"]
    # The last two are added by the child's own runtime, not passed by us.
    assert set(seen) <= {"MAKER_KEY", "HOME", "PATH", "TMPDIR", "LANG", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["relative", "missing", "directory", "not executable", "no interpreter", "bad name"])
async def test_a_command_that_cannot_run(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    command = write_program(tmp_path, "")
    environment = {}
    if kind == "relative":
        monkeypatch.chdir(tmp_path)
        command = Path(command.name)
    elif kind == "missing":
        command = tmp_path / "absent"
    elif kind == "directory":
        command = tmp_path
    elif kind == "not executable":
        command.chmod(0o644)
    elif kind == "no interpreter":
        command.write_text("#!/no/such/interpreter\n", encoding="utf-8")
    else:
        environment = {"KEY": "a\0b"}

    with pytest.raises(ProgramFailed) as raised:
        await run_program(command, [], b"", seconds=5, extra_environment=environment)

    assert raised.value.kind == "not_runnable"


@pytest.mark.asyncio
async def test_over_its_time_it_is_ended_with_what_it_started(tmp_path: Path) -> None:
    pids = tmp_path / "own", tmp_path / "child"
    command = write_program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "30"])
        open({str(pids[0])!r}, "w").write(str(os.getpid()))
        open({str(pids[1])!r}, "w").write(str(child.pid))
        sys.stderr.write("still loading")
        sys.stderr.flush()
        time.sleep(30)
        """,
    )
    began = time.monotonic()

    with pytest.raises(ProgramFailed) as raised:
        await run_program(command, [], b"", seconds=1)

    assert (raised.value.kind, raised.value.said) == ("too_slow", "still loading")
    assert time.monotonic() - began < 4
    for pid in pids:
        assert await gone(await pid_from(pid))


@pytest.mark.asyncio
async def test_too_much_output_ends_it_at_once(tmp_path: Path) -> None:
    pid = tmp_path / "pid"
    command = write_program(
        tmp_path,
        f"""
        open({str(pid)!r}, "w").write(str(os.getpid()))
        while True:
            sys.stdout.write("x" * 65536)
        """,
    )
    began = time.monotonic()

    with pytest.raises(ProgramFailed) as raised:
        await run_program(command, [], b"", seconds=20)

    assert raised.value.kind == "too_much_output"
    assert time.monotonic() - began < 5
    assert await gone(await pid_from(pid))


@pytest.mark.asyncio
async def test_the_output_limit_is_the_callers(tmp_path: Path) -> None:
    command = write_program(tmp_path, "sys.stdout.write('x' * 100)")

    assert len(await run_program(command, [], b"", seconds=5, output_limit=100)) == 100
    with pytest.raises(ProgramFailed) as raised:
        await run_program(command, [], b"", seconds=5, output_limit=99)
    assert raised.value.kind == "too_much_output"


@pytest.mark.asyncio
async def test_a_failing_program_is_quoted_only_where_it_is_asked_for(tmp_path: Path) -> None:
    command = write_program(tmp_path, "sys.stderr.buffer.write(b'private \\xff' + b'y' * 5000)\nsys.exit(3)")

    with pytest.raises(ProgramFailed) as raised:
        await run_program(command, [], b"", seconds=5)

    failure = raised.value
    assert (failure.kind, failure.status) == ("exit_status", 3)
    assert failure.said.startswith("private \\xff" + "y" * 100)
    assert len(failure.said) < 2100
    # What the program said is not in the message, which could end up in front of a person.
    assert "private" not in str(failure)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [0, 1])
async def test_a_child_that_outlives_its_parent_is_ended(tmp_path: Path, status: int) -> None:
    pid = tmp_path / "pid"
    command = write_program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "30"], stdout=subprocess.DEVNULL)
        open({str(pid)!r}, "w").write(str(child.pid))
        print("answer")
        sys.exit({status})
        """,
    )
    began = time.monotonic()

    if status:
        with pytest.raises(ProgramFailed):
            await run_program(command, [], b"", seconds=20)
    else:
        assert await run_program(command, [], b"", seconds=20) == b"answer\n"

    assert time.monotonic() - began < 4
    assert await gone(await pid_from(pid))


@pytest.mark.asyncio
async def test_a_cancelled_run_ends_the_program(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = write_program(tmp_path, f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(30)")
    task = asyncio.create_task(run_program(command, [], b"", seconds=20))
    pid = await pid_from(pid_file)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not alive(pid)


@pytest.mark.asyncio
@pytest.mark.parametrize("turns", [1, 2, 3, 4])
async def test_a_run_cancelled_while_it_starts_leaves_nothing(tmp_path: Path, turns: int) -> None:
    pid_file = tmp_path / "pid"
    command = write_program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "6"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(6)
        """,
    )
    task = asyncio.create_task(run_program(command, [], b"", seconds=20))
    for _ in range(turns):
        await asyncio.sleep(0)
    # A busy loop: if the program has been started, it starts its child before the creation is seen to finish.
    for _ in range(50):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.01)

    try:
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=3)
        assert done, "the cancelled run was still waiting after 3 s"
        assert task.cancelled()
        await asyncio.sleep(0.2)
        if pid_file.exists() and pid_file.read_text():
            assert await gone(int(pid_file.read_text()))
    finally:
        if pid_file.exists() and pid_file.read_text():
            with suppress(ProcessLookupError):
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
        await asyncio.wait({task})
