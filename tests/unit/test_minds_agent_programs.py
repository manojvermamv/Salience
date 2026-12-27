"""Agent programs that answer where no model is chosen: claude, codex, agy and opencode, each run once for a question."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from salience import cli
from salience.minds import agent_programs
from salience.minds.agent_programs import PROGRAMS, ProgramAway
from salience.minds.connections import Connections, NotConnected
from salience.minds.mind import Mind, MindAway, NoAnswer

PNG = b"\x89PNG\r\n\x1a\nrest"
SHAPE = {"type": "object", "properties": {"says": {"type": "string"}}, "required": ["says"], "additionalProperties": False}

# What each stand-in does once it has written down how it was called.
CLAUDE = 'print(json.dumps({"type": "system"})); print(json.dumps({"type": "result", "is_error": False, "structured_output": {"says": "from claude"}}))'
CODEX = 'Path(args[args.index("-o") + 1]).write_text(json.dumps({"says": "from codex"}))'
AGY = 'print(json.dumps({"status": "SUCCESS", "response": "x", "structured_output": {"says": "from agy"}}))'
OPENCODE = (
    'print(json.dumps({"type": "step_start"})); '
    'print(json.dumps({"type": "text", "part": {"type": "text", "text": "Here it is: {\\"says\\": \\"from opencode\\"} Done."}}))'
)
FAILS = "sys.exit(1)"


class Hello(BaseModel):
    says: str


def program(folder: Path, name: str, does: str) -> Path:
    """A stand-in for an agent program. It writes its arguments, its input and its environment beside itself."""
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "args, typed = sys.argv[1:], sys.stdin.read()\n"
        'Path(__file__ + ".seen").write_text(json.dumps({"args": args, "typed": typed, "cwd": os.getcwd(), "env": dict(os.environ)}))\n'
        f"{does}\n"
    )
    path.chmod(0o755)
    return path


def seen(path: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(Path(f"{path}.seen").read_text())
    return found


async def asked(name: str, environment: dict[str, str], *, pictures: list[bytes] | None = None, seconds: float = 20) -> str:
    return await agent_programs.ask(name, "Be kind.", "Greet me.", SHAPE, pictures or [], seconds, environment)


# --- Each program, as it is called


@pytest.mark.asyncio
async def test_claude_is_asked_without_tools_and_shown_the_pictures(tmp_path: Path) -> None:
    path = program(tmp_path / "bin", "claude", CLAUDE)
    assert json.loads(await asked("claude", {"PATH": str(tmp_path / "bin")}, pictures=[PNG])) == {"says": "from claude"}
    args, typed = seen(path)["args"], json.loads(seen(path)["typed"])
    assert args[args.index("--tools") + 1] == "" and "--strict-mcp-config" in args and "-p" in args
    assert args[args.index("--system-prompt") + 1] == "Be kind." and json.loads(args[args.index("--json-schema") + 1]) == SHAPE
    picture, words = typed["message"]["content"]
    assert picture["source"]["media_type"] == "image/png" and words == {"type": "text", "text": "Greet me."}


@pytest.mark.asyncio
async def test_codex_may_only_read_and_writes_its_answer_into_a_file(tmp_path: Path) -> None:
    path = program(tmp_path / "bin", "codex", CODEX)
    assert json.loads(await asked("codex", {"PATH": str(tmp_path / "bin")}, pictures=[PNG])) == {"says": "from codex"}
    args = seen(path)["args"]
    assert args[0] == "exec" and args[args.index("--sandbox") + 1] == "read-only" and "-i" in args
    assert "Be kind." in seen(path)["typed"] and "Greet me." in seen(path)["typed"]


@pytest.mark.asyncio
async def test_agy_and_opencode_answer_too(tmp_path: Path) -> None:
    agy, opencode = program(tmp_path / "bin", "agy", AGY), program(tmp_path / "bin", "opencode", OPENCODE)
    environment = {"PATH": str(tmp_path / "bin")}
    assert json.loads(await asked("agy", environment)) == {"says": "from agy"}
    assert json.loads(await asked("opencode", environment)) == {"says": "from opencode"}  # the JSON among other words
    assert "--sandbox" in seen(agy)["args"] and "Greet me." in " ".join(seen(agy)["args"])
    said = seen(opencode)["args"]
    assert said[:2] == ["run", "--format"] and "Greet me." in said[-1] and '"says"' in said[-1]  # the shape in words


@pytest.mark.asyncio
async def test_a_program_works_in_an_empty_folder_and_is_told_no_secrets(tmp_path: Path) -> None:
    path = program(tmp_path / "bin", "claude", CLAUDE)
    environment = {"PATH": str(tmp_path / "bin"), "HOME": str(tmp_path), "DATABASE_URL": "secret", "CONTROL_PLANE_TOKEN": "t"}
    await asked("claude", environment)
    told = seen(path)
    assert told["env"]["HOME"] == str(tmp_path) and not {"DATABASE_URL", "CONTROL_PLANE_TOKEN"} & set(told["env"])
    assert Path(told["cwd"]) != Path.cwd() and not Path(told["cwd"]).exists()  # of its own, and gone afterwards


@pytest.mark.asyncio
async def test_a_program_that_fails_or_is_slow_or_is_not_there_is_away(tmp_path: Path) -> None:
    program(tmp_path / "bin", "claude", FAILS)
    program(tmp_path / "bin", "codex", "time.sleep(30)")
    environment = {"PATH": str(tmp_path / "bin")}
    with pytest.raises(ProgramAway, match="claude did not answer.*sign"):
        await asked("claude", environment)
    with pytest.raises(ProgramAway, match="codex did not answer in time"):
        await asked("codex", environment, seconds=0.5)
    with pytest.raises(ProgramAway, match="agy is not installed"):
        await asked("agy", environment)
    with pytest.raises(ProgramAway, match="No agent program is called nobody"):
        await asked("nobody", environment)


def test_programs_are_found_on_the_path_and_where_they_install_themselves(tmp_path: Path) -> None:
    program(tmp_path / ".local", "x", "")
    program(tmp_path / ".local" / "bin", "agy", AGY)
    program(tmp_path / "bin", "codex", CODEX)
    assert agent_programs.found({}) == []  # nothing of this computer is taken without being told
    assert agent_programs.found({"PATH": str(tmp_path / "bin"), "HOME": str(tmp_path)}) == ["codex", "agy"]
    assert list(PROGRAMS) == ["claude", "codex", "agy", "opencode"]


# --- The order: a chosen model, else the first agent program that answers


def connections_with(tmp_path: Path, **programs: str) -> Connections:
    for name, does in programs.items():
        program(tmp_path / "bin", name, does)
    return Connections(tmp_path / "connections", {"PATH": str(tmp_path / "bin")})


@pytest.mark.asyncio
async def test_without_a_model_the_first_program_that_answers_is_the_brain(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, claude=FAILS, opencode=OPENCODE)
    mind = Mind(connections)
    assert mind.name("writer") == "cli/claude" and mind.obstacle("writer") is None
    answer = await mind.ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)
    assert answer.says == "from opencode" and connections.spent_today() == 0
    assert mind.name("writer") == "cli/opencode"  # claude is left alone for a while
    assert connections.model_for("checks") == "cli/opencode"


@pytest.mark.asyncio
async def test_when_no_program_answers_the_last_reason_is_told(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, claude=FAILS, codex=FAILS)
    with pytest.raises(MindAway, match="codex did not answer"):
        await Mind(connections).ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)
    with pytest.raises(NotConnected, match="No model is connected"):
        Mind(connections).name("writer")
    assert connections.model_for("writer") is None


@pytest.mark.asyncio
async def test_a_chosen_model_comes_before_every_program(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, claude=CLAUDE)
    connections.change(model="agent/me")
    assert connections.model_for("writer") == "agent/me"
    with pytest.raises(MindAway, match="No agent is there"):
        await Mind(connections).ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)


@pytest.mark.asyncio
async def test_a_program_that_the_owner_chose_is_the_only_one_asked(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, claude=FAILS, opencode=OPENCODE)
    connections.change(model="cli/claude")
    with pytest.raises(MindAway, match="claude did not answer"):
        await Mind(connections).ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)
    assert connections.model_for("writer") == "cli/claude"  # and it does not rest
    connections.change(model="cli/opencode")
    assert (await Mind(connections).ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)).says == "from opencode"


@pytest.mark.asyncio
async def test_the_owner_sets_the_order_and_can_turn_the_programs_off(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, claude=CLAUDE, opencode=OPENCODE)
    connections.change(agents=("opencode", "claude"))
    assert (await Mind(connections).ask("writer", "Be kind.", "Greet me.", Hello, seconds=20)).says == "from opencode"
    connections.change(agents=())
    assert connections.model_for("writer") is None
    with pytest.raises(Exception, match="agents"):
        connections.change(agents=("nobody",))


@pytest.mark.asyncio
async def test_pictures_go_to_a_program_that_sees(tmp_path: Path) -> None:
    connections = connections_with(tmp_path, agy=AGY, claude=CLAUDE)
    connections.change(agents=("agy", "claude"))
    mind = Mind(connections)
    assert (await mind.ask("eye", "Look.", "What is it?", Hello, pictures=[PNG], seconds=20)).says == "from claude"
    assert mind.name("eye") == "cli/agy"  # it did not fail, so it does not rest
    connections.change(agents=("agy",))
    with pytest.raises(NoAnswer, match="cannot look at pictures"):
        await mind.ask("eye", "Look.", "What is it?", Hello, pictures=[PNG], seconds=20)


# --- The commands


def run(capsys: pytest.CaptureFixture[str], *words: str) -> Any:
    cli.main(["model", *words])
    return json.loads(capsys.readouterr().out)


def test_the_owner_sees_and_changes_which_programs_stand_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    program(tmp_path / "bin", "codex", CODEX)
    program(tmp_path / "bin", "opencode", OPENCODE)
    monkeypatch.setenv("MODEL_CONNECTIONS_DIR", str(tmp_path / "connections"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("HOME", str(tmp_path))
    status = run(capsys, "status")
    assert status["work"]["writer"] == "cli/codex"
    assert status["agents"] == {"order": ["claude", "codex", "agy", "opencode"], "installed": ["codex", "opencode"]}
    assert run(capsys, "agents", "opencode", "codex")["work"]["writer"] == "cli/opencode"
    assert run(capsys, "test")["says"] == "from opencode"
    assert run(capsys, "use", "cli/codex")["work"]["eye"] == "cli/codex"
    assert run(capsys, "use", "none")["work"]["eye"] == "cli/opencode"
    assert run(capsys, "agents", "none")["work"]["writer"].startswith("none")
    for wrong in (["use", "cli/nobody"], ["agents", "nobody"]):
        with pytest.raises(SystemExit):
            cli.main(["model", *wrong])
    assert "claude, codex, agy" in capsys.readouterr().err
