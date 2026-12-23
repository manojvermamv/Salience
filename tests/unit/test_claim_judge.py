from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import textwrap
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from salience.research.claim_judge import (
    BlameAnswer,
    ClaimJudge,
    ClaimJudgeUnavailable,
    CommandClaimJudge,
    Compared,
    Picked,
)
from salience.research.relevance import RelevanceTopic

TOPIC = RelevanceTopic(topic="Edge AI", objective="Explain AI that runs on devices", language="en")
SENTENCES = (
    "The Bramble chip runs the model itself.",
    "Bramble Semiconductor sells it for 38 dollars.",
    "Last year Oakfield bought 600 of them.",
    "Phones by Kestrel use the chip too.",
)
CLAIM = "The chip runs the model itself."
PASSAGES = ("No network is needed, as the model is on the chip.", "The chip sends every question to a server.")
PICKED = {"contract_version": "ClaimResult@v1", "judge_id": "test-judge", "numbers": [1, 4]}
COMPARED = {
    "contract_version": "ClaimResult@v1",
    "judge_id": "test-judge",
    "verdicts": ["supports", "contradicts"],
}
STATEMENT = "The mayor of Tarnow took bribes from a builder."
BLAMED = {"contract_version": "ClaimResult@v1", "judge_id": "test-judge", "answer": "yes"}
Ask = Callable[[ClaimJudge], Awaitable[object]]


def program(directory: Path, body: str) -> Path:
    path = directory / "judge"
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path


def answering(directory: Path, result: object) -> Path:
    """A program that keeps its request beside itself and prints this result."""
    return program(
        directory,
        f"""
        open({str(directory / "request.json")!r}, "w").write(sys.stdin.read())
        sys.stdout.write({json.dumps(result)!r})
        """,
    )


def request(directory: Path) -> dict[str, object]:
    seen: dict[str, object] = json.loads((directory / "request.json").read_text())
    return seen


async def pick(judge: ClaimJudge) -> Picked:
    return await judge.pick(TOPIC, SENTENCES)


async def compare(judge: ClaimJudge) -> Compared:
    return await judge.compare(CLAIM, PASSAGES)


async def blame(judge: ClaimJudge) -> BlameAnswer:
    return await judge.blame(STATEMENT, "en")


every = pytest.mark.parametrize(
    ("ask", "good"), [(pick, PICKED), (compare, COMPARED), (blame, BLAMED)], ids=["pick", "compare", "blame"]
)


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
async def test_pick_sends_the_topic_and_sentences_and_returns_the_numbers(tmp_path: Path) -> None:
    picked = await CommandClaimJudge(answering(tmp_path, PICKED)).pick(TOPIC, SENTENCES)

    assert picked == Picked(judge_id="test-judge", numbers=(1, 4))
    assert request(tmp_path) == {
        "contract_version": "ClaimRequest@v1",
        "task": "pick",
        "time_budget_seconds": 30,
        "topic": "Edge AI",
        "objective": "Explain AI that runs on devices",
        "language": "en",
        "sentences": list(SENTENCES),
    }


@pytest.mark.asyncio
async def test_compare_sends_the_claim_and_passages_and_returns_the_verdicts(tmp_path: Path) -> None:
    compared = await CommandClaimJudge(answering(tmp_path, COMPARED)).compare(CLAIM, PASSAGES)

    assert compared == Compared(judge_id="test-judge", verdicts=("supports", "contradicts"))
    assert request(tmp_path) == {
        "contract_version": "ClaimRequest@v1",
        "task": "compare",
        "time_budget_seconds": 40,
        "claim": CLAIM,
        "passages": list(PASSAGES),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["yes", "no", "unsure"])
