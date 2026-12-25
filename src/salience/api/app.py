import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID
from collections.abc import Coroutine, Mapping
from typing import Any

from fastapi import FastAPI

from salience.api.routes import agents, base, control, creative, health, home, intelligence, loop, page, posts, publication, steady, videos
from salience.agents.execution import AgentService
from salience.agents.fixtures import fixture_agent_service
from salience.api.routes.watch import watch_router
from salience.api.sessions import Sessions
from salience.base.control import ControlPlane
from salience.base.control_memory import InMemoryControlPlane
from salience.base.report import tell_forever
from salience.base.runtime import BaseRuntime, in_memory_runtime, postgres_runtime, posting_loop, run_forever
from salience.base.setup import research_checks
from salience.config import Settings
from salience.posting.runtime import close_places, open_places
from salience.creative.providers import CreativeProvider
from salience.creative.repository import CreativeRepository
from salience.publication.contracts import PublisherAdapter
from salience.publication.repository import PublicationRepository
from salience.studio.board import configured_studio
from salience.workflows.control_plane import TemporalControlPlane


def _configured_avatar_store():
    bucket = os.environ.get("SALIENCE_AVATAR_OBJECT_BUCKET")
    endpoint = os.environ.get("OBJECT_STORE_ENDPOINT")
    if not bucket:
        return None
    if not endpoint:
        raise ValueError("avatar storage requires an explicit object store endpoint")

    import boto3
    from botocore.config import Config
    from salience.storage.s3 import InMemoryArtifactRecorder, S3ObjectStore

    client = boto3.client("s3", endpoint_url=endpoint, config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1},
    ))
    return S3ObjectStore(client=client, bucket=bucket, artifact_recorder=InMemoryArtifactRecorder())


