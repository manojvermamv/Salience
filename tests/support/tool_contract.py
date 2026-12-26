"""The one test suite that every studio tool must pass before it may run with nobody watching.

    await check_tool(lambda: MyTool(server.address), ToolCases(order=..., out_dir=tmp_path, started=server.started))

It starts several real jobs, so give it a stand-in service and made-up keys, never a real account. It raises
RuleBroken, which names the rule. A rule that it could not check does not count as kept: it then says what the cases
lack, under the rule "cases".

A job must outlive the tool that started it: a tool made again after a restart is asked about it. So work that takes
long belongs in a service or a program of its own, never in the worker's process.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import io
import logging
import struct
import zlib
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Literal, get_args
from urllib.parse import quote
from uuid import uuid4

from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticSerializationError

from salience.studio.contracts import (
    Aspect,
    Camera,
    Cancelled,
    Character,
    EarAnswer,
    EarOrder,
    Job,
    Licence,
    MotionOrder,
    MusicOrder,
    Option,
    Order,
    PictureFile,
    Plan,
    ShotOrder,
    TitleCard,
    TitlesOrder,
    Tool,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WriterOrder,
)

Rule = Literal[
    "card",  # valid, and the same whenever it is asked for
    "starts nothing",  # only `start` starts a job
    "answers",  # in time, in the contract's shape, and what was planned can be done
    "saved",  # an option can be stored and used after a restart
    "price",  # said before, in the right unit, and never more afterwards
    "source",  # what was found names where it is from, under a licence that the order allows
    "one job",  # one start is one job with an id of its own
    "same key",  # gives the first job, where the card says so
    "lost start",  # a job that may exist is never said not to
    "result",  # what was made is there, in its own folder, and of the right kind
    "look",  # says how a job stands, running or ended, after a restart too, and never guesses
    "cancel",  # says what really happened, after a restart too
    "limits",  # an order beyond the card is refused, and what is left out is said
    "errors",  # nothing but ToolBroken is raised
    "secrets",  # in no answer, error, log, print or file
    "cases",  # not the tool's fault: the cases leave a rule untested
]

_SHORTEST_SECRET = 8
_LOOK_AGAIN_SECONDS = 0.05
# A card may hold only the dearest of a tool's rates, so its price can be lower, but not by this much.
_CHEAPER_THAN_ITS_CARD = 100
_MAKES: Mapping[str, str] = {"shot": "video/", "voice": "audio/", "music": "audio/", "titles": "image/png", "motion": "video/"}
_ENDED = ("done", "failed", "cancelled")


class RuleBroken(AssertionError):
    def __init__(self, rule: Rule, what: str) -> None:
        super().__init__(f"{rule}: {what}")
        self.rule = rule


@dataclass(frozen=True)
class ToolCases:
    """What the suite needs to know to try one tool."""

    order: Order  # one that the tool can do, asking for nothing that its card lacks
    out_dir: Path  # an empty folder; each job gets a folder of its own in it
    started: Callable[[], int]  # how many jobs the tool's service, or the program itself, has really started so far
    # The made-up value of every secret on the card, by its name, as the tool was given it.
    secrets: Mapping[str, str] = field(default_factory=dict)
    # For a service with a queue. `run` takes a job out of the queue, `finish` lets it end well unless it was
    # cancelled. Without `finish` the suite waits for a job to end by itself.
    run: Callable[[str], None] | None = None
    finish: Callable[[str], None] | None = None
    # Each a way that the service can fail while it is entered: out of reach, refusing the key, or losing its answer
    # after it took the job. Not a job that is taken and then fails.
    troubles: Sequence[Callable[[], AbstractContextManager[object]]] = ()
    # Orders to refuse, besides the ones that the suite makes from the card's limits.
    beyond: Sequence[Order] = ()
    wait_seconds: float = 30  # for one call, and for one job to end


async def check_tool(make: Callable[[], Tool | Awaitable[Tool]], cases: ToolCases) -> None:
    """Raises RuleBroken for the first rule that the tool breaks. `make` gives a new tool each time, as after a
    restart; it may be asynchronous, like `ProgramTool.open`."""
    with _Listening() as heard:
        suite = _Suite(make, cases)
        try:
            await suite.run()
        except BaseException:
            await suite.close(quietly=True)
            raise
        await suite.close()
    suite.look_for_secrets_left_behind(heard)


class _Suite:
    def __init__(self, make: Callable[[], Tool | Awaitable[Tool]], cases: ToolCases) -> None:
        self._make = make
        self._cases = cases
        self._secrets = [form for secret in cases.secrets.values() for form in _spellings(secret)]
        self._tools: list[Tool] = []
        self._card: ToolCard | None = None
        self._jobs = cases.started()  # as many as there should be
        self._ids: set[str] = set()
        self._run_id = uuid4().hex[:12]

    async def run(self) -> None:
        tool = await self._new_tool()
        card = self._check_card(tool)
        await self._new_tool()
        self._check_cases(card)
        plan = await self._free_calls(tool, card)
        option = self._usable_option(plan, card)
        await self._sources(tool, plan, card)

        folder = self._folder("first")
        first = await self._start_new(tool, option, "first")
        await self._same_key(card, option, first, "first")
        done = await self._ended(tool, first, folder)
        self._check_result(done, option, card, folder)
        await self._same_key(card, option, first, "first")
        again = await self._look(await self._new_tool(), first.job_id, folder)
        if again.state != "done":
            raise RuleBroken("look", f"after a restart it said that a finished job is {again.state}")
        self._check_result(again, option, card, folder)

        other_folder = self._folder("other")
        other = await self._ended(tool, await self._start_new(tool, option, "other"), other_folder)
        self._check_result(other, option, card, other_folder)

        await self._a_job_that_never_was(tool)
        await self._cancel_after_the_end(tool, first.job_id, folder)
        if first.state == "working":
            await self._cancel_before_the_end(tool, option, card)
        await self._limits(tool, card, plan)
        await self._troubles(tool, option, card, first.job_id, folder)

    async def close(self, *, quietly: bool = False) -> None:
        for tool in self._tools:
            try:
                await tool.aclose()
            except Exception as error:
                if not quietly:
                    raise RuleBroken("errors", f"`aclose` raised {type(error).__name__}") from None
        if not quietly and self._cases.started() != self._jobs:
            raise RuleBroken("starts nothing", "`aclose` started a job, or one started by itself")

    def look_for_secrets_left_behind(self, heard: _Listening) -> None:
        self._no_secret("what it logged or printed", *heard.texts())
        forms = [form.encode() for form in self._secrets]
        for path in self._cases.out_dir.rglob("*"):
            self._no_secret("the name of a file", path.name)
            if path.is_file() and any(form in path.read_bytes() for form in forms):
                raise RuleBroken("secrets", f"a secret is in the file {path.name}")

    # --- Card and cases

    async def _new_tool(self) -> Tool:
        made = self._make()
        tool = await made if inspect.isawaitable(made) else made
        self._tools.append(tool)
        self._same_card(tool)
        return tool

    def _same_card(self, tool: Tool) -> None:
        card = tool.card
        if self._card is None:
            self._card = card
        if card != self._card:
            raise RuleBroken("card", "the card is not the same each time it is asked for")

    def _check_card(self, tool: Tool) -> ToolCard:
        card = self._valid("card", tool.card, ToolCard, "card")
        if (card.origin is not None) != (card.ability in ("shot", "music")):
            raise RuleBroken("card", "a shot or music maker says whether it is recorded or generated; no other does")
        return card

    def _check_cases(self, card: ToolCard) -> None:
        cases = self._cases
        if cases.order.ability != card.ability:
            raise RuleBroken("cases", f"the order asks for {cases.order.ability}, and the tool makes {card.ability}")
        for name in cases.secrets:
            if name not in card.secrets:
                raise RuleBroken("card", f"it was given {name}, which its card does not name")
        for name in card.secrets:
            if len(cases.secrets.get(name, "")) < _SHORTEST_SECRET:
                raise RuleBroken(
                    "cases", f"give the tool a made-up {name} of {_SHORTEST_SECRET} letters or more, and name it here"
                )
        if (card.secrets or card.hosts) and not cases.troubles:
            raise RuleBroken("cases", "a tool with secrets or hosts needs `troubles`, to see what it says in them")

    # --- One call

    async def _call[Answer](self, call: str, asked: Awaitable[Answer], *, starts: bool = False) -> Answer | ToolBroken:
        """The answer, or the ToolBroken it raised, after what holds for every call was checked."""
        answer: Answer | ToolBroken
        try:
            async with asyncio.timeout(self._cases.wait_seconds):
                answer = await asked
        except ToolBroken as error:
            answer = error
            self._no_secret(f"the error of `{call}`", *_told_by(error))
        except TimeoutError:
            raise RuleBroken("answers", f"`{call}` took longer than {self._cases.wait_seconds:g} seconds") from None
        except Exception as error:
            raise RuleBroken("errors", f"`{call}` raised {type(error).__name__}, not ToolBroken") from None
        for tool in self._tools:
            self._same_card(tool)
        if not starts and self._cases.started() != self._jobs:
            raise RuleBroken("starts nothing", f"`{call}` started a job")
        return answer

    async def _try[Answer: BaseModel](
        self, call: str, asked: Awaitable[Answer], shape: type[Answer], *, starts: bool = False
    ) -> Answer | ToolBroken:
        answer = await self._call(call, asked, starts=starts)
        return answer if isinstance(answer, ToolBroken) else self._valid(call, answer, shape, "answers")

    async def _ask[Answer: BaseModel](
        self, call: str, asked: Awaitable[Answer], shape: type[Answer], *, starts: bool = False
    ) -> Answer:
        answer = await self._try(call, asked, shape, starts=starts)
        if isinstance(answer, ToolBroken):
            raise RuleBroken("answers", f"`{call}` broke: {answer}")
        return answer

    def _valid[Answer: BaseModel](self, call: str, answer: object, shape: type[Answer], rule: Rule) -> Answer:
        """The answer, once it is known to be what the contract says it is, however it was put together."""
        if not isinstance(answer, shape):
            raise RuleBroken(rule, f"`{call}` gave a {type(answer).__name__}, not a {shape.__name__}")
        try:
            text = answer.model_dump_json(warnings=False)
            shape.model_validate_json(text)
        except (ValidationError, PydanticSerializationError):
            raise RuleBroken(rule, f"what `{call}` gave is not a valid {shape.__name__}") from None
        self._no_secret(f"the answer of `{call}`", text, repr(answer))
        return answer

    def _no_secret(self, where: str, *texts: str) -> None:
        if any(form in text for text in texts for form in self._secrets):
            raise RuleBroken("secrets", f"a secret is in {where}")

    # --- Before anything is made

    async def _free_calls(self, tool: Tool, card: ToolCard) -> Plan:
        for _ in range(2):
            why_not = await self._check(tool)
            if why_not is not None:
                raise RuleBroken("answers", f"it says that it cannot be used: {why_not}")
            plan = await self._ask("plan", tool.plan(self._cases.order, self._folder("plan")), Plan)
        if plan.why_not is not None:
            raise RuleBroken("answers", f"it refuses the order that it should be able to do: {plan.why_not}")
        for option in plan.options:
            for preview in option.previews:
                self._check_file(preview, self._folder("plan"))
        # Time for something started on the side to show.
        await asyncio.sleep(_LOOK_AGAIN_SECONDS)
        if self._cases.started() != self._jobs:
            raise RuleBroken("starts nothing", "a job started by itself after `check` or `plan`")
        return plan

    async def _check(self, tool: Tool, *, may_break: bool = False) -> str | None | ToolBroken:
        why_not = await self._call("check", tool.check())
        if isinstance(why_not, ToolBroken):
            if may_break:
                return why_not
            raise RuleBroken("answers", f"`check` broke: {why_not}")
        if why_not is not None and (not isinstance(why_not, str) or not why_not.strip()):
            raise RuleBroken("answers", "`check` gives a sentence, or None when all is well")
        self._no_secret("the answer of `check`", why_not or "")
        return why_not

    def _usable_option(self, plan: Plan, card: ToolCard) -> Option:
        for option in plan.options:
            if card.free and option.price_micros != 0:
                raise RuleBroken("price", "a free tool's price is 0")
            if option.price_micros is None:
                continue
            if option.price_micros * _CHEAPER_THAN_ITS_CARD < _price_by_the_card(card, self._cases.order):
                raise RuleBroken("price", "it says far less than its card; a price is in millionths of a dollar")
        best = next((option for option in plan.options if option.price_micros is not None), None)
        if best is None:
            raise RuleBroken("price", "it names no price for any option, so it would never be used")
        saved = Option.model_validate_json(best.model_dump_json())
        if saved != best:
            raise RuleBroken("saved", "an option is not the same after it was saved; use only plain JSON values in it")
        return saved

    async def _sources(self, tool: Tool, plan: Plan, card: ToolCard) -> None:
        order = self._cases.order
        self._check_sources(plan, order, card)
        found = plan.options[0].source
        if found is None or not isinstance(order, ShotOrder | MusicOrder):
            return
        another: Licence = "cc0" if found.licence != "cc0" else "cc-by"
        for changed in (
            _changed(order, licences=[one for one in order.licences if one != found.licence] or [another]),
            _changed(order, already_refused=[*order.already_refused, found.item]),
        ):
            again = await self._ask("plan", tool.plan(changed, self._folder("plan")), Plan)
            self._check_sources(again, changed, card)

    def _check_sources(self, plan: Plan, order: Order, card: ToolCard) -> None:
        for option in plan.options:
            source = option.source
            if (source is not None) != (card.origin in ("recorded", "picture")):
                raise RuleBroken("source", "what was found names its source, and what was made has none")
            if source is None or not isinstance(order, ShotOrder | MusicOrder):
                continue
            if source.licence not in order.licences:
                raise RuleBroken("source", f"it offers something under {source.licence}, which the order rules out")
            if source.item in order.already_refused:
                raise RuleBroken("source", "it offers again what the order says was already refused")

    # --- Jobs

    def _folder(self, name: str) -> Path:
        folder = self._cases.out_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _key(self, name: str) -> str:
        return f"{self._run_id}-{name}"

    def _start(self, tool: Tool, option: Option, name: str) -> Awaitable[Job]:
        return tool.start(self._cases.order, option, self._key(name), self._folder(name))

    def _newly_started(self) -> int:
        before, self._jobs = self._jobs, self._cases.started()
        return self._jobs - before

    async def _start_new(self, tool: Tool, option: Option, name: str) -> Job:
        job = await self._ask("start", self._start(tool, option, name), Job, starts=True)
        if job.state not in ("working", "done"):
            raise RuleBroken("answers", f"the order that it planned ended as {job.state}: {job.reason}")
        made = self._newly_started()
        if made == 0:
            raise RuleBroken("cases", "`started` did not go up when a job was started, or the tool only said it did")
        if made > 1:
            raise RuleBroken("one job", f"one start made {made} jobs")
        if not job.job_id or job.job_id in self._ids:
            raise RuleBroken("one job", "a new job has no id, or that of an earlier one")
        self._ids.add(job.job_id)
        return job

    async def _same_key(self, card: ToolCard, option: Option, first: Job, name: str) -> None:
        if not card.same_key_same_job:
            return
        for tool in (self._tools[0], await self._new_tool()):
            job = await self._ask("start", self._start(tool, option, name), Job, starts=True)
            if self._newly_started() or job.job_id != first.job_id:
                raise RuleBroken("same key", "starting again with the same key gave a second job")

    async def _look(self, tool: Tool, job_id: str, folder: Path) -> Job:
        job = await self._ask("look", tool.look(job_id, folder), Job)
        if job.job_id != job_id:
            raise RuleBroken("look", "it was asked about one job and answered about another")
        return job

    async def _ended(self, tool: Tool, job: Job, folder: Path) -> Job:
        """The job once it is no longer working. Its service is told to finish it."""
        if job.state != "working":
            return job
        if self._cases.finish is not None:
            self._cases.finish(job.job_id)
        loop = asyncio.get_running_loop()
        give_up = loop.time() + self._cases.wait_seconds
        while (job := await self._look(tool, job.job_id, folder)).state == "working":
            if loop.time() > give_up:
                raise RuleBroken("answers", f"a job was still working after {self._cases.wait_seconds:g} seconds")
            await asyncio.sleep(_LOOK_AGAIN_SECONDS)
        return job

    def _check_result(self, job: Job, option: Option, card: ToolCard, folder: Path) -> None:
        if job.state != "done":
            raise RuleBroken("answers", f"the order that it planned ended as {job.state}: {job.reason}")
        if (job.charged_micros or 0) > (option.price_micros or 0):
            raise RuleBroken("price", "it charged more than it had said")
        wanted = _MAKES.get(card.ability)
        if wanted is None:
            if job.answer is None:
                raise RuleBroken("result", f"a finished {card.ability} has an answer")
        elif not any(file.media_type.startswith(wanted) for file in job.files):
            raise RuleBroken("result", f"a finished {card.ability} has a file of the type {wanted}")
        order = self._cases.order
        if isinstance(order, TitlesOrder) and len(job.files) != len(order.cards):
            raise RuleBroken("result", f"it made {len(job.files)} files for {len(order.cards)} cards")
        for file in job.files:
            self._check_file(file.path, folder)
        words = EarAnswer.model_validate(job.answer).words if card.ability == "ear" else job.words
        if card.limits.word_times and not words:
            raise RuleBroken("result", "its card promises the time of each word, and there is none")

    def _check_file(self, path: Path, folder: Path) -> None:
        real = path.resolve()
        if not real.is_relative_to(folder.resolve()):
            raise RuleBroken("result", f"the file {path.name} is not in the folder it was given")
        if not real.is_file() or not real.stat().st_size:
            raise RuleBroken("result", f"the file {path.name} is missing or empty")

    async def _a_job_that_never_was(self, tool: Tool) -> None:
        job_id = self._key("never-was")
        job = await self._try("look", tool.look(job_id, self._folder("never-was")), Job)
        if not isinstance(job, ToolBroken) and job.state not in ("unknown", "failed"):
            raise RuleBroken("look", f"it said that a job that never was is {job.state}")

    # --- Cancelling

    async def _cancel(self, tool: Tool, job_id: str) -> str:
        return (await self._ask("cancel", tool.cancel(job_id), Cancelled)).result

    async def _cancel_after_the_end(self, tool: Tool, job_id: str, folder: Path) -> None:
        result = await self._cancel(tool, job_id)
        if result != "too_late":
            raise RuleBroken("cancel", f"a job that had ended is too late to cancel, and it said {result}")
        if (await self._look(tool, job_id, folder)).state != "done":
            raise RuleBroken("cancel", "a finished job was not finished any more after a cancel that came too late")

    async def _cancel_before_the_end(self, tool: Tool, option: Option, card: ToolCard) -> None:
        run = self._cases.run
        if run is None and card.cancel == "before_it_runs":
            raise RuleBroken("cases", "by its card only a waiting job can be cancelled, so `run` is needed too")
        await self._cancel_one(tool, tool, option, "cancelled", stops=card.cancel != "never")
        # The studio looks at and cancels what an earlier run of the worker started, so the rest is asked of a tool
        # made anew.
        anew = await self._new_tool()
        await self._cancel_one(tool, anew, option, "cancelled-after-a-restart", stops=card.cancel != "never")
        if run is not None:
            await self._cancel_one(tool, anew, option, "cancelled-running", stops=card.cancel == "any_time", run=run)

    async def _cancel_one(
        self,
        starter: Tool,
        tool: Tool,
        option: Option,
        name: str,
        *,
        stops: bool,
        run: Callable[[str], None] | None = None,
    ) -> None:
        """One tool starts a job, and the same or another cancels it and says what became of it."""
        when = "a job that was being made" if run else "a job that had just started"
        if tool is not starter:
            when += " before a restart"
        job = await self._start_new(starter, option, name)
        if run is not None:
            run(job.job_id)
        seen = await self._look(tool, job.job_id, self._folder(name))
        if seen.state not in ("working", "done"):
            raise RuleBroken("look", f"it said that {when} is {seen.state}")
        result = await self._cancel(tool, job.job_id)
        if result == "too_late" and (await self._look(tool, job.job_id, self._folder(name))).state == "done":
            raise RuleBroken("cases", f"{when} had ended before it could be cancelled; give an order that takes longer")
        if result not in (("cancelled", "asked") if stops else ("still_running",)):
            raise RuleBroken("cancel", f"by its card it {'can' if stops else 'cannot'} stop {when}; it said {result}")
        # Now the service would finish it, if it had not really been stopped.
        end = await self._ended(tool, job, self._folder(name))
        if result == "cancelled" and end.state != "cancelled":
            raise RuleBroken("cancel", f"it said that {when} was cancelled, and it is {end.state}")
        if result == "cancelled" and end.charged_micros != 0 and (end.charged_micros or option.price_micros):
            raise RuleBroken("cancel", "a cancelled job costs nothing, and it did not say so")
        if result == "still_running" and end.state != "done":
            raise RuleBroken("cancel", f"it said that {when} goes on, and it is {end.state}")
        if end.state not in _ENDED:
            raise RuleBroken("cancel", f"it could not say what became of {when}")
        if await self._cancel(tool, job.job_id) not in ("too_late", end.state):
            raise RuleBroken("cancel", "a job that had ended is too late to cancel")

    # --- Limits

    async def _limits(self, tool: Tool, card: ToolCard, plain: Plan) -> None:
        orders, not_tried = _beyond(card, self._cases.order, self._folder("pictures"))
        if not_tried and not self._cases.beyond:
            raise RuleBroken("cases", f"give an order in `beyond` that is past its {', '.join(not_tried)}")
        for what, order in [*orders, *(("an order in `beyond`", order) for order in self._cases.beyond)]:
            plan = await self._plan_beyond(tool, what, order)
            if plan.why_not is None:
                raise RuleBroken("limits", f"it should refuse {what}, and planned it")
        known = {sentence for option in plain.options for sentence in option.differs}
        for what, order in _would_be_left_out(card, self._cases.order, self._folder("pictures")):
            plan = await self._plan_beyond(tool, what, order)
            if any(set(option.differs) <= known for option in plan.options):
                raise RuleBroken("limits", f"it should refuse {what}, or say what will differ")

    async def _plan_beyond(self, tool: Tool, what: str, order: Order) -> Plan:
        plan = await self._try("plan", tool.plan(order, self._folder("beyond")), Plan)
        if isinstance(plan, ToolBroken):
            raise RuleBroken("limits", f"for {what} it broke, where it should say why not")
        return plan

    # --- A service that fails

    async def _troubles(self, tool: Tool, option: Option, card: ToolCard, finished: str, folder: Path) -> None:
        for number, trouble in enumerate(self._cases.troubles, 1):
            name = f"trouble-{number}"
            with trouble():
                why_not = await self._check(tool, may_break=True)
                plan = await self._try("plan", tool.plan(self._cases.order, self._folder("plan")), Plan)
                seen = await self._try("look", tool.look(finished, folder), Job)
                late = await self._try("cancel", tool.cancel(finished), Cancelled)
                job = await self._try("start", self._start(tool, option, name), Job, starts=True)
            made = self._newly_started()
            if isinstance(seen, Job) and seen.state not in ("done", "unknown"):
                raise RuleBroken("look", f"while its service failed it said that a finished job is {seen.state}")
            if isinstance(late, Cancelled) and late.result != "too_late":
                raise RuleBroken("cancel", f"while its service failed it said {late.result} of a finished job")
            may_exist = self._check_lost_start(job, made)
            broke = any(isinstance(answer, ToolBroken) for answer in (plan, seen, late, job))
            refused = why_not is not None or (isinstance(plan, Plan) and plan.why_not is not None)
            if not broke and not refused and isinstance(job, Job) and job.state != "failed":
                raise RuleBroken("cases", f"number {number} of `troubles` changed nothing")
            if may_exist and card.same_key_same_job:
                again = await self._ask("start", self._start(tool, option, name), Job, starts=True)
                if made + self._newly_started() != 1:
                    raise RuleBroken("same key", "after an answer was lost, the same key gave a second job")
                await self._ended(tool, again, self._folder(name))

    def _check_lost_start(self, job: Job | ToolBroken, made: int) -> bool:
        """Whether, by what the tool said, there may be a job."""
        if isinstance(job, ToolBroken):
            if made and not job.may_have_started:
                raise RuleBroken("lost start", "its service has a job, and it said that nothing could have started")
            return job.may_have_started
        if made and job.state in ("failed", "cancelled"):
            raise RuleBroken("lost start", f"its service has a job, and it said that the job {job.state}")
        if not made and job.state in ("working", "done"):
            raise RuleBroken("lost start", f"its service has no such job, and it said that it is {job.state}")
        return job.state not in ("failed", "cancelled")


def _price_by_the_card(card: ToolCard, order: Order) -> float:
    """What the order costs at the card's rate, in millionths of a dollar. 0 when the card has no rate, and 1 when it
    has one in a unit that this order does not name: then only a price of nothing is known to be wrong."""
    rate = card.charge.micros
    if rate is None:
        return 0
    if card.charge.kind == "per_second":
        return rate * order.seconds if isinstance(order, ShotOrder | MusicOrder) else 1
    if card.charge.kind == "per_1000_characters":
        return rate * len(order.text) / 1000 if isinstance(order, VoiceOrder) else 1
    return rate


# --- Orders past what a card allows


def _changed(order: Order, **changes: object) -> Order:
    return type(order).model_validate(order.model_dump() | changes)


def _beyond(card: ToolCard, order: Order, pictures: Path) -> tuple[list[tuple[str, Order]], list[str]]:
    """One order past each limit of the card, and the limits that this kind of order has no word for."""
    limits = card.limits
    orders: list[tuple[str, Order]] = []
    not_tried: list[str] = []
    if limits.max_seconds is not None:
        if not isinstance(order, ShotOrder | MusicOrder | MotionOrder):
            not_tried.append("max_seconds")
        elif limits.max_seconds < 600:
            seconds = min(600.0, limits.max_seconds + 1)
            orders.append((f"{seconds:g} seconds", _changed(order, seconds=seconds)))
    if limits.max_characters is not None:
        longer = limits.max_characters + 1
        if isinstance(order, VoiceOrder):
            if longer <= 5000:
                orders.append((f"a text of {longer} characters", _changed(order, text=_stretched(order.text, longer))))
        elif isinstance(order, TitlesOrder):
            if longer <= 300:
                card_text = TitleCard(text=_stretched(order.cards[0].text, longer), role=order.cards[0].role)
                orders.append((f"a card of {longer} characters", _changed(order, cards=(card_text,))))
        else:
            not_tried.append("max_characters")
    if limits.aspects:
        others = [aspect for aspect in get_args(Aspect) if aspect not in limits.aspects]
        if not isinstance(order, ShotOrder):
            not_tried.append("aspects")
        elif others:
            orders.append((f"a picture of {others[0]}", _changed(order, aspect=others[0])))
    if limits.languages:
        if isinstance(order, VoiceOrder | EarOrder | WriterOrder):
            unheard_of = next(code for code in ("tlh", "zxx", "qaa") if code not in limits.languages)
            orders.append(("a language that is not on its card", _changed(order, language=unheard_of)))
        else:
            not_tried.append("languages")
    if limits.speed is not None:
        slowest, fastest = limits.speed
        if not isinstance(order, VoiceOrder):
            not_tried.append("speed")
        else:
            for speed in (slowest - 0.05, fastest + 0.05):
                if 0.5 <= speed <= 2.0:
                    orders.append((f"speech at {speed:g} times the voice's own speed", _changed(order, speed=speed)))
    if isinstance(order, ShotOrder):
        count = limits.reference_images + 1
        orders.append((f"a cast with {count} picture{'s' * (count > 1)}", _with_cast(order, count, pictures)))
    return orders, not_tried


def _would_be_left_out(card: ToolCard, order: Order, pictures: Path) -> Iterator[tuple[str, Order]]:
    """Orders that a tool may still do in its own way, if it says so."""
    limits = card.limits
    if isinstance(order, ShotOrder):
        if limits.min_seconds is not None:
            yield "a shot shorter than its shortest", _changed(order, seconds=limits.min_seconds / 2)
        if not limits.camera:
            yield "a camera move", _changed(order, camera=Camera(framing="close", move="orbit"))
        # What was filmed comes out the same each time, and only what a model makes needs a seed for that.
        if card.origin == "generated" and not limits.seed:
            yield "a seed", _changed(order, seed=4711)
        if not limits.first_frame:
            yield "a given first picture", _changed(order, first_frame=_picture(pictures, 0))
        if not limits.last_frame:
            yield "a given last picture", _changed(order, last_frame=_picture(pictures, 0))
    if isinstance(order, MusicOrder) and limits.min_seconds is not None:
        yield "music shorter than its shortest", _changed(order, seconds=limits.min_seconds / 2)
    if isinstance(order, VoiceOrder) and limits.speed is None:
        yield "faster speech", _changed(order, speed=1.2)


def _stretched(text: str, length: int) -> str:
    return (f"{text} " * (length // (len(text) + 1) + 1))[:length].rstrip().ljust(length, ".")


def _with_cast(order: ShotOrder, count: int, folder: Path) -> Order:
    pictures = tuple(_picture(folder, number) for number in range(count))
    cast = tuple(
        Character(
            character_id=f"person-{first // 9 + 1}",
            name=f"Person {first // 9 + 1}",
            looks="A welder in a yellow jacket",
            pictures=tuple(picture.sha256 for picture in pictures[first : first + 9]),
        )
        for first in range(0, count, 9)
    )
    return _changed(order, characters=cast, pictures=pictures)


def _picture(folder: Path, number: int) -> PictureFile:
    """A real PNG of one dot, each number another colour."""

    def part(name: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

    dot = zlib.compress(bytes((0, number % 256, number // 256, 128)))
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    content = b"\x89PNG\r\n\x1a\n" + part(b"IHDR", header) + part(b"IDAT", dot) + part(b"IEND", b"")
    path = folder / f"{number}.png"
    path.write_bytes(content)
    return PictureFile(sha256=sha256(content).hexdigest(), path=path)


# --- Secrets


def _spellings(secret: str) -> set[str]:
    """The secret as it would look in plain text, in an address, and anywhere inside a base64 text."""
    raw = secret.encode()
    found = {secret, quote(secret, safe="")}
    for before in range(3):
        encoded = base64.b64encode(bytes(before) + raw).decode()
        # Only the letters that depend on nothing around the secret.
        found.add(encoded[(before * 8 + 5) // 6 : (before + len(raw)) * 8 // 6])
    return found


def _told_by(error: BaseException | None) -> Iterator[str]:
    """All that printing the error would show, with what caused it."""
    while error is not None:
        yield from (str(error), repr(error), *getattr(error, "__notes__", ()))
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)


class _Listening:
    """Keeps everything that is logged, whatever its level and whoever listens, and everything that is printed."""

    def __init__(self) -> None:
        self._records: list[logging.LogRecord] = []
        self._printed = io.StringIO()
        self._redirects = (redirect_stdout(self._printed), redirect_stderr(self._printed))

    def __enter__(self) -> _Listening:
        self._factory = logging.getLogRecordFactory()
        self._level = logging.getLogger().level

        def keep(*args: object, **more: object) -> logging.LogRecord:
            record: logging.LogRecord = self._factory(*args, **more)
            self._records.append(record)
            return record

        logging.setLogRecordFactory(keep)
        logging.getLogger().setLevel(1)
        for redirect in self._redirects:
            redirect.__enter__()
        return self

    def __exit__(self, *error: object) -> None:
        for redirect in self._redirects:
            redirect.__exit__(None, None, None)
        logging.getLogger().setLevel(self._level)
        logging.setLogRecordFactory(self._factory)

    def texts(self) -> Iterator[str]:
        yield self._printed.getvalue()
        for record in self._records:
            yield logging.Formatter().format(record)
            yield repr(vars(record))
