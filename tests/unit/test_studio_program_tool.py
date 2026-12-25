from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import salience
from salience.posting.places import BUILT_IN as PLACES
from salience.studio.contracts import MadeFile, Option, Plan, ShotOrder, ToolBroken
from salience.studio.program import ProgramTool, _is_the_workers
from support.studio_tools import write_program

ORDER = ShotOrder(wanted="A robot arm welds a car door", seconds=4, aspect="9:16")
OPTION = Option(settings={"clip": "weld-1"}, price_micros=0)
CARD: dict[str, Any] = {
    "tool_id": "test-shots",
    "version": "1",
    "name": "Test shots",
    "ability": "shot",
    "origin": "recorded",
    "charge": {"kind": "free"},
    "cancel": "never",
    "same_key_same_job": True,
}
WORKING = {"job_id": "job-1", "state": "working"}
SECRET = "sk-very-secret-4711"


def answering(folder: Path, answers: Mapping[str, object], *, first: str = "") -> Path:
    """A program that prints the answer named for each call, and keeps what it was asked in `asked.jsonl`."""
    return write_program(
        folder,
        f"""
        call, request = sys.argv[1], json.loads(sys.stdin.read())
        with open({str(folder / "asked.jsonl")!r}, "a") as asked:
            asked.write(json.dumps({{"call": call, "request": request, "environment": dict(os.environ)}}) + "\\n")
        """
        + first
        + f"""
        print(json.dumps(json.loads({json.dumps(json.dumps({"card": CARD, **answers}))})[call]))
        """,
    )


def asked(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (folder / "asked.jsonl").read_text().splitlines()]


async def opened(command: Path, environment: Mapping[str, str] | None = None, **times: float) -> ProgramTool:
    return await ProgramTool.open(command, environment=environment or {}, **times)


@pytest.fixture
def out(tmp_path: Path) -> Path:
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


# --- The six calls


@pytest.mark.asyncio
async def test_each_call_sends_only_what_it_has_and_returns_the_contracts_answer(tmp_path: Path, out: Path) -> None:
    clip = out / "clip.mp4"
    clip.write_bytes(b"moving picture")
    option = {"settings": {"clip": "weld-1"}, "price_micros": 0}
    command = answering(
        tmp_path,
        {
            "check": {"why_not": None},
            "plan": {"options": [option]},
            "start": WORKING,
            "look": {"job_id": "job-1", "state": "done", "files": [{"path": str(clip), "media_type": "video/mp4"}]},
            "cancel": {"result": "too_late"},
        },
    )
    tool = await opened(command)

    assert tool.card.tool_id == "test-shots"
    assert await tool.check() is None
    assert await tool.plan(ORDER, out) == Plan(options=(OPTION,))
    assert (await tool.start(ORDER, OPTION, "key-1", out)).state == "working"
    assert (await tool.look("job-1", out)).files == (MadeFile(path=clip, media_type="video/mp4"),)
    assert (await tool.cancel("job-1")).result == "too_late"
    await tool.aclose()

    order, plain_option = ORDER.model_dump(mode="json"), OPTION.model_dump(mode="json")
    version = {"contract_version": "ToolCall@v1"}
    assert [entry["call"] for entry in asked(tmp_path)] == ["card", "check", "plan", "start", "look", "cancel"]
    assert [entry["request"] for entry in asked(tmp_path)] == [
        {**version, "call": "card"},
        {**version, "call": "check"},
        {**version, "call": "plan", "order": order, "out_dir": str(out)},
        {**version, "call": "start", "order": order, "option": plain_option, "key": "key-1", "out_dir": str(out)},
        {**version, "call": "look", "job_id": "job-1", "out_dir": str(out)},
        {**version, "call": "cancel", "job_id": "job-1"},
    ]


@pytest.mark.asyncio
async def test_a_tool_that_cannot_work_now_says_why(tmp_path: Path) -> None:
    tool = await opened(answering(tmp_path, {"check": {"why_not": "The model is still being installed."}}))

    assert await tool.check() == "The model is still being installed."