def create_app(
    *,
    control_token: str,
    control_plane: ControlPlane | None = None,
    agent_service: AgentService | None = None,
    creative_providers: Mapping[str, CreativeProvider] | None = None,
    creative_repository: CreativeRepository | None = None,
    publisher_adapters: Mapping[str, PublisherAdapter] | None = None,
    publication_repository: PublicationRepository | None = None,
    legacy_intelligence_router=None,
    legacy_control_router=None,
    legacy_creative_router=None,
    legacy_publication_router=None,
    project_jobs=None,
    base_runtime: BaseRuntime | None = None,
) -> FastAPI:
    # The pages for developers load their scripts from the internet. Where the owner's page is, at the same address, such a
    # script could do all that the page can.
    base_enabled = bool(control_token.strip())
    pages = {"docs_url": None, "redoc_url": None} if base_enabled else {}
    app = FastAPI(title="Salience control plane", version="0.1.0", **pages)
    app.state.control_token = control_token
    app.state.control_plane = control_plane or InMemoryControlPlane()
    # The base contract authenticates with the control token; an app without one (P0) has no base routes.
    app.state.base = (base_runtime or in_memory_runtime(app.state.control_plane)) if base_enabled else None
    app.state.sessions = Sessions()
    app.state.agent_service = agent_service or fixture_agent_service()
    app.state.creative_providers = dict(creative_providers or {})
    app.state.creative_repository = creative_repository
    app.state.publisher_adapters = dict(publisher_adapters or {})
    app.state.publication_repository = publication_repository
    if project_jobs is not None:
        if not control_token.strip() or legacy_creative_router is not None:
            raise ValueError("private project jobs require a dedicated authenticated control app")
        if project_jobs.read_token is not None and (
            not project_jobs.read_token.strip() or control_token == project_jobs.read_token
        ):
            raise ValueError("project observer credentials must be distinct and non-empty")
        app.include_router(project_jobs.router())
    app.include_router(health.router)
    if base_enabled:
        app.include_router(base.router)
        app.include_router(videos.router)
        app.include_router(posts.router)
        app.include_router(steady.router)
        app.include_router(home.router)
        app.include_router(loop.router)
        app.include_router(page.router)
    app.include_router(legacy_control_router or control.router)
    app.include_router(agents.router)
    app.include_router(legacy_intelligence_router or intelligence.router)
    app.include_router(legacy_creative_router or creative.router)
    app.include_router(legacy_publication_router or publication.router)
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
    async def lifespan(application: FastAPI):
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
    mode = os.environ.get("SALIENCE_DEPLOYMENT_MODE", "fixture")
    registry = "SALIENCE_PROJECT_REGISTRY" in os.environ
    if registry and mode != "fixture":
        raise ValueError("program registry requires fixture mode")
    if mode == "p0":
        from salience.api.p0 import create_p0_app

        if os.environ.get("SALIENCE_TENANCY") != "single-workspace" or os.environ.get("SALIENCE_EFFECTS_ENABLED", "false") != "false":
            raise ValueError("P0 requires single-workspace tenancy and disabled effects")
        return create_p0_app(
            database_url=os.environ["DATABASE_URL"],
            workspace_id=UUID(os.environ["SALIENCE_WORKSPACE_ID"]),
            issuer=os.environ["SALIENCE_IDENTITY_ISSUER"],
            audience=os.environ["SALIENCE_IDENTITY_AUDIENCE"],
            public_key=Path(os.environ["SALIENCE_IDENTITY_PUBLIC_KEY_FILE"]).read_text(),
            avatar_object_store=_configured_avatar_store(),
        )
    if mode != "fixture":
        raise ValueError("production deployment is not qualified; use isolated P0 or private fixture mode")
    if registry or os.environ.get("SALIENCE_PARALLEL_AGENT_TEAMS_ENABLED", "false") == "true" or os.environ.get("V4_LEGACY_DISPATCH_ENABLED", "false") == "true":
        from salience.api.p0 import create_p0_app

        app = create_p0_app(
            database_url=os.environ["DATABASE_URL"],
            workspace_id=UUID(os.environ["SALIENCE_WORKSPACE_ID"]),
            issuer=os.environ["SALIENCE_IDENTITY_ISSUER"],
            audience=os.environ["SALIENCE_IDENTITY_AUDIENCE"],
            public_key=Path(os.environ["SALIENCE_IDENTITY_PUBLIC_KEY_FILE"]).read_text(),
            enable_parallel_agent_teams=os.environ.get("SALIENCE_PARALLEL_AGENT_TEAMS_ENABLED", "false") == "true",
            enable_legacy_dispatch=os.environ.get("V4_LEGACY_DISPATCH_ENABLED", "false") == "true",
            legacy_fixture_queue=os.environ.get("V4_LEGACY_FIXTURE_QUEUE"),
            legacy_temporal_target=os.environ["TEST_TEMPORAL_TARGET"] if os.environ.get("V4_LEGACY_TEMPORAL_SCHEDULES","false")=="true" else None,
            avatar_object_store=_configured_avatar_store(),
        )
        if registry:
            from salience.api.routes.hosted_project import hosted_router
            from salience.creative.project_host import ProjectHost

            app.include_router(hosted_router(
                ProjectHost.configured(), temporal_target=os.environ["TEMPORAL_TARGET"],
                task_queue=os.environ["WORKER_TASK_QUEUE"],
            ))
            app.state.project_registry = True
        return app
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
        creative_repository=CreativeRepository(settings.database_url),
        publication_repository=PublicationRepository(settings.database_url),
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

    if "SALIENCE_PROJECT_ROOT" in os.environ:
        from salience.api.routes.hosted_project import hosted_router
        from salience.creative.project_host import ProjectHost

        owner = os.environ.get("SALIENCE_PROJECT_OWNER_TOKEN", "")
        if owner.strip() == app.state.control_token.strip():
            raise ValueError("project owner and preview control credentials must differ")
        app.include_router(hosted_router(
            ProjectHost.configured(), temporal_target=settings.temporal_target,
            task_queue=settings.worker_task_queue, owner_token=owner,
        ))
    return app
