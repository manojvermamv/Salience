from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import textwrap
import time
import tracemalloc
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

import pytest

from salience.research.relevance import (
    CommandRelevanceJudge,
    RelevanceJudgeUnavailable,
    RelevanceReport,
    RelevanceTopic,
    SourceText,
    SourceVerdict,
)

TOPIC = RelevanceTopic(topic="Edge AI", objective="Explain AI that runs on devices", language="en")
ATTEMPTS = 60
SOURCES = (SourceText("On-device models", "Chips now run models locally."), SourceText("A hiring edge", "Job skills."))
GOOD = {
    "contract_version": "RelevanceResult@v1",
    "judge_id": "test-judge",
    "topic_meaning": "AI that runs on the device.",
    "verdicts": [{"verdict": "about", "subject": "on-device AI"}, {"verdict": "not_about", "subject": "job skills"}],
}


def program(directory: Path, body: str) -> Path:
    path = directory / "judge"
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path


def answering(directory: Path, result: object) -> Path:
    return program(directory, f"sys.stdin.read()\nsys.stdout.write({json.dumps(result)!r})\n")


async def judge(command: Path, *, time_budget_seconds: int = 5, grace_seconds: int = 3) -> RelevanceReport:
    runner = CommandRelevanceJudge(command, time_budget_seconds=time_budget_seconds, grace_seconds=grace_seconds)
    return await runner.judge(TOPIC, SOURCES)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def gone(pid: int) -> bool:
    """Waits briefly: a killed grandchild is reaped by the system, not by us."""
    for _ in range(100):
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
async def test_sends_the_request_and_returns_the_report(tmp_path: Path) -> None:
    seen = tmp_path / "request.json"
    command = program(
        tmp_path,
        f"""
        open({str(seen)!r}, "w").write(sys.stdin.read())
        sys.stdout.write({json.dumps(GOOD)!r})
        """,
    )

    report = await CommandRelevanceJudge(command).judge(TOPIC, SOURCES)

    assert report == RelevanceReport(
        judge_id="test-judge",
        topic_meaning="AI that runs on the device.",
        verdicts=(SourceVerdict("about", "on-device AI"), SourceVerdict("not_about", "job skills")),
    )
    assert json.loads(seen.read_text()) == {
        "contract_version": "RelevanceRequest@v1",
        "topic": "Edge AI",
        "objective": "Explain AI that runs on devices",
        "language": "en",
        "time_budget_seconds": 180,
        "sources": [
            {"title": "On-device models", "text": "Chips now run models locally."},
            {"title": "A hiring edge", "text": "Job skills."},
        ],
    }


@pytest.mark.asyncio
async def test_the_program_is_told_the_name_of_the_owners_program_when_there_is_one(tmp_path: Path) -> None:
    seen = tmp_path / "request.json"
    command = program(
        tmp_path,
        f"""
        open({str(seen)!r}, "w").write(sys.stdin.read())
        sys.stdout.write({json.dumps(GOOD)!r})
        """,
    )

    await CommandRelevanceJudge(command).judge(replace(TOPIC, program="Chips\0 " + "x" * 300), SOURCES)

    assert json.loads(seen.read_text())["program"] == ("Chips " + "x" * 300)[:200]


@pytest.mark.asyncio
async def test_cuts_what_is_sent_and_what_comes_back(tmp_path: Path) -> None:
    seen = tmp_path / "request.json"
    result = {
        **GOOD,
        "judge_id": "j" * 900,
        "topic_meaning": "m" * 900,
        "verdicts": [{"verdict": "unchecked", "subject": "s\0" * 900}],
    }
    command = program(
        tmp_path,
        f"""
        open({str(seen)!r}, "w").write(sys.stdin.read())
        sys.stdout.write({json.dumps(result)!r})
        """,
    )

    report = await CommandRelevanceJudge(command).judge(TOPIC, [SourceText("t" * 900, "x" * 9000)])

    assert json.loads(seen.read_text())["sources"] == [{"title": "t" * 300, "text": "x" * 1200}]
    assert report.judge_id == "j" * 200
    assert report.topic_meaning == "m" * 400
    # A NUL cannot be stored in the run record, so it is dropped rather than failing the run later.
    assert report.verdicts == (SourceVerdict("unchecked", "s" * 200),)