@pytest.mark.asyncio
async def test_a_card_that_changes_is_read_once(tmp_path: Path) -> None:
    command = write_program(
        tmp_path, f"print(json.dumps({{**{CARD!r}, 'version': str(time.time_ns())}}))"
    )

    tool = await opened(command)

    assert tool.card == tool.card
    assert tool.card != (await opened(command)).card


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "card", [{**CARD, "tool_id": "Not An Id"}, {**CARD, "charge": {"kind": "per_second"}}, {**CARD, "free": True}, []]
)
async def test_a_card_that_is_not_the_contract_stops_the_tool_being_opened(tmp_path: Path, card: object) -> None:
    with pytest.raises(ToolBroken, match="^The program tool gave an answer that could not be understood.$"):
        await opened(answering(tmp_path, {"card": card}))


# --- Secrets


@pytest.mark.asyncio
async def test_a_program_gets_only_the_secrets_its_card_names(tmp_path: Path) -> None:
    card = {**CARD, "secrets": ["MAKER_KEY"]}
    command = answering(tmp_path, {"card": card, "check": {"why_not": None}})

    tool = await opened(command, {"MAKER_KEY": SECRET, "OTHER_KEY": "other", "DATABASE_URL": "postgresql://x"})
    await tool.check()

    for_card, for_check = (entry["environment"] for entry in asked(tmp_path))
    assert "MAKER_KEY" not in for_card
    assert for_check["MAKER_KEY"] == SECRET
    assert not {"OTHER_KEY", "DATABASE_URL"} & (set(for_card) | set(for_check))


def test_no_tool_can_ask_for_the_keys_of_a_posting_place() -> None:
    """With those it could post. A place that is added later is held against this too."""
    names = {name for place in PLACES.values() for name in place({}).card.secrets}
    assert {"YOUTUBE_REFRESH_TOKEN", "MASTODON_TOKEN"} <= names
    assert [name for name in sorted(names) if not _is_the_workers(name, {})] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["DATABASE_URL", "BASE_NOTIFY_WEBHOOK_URL", "SOME_MODEL_KEY"])
async def test_a_card_cannot_ask_for_the_workers_own_settings(tmp_path: Path, name: str) -> None:
    command = answering(tmp_path, {"card": {**CARD, "secrets": ["MAKER_KEY", name]}})
    # The worker names the variables that hold its own secrets in this way.
    environment = {"MAKER_KEY": SECRET, name: "the worker's own", "MODEL_SECRET_REF": "env://SOME_MODEL_KEY"}

    with pytest.raises(ToolBroken, match=f"^The program tool asks for {name}, which is not for tools.$"):
        await opened(command, environment)


