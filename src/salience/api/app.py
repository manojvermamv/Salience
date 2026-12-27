import asyncio
import logging
import os
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator, Coroutine
from typing import Any

from fastapi import FastAPI

from salience.api.routes import base, control, health, home, intelligence, loop, page, posts, steady, videos
from salience.api.routes.watch import watch_router
from salience.api.sessions import Sessions
from salience.base.control import ControlPlane
from salience.base.control_memory import InMemoryControlPlane
from salience.base.report import tell_forever
from salience.base.runtime import BaseRuntime, in_memory_runtime, postgres_runtime, posting_loop, run_forever
from salience.base.setup import research_checks
from salience.config import Settings
from salience.posting.runtime import close_places, open_places
from salience.studio.board import configured_studio
from salience.workflows.control_plane import TemporalControlPlane


def create_app(
    *,
    control_token: str,
    control_plane: ControlPlane | None = None,
    base_runtime: BaseRuntime | None = None,
) -> FastAPI:
    # The pages for developers load their scripts from the internet. Where the owner's page is, at the same address, such a
    # script could do all that the page can.
    base_enabled = bool(control_token.strip())
    pages: dict[str, Any] = {"docs_url": None, "redoc_url": None} if base_enabled else {}
    app = FastAPI(title="Salience control plane", version="0.1.0", **pages)
    app.state.control_token = control_token
    app.state.control_plane = control_plane or InMemoryControlPlane()
    # The base authenticates with the control token; an app without one has no base routes.
    app.state.base = (base_runtime or in_memory_runtime(app.state.control_plane)) if base_enabled else None
    app.state.sessions = Sessions()
    app.include_router(health.router)
    if base_enabled:
        app.include_router(base.router)
        app.include_router(videos.router)
        app.include_router(posts.router)
        app.include_router(steady.router)
        app.include_router(home.router)
        app.include_router(loop.router)
        app.include_router(page.router)
    app.include_router(control.router)
    app.include_router(intelligence.router)
    return app


def _show_the_base_in_the_log() -> None:
    """Nothing configures logging here, and then only warnings are shown. What the base tells the log has to be seen: its
    notifications, and the number and hash of the record's newest entry."""
    base_log = logging.getLogger("salience.base")
    if base_log.hasHandlers():
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s: %(name)s: %(message)s"))
    base_log.addHandler(handler)
    base_log.setLevel(logging.INFO)


def _run_base_in_background(app: FastAPI) -> None:
    app.state.base_runner_task = None
    if app.state.base is None or os.environ.get("BASE_RUNNER_ENABLED", "true") == "false":
        return
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[Any]:
        async with inner(application) as state:
            runtime: BaseRuntime = application.state.base
            loops: list[Coroutine[Any, Any, None]] = [run_forever(runtime)]
            if runtime.posting is not None:
                loops += [posting_loop(runtime.posting), tell_forever(runtime)]
            tasks = [asyncio.create_task(loop) for loop in loops]
            application.state.base_runner_task = tasks[0]
            application.state.posting_task = tasks[1] if len(tasks) > 1 else None
            try:
                yield state
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if runtime.posting is not None:
                    await close_places(runtime.posting.places)

    app.router.lifespan_context = lifespan


def create_configured_app() -> FastAPI:
    _show_the_base_in_the_log()
    settings = Settings.from_environment()
    control_plane = TemporalControlPlane(
        database_url=settings.database_url,
        temporal_target=settings.temporal_target,
        task_queue=settings.worker_task_queue,
    )
    app = create_app(
        control_token=os.environ["CONTROL_PLANE_TOKEN"],
        control_plane=control_plane,
        base_runtime=postgres_runtime(
            control_plane,
            settings.database_url,
            webhook_url=os.environ.get("BASE_NOTIFY_WEBHOOK_URL") or None,
            studio=configured_studio(settings.database_url, settings.studio_tools, settings.studio_files_dir),
            places=open_places(settings, os.environ),
            setup=research_checks(settings),
        ),
    )
    if settings.own_page_dir is not None:
        # Also when no goal may post there any more, so that what is there can still be watched.
        app.include_router(watch_router(settings.own_page_dir, settings.own_page_address))
    _run_base_in_background(app)
    return app