@pytest.mark.asyncio
async def test_the_program_sees_none_of_the_workers_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    seen = tmp_path / "environment.json"
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        json.dump(dict(os.environ), open({str(seen)!r}, "w"))
        sys.stdout.write({json.dumps(GOOD)!r})
        """,
    )

    await judge(command)

    environment = json.loads(seen.read_text())
    assert environment["LANG"] == "en_US.UTF-8"
    assert environment["PATH"] == os.environ["PATH"]
    # The last two are added by the child's own runtime, not passed by us.
    assert set(environment) <= {"HOME", "PATH", "TMPDIR", "LANG", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@pytest.mark.asyncio
async def test_no_sources_starts_nothing(tmp_path: Path) -> None:
    started = tmp_path / "started"
    command = program(tmp_path, f"open({str(started)!r}, 'w').write('x')\n")

    report = await CommandRelevanceJudge(command).judge(TOPIC, [])

    assert report == RelevanceReport(judge_id="", topic_meaning="", verdicts=())
    assert not started.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["relative", "missing", "directory", "not executable"])
async def test_refuses_a_command_it_must_not_run(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    command = answering(tmp_path, GOOD)
    if kind == "relative":
        monkeypatch.chdir(tmp_path)
        command = Path(command.name)
    elif kind == "missing":
        command = tmp_path / "absent"
    elif kind == "directory":
        command = tmp_path
    else:
        command.chmod(0o644)

    with pytest.raises(RelevanceJudgeUnavailable, match="absolute path to an executable file"):
        await judge(command)


@pytest.mark.asyncio
async def test_a_program_that_cannot_start(tmp_path: Path) -> None:
    command = tmp_path / "judge"
    command.write_text("#!/no/such/interpreter\n", encoding="utf-8")
    command.chmod(0o755)

    with pytest.raises(RelevanceJudgeUnavailable, match="could not be started"):
        await judge(command)


@pytest.mark.asyncio
async def test_a_failing_program_keeps_its_stderr_to_itself(tmp_path: Path) -> None:
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        sys.stdout.write({json.dumps(GOOD)!r})
        sys.stderr.write("private detail " * 100_000)
        sys.exit(3)
        """,
    )

    with pytest.raises(RelevanceJudgeUnavailable) as raised:
        await judge(command)

    assert str(raised.value) == "the relevance judge failed with exit status 3"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "printed",
    [
        "not json",
        "",
        "\udcff",
        "[" * 100_000,
        json.dumps({**GOOD, "contract_version": "RelevanceResult@v2"}),
        json.dumps({**GOOD, "verdicts": [{"verdict": "maybe"}, {"verdict": "about"}]}),
        json.dumps({**GOOD, "verdicts": "about"}),
        json.dumps({key: value for key, value in GOOD.items() if key != "judge_id"}),
    ],
    ids=["rubbish", "nothing", "not utf-8", "too deep", "version", "verdict", "shape", "field missing"],
)
async def test_an_answer_that_is_not_the_contract(tmp_path: Path, printed: str) -> None:
    raw = printed.encode("utf-8", "surrogateescape")
    command = program(tmp_path, f"sys.stdin.read()\nsys.stdout.buffer.write({raw!r})\n")

    with pytest.raises(RelevanceJudgeUnavailable, match="not a RelevanceResult@v1"):
        await judge(command)


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 3])
async def test_the_wrong_number_of_verdicts(tmp_path: Path, count: int) -> None:
    command = answering(tmp_path, {**GOOD, "verdicts": [{"verdict": "about"}] * count})

    with pytest.raises(RelevanceJudgeUnavailable, match=f"{count} verdicts for 2 sources"):
        await judge(command)


@pytest.mark.asyncio
async def test_a_program_that_never_reads_its_request(tmp_path: Path) -> None:
    command = program(tmp_path, "sys.exit(1)\n")

    with pytest.raises(RelevanceJudgeUnavailable, match="exit status 1"):
        await CommandRelevanceJudge(command).judge(TOPIC, [SourceText("t" * 300, "x" * 1200)] * 200)


