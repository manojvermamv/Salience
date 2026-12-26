"""Any program as a tool: one JSON request on its stdin, one JSON answer on its stdout.

It is run once for each call, as `<command> <card|check|plan|start|look|cancel>`. What it prints is not trusted: it
must have the contract's shape, name only files in the folder it was given, and hold none of the secrets it got.
"""

from __future__ import annotations

import json
import logging
import math
import re
import stat
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, NoReturn

from pydantic import BaseModel, ConfigDict, ValidationError

from salience.programs import ProgramFailed, run_program
from salience.studio.contracts import (
    Cancelled,
    Job,
    MadeFile,
    Option,
    Order,
    Plan,
    Sentence,
    ToolBroken,
    ToolCard,
)

Call = Literal["card", "check", "plan", "start", "look", "cancel"]

_REQUEST_VERSION = "ToolCall@v1"
_LONG_ANSWER = 1_000_000  # a plan or a job, which can hold a long text and the time of each word
_SHORT_ANSWER = 64_000
_SENTENCE_LIMIT = 400  # the contract's, for `Sentence`
_SAID_LIMIT = 300
# How the names of the worker's own settings begin. The names on a card are the program's choice, so these are refused.
_THE_WORKERS_OWN = tuple(
    "DATABASE_ CONTROL_PLANE_ SALIENCE_ BASE_ WORKER_ TEMPORAL_ OBJECT_STORE_ MODEL_ RESEARCH_ RELEVANCE_ CLAIM_ "
    "BROWSER_ AWS_ MCP_ A2A_ CREATIVE_ STUDIO_ SYNTHESIA_ YOUTUBE_ MASTODON_ OWN_PAGE_ POSTING_ "
    "BLUESKY_ DISCORD_ FACEBOOK_ INSTAGRAM_ LINKEDIN_ PEERTUBE_ PINTEREST_ PIXELFED_ TELEGRAM_ THREADS_ TIKTOK_ MOCK_ TEST_ V4_"
    .split()
)
# A shorter secret would turn up in good answers by chance.
_SECRET_LOOKED_FOR = 8
_LARGEST_NUMBER = 2**63 - 1  # the largest whole number the database can store
# Text that a person reads. All else is kept exactly as the program printed it.
_SENTENCES = frozenset({"name", "why_not", "differs", "reason", "title", "author", "warnings"})
_ADDRESSES = frozenset({"page_url", "licence_url"})
_THE_TOOLS_OWN = frozenset({"settings", "answer"})
_TURNS_TEXT_AROUND = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9.+-]{0,60}/[a-z0-9][a-z0-9.+-]{0,90}")

logger = logging.getLogger(__name__)


class _CheckAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    why_not: Sentence | None


class ToolTooSlow(ToolBroken):
    """A tool was ended for taking too long. It may be slow and still work, so this alone says little against it."""


class _NotUsable(ValueError):
    """An answer that is JSON, but that the studio could not keep."""


