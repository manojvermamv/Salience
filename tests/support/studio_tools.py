"""Stand-in tools for the studio: programs written on the spot, a tool that says what a test scripts, a good free
voice and a good paid shot maker with a pretend service behind it."""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from salience.studio.contracts import (
    Ability,
    Cancelled,
    Charge,
    Job,
    Limits,
    MadeFile,
    Option,
    Order,
    Plan,
    ShotOrder,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from support.tool_contract import ToolCases

FREE = Charge(kind="free")
PAID = Charge(
    kind="per_second", micros=50_000, source_url="https://maker.example/prices", checked_on=date(2026, 12, 23)
)


def write_program(folder: Path, body: str, name: str = "tool") -> Path:
    """An executable that runs `body` as Python. It starts quickly, since it loads no installed packages."""
    path = folder / name
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path


class ScriptedTool:
    """Answers `check` and `plan` as a test scripts them, and records every call. An exception is raised; a number is
    how many seconds it takes before it says that all is well."""

    def __init__(
        self,
        tool_id: str,
        *,
        ability: Ability = "shot",
        charge: Charge = FREE,
        check: str | Exception | float | None = None,
        plan: Plan | Exception | float | None = None,
        secrets: Sequence[str] = (),
        hosts: Sequence[str] = (),
    ) -> None:
        self.card = ToolCard(
            tool_id=tool_id,
            version="1",
            name=tool_id.replace("-", " ").capitalize(),
            ability=ability,
            origin="recorded" if ability in ("shot", "music") else None,
            charge=charge,
            cancel="never",
            same_key_same_job=True,
            secrets=tuple(secrets),
            hosts=tuple(hosts),
        )
        self._check = check
        self._plan = plan
        self.calls: list[str] = []
        self.closed = False

    async def check(self) -> str | None:
        self.calls.append("check")
        if isinstance(self._check, Exception):
            raise self._check
        if isinstance(self._check, float):
            await asyncio.sleep(self._check)
            return None
        return self._check

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        self.calls.append("plan")
        if isinstance(self._plan, Exception):
            raise self._plan
        if isinstance(self._plan, float):
            await asyncio.sleep(self._plan)
        if isinstance(self._plan, Plan):
            return self._plan
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.calls.append("start")
        raise ToolBroken("It is only for planning.")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        self.calls.append("look")
        raise ToolBroken("It is only for planning.")

    async def cancel(self, job_id: str) -> Cancelled:
        self.calls.append("cancel")
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        self.closed = True


# --- A good free tool: it runs here and has finished by the time `start` answers


class FreeVoice:
    CARD = ToolCard(
        tool_id="free-voice",
        version="1",
        name="Free voice",
        ability="voice",
        limits=Limits(max_characters=200, languages=("en", "de"), speed=(0.8, 1.2), word_times=True),
        charge=FREE,
        cancel="never",
        same_key_same_job=True,
    )

    def __init__(self, spoken: list[str]) -> None:
        self.spoken = spoken  # one entry for each time it really spoke

    @property
    def card(self) -> ToolCard:
        return self.CARD

    async def check(self) -> str | None:
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, VoiceOrder)
        limits = self.CARD.limits
        assert limits.max_characters is not None and limits.speed is not None
        if len(order.text) > limits.max_characters:
            return Plan(why_not=f"It can say {limits.max_characters} characters at once, and this is more.")
        if order.language not in limits.languages:
            return Plan(why_not="It speaks only English and German.")
        if not limits.speed[0] <= order.speed <= limits.speed[1]:
            return Plan(why_not="It can speak between 0.8 and 1.2 times its own speed.")
        return Plan(options=(Option(settings={"voice": "plain", "speed": order.speed}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        assert isinstance(order, VoiceOrder)
        if not (out_dir / "speech.wav").exists():
            self.spoken.append(key)
            (out_dir / "speech.wav").write_bytes(b"RIFF" + order.text.encode())
        return await self.look(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not (out_dir / "speech.wav").exists():
            return Job(job_id=job_id, state="unknown", reason="It never spoke this.")
        return Job(
            job_id=job_id,
            state="done",
            files=(MadeFile(path=out_dir / "speech.wav", media_type="audio/wav"),),
            words=(WordTime(text="Robots", start_ms=0, end_ms=300), WordTime(text="weld.", start_ms=300, end_ms=700)),
            charged_micros=0,
        )

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        pass


def free_voice_cases(out_dir: Path, spoken: list[str]) -> ToolCases:
    return ToolCases(
        order=VoiceOrder(text="Robots weld.", language="en"), out_dir=out_dir, started=lambda: len(spoken)
    )


# --- A good paid tool, and the service it pays


@dataclass
class _ServiceJob:
    key: str
    price: int
    state: Literal["queued", "running", "done", "cancelled"] = "queued"


class PretendService:
    """A maker's server in memory. Like real ones, it queues jobs, knows a repeated key, and can be out of reach or
    lose the answer to a job that it did take. What goes wrong is told with the caller's secret in it."""

    def __init__(self) -> None:
        self.jobs: dict[str, _ServiceJob] = {}
        self._out_of_reach = False
        self._loses_answers = False

    def started(self) -> int:
        return len(self.jobs)

    def ask(self, secret: str) -> None:
        if self._out_of_reach:
            raise ConnectionError(f"no route to https://maker.example/?key={secret}")

    def submit(self, secret: str, key: str, price: int) -> str:
        self.ask(secret)
        for job_id, job in self.jobs.items():
            if job.key == key:
                return job_id
        return self.add(secret, key, price)

    def add(self, secret: str, key: str, price: int) -> str:
        job_id = f"job-{len(self.jobs) + 1}"
        self.jobs[job_id] = _ServiceJob(key, price)
        if self._loses_answers:
            raise ConnectionError(f"connection lost while reading https://maker.example/?key={secret}")
        return job_id

    def stop(self, job_id: str) -> bool:
        """Only a job that still waits in the queue can be stopped."""
        if self.jobs[job_id].state == "queued":
            self.jobs[job_id].state = "cancelled"
        return self.jobs[job_id].state == "cancelled"

    def run(self, job_id: str) -> None:
        if self.jobs[job_id].state == "queued":
            self.jobs[job_id].state = "running"

    def finish(self, job_id: str) -> None:
        if self.jobs[job_id].state != "cancelled":
            self.jobs[job_id].state = "done"

    @contextmanager
    def out_of_reach(self) -> Iterator[None]:
        self._out_of_reach = True
        yield
        self._out_of_reach = False

    @contextmanager
    def losing_answers(self) -> Iterator[None]:
        self._loses_answers = True
        yield
        self._loses_answers = False


class PaidMaker:
    CARD = ToolCard(
        tool_id="paid-maker",
        version="1",
        name="Paid maker",
        ability="shot",
        origin="generated",
        limits=Limits(min_seconds=2, max_seconds=10, aspects=("9:16", "16:9"), reference_images=1),
        charge=PAID,
        cancel="before_it_runs",
        same_key_same_job=True,
        secrets=("MAKER_KEY",),
        hosts=("maker.example",),
    )

    def __init__(self, service: PretendService, secret: str) -> None:
        self.service = service
        self.secret = secret

    @property
    def card(self) -> ToolCard:
        return self.CARD

    async def check(self) -> str | None:
        try:
            self.service.ask(self.secret)
        except ConnectionError:
            return "Its service cannot be reached."
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        assert isinstance(order, ShotOrder)
        if not 2 <= order.seconds <= 10:
            return Plan(why_not="It makes shots of 2 to 10 seconds.")
        if order.aspect not in self.CARD.limits.aspects:
            return Plan(why_not=f"It cannot make a picture of {order.aspect}.")
        if len(order.pictures) > 1:
            return Plan(why_not="It takes one picture of a character, not more.")
        differs = []
        if order.camera.move or order.camera.framing:
            differs.append("It cannot follow a camera move, so that is left out.")
        if order.first_frame or order.last_frame:
            differs.append("It cannot begin or end with a given picture, so that is left out.")
        if order.seed is not None:
            differs.append("It takes no seed, so making it again gives another clip.")
        price = round(order.seconds * 50_000)
        settings = {"prompt": order.wanted, "seconds": order.seconds}
        return Plan(options=(Option(settings=settings, price_micros=price, differs=tuple(differs)),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        assert option.price_micros is not None
        (out_dir / "request.json").write_text(json.dumps(option.settings), encoding="utf-8")
        try:
            job_id = self.submit(key, option.price_micros, out_dir)
        except ConnectionError:
            raise ToolBroken("Paid maker did not answer.", may_have_started=True) from None
        return Job(job_id=job_id, state="working")

    def submit(self, key: str, price: int, out_dir: Path) -> str:
        return self.service.submit(self.secret, key, price)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        try:
            self.service.ask(self.secret)
        except ConnectionError:
            raise ToolBroken("Paid maker did not answer.") from None
        job = self.service.jobs.get(job_id)
        if job is None:
            return Job(job_id=job_id, state="unknown", reason="Its service does not know this job.")
        if job.state == "cancelled":
            return Job(job_id=job_id, state="cancelled", charged_micros=0)
        if job.state != "done":
            return Job(job_id=job_id, state="working")
        (out_dir / "clip.mp4").write_bytes(b"moving picture")
        files = (MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),)
        return Job(job_id=job_id, state="done", files=files, charged_micros=job.price)

    async def cancel(self, job_id: str) -> Cancelled:
        try:
            self.service.ask(self.secret)
        except ConnectionError:
            raise ToolBroken("Paid maker did not answer.") from None
        if self.service.jobs[job_id].state in ("done", "cancelled"):
            return Cancelled(result="too_late")
        return Cancelled(result="cancelled" if self.service.stop(job_id) else "still_running")

    async def aclose(self) -> None:
        pass


def paid_maker_cases(out_dir: Path, service: PretendService, secret: str) -> ToolCases:
    return ToolCases(
        order=ShotOrder(wanted="A robot arm welds a car door", seconds=4, aspect="9:16"),
        out_dir=out_dir,
        started=service.started,
        secrets={"MAKER_KEY": secret},
        run=service.run,
        finish=service.finish,
        troubles=(service.out_of_reach, service.losing_answers),
    )