@pytest.mark.asyncio
async def test_too_much_output_stops_the_program_at_once(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        while True:
            sys.stdout.write("x" * 65536)
        """,
    )
    started = time.monotonic()

    with pytest.raises(RelevanceJudgeUnavailable, match="more than 1 MB"):
        await judge(command)

    assert time.monotonic() - started < 3
    assert not alive(await pid_from(pid_file))


@pytest.mark.asyncio
@pytest.mark.parametrize("closes_stdout", [False, True])
async def test_a_program_over_its_time_is_killed(tmp_path: Path, closes_stdout: bool) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        if {closes_stdout}:
            os.close(1)
        time.sleep(30)
        """,
    )

    with pytest.raises(RelevanceJudgeUnavailable, match="took too long"):
        await judge(command, time_budget_seconds=0, grace_seconds=1)

    assert not alive(await pid_from(pid_file))


@pytest.mark.asyncio
async def test_a_cancelled_judgement_kills_the_program(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(30)
        """,
    )
    task = asyncio.create_task(judge(command))
    pid = await pid_from(pid_file)
    assert alive(pid)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not alive(pid)


@pytest.mark.asyncio
async def test_what_the_program_started_is_killed_with_it(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "30"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        """,
    )

    with pytest.raises(RelevanceJudgeUnavailable, match="took too long"):
        await judge(command, time_budget_seconds=0, grace_seconds=1)

    assert await gone(await pid_from(pid_file))


@pytest.mark.asyncio
async def test_a_process_out_of_reach_cannot_hold_up_the_judgement(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "8"], start_new_session=True)
        open({str(pid_file)!r}, "w").write(str(child.pid))
        """,
    )
    started = time.monotonic()
    try:
        with pytest.raises(RelevanceJudgeUnavailable, match="took too long"):
            await judge(command, time_budget_seconds=0, grace_seconds=1)
        assert time.monotonic() - started < 4
    finally:
        os.kill(await pid_from(pid_file), signal.SIGKILL)
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_a_command_in_a_folder_the_worker_cannot_enter(tmp_path: Path) -> None:
    folder = tmp_path / "private"
    folder.mkdir()
    command = answering(folder, GOOD)
    folder.chmod(0)
    try:
        with pytest.raises(RelevanceJudgeUnavailable, match="absolute path to an executable file"):
            await judge(command)
    finally:
        folder.chmod(0o755)


@pytest.mark.asyncio
async def test_a_command_path_that_is_too_long(tmp_path: Path) -> None:
    with pytest.raises(RelevanceJudgeUnavailable, match="absolute path to an executable file"):
        await judge(tmp_path / ("j" * 5000))


@pytest.mark.asyncio
async def test_the_start_of_what_a_failing_program_said_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    command = program(
        tmp_path,
        """
        sys.stdin.read()
        sys.stderr.write("the model is away\\n\\x1b[2J" + "x" * 900)
        sys.exit(3)
        """,
    )

    with pytest.raises(RelevanceJudgeUnavailable) as raised:
        await judge(command)

    assert str(raised.value) == "the relevance judge failed with exit status 3"
    (record,) = [entry for entry in caplog.records if entry.name == "salience.research.relevance"]
    assert record.levelno == logging.WARNING
    said = (b"the model is away\n\x1b[2J" + b"x" * 900)[:300]
    assert record.args == (3, said)
    # Quoted, so that a program cannot forge log lines or drive the operator's terminal.
    assert repr(said) in record.getMessage()
    assert "\x1b" not in record.getMessage() and "\n" not in record.getMessage()


@pytest.mark.asyncio
async def test_a_flood_on_stderr_neither_hangs_nor_grows_memory(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    command = program(
        tmp_path,
        """
        sys.stdin.read()
        for _ in range(500):
            sys.stderr.write("y" * 65536)
        sys.exit(1)
        """,
    )
    tracemalloc.start()
    try:
        with pytest.raises(RelevanceJudgeUnavailable, match="exit status 1"):
            await judge(command)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 4_000_000
    assert [entry.args for entry in caplog.records if entry.name == "salience.research.relevance"] == [
        (1, b"y" * 300)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [0, 1])
@pytest.mark.parametrize("keeps_stderr", [False, True])
async def test_nothing_the_program_started_outlives_its_exit(tmp_path: Path, status: int, keeps_stderr: bool) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        child = subprocess.Popen(
            ["/bin/sleep", "30"], stdout=subprocess.DEVNULL, stderr=None if {keeps_stderr} else subprocess.DEVNULL
        )
        open({str(pid_file)!r}, "w").write(str(child.pid))
        sys.stdout.write({json.dumps(GOOD)!r})
        sys.exit({status})
        """,
    )
    started = time.monotonic()

    try:
        if status:
            with pytest.raises(RelevanceJudgeUnavailable, match="exit status 1"):
                await judge(command)
        else:
            assert (await judge(command)).judge_id == "test-judge"
        assert time.monotonic() - started < 3
        assert await gone(await pid_from(pid_file))
    finally:
        pid = await pid_from(pid_file)
        if alive(pid):
            os.kill(pid, signal.SIGKILL)