def test_every_setting_the_worker_reads_is_kept_from_tools() -> None:
    source = Path(salience.__file__).parent
    read = set(re.findall(r'"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)"', (source / "config.py").read_text(encoding="utf-8")))
    for path in source.rglob("*.py"):
        if "studio" not in path.parts:
            read |= set(re.findall(r"environ(?:\.get\(|\[)\s*[\"']([A-Z0-9_]+)", path.read_text(encoding="utf-8")))

    assert {"DATABASE_URL", "CLAIM_JUDGE_COMMAND", "BASE_NOTIFY_WEBHOOK_URL"} <= read
    assert [name for name in sorted(read) if not _is_the_workers(name, {})] == []
    assert not any(_is_the_workers(name, {}) for name in ("ELEVENLABS_API_KEY", "HIGGSFIELD_KEY_ID", "MAKER_KEY"))


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", [{}, {"MAKER_KEY": ""}])
async def test_a_missing_secret_is_said_without_running_the_program(
    tmp_path: Path, environment: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    tool = await opened(answering(tmp_path, {"card": {**CARD, "secrets": ["MAKER_KEY"]}}), environment)

    assert await tool.check() == "There is no key for Test shots."
    # The setting's name is for the operator, not for a person reading why a tool was passed over.
    assert "MAKER_KEY" in caplog.text
    assert [entry["call"] for entry in asked(tmp_path)] == ["card"]


@pytest.mark.asyncio
async def test_an_answer_that_holds_a_secret_is_not_used(tmp_path: Path, out: Path) -> None:
    secret = 'sk-"quoted"-4711'
    command = answering(
        tmp_path,
        {
            "card": {**CARD, "secrets": ["MAKER_KEY"]},
            "start": {"job_id": "job-1", "state": "working", "answer": {"url": f"https://maker.example/{secret}"}},
        },
    )
    tool = await opened(command, {"MAKER_KEY": secret})

    with pytest.raises(ToolBroken) as raised:
        await tool.start(ORDER, OPTION, "key-1", out)

    assert str(raised.value) == "Test shots put one of its keys in an answer, so the answer was not used."
    assert raised.value.may_have_started


@pytest.mark.asyncio
async def test_what_a_failing_program_said_goes_to_the_log_without_its_secrets(
    tmp_path: Path, out: Path, caplog: pytest.LogCaptureFixture
) -> None:
    command = answering(
        tmp_path,
        {"card": {**CARD, "secrets": ["MAKER_KEY"]}},
        first="""
        if call == "plan":
            sys.stderr.write("refused key " + os.environ["MAKER_KEY"] + "\\x1b[2J\\n")
            sys.exit(1)
        """,
    )
    tool = await opened(command, {"MAKER_KEY": SECRET})

    with pytest.raises(ToolBroken) as raised:
        await tool.plan(ORDER, out)

    assert str(raised.value) == "Test shots stopped with an error."
    assert "refused key" in caplog.text and "test-shots" in caplog.text
    assert SECRET not in caplog.text
    # Quoted, so that a program cannot forge log lines or drive the operator's terminal.
    assert "\x1b" not in caplog.text


@pytest.mark.asyncio
async def test_a_secret_cut_off_by_the_limit_on_what_is_kept_stays_hidden(
    tmp_path: Path, out: Path, caplog: pytest.LogCaptureFixture
) -> None:
    long_secret = "k" + "0123456789" * 30
    command = answering(
        tmp_path,
        {"card": {**CARD, "secrets": ["MAKER_KEY"]}},
        first="""
        if call == "plan":
            sys.stderr.write((os.environ["MAKER_KEY"] + " ") * 50)
            sys.exit(1)
        """,
    )
    tool = await opened(command, {"MAKER_KEY": long_secret})

    with pytest.raises(ToolBroken):
        await tool.plan(ORDER, out)

    assert "k0123" not in caplog.text


# --- Answers that cannot be trusted


def job(*paths: Path | str, media_type: str = "video/mp4", state: str = "done") -> dict[str, object]:
    return {
        "job_id": "job-1",
        "state": state,
        "files": [{"path": str(path), "media_type": media_type} for path in paths],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["elsewhere", "dots", "link", "linked folder", "relative", "the folder's neighbour"])
async def test_a_file_outside_the_tools_folder_is_refused(tmp_path: Path, out: Path, kind: str) -> None:
    outside = tmp_path / "out-other"
    outside.mkdir()
    secret_file = outside / "private.mp4"
    secret_file.write_bytes(b"private")
    (out / "link.mp4").symlink_to(secret_file)
    (out / "folder").symlink_to(outside)
    names: dict[str, Path | str] = {
        "elsewhere": secret_file,
        "dots": f"{out}/../out-other/private.mp4",
        "link": out / "link.mp4",
        "linked folder": out / "folder" / "private.mp4",
        "relative": "clip.mp4",
        "the folder's neighbour": f"{out}-other/private.mp4",
    }
    named = names[kind]
    preview = {"settings": {}, "price_micros": 0, "previews": [str(named)]}
    tool = await opened(answering(tmp_path, {"look": job(named), "start": job(named), "plan": {"options": [preview]}}))
    sentence = "^Test shots named a file that is not in its own folder.$"

    with pytest.raises(ToolBroken, match=sentence) as from_look:
        await tool.look("job-1", out)
    with pytest.raises(ToolBroken, match=sentence) as from_start:
        await tool.start(ORDER, OPTION, "key-1", out)
    with pytest.raises(ToolBroken, match=sentence):
        await tool.plan(ORDER, out)
    assert (from_look.value.may_have_started, from_start.value.may_have_started) == (False, True)


@pytest.mark.asyncio
async def test_a_file_named_by_another_way_to_the_same_folder_is_accepted(tmp_path: Path, out: Path) -> None:
    (out / "clip.mp4").write_bytes(b"moving picture")
    (out / "best.mp4").symlink_to("clip.mp4")
    other_way = tmp_path / "other-way"
    other_way.symlink_to(out)
    tool = await opened(answering(tmp_path, {"look": job(out.resolve() / "clip.mp4", out / "best.mp4")}))

    done = await tool.look("job-1", other_way)

    # The files are named by the folder the studio gave, and by what is really there.
    assert [file.path for file in done.files] == [other_way / "clip.mp4", other_way / "clip.mp4"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["missing", "empty", "folder", "pipe", "broken link"])
async def test_a_finished_job_without_its_file_is_not_finished(tmp_path: Path, out: Path, kind: str) -> None:
    path = out / "clip.mp4"
    if kind == "empty":
        path.touch()
    elif kind == "folder":
        path.mkdir()
    elif kind == "pipe":
        os.mkfifo(path)
    elif kind == "broken link":
        path.symlink_to(out / "nothing.mp4")
    tool = await opened(answering(tmp_path, {"look": job(path)}))

    with pytest.raises(ToolBroken, match="^Test shots named a file that is missing or empty.$"):
        await tool.look("job-1", out)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "printed",
    [
        "not json",
        "",
        "[" * 100_000,
        '{"options": [], "why_not": "No."} and more',
        '{"options": [{"settings": {}, "price_micros": NaN}]}',
        '{"options": [{"settings": {"strength": 1e999}, "price_micros": 0}]}',
        '{"options": [{"settings": {"strength": NaN}, "price_micros": 0}]}',
        '{"options": [{"settings": {"name": "a\\u0000b"}, "price_micros": 0}]}',
        '{"options": [{"settings": {"name": "\\ud800"}, "price_micros": 0}]}',
        '{"options": [{"settings": {}, "price_micros": 99999999999999999999}]}',
        '{"options": [{"settings": {}, "price_micros": -1}]}',
        '{"options": [{"settings": {}, "price_micros": 0}], "why_not": "No."}',
        '{"options": []}',
        '{"why_not": "\\u0007"}',
        '{"why_not": "No.", "extra": 1}',
        '{"why_not": ["No."]}',
        "[]",
    ],
)
async def test_an_answer_that_is_not_the_contract(tmp_path: Path, out: Path, printed: str) -> None:
    command = answering(
        tmp_path, {}, first=f"if call == 'plan':\n            print({printed!r})\n            sys.exit()\n"
    )
    tool = await opened(command)

    with pytest.raises(ToolBroken, match="^Test shots gave an answer that could not be understood.$") as raised:
        await tool.plan(ORDER, out)

    assert not raised.value.may_have_started


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        {"job_id": "another", "state": "working"},
        {"job_id": "", "state": "working"},
        {"job_id": "job-1", "state": "failed"},
        {"job_id": "job-1", "state": "done"},
        {"job_id": "job-1", "state": "working", "files": [{"path": "/x", "media_type": "video/mp4\r\nX: y"}]},
    ],
    ids=["another job", "no id", "no reason", "nothing made", "media type"],
)
async def test_a_job_that_is_not_the_contract(tmp_path: Path, out: Path, answer: dict[str, object]) -> None:
    tool = await opened(answering(tmp_path, {"look": answer}))

    with pytest.raises(ToolBroken, match="could not be understood"):
        await tool.look("job-1", out)