class ProgramTool:
    """A program that answers the six calls. Make one with `open`, which asks it for its card."""

    def __init__(
        self,
        command: Path,
        *,
        secrets: Mapping[str, str],
        plan_seconds: float = 60,
        start_seconds: float = 180,
    ) -> None:
        self._command = command
        self._secrets = dict(secrets)
        self._plan_seconds = plan_seconds
        self._start_seconds = start_seconds
        self._card: ToolCard | None = None

    @classmethod
    async def open(
        cls,
        command: Path,
        *,
        environment: Mapping[str, str],
        plan_seconds: float = 60,
        start_seconds: float = 180,
    ) -> ProgramTool:
        """Asks for the card, without any secret, then takes from `environment` only the secrets the card names."""
        asking = cls(command, secrets={}, plan_seconds=plan_seconds, start_seconds=start_seconds)
        card = await asking._ask(ToolCard, "card", limit=_SHORT_ANSWER)
        for name in card.secrets:
            if _is_the_workers(name, environment):
                raise asking._broken("card", f"asks for {name}, which is not for tools")
        secrets = {name: environment[name] for name in card.secrets if environment.get(name)}
        tool = cls(command, secrets=secrets, plan_seconds=plan_seconds, start_seconds=start_seconds)
        tool._card = card
        return tool

    @property
    def card(self) -> ToolCard:
        if self._card is None:
            raise RuntimeError("the program was not asked for its card; use ProgramTool.open")
        return self._card

    async def check(self) -> str | None:
        missing = [name for name in self.card.secrets if name not in self._secrets]
        if missing:
            logger.warning("tool %s: check: these settings are missing: %s", self._id, ", ".join(missing))
            return f"There is no key for {self.card.name}."
        return (await self._ask(_CheckAnswer, "check", limit=_SHORT_ANSWER)).why_not

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plan = await self._ask(Plan, "plan", order=order.model_dump(mode="json"), out_dir=str(out_dir))
        options = tuple(
            option.model_copy(update={"previews": tuple(self._made(path, out_dir, "plan") for path in option.previews)})
            for option in plan.options
        )
        return plan.model_copy(update={"options": options})

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        job = await self._ask(
            Job,
            "start",
            order=order.model_dump(mode="json"),
            option=option.model_dump(mode="json"),
            key=key,
            out_dir=str(out_dir),
        )
        if job.state == "working" and not job.job_id:
            self._refuse("start", "a job that is working has no id")
        return self._with_files(job, out_dir, "start")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await self._ask(Job, "look", job_id=job_id, out_dir=str(out_dir))
        if job.job_id != job_id:
            self._refuse("look", "the answer is about another job")
        return self._with_files(job, out_dir, "look")

    async def cancel(self, job_id: str) -> Cancelled:
        return await self._ask(Cancelled, "cancel", limit=_SHORT_ANSWER, job_id=job_id)

    async def aclose(self) -> None:
        """Nothing is kept open between calls."""

    # --- Asking

    async def _ask[Answer: BaseModel](
        self, shape: type[Answer], call: Call, *, limit: int = _LONG_ANSWER, **fields: object
    ) -> Answer:
        request = {"contract_version": _REQUEST_VERSION, "call": call, **fields}
        try:
            printed = await run_program(
                self._command,
                (call,),
                json.dumps(request).encode("ascii"),
                # A look may have to fetch the finished file.
                seconds=self._start_seconds if call in ("start", "look") else self._plan_seconds,
                extra_environment=self._secrets,
                output_limit=limit,
            )
        except ProgramFailed as failure:
            self._not_answered(call, failure)
        try:
            answer = json.loads(printed.decode("utf-8"))
            if self._holds_a_secret(answer):
                raise self._broken(call, "put one of its keys in an answer, so the answer was not used")
            answer = _readable(answer)
            _check_can_be_kept(answer)
            return shape.model_validate(answer)
        except ValidationError as error:
            wrong = "; ".join(
                f"{'.'.join(map(str, part['loc']))}: {part['msg']}"
                for part in error.errors(include_url=False, include_input=False, include_context=False)[:5]
            )
        except _NotUsable as error:
            wrong = str(error)
        except (ValueError, RecursionError):
            wrong = "it is not JSON"
        self._refuse(call, wrong)

    def _not_answered(self, call: Call, failure: ProgramFailed) -> NoReturn:
        # What the program said is its own text, so it is quoted and goes nowhere else.
        said = self._without_secrets(failure.said)[:_SAID_LIMIT]
        logger.warning("tool %s: %s: %s, status %s: %r", self._id, call, failure, failure.status, said)
        sentence = {
            "not_runnable": "could not be run",
            "too_slow": "took too long to answer",
            "too_much_output": "gave far too long an answer",
            "exit_status": "stopped with an error",
        }[failure.kind]
        if failure.kind == "too_slow":
            raise self._broken(call, sentence, kind=ToolTooSlow) from None
        raise self._broken(call, sentence, ran=failure.kind != "not_runnable") from None

    def _refuse(self, call: Call, wrong: str) -> NoReturn:
        """`wrong` is for the operator's log. It names fields, which can also be the program's own words."""
        logger.warning("tool %s: %s: not the contract's answer: %r", self._id, call, self._without_secrets(wrong)[:600])
        raise self._broken(call, "gave an answer that could not be understood") from None

    def _broken(self, call: Call, what: str, *, ran: bool = True, kind: type[ToolBroken] = ToolBroken) -> ToolBroken:
        name = self._card.name if self._card is not None else f"The program {self._command.name}"
        # Once a start has run, a job can exist whatever came back.
        return kind(f"{name} {what}.", may_have_started=ran and call == "start")

    @property
    def _id(self) -> str:
        return self._card.tool_id if self._card is not None else self._command.name

    # --- Files

    def _with_files(self, job: Job, out_dir: Path, call: Call) -> Job:
        files = []
        for file in job.files:
            if not _MEDIA_TYPE.fullmatch(file.media_type):
                self._refuse(call, "a file has no usable media type")
            path = self._made(file.path, out_dir, call) if job.state == "done" else self._own(file.path, out_dir, call)
            files.append(MadeFile(path=path, media_type=file.media_type))
        return job.model_copy(update={"files": tuple(files)})

    def _own(self, path: Path, out_dir: Path, call: Call) -> Path:
        """Where the file really is, as a path in `out_dir`. Refused when it is not in there, links followed."""
        try:
            return out_dir / path.resolve().relative_to(out_dir.resolve())
        except (ValueError, OSError, RuntimeError):
            raise self._broken(call, "named a file that is not in its own folder") from None

    def _made(self, path: Path, out_dir: Path, call: Call) -> Path:
        """As `_own`, for a file that must be there: a plain file, since reading a pipe could wait forever."""
        own = self._own(path, out_dir, call)
        try:
            facts = own.lstat()
        except OSError:
            facts = None
        if facts is None or not stat.S_ISREG(facts.st_mode) or not facts.st_size:
            raise self._broken(call, "named a file that is missing or empty")
        return own

    # --- Secrets

    def _holds_a_secret(self, answer: object) -> bool:
        secrets = [secret for secret in self._secrets.values() if len(secret) >= _SECRET_LOOKED_FOR]
        return bool(secrets) and any(secret in text for text in _texts(answer) for secret in secrets)

    def _without_secrets(self, text: str) -> str:
        secrets = sorted(self._secrets.values(), key=len, reverse=True)
        for secret in secrets:
            text = text.replace(secret, "[hidden]")
        # The text may have been cut in the middle of one.
        for secret in secrets:
            for length in range(len(secret) - 1, 3, -1):
                if text.endswith(secret[:length]):
                    text = text[:-length] + "[hidden]"
                    break
        return text