@pytest.mark.asyncio
@pytest.mark.parametrize("judge_id", ["", "\0"])
async def test_a_result_must_name_its_judge(tmp_path: Path, judge_id: str) -> None:
    command = answering(tmp_path, {**GOOD, "judge_id": judge_id})

    with pytest.raises(RelevanceJudgeUnavailable, match="not a RelevanceResult@v1"):
        await judge(command)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [0, 1])
async def test_a_process_out_of_reach_holding_stderr_costs_neither_answer_nor_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        child = subprocess.Popen(["/bin/sleep", "20"], stdout=subprocess.DEVNULL, start_new_session=True)
        open({str(pid_file)!r}, "w").write(str(child.pid))
        sys.stdout.write({json.dumps(GOOD)!r})
        sys.stderr.write("the reason")
        sys.exit({status})
        """,
    )
    started = time.monotonic()

    try:
        if status:
            with pytest.raises(RelevanceJudgeUnavailable, match="exit status 1"):
                await judge(command)
            assert [entry.args for entry in caplog.records if entry.name == "salience.research.relevance"] == [
                (1, b"the reason")
            ]
        else:
            assert (await judge(command)).judge_id == "test-judge"
        assert time.monotonic() - started < 4
    finally:
        os.kill(await pid_from(pid_file), signal.SIGKILL)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancels", [1, 2])
@pytest.mark.parametrize("turns", [1, 2, 3, 4])
async def test_cancelling_while_the_program_is_created_neither_hangs_nor_leaves_anything(
    tmp_path: Path, turns: int, cancels: int
) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "6"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(6)
        """,
    )
    task = asyncio.create_task(judge(command))
    for _ in range(turns):
        await asyncio.sleep(0)
    # A busy loop: if the program has been started, it starts its child before the creation is seen to finish.
    for _ in range(50):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.01)

    try:
        for _ in range(cancels):
            task.cancel()
            await asyncio.sleep(0)
        done, _ = await asyncio.wait({task}, timeout=3)
        assert done, "the cancelled judgement was still waiting after 3 s"
        assert task.cancelled()
        await asyncio.sleep(0.2)
        if pid_file.exists() and pid_file.read_text():
            assert await gone(int(pid_file.read_text()))
    finally:
        if pid_file.exists() and pid_file.read_text() and alive(int(pid_file.read_text())):
            os.kill(int(pid_file.read_text()), signal.SIGKILL)
        await asyncio.wait({task})


def group_left(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Only the dead, not yet reaped.
        return True
    return True


@pytest.mark.asyncio
async def test_a_child_being_started_at_the_moment_of_the_kill_does_not_survive(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = tmp_path / "judge"
    # A shell that is starting children for as long as it lives, but never more than 200 of them.
    command.write_text(
        f"#!/bin/sh\necho $$ > '{pid_file}'\ni=0\n"
        "while [ $i -lt 200 ]; do /bin/sleep 5 >/dev/null 2>&1 & i=$((i+1)); done\nwait\n",
        encoding="utf-8",
    )
    command.chmod(0o755)
    survived = 0

    for attempt in range(ATTEMPTS):
        pid_file.unlink(missing_ok=True)
        task = asyncio.create_task(judge(command))
        group = await pid_from(pid_file)
        await asyncio.sleep(0.001 * (attempt % 8))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(50):
            if not group_left(group):
                break
            await asyncio.sleep(0.01)
        else:
            survived += 1
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGKILL)

    assert survived == 0, f"{survived} of {ATTEMPTS} kills left a child running"
