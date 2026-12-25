"""The API with the base in memory and real files, as the page and an agent meet it."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.api.dependencies import ControlContentProgram, ControlWorkspace
from salience.posting.contracts import Place
from salience.studio.contracts import Source
from salience.studio.production import recipe, shot_part
from salience.studio.store import Ending
from support.posting_pipeline import OwnPaper, PostingEnv
from support.studio_productions import ORDER, card, option
from support.video_pipeline import PROG, SHOTS, WS

TOKEN = "a-token-that-nobody-may-see"
OWNER = {"Authorization": f"Bearer {TOKEN}"}
HERE = "http://127.0.0.1:8000"
FROM_THE_PAGE = {"Origin": HERE}
PAGE_KEY = "X-Salience-Page"


class House:
    """A browser on this computer is `browser()`, and whoever holds the token is `by_token`."""

    def __init__(self, folder: Path, places: Mapping[str, Place] | None = None) -> None:
        self.folder = folder
        self.env = PostingEnv(folder, {"own-page": OwnPaper()} if places is None else places)
        # The one place in which videos from a few words are made is the one that this pipeline has claims for.
        self.env.pipeline._workspaces[WS] = ControlWorkspace(workspace_id=WS, slug="my-videos", display_name="")
        self.env.pipeline._content_programs[(WS, "my-videos")] = ControlContentProgram(
            content_program_id=PROG, workspace_id=WS, slug="my-videos", name="", niche=""
        )
        # Such an order names no actions, so no shot shows one.
        self.env.pipeline.shots = tuple(shot.model_copy(update={"action": None}) for shot in SHOTS)
        self.app: FastAPI = create_app(
            control_token=TOKEN, control_plane=self.env.pipeline, base_runtime=self.env.runtime
        )
        self.app.state.sessions.clock = self.env.clock
        self.by_token = TestClient(self.app, base_url=HERE, headers=OWNER)

    def browser(self, address: str = HERE) -> TestClient:
        return TestClient(self.app, base_url=address)

    def code(self, headers: Mapping[str, str] = OWNER) -> str:
        given = self.browser().post("/v1/base/session/code", headers=dict(headers))
        assert given.status_code == 201, given.text
        return str(given.json()["code"])

    def signed_in(self, headers: Mapping[str, str] = OWNER) -> TestClient:
        """A browser in which the page was opened. It sends its origin with every request, as a page does."""
        browser = self.browser()
        browser.headers.update(FROM_THE_PAGE)
        taken = browser.post("/v1/base/session", json={"code": self.code(headers)})
        assert taken.status_code == 200, taken.text
        browser.headers[PAGE_KEY] = taken.json()["key"]
        return browser

    def start(self, **asked: Any) -> dict[str, Any]:
        started = self.by_token.post("/v1/base/videos", json={"about": "Robots that weld", **asked})
        assert started.status_code == 202, started.text
        body: dict[str, Any] = started.json()
        return body

    def film(self, production_id: str, **source: Any) -> str:
        """One shot of a video gets a film from elsewhere, and the video is finished anew with it. Gives the film's hash."""

        async def give() -> str:
            store, clock = self.env.videos, self.env.clock
            video = await store.get(production_id)
            part = shot_part(video.shots[0].shot_id)
            kept = []
            for name in ("film", "finished"):
                path = self.folder / f"{name}-{production_id}.mp4"
                path.write_bytes(b"\0\0\0\x18ftypmp42" + f"{name} {production_id}".encode())
                kept.append(await self.env.files.keep(path))
            take, _ = await store.claim_take(
                production_id, part, recipe(video, part), try_number=1, card=card(), order=ORDER, option=option(0)
            )
            await store.start_begun(take.take_id)
            await store.job_started(take.take_id, "job")
            told = {
                "item": "bee", "page_url": "https://films.example/bee", "title": "A bee on a flower",
                "author": "Ada Example", "licence": "cc-by", "licence_url": "https://licences.example/by",
                "read_at": clock(),
            }  # fmt: skip
            ending = Ending(
                state="ready", charged_micros=0, file_sha256=kept[0], seconds=4.0,
                source=Source.model_validate(told | source),
            )
            await store.take_ended(take.take_id, ending, job_id="job")
            render = await store.add_render(video, file_sha256=kept[1], seconds=12.0, takes={part: take.take_id})
            await store.render_checked(render.render_id, self.env.pipeline.findings(video))
            return kept[0]

        return asyncio.run(give())

    def home(self) -> dict[str, Any]:
        shown = self.by_token.get("/v1/base/home")
        assert shown.status_code == 200, shown.text
        body: dict[str, Any] = shown.json()
        return body

    def answer(self, approval_id: str, action: str = "approve") -> None:
        shown = self.by_token.get(f"/v1/base/approvals/{approval_id}").json()
        body = {"action": action, "reason": "Looked at it", "subject_sha256": shown["subject_sha256"]}
        answered = self.by_token.post(f"/v1/base/approvals/{approval_id}/decision", json=body)
        assert answered.status_code == 200, answered.text

    def tick(self, **time: float) -> None:
        """What the two runners do in one round, after this time."""

        async def work() -> None:
            self.env.clock.forward(**time)
            await self.env.posting.sender.send_due()
            await self.env.posting.sender.look_due()
            await self.env.orch.tick()

        asyncio.run(work())