@pytest.mark.asyncio
async def test_a_started_job_needs_an_id_to_be_looked_at(tmp_path: Path, out: Path) -> None:
    tool = await opened(answering(tmp_path, {"start": {"job_id": "", "state": "working"}}))

    with pytest.raises(ToolBroken) as raised:
        await tool.start(ORDER, OPTION, "key-1", out)

    assert raised.value.may_have_started


@pytest.mark.asyncio
async def test_what_a_person_reads_is_cleaned_and_cut_and_nothing_else_is(tmp_path: Path, out: Path) -> None:
    source = {
        "item": "File:Weld\t1.webm",
        "page_url": "https://footage.example/weld\x1b?" + "p" * 900,
        "title": "Weld\x1b[2Jing \u202egnidlew",
        "author": "A. Person\r\nLicence: none",
        "licence": "cc0",
        "warnings": ["Shows\x07 a face."],
        "read_at": datetime(2026, 12, 23, tzinfo=UTC).isoformat(),
    }
    option = {
        "settings": {"note": "kept\nas it is"},
        "price_micros": 0,
        "differs": ["It is  slower.\n\x00", "d" * 900],
        "source": source,
    }
    tool = await opened(answering(tmp_path, {"plan": {"options": [option]}, "check": {"why_not": "Busy.\nReally."}}))

    (planned,) = (await tool.plan(ORDER, out)).options

    assert planned.differs[0] == "It is slower."
    assert len(planned.differs[1]) == 400 and planned.differs[1].endswith("d…")
    assert planned.source is not None
    # An address is never cut, since a part of it leads nowhere.
    assert planned.source.page_url == "https://footage.example/weld?" + "p" * 900
    assert planned.source.title == "Weld[2Jing gnidlew"
    assert planned.source.author == "A. Person Licence: none"
    assert planned.source.warnings == ("Shows a face.",)
    assert planned.source.item == "File:Weld\t1.webm"
    assert planned.settings == {"note": "kept\nas it is"}
    assert await tool.check() == "Busy. Really."


