from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType

import pytest

from salience.studio.contracts import Tool, ToolBroken
from salience.studio.toolbox import Toolbox, load_toolbox
from support.studio_tools import ScriptedTool, write_program


def program(folder: Path, tool_id: str) -> Path:
    card = ScriptedTool(tool_id).card.model_copy(update={"secrets": ("MAKER_KEY",)})
    return write_program(folder, f"print({card.model_dump_json()!r})", name=tool_id)


@pytest.fixture
def built_in(monkeypatch: pytest.MonkeyPatch) -> list[tuple[ScriptedTool, Mapping[str, str]]]:
    """Two built-in tools, and what was made of them."""
    made: list[tuple[ScriptedTool, Mapping[str, str]]] = []

    def maker(tool_id: str) -> Callable[[Mapping[str, str]], Tool]:
        def make(environment: Mapping[str, str]) -> Tool:
            made.append((ScriptedTool(tool_id), environment))
            return made[-1][0]

        return make

    module = ModuleType("salience.studio.tools")
    module.BUILT_IN = {"footage": maker("footage"), "music": maker("music")}  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "salience.studio.tools", module)
    return made


def test_finds_a_tool_by_its_id_and_all_with_one_ability_in_order() -> None:
    first, voice, second = ScriptedTool("one"), ScriptedTool("voice", ability="voice"), ScriptedTool("two")
    toolbox = Toolbox([first, voice, second])

    assert toolbox.get("voice") is voice
    assert toolbox.with_ability("shot") == (first, second)
    assert toolbox.with_ability("music") == ()
    with pytest.raises(KeyError):
        toolbox.get("three")


def test_two_tools_with_one_id_are_refused() -> None:
    with pytest.raises(ValueError, match="two tools are called one"):
        Toolbox([ScriptedTool("one"), ScriptedTool("one", ability="voice")])


@pytest.mark.asyncio
async def test_closing_closes_every_tool_even_when_one_fails() -> None:
    class Stuck(ScriptedTool):
        async def aclose(self) -> None:
            raise OSError("private address")

    tools = [ScriptedTool("one"), Stuck("two"), ScriptedTool("three")]

    await Toolbox(tools).aclose()

    assert [tool.closed for tool in tools] == [True, False, True]


@pytest.mark.asyncio
async def test_loads_programs_by_path_and_built_in_tools_by_name_in_the_order_given(
    tmp_path: Path, built_in: list[tuple[ScriptedTool, Mapping[str, str]]]
) -> None:
    environment = {"MAKER_KEY": "k"}

    toolbox = await load_toolbox(["music", str(program(tmp_path, "from-disk")), "footage"], environment)

    assert [tool.card.tool_id for tool in toolbox.with_ability("shot")] == ["music", "from-disk", "footage"]
    assert [given for _, given in built_in] == [environment, environment]
    # The program was given the secret that its card names, so nothing is missing.
    assert json.dumps(toolbox.get("from-disk").card.secrets) == '["MAKER_KEY"]'
    await toolbox.aclose()


@pytest.mark.asyncio
async def test_no_tools_and_no_built_in_module_is_an_empty_toolbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "salience.studio.tools", None)

    assert (await load_toolbox([], {})).with_ability("shot") == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["unheard-of", "tools/footage", "", "footage "])
async def test_an_entry_that_is_neither_is_refused(
    entry: str, built_in: list[tuple[ScriptedTool, Mapping[str, str]]]
) -> None:
    with pytest.raises(ValueError, match="neither a built-in tool nor the full path of a program") as raised:
        await load_toolbox(["music", entry], {})

    assert "footage, music" in str(raised.value)
    assert [tool.closed for tool, _ in built_in] == [True]


@pytest.mark.asyncio
async def test_a_program_that_gives_no_card_stops_the_loading_and_closes_the_others(
    tmp_path: Path, built_in: list[tuple[ScriptedTool, Mapping[str, str]]]
) -> None:
    broken = write_program(tmp_path, "sys.exit(1)", name="broken-tool")

    with pytest.raises(ToolBroken, match="broken-tool stopped with an error"):
        await load_toolbox(["footage", str(broken)], {})

    assert [tool.closed for tool, _ in built_in] == [True]


@pytest.mark.asyncio
async def test_one_tool_listed_twice_is_refused_and_closed(
    built_in: list[tuple[ScriptedTool, Mapping[str, str]]],
) -> None:
    with pytest.raises(ValueError, match="two tools are called music"):
        await load_toolbox(["music", "music"], {})

    assert [tool.closed for tool, _ in built_in] == [True, True]


@pytest.mark.asyncio
async def test_a_fault_inside_the_built_in_tools_is_not_taken_for_their_absence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "tools.py").write_text("import a_package_that_is_not_there\n", encoding="utf-8")
    monkeypatch.delitem(sys.modules, "salience.studio.tools", raising=False)
    monkeypatch.setattr("salience.studio.__path__", [str(tmp_path)])

    with pytest.raises(ModuleNotFoundError, match="a_package_that_is_not_there"):
        await load_toolbox([], {})