def _is_the_workers(name: str, environment: Mapping[str, str]) -> bool:
    """Whether it is a setting of the worker, or holds a secret that one of its settings points to."""
    return name.startswith(_THE_WORKERS_OWN) or f"env://{name}" in environment.values()


def _texts(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for pair in value.items() for part in pair for text in _texts(part)]
    if isinstance(value, list):
        return [text for part in value for text in _texts(part)]
    return []


def _readable(value: Any, field: str = "") -> Any:
    """The same answer, with the text that a person reads made safe to show and short enough to keep."""
    if isinstance(value, dict):
        return {key: part if key in _THE_TOOLS_OWN else _readable(part, key) for key, part in value.items()}
    if isinstance(value, list):
        return [_readable(part, field) for part in value]
    if isinstance(value, str) and field in _SENTENCES:
        text = _plain(value)
        return text if len(text) <= _SENTENCE_LIMIT else text[: _SENTENCE_LIMIT - 1].rstrip() + "…"
    if isinstance(value, str) and field in _ADDRESSES:
        return _plain(value)
    return value


def _plain(text: str) -> str:
    """One line, without the characters that drive a terminal or turn the text around."""
    return "".join(
        letter
        for letter in " ".join(text.split())
        if unicodedata.category(letter) not in ("Cc", "Cs") and letter not in _TURNS_TEXT_AROUND
    )


def _check_can_be_kept(value: object) -> None:
    """Refuses what JSON allows and the database does not: no such number, a NUL, half a character."""
    if isinstance(value, dict):
        for key, part in value.items():
            _check_can_be_kept(key)
            _check_can_be_kept(part)
    elif isinstance(value, list):
        for part in value:
            _check_can_be_kept(part)
    elif isinstance(value, float) and not math.isfinite(value):
        raise _NotUsable("a number is not a real number")
    elif isinstance(value, int) and abs(value) > _LARGEST_NUMBER:
        raise _NotUsable("a number is too large")
    elif isinstance(value, str) and ("\0" in value or any("\ud800" <= letter <= "\udfff" for letter in value)):
        raise _NotUsable("a text has a character that cannot be stored")