@pytest.mark.asyncio
async def test_the_log_says_what_was_wrong_with_an_answer_but_not_what_it_held(
    tmp_path: Path, out: Path, caplog: pytest.LogCaptureFixture
) -> None:
    answer = {"options": [{"settings": {}, "price_micros": "private words"}]}
    tool = await opened(answering(tmp_path, {"plan": answer}))

    with pytest.raises(ToolBroken):
        await tool.plan(ORDER, out)

    assert "options.0.price_micros" in caplog.text
    assert "private words" not in caplog.text


# --- Programs that do not answer


@pytest.mark.asyncio
async def test_only_a_start_that_got_no_answer_may_have_started(tmp_path: Path, out: Path) -> None:
    command = answering(tmp_path, {}, first="if call != 'card': time.sleep(30)")
    tool = await opened(command, plan_seconds=1, start_seconds=1)
    began = time.monotonic()

    with pytest.raises(ToolBroken, match="^Test shots took too long to answer.$") as from_plan:
        await tool.plan(ORDER, out)
    with pytest.raises(ToolBroken, match="^Test shots took too long to answer.$") as from_start:
        await tool.start(ORDER, OPTION, "key-1", out)
    with pytest.raises(ToolBroken) as from_look:
        await tool.look("job-1", out)

    assert from_plan.value.may_have_started is False
    assert from_start.value.may_have_started is True
    assert from_look.value.may_have_started is False
    assert time.monotonic() - began < 10


@pytest.mark.asyncio
async def test_a_start_that_ends_with_an_error_may_have_started(tmp_path: Path, out: Path) -> None:
    tool = await opened(answering(tmp_path, {}, first="if call == 'start': sys.exit(1)"))

    with pytest.raises(ToolBroken) as raised:
        await tool.start(ORDER, OPTION, "key-1", out)

    assert raised.value.may_have_started is True


@pytest.mark.asyncio
async def test_a_program_that_is_gone_cannot_have_started_anything(tmp_path: Path, out: Path) -> None:
    command = answering(tmp_path, {})
    tool = await opened(command)
    command.unlink()

    with pytest.raises(ToolBroken, match="^Test shots could not be run.$") as raised:
        await tool.start(ORDER, OPTION, "key-1", out)

    assert raised.value.may_have_started is False


@pytest.mark.asyncio
async def test_a_flood_of_output_is_cut_off(tmp_path: Path, out: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    tool = await opened(answering(tmp_path, {}, first="if call == 'plan':\n            while True: print('x' * 65536)"))

    with pytest.raises(ToolBroken, match="^Test shots gave far too long an answer.$"):
        await tool.plan(ORDER, out)


@pytest.mark.asyncio
async def test_a_short_answer_has_a_lower_limit_than_a_plan(tmp_path: Path, out: Path) -> None:
    words = "w" * 100_000
    option = {"settings": {"prompt": words}, "price_micros": 0}
    tool = await opened(answering(tmp_path, {"check": {"why_not": words}, "plan": {"options": [option]}}))

    assert (await tool.plan(ORDER, out)).options[0].settings == {"prompt": words}
    with pytest.raises(ToolBroken, match="far too long an answer"):
        await tool.check()


@pytest.mark.asyncio
async def test_starting_and_looking_have_longer_than_planning(tmp_path: Path, out: Path) -> None:
    command = answering(tmp_path, {"start": WORKING, "look": WORKING}, first="if call != 'card': time.sleep(1.5)")
    tool = await opened(command, plan_seconds=1, start_seconds=20)

    with pytest.raises(ToolBroken, match="took too long to answer"):
        await tool.plan(ORDER, out)
    assert (await tool.start(ORDER, OPTION, "key-1", out)).state == "working"
    assert (await tool.look("job-1", out)).state == "working"
