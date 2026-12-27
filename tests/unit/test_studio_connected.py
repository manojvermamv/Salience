"""The writer and the eye that are the connected model."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from salience.minds.connections import Connections, Price
from salience.minds.mind import MindAway, NoAnswer
from salience.studio.contracts import EyeAnswer, EyeOrder, Job, PictureFile, WriterOrder
from salience.studio.eyes import MOVES
from salience.studio.for_the_ear import LONGEST_BREATH, LONGEST_HOOK
from salience.studio.tools import BUILT_IN
from salience.studio.tools.connected import ConnectedEye, ConnectedWriter
from support.studio_clips import moving, needs_ffmpeg
from support.tool_contract import ToolCases, check_tool

SCRIPT = {
    "topic": "Bees", "objective": "Show how bees work.", "audience": "", "actions": ["A bee on a flower"], "seconds": 10,
    "claims": [{"claim_id": "c1", "text": "A honey bee visits about 100 flowers on one trip."}],
}  # fmt: skip
GOOD = {
    "headline": "How far a bee flies", "lines": [{"text": "A honey bee visits about 100 flowers on one trip.", "claims": [1], "shot": 1}],
    "shots": [{"action": 1, "wanted": "A bee on a flower", "search": ["bee flower"]}],
}  # fmt: skip


class StandInMind:
    """Answers with what it is told to, and keeps what it was asked."""

    def __init__(self, *answers: dict[str, Any] | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, str, int]] = []
        self.told: list[str] = []

    def name(self, role: str) -> str:
        return "acme/big"

    async def ask(
        self, role: str, instructions: str, question: str, shape: type[BaseModel], *, pictures: Sequence[bytes] = (),
        seconds: float = 90,
    ) -> Any:  # fmt: skip
        self.asked.append((role, question, len(pictures)))
        self.told.append(instructions)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return shape.model_validate(answer)


def order(task: str = "script", given: dict[str, Any] = SCRIPT) -> WriterOrder:
    return WriterOrder(task=task, given=given, language="en")


async def made(tool: Any, of: Any, folder: Path, key: str = "one") -> Job:
    plan = await tool.plan(of, folder)
    assert plan.options, plan.why_not
    job: Job = await tool.start(of, plan.options[0], key, folder)
    return job


def picture(folder: Path, name: str) -> PictureFile:
    path = folder / name
    path.write_bytes(name.encode())
    return PictureFile(path=path, sha256=sha256(name.encode()).hexdigest())


def seen(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "number": number, "shows": "a bee", "matches": "yes", "harm": "none", "focus_from_left": 0.5, "focus_from_top": 0.4,
        "same": "not_asked", "made": "filmed",
    } | changes  # fmt: skip


@pytest.mark.asyncio
@pytest.mark.parametrize("ability", ["writer", "eye"])
async def test_they_keep_the_rules_for_every_tool(ability: str, tmp_path: Path) -> None:
    mind = StandInMind(GOOD if ability == "writer" else {"pictures": [seen(1)], "overlay": "none"})
    make: Callable[[], Any] = lambda: (ConnectedWriter if ability == "writer" else ConnectedEye)({}, mind=mind)
    of = order() if ability == "writer" else EyeOrder(pictures=(picture(tmp_path, "a.jpg"),), wanted="a bee")
    (tmp_path / "jobs").mkdir()
    await check_tool(make, ToolCases(order=of, out_dir=tmp_path / "jobs", started=lambda: len(mind.asked)))


@pytest.mark.asyncio
async def test_without_a_model_they_say_so_and_with_one_where_it_is(tmp_path: Path) -> None:
    for name in ("connected-writer", "connected-eye"):
        assert "No model is connected" in str(await BUILT_IN[name]({}).check())
        environment = {"MODEL_CONNECTIONS_DIR": str(tmp_path)}
        assert "No model is connected" in str(await BUILT_IN[name](environment).check())
    connections = Connections(tmp_path, {})
    connections.change(model="openai/big", prices={"openai/big": Price(asked=1, answered=1)})
    tool = BUILT_IN["connected-writer"](environment)
    assert await tool.check() is None and tool.card.hosts == ("api.openai.com",) and tool.card.free
    connections.change(most_usd_a_day=0)
    assert "limit" in str(await tool.check())


@pytest.mark.asyncio
async def test_a_script_with_a_fault_is_written_once_more_with_the_fault_told(tmp_path: Path) -> None:
    line = {"text": "A honey bee visits about 900 flowers in Ghent.", "claims": [1], "shot": 1}
    mind = StandInMind(GOOD | {"lines": [line]}, GOOD)
    job = await made(ConnectedWriter({}, mind=mind), order(), tmp_path)
    assert job.answer is not None and job.answer["lines"][0]["text"] == GOOD["lines"][0]["text"]
    assert "the number 900" in mind.asked[1][1] and len(mind.asked) == 2
    always = await made(ConnectedWriter({}, mind=StandInMind(GOOD | {"lines": [line]})), order(), tmp_path, "two")
    assert (always.state, always.again) == ("failed", "never") and "900" in str(always.reason)


@pytest.mark.asyncio
async def test_a_writer_of_scripts_is_told_how_to_write_for_the_ear_and_to_add_nothing_for_it(tmp_path: Path) -> None:
    found = "Line 1 opens with 18 words."
    mind = StandInMind(GOOD)
    await made(ConnectedWriter({}, mind=mind), order(given=SCRIPT | {"before": ["A line."], "findings": [found]}), tmp_path)
    ((_, question, _),), (told,) = mind.asked, mind.told
    assert found in question
    assert f"at most {LONGEST_HOOK} words" in told and f"at most {LONGEST_BREATH} words" in told
    # What sounds better is no reason to say more, and the words that join two facts can say more than both.
    assert '"but", "so" and "because" only where a claim itself says' in told
    assert "`findings`" in told and "`before`" in told and "changes no fact" in told


@pytest.mark.asyncio
async def test_a_line_that_is_still_too_long_is_not_taken(tmp_path: Path) -> None:
    mind = StandInMind({"line": "This is far too long."})
    job = await made(ConnectedWriter({}, mind=mind), order("shorten", {"line": "Long.", "max_characters": 8}), tmp_path)
    assert (job.state, job.again) == ("failed", "never")


@pytest.mark.asyncio
async def test_a_line_given_back_as_it_is_means_it_cannot_be_shortened_and_is_not_asked_for_again(tmp_path: Path) -> None:
    """The writer is told to do so when nothing can go without loss."""
    mind = StandInMind({"line": "Common containers are pots."})
    given = {"line": "Common containers are pots.", "max_characters": 8}
    job = await made(ConnectedWriter({}, mind=mind), order("shorten", given), tmp_path)
    assert job.state == "done" and job.answer == {"line": "Common containers are pots."}
    assert len(mind.asked) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "again"), [(MindAway("It is busy."), "later"), (NoAnswer("It declined."), "never")])
async def test_what_goes_wrong_is_told_as_it_is(error: Exception, again: str, tmp_path: Path) -> None:
    job = await made(ConnectedWriter({}, mind=StandInMind(error)), order(), tmp_path)
    assert (job.state, job.again, job.reason) == ("failed", again, str(error))


@pytest.mark.asyncio
async def test_the_eye_judges_each_picture_of_the_clip_and_not_the_known_ones(tmp_path: Path) -> None:
    clip, known = (picture(tmp_path, "a.jpg"), picture(tmp_path, "b.jpg")), (picture(tmp_path, "k.jpg"),)
    mind = StandInMind({"pictures": [seen(2, matches="cannot_tell", harm="unclear"), seen(1, same="no", made="drawn")], "overlay": "seen"})
    job = await made(ConnectedEye({}, mind=mind), EyeOrder(pictures=clip, wanted="a bee", same_as=known), tmp_path)
    assert mind.asked[0][2] == 3 and "Wanted: a bee" in mind.asked[0][1]
    answer = EyeAnswer.model_validate(json.loads(json.dumps(job.answer)))
    one, two = answer.pictures
    assert (one.matches, one.judged, one.same, one.focus) == (True, True, False, (0.5, 0.4))
    assert (two.matches, two.judged, two.harm) == (False, False, "unclear")
    assert (answer.overlay, answer.made, answer.motion) == ("seen", "drawn", None)


@pytest.mark.asyncio
async def test_a_picture_that_was_not_judged_is_no_answer(tmp_path: Path) -> None:
    clip = (picture(tmp_path, "a.jpg"), picture(tmp_path, "b.jpg"))
    mind = StandInMind({"pictures": [seen(1)], "overlay": "none"})
    job = await made(ConnectedEye({}, mind=mind), EyeOrder(pictures=clip), tmp_path)
    assert (job.state, job.again) == ("failed", "later")


@needs_ffmpeg
@pytest.mark.asyncio
async def test_the_eye_measures_in_the_clip_how_much_moves_by_itself(tmp_path: Path) -> None:
    mind = StandInMind({"pictures": [seen(1)], "overlay": "none"})
    tool = ConnectedEye({"PATH": os.environ["PATH"]}, mind=mind)
    of = EyeOrder(pictures=(picture(tmp_path, "a.jpg"),), wanted="a bee", clip=moving(tmp_path / "moving.mp4"))
    assert (await tool.plan(of, tmp_path)).options[0].differs == ()
    job = await made(tool, of, tmp_path)
    answer = EyeAnswer.model_validate(json.loads(json.dumps(job.answer)))
    assert answer.motion is not None and answer.motion.by_itself >= MOVES
    assert answer.pictures[0].matches and tool.card.version == "2"


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_clip_that_cannot_be_measured_is_no_answer_and_the_model_is_not_asked(tmp_path: Path) -> None:
    mind = StandInMind({"pictures": [seen(1)], "overlay": "none"})
    clip = tmp_path / "no.mp4"
    clip.write_bytes(b"This is not a video.")
    of = EyeOrder(pictures=(picture(tmp_path, "a.jpg"),), wanted="a bee", clip=clip)
    job = await made(ConnectedEye({"PATH": os.environ["PATH"]}, mind=mind), of, tmp_path)
    assert (job.state, job.again) == ("failed", "never") and "could not be measured" in str(job.reason)
    assert mind.asked == []
    # Without FFmpeg it can be asked again once that is installed.
    job = await made(ConnectedEye({}, mind=mind), of, tmp_path, "two")
    assert (job.state, job.again) == ("failed", "later") and "FFmpeg" in str(job.reason)