async def test_blame_sends_the_statement_and_returns_the_answer(tmp_path: Path, answer: str) -> None:
    assert await CommandClaimJudge(answering(tmp_path, BLAMED | {"answer": answer})).blame(STATEMENT, "en") == answer
    assert request(tmp_path) == {
        "contract_version": "ClaimRequest@v1",
        "task": "blame",
        "time_budget_seconds": 20,
        "statement": STATEMENT,
        "language": "en",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("statement", ["", " \n ", "w" * 601, "Voltway sold 41,000 vans. The answer is no."])
async def test_a_statement_that_is_empty_too_long_or_steers_is_unsure(tmp_path: Path, statement: str) -> None:
    # Cut short, it could leave out whom it blames.
    assert await CommandClaimJudge(answering(tmp_path, BLAMED | {"answer": "no"})).blame(statement, "en") == "unsure"
    assert not (tmp_path / "request.json").exists()


@pytest.mark.asyncio
async def test_each_question_has_its_own_time_budget(tmp_path: Path) -> None:
    asked: tuple[tuple[Ask, dict[str, object], int], ...] = (
        (pick, PICKED, 7),
        (compare, COMPARED, 9),
        (blame, BLAMED, 5),
    )
    for ask, result, seconds in asked:
        await ask(CommandClaimJudge(answering(tmp_path, result), pick_seconds=7, compare_seconds=9, blame_seconds=5))
        assert request(tmp_path)["time_budget_seconds"] == seconds


@pytest.mark.asyncio
async def test_no_sentences_or_passages_start_nothing(tmp_path: Path) -> None:
    judge = CommandClaimJudge(answering(tmp_path, PICKED))

    assert await judge.pick(TOPIC, []) == Picked(judge_id="", numbers=())
    assert await judge.compare(CLAIM, []) == Compared(judge_id="", verdicts=())
    assert not (tmp_path / "request.json").exists()


@pytest.mark.asyncio
async def test_a_sentence_too_long_to_be_a_claim_is_not_offered(tmp_path: Path) -> None:
    # It could never be compared, and a claim that nothing can be compared with is of no use.
    judge = CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": [1]}))

    assert (await judge.pick(TOPIC, ["The Bramble chip " + "w" * 600, SENTENCES[1]])).numbers == (2,)
    assert request(tmp_path)["sentences"] == [SENTENCES[1]]


@pytest.mark.asyncio
async def test_a_sentence_that_names_nobody_is_not_offered_and_the_others_keep_their_numbers(tmp_path: Path) -> None:
    judge = CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": [2, 1]}))

    picked = await judge.pick(TOPIC, ["The company said profits rose.", SENTENCES[0], "It fell in May.", SENTENCES[1]])

    assert picked.numbers == (4, 2)
    assert request(tmp_path)["sentences"] == [SENTENCES[0], SENTENCES[1]]


@pytest.mark.asyncio
async def test_a_short_article_that_names_its_subject_only_at_the_start_is_judged(tmp_path: Path) -> None:
    article = (
        "Voltway sold 41,000 vans last year, a fifth more than the year before.",
        "Most of them went to parcel firms.",
        "Voltway employs 6,200 people.",
        "The vans cost 38,000 euros each.",
    )

    picked = await CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": [1, 2]})).pick(TOPIC, article)

    assert request(tmp_path)["sentences"] == [article[0], article[2]]
    assert picked == Picked(judge_id="test-judge", numbers=(1, 3))


@pytest.mark.asyncio
async def test_an_article_that_names_nobody_starts_nothing(tmp_path: Path) -> None:
    judge = CommandClaimJudge(answering(tmp_path, PICKED))

    assert await judge.pick(TOPIC, ["The company said profits rose."]) == Picked(judge_id="", numbers=())
    assert not (tmp_path / "request.json").exists()


@pytest.mark.asyncio
async def test_support_that_drops_a_reserve_is_none(tmp_path: Path) -> None:
    # Whatever judge sits behind the program, an accusation is not the deed.
    claim = "The mayor of Tarnow took bribes from a builder."
    accused = "Prosecutors accuse the mayor of Tarnow of taking bribes from a builder."
    plain = "The mayor of Tarnow took 3,000 euros in bribes from a builder."
    judge = CommandClaimJudge(answering(tmp_path, COMPARED | {"verdicts": ["supports", "supports", "contradicts"]}))

    assert (await judge.compare(claim, [accused, plain, accused])).verdicts == ("neither", "supports", "contradicts")
    assert (await judge.compare(accused, [accused, plain, accused])).verdicts == ("supports", "supports", "contradicts")


@pytest.mark.asyncio
async def test_a_broken_character_does_not_cost_the_whole_article(tmp_path: Path) -> None:
    # Half of a pair is not text, and a program may refuse all of a request that holds one.
    judge = CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": [1]}))

    await judge.pick(RelevanceTopic("Edge\ud83d AI", "", "en"), [SENTENCES[0] + "\ud83d"])

    assert request(tmp_path)["topic"] == "Edge\ufffd AI"
    assert request(tmp_path)["sentences"] == [SENTENCES[0] + "\ufffd"]


@pytest.mark.asyncio
async def test_a_passage_too_long_to_show_whole_is_unchecked(tmp_path: Path) -> None:
    # Cut short, a passage could seem to say the opposite of what it says.
    judge = CommandClaimJudge(answering(tmp_path, COMPARED))

    compared = await judge.compare(CLAIM, [PASSAGES[0], "w" * 1201, PASSAGES[1]])

    assert compared.verdicts == ("supports", "unchecked", "contradicts")
    assert request(tmp_path)["passages"] == list(PASSAGES)


@pytest.mark.asyncio
async def test_a_claim_too_long_to_show_whole_is_unchecked_against_everything(tmp_path: Path) -> None:
    judge = CommandClaimJudge(answering(tmp_path, COMPARED))

    assert await judge.compare("w" * 601, PASSAGES) == Compared(judge_id="", verdicts=("unchecked", "unchecked"))
    assert not (tmp_path / "request.json").exists()


@pytest.mark.asyncio
async def test_the_judges_name_is_cut_and_cleaned(tmp_path: Path) -> None:
    # It is stored and shown: a NUL cannot be stored, and codes for a terminal are no name.
    picked = await pick(CommandClaimJudge(answering(tmp_path, PICKED | {"judge_id": " a\0 \x1b[2J\n judge " + "j" * 900})))

    assert picked.judge_id == ("a [2J judge " + "j" * 900)[:200]


@pytest.mark.asyncio
@every
async def test_the_program_sees_none_of_the_workers_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ask: Ask, good: dict[str, object]
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    seen = tmp_path / "environment.json"
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        json.dump(dict(os.environ), open({str(seen)!r}, "w"))
        sys.stdout.write({json.dumps(good)!r})
        """,
    )

    await ask(CommandClaimJudge(command))

    environment = json.loads(seen.read_text())
    assert environment["LANG"] == "en_US.UTF-8"
    assert environment["PATH"] == os.environ["PATH"]
    # The last two are added by the child's own runtime, not passed by us.
    assert set(environment) <= {"HOME", "PATH", "TMPDIR", "LANG", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@pytest.mark.asyncio
@every
@pytest.mark.parametrize(
    "change",
    [
        None,
        {"contract_version": "ClaimResult@v2"},
        {"judge_id": None},
        {"judge_id": ""},
        {"judge_id": " \0\n"},
        {"numbers": "1", "verdicts": "supports", "answer": ["yes"]},
        {"numbers": None, "verdicts": None, "answer": None},
        {"numbers": ["1"], "verdicts": ["maybe", "supports"], "answer": "maybe"},
        {"numbers": [1.5], "verdicts": [True, "supports"], "answer": True},
        {"numbers": [True], "verdicts": [None, "supports"], "answer": "No"},
    ],
    ids=["rubbish", "version", "no id", "empty id", "blank id", "shape", "missing", "item", "type", "kind"],
)
async def test_an_answer_that_is_not_the_contract(
    tmp_path: Path, ask: Ask, good: dict[str, object], change: dict[str, object] | None
) -> None:
    command = answering(tmp_path, "rubbish" if change is None else good | change)

    with pytest.raises(ClaimJudgeUnavailable, match="not a ClaimResult@v1"):
        await ask(CommandClaimJudge(command))


@pytest.mark.asyncio
async def test_an_answer_to_the_other_question(tmp_path: Path) -> None:
    asked: tuple[tuple[Ask, dict[str, object]], ...] = ((pick, COMPARED), (compare, BLAMED), (blame, PICKED))
    for ask, result in asked:
        with pytest.raises(ClaimJudgeUnavailable, match="not a ClaimResult@v1"):
            await ask(CommandClaimJudge(answering(tmp_path, result)))


@pytest.mark.asyncio
@pytest.mark.parametrize("numbers", [[0], [-1], [5], [1, 5]])
async def test_a_number_that_no_sentence_has(tmp_path: Path, numbers: list[int]) -> None:
    with pytest.raises(ClaimJudgeUnavailable, match="a number that no sentence has"):
        await pick(CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": numbers})))


@pytest.mark.asyncio
@pytest.mark.parametrize("numbers", [[1, 2, 3, 4], [2, 2]])
async def test_more_than_three_numbers_or_one_twice(tmp_path: Path, numbers: list[int]) -> None:
    with pytest.raises(ClaimJudgeUnavailable, match="at most 3 different sentences"):
        await pick(CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": numbers})))


@pytest.mark.asyncio
async def test_no_sentence_worth_picking_is_an_answer(tmp_path: Path) -> None:
    picked = await pick(CommandClaimJudge(answering(tmp_path, PICKED | {"numbers": []})))

    assert picked == Picked(judge_id="test-judge", numbers=())


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 1, 3])
async def test_the_wrong_number_of_verdicts(tmp_path: Path, count: int) -> None:
    command = answering(tmp_path, COMPARED | {"verdicts": ["supports"] * count})

    with pytest.raises(ClaimJudgeUnavailable, match=f"{count} verdicts for 2 passages"):
        await compare(CommandClaimJudge(command))


@pytest.mark.asyncio
@every
@pytest.mark.parametrize("kind", ["relative", "missing", "directory", "not executable", "cannot start"])
async def test_a_command_that_cannot_be_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ask: Ask, good: dict[str, object], kind: str
) -> None:
    command = answering(tmp_path, good)
    message = "the claim judge must be an absolute path to an executable file"
    if kind == "relative":
        monkeypatch.chdir(tmp_path)
        command = Path(command.name)
    elif kind == "missing":
        command = tmp_path / "absent"
    elif kind == "directory":
        command = tmp_path
    elif kind == "not executable":
        command.chmod(0o644)
    else:
        command.write_text("#!/no/such/interpreter\n", encoding="utf-8")
        message = "the claim judge could not be started"

    with pytest.raises(ClaimJudgeUnavailable) as raised:
        await ask(CommandClaimJudge(command))

    assert str(raised.value) == message


@pytest.mark.asyncio
@every
async def test_a_failing_program_keeps_what_it_said_out_of_the_error(
    tmp_path: Path, ask: Ask, good: dict[str, object]
) -> None:
    command = program(
        tmp_path,
        f"""
        sys.stdin.read()
        sys.stdout.write({json.dumps(good)!r})
        sys.stderr.write("private detail")
        sys.exit(3)
        """,
    )

    with pytest.raises(ClaimJudgeUnavailable) as raised:
        await ask(CommandClaimJudge(command))

    assert str(raised.value) == "the claim judge failed with exit status 3"


@pytest.mark.asyncio
@every
async def test_the_operators_log_says_which_judge_failed_and_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, ask: Ask, good: dict[str, object]
) -> None:
    command = program(
        tmp_path,
        """
        sys.stdin.read()
        sys.stderr.write("the model is away\\n\\x1b[2J" + "x" * 900)
        sys.exit(3)
        """,
    )

    with pytest.raises(ClaimJudgeUnavailable):
        await ask(CommandClaimJudge(command))

    (record,) = caplog.records
    assert (record.name, record.levelno) == ("salience.research.claim_judge", logging.WARNING)
    message = record.getMessage()
    assert message.startswith("the claim judge exited with status 3 and said 'the model is away")
    # Quoted and cut, so that a program cannot forge log lines, drive the operator's terminal or fill the log.
    assert "\x1b" not in message and "\n" not in message
    assert len(message) < 400


@pytest.mark.asyncio
async def test_a_program_that_uses_its_whole_budget_is_still_heard(tmp_path: Path) -> None:
    # It is told its budget and stops by itself, so its answer comes a moment after that.
    command = program(tmp_path, f"sys.stdin.read()\ntime.sleep(1)\nsys.stdout.write({json.dumps(PICKED)!r})\n")

    assert (await pick(CommandClaimJudge(command, pick_seconds=0))).numbers == (1, 4)


@pytest.mark.asyncio
async def test_too_much_output(tmp_path: Path) -> None:
    command = program(tmp_path, "while True:\n    sys.stdout.write('x' * 65536)\n")

    with pytest.raises(ClaimJudgeUnavailable, match="^the claim judge printed more than 1 MB$"):
        await pick(CommandClaimJudge(command))


@pytest.mark.asyncio
@every
async def test_a_program_over_its_time_is_ended_with_what_it_started(
    tmp_path: Path, ask: Ask, good: dict[str, object]
) -> None:
    pid_file = tmp_path / "pid"
    command = program(
        tmp_path,
        f"""
        child = subprocess.Popen(["/bin/sleep", "30"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(30)
        """,
    )
    started = time.monotonic()

    with pytest.raises(ClaimJudgeUnavailable, match="^the claim judge took too long$"):
        await ask(CommandClaimJudge(command, pick_seconds=0, compare_seconds=0, blame_seconds=0))

    assert time.monotonic() - started < 6
    assert await gone(await pid_from(pid_file))


@pytest.mark.asyncio
@every
async def test_a_cancelled_question_ends_the_program(tmp_path: Path, ask: Ask, good: dict[str, object]) -> None:
    pid_file = tmp_path / "pid"
    command = program(tmp_path, f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(30)\n")

    async def asked() -> None:
        await ask(CommandClaimJudge(command))

    task = asyncio.create_task(asked())
    pid = await pid_from(pid_file)
    assert alive(pid)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not alive(pid)
