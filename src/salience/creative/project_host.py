"""Private projects shared by the fixture control plane and its approved workers."""
from dataclasses import dataclass, field, replace
from collections.abc import Callable
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import UUID

from salience.creative.project_dispatch import dispatch_project_job
from salience.creative.project_providers import media_route
from salience.creative.project_queue import ProjectQueue
from salience.creative.project_store import Project, _check_private_directory, _write_bytes


@dataclass(frozen=True)
class ProjectHost:
    project: Project
    policy: Path
    exchange: Path
    workspace: UUID
    program: UUID
    actor: UUID | None = None
    authority: Callable | None = field(default=None, repr=False)

    @classmethod
    def configured(cls):
        if "SALIENCE_PROJECT_REGISTRY" in os.environ:
            return ProgramHosts.configured()
        if "SALIENCE_PROJECT_ROOT" not in os.environ:
            return None
        if (os.environ.get("SALIENCE_EFFECTS_ENABLED") != "false"
                or os.environ.get("SALIENCE_DEPLOYMENT_MODE", "fixture") != "fixture"):
            raise ValueError("project jobs require explicitly disabled fixture effects")
        root = Path(os.environ["SALIENCE_PROJECT_ROOT"])
        exchange = Path(os.environ["SALIENCE_PROJECT_EXCHANGE"])
        policy = Path(os.environ["SALIENCE_PROJECT_POLICY"])
        if (root.resolve() != root or policy.resolve() != policy or exchange.resolve() != exchange
                or exchange.is_relative_to(root)):
            raise ValueError("use canonical private paths and an exchange outside the project")
        return cls(Project(root), policy, exchange, UUID(os.environ["SALIENCE_PROJECT_WORKSPACE"]),
                   UUID(os.environ["SALIENCE_PROJECT_PROGRAM"])).bind()

    def bind(self):
        _check_private_directory(self.exchange)
        project, root = self.project, self.project.root
        project.show()
        with project._lock():
            binding = root / ".host-owner"
            if not os.path.lexists(binding):
                _write_bytes(binding, self.owner)
            self.check_owner()
        return self

    @property
    def owner(self):
        return f"{self.workspace}/{self.program}".encode()

    def check_owner(self):
        binding = self.project.root / ".host-owner"
        if binding.resolve() != binding or binding.read_bytes() != self.owner:
            raise ValueError("project already bound to a different owner")

    def authorize(self, scope="control:write"):
        if self.actor is not None:
            if self.authority is None:
                raise PermissionError("missing program authority")
            self.authority(self, scope)

    def inspect(self, key):
        self.check_owner()
        job = ProjectQueue(self.project).status(key)
        if job["payload"]["action"] == "generate" and not (job["route_pin"] or job["pending_request_sha256"]):
            raise ValueError("operator pin required")
        if "avatar_selection" in self.project.load(job["revision"]):
            raise ValueError("personal projects are unavailable on this worker")
        return job

    def command(self, job, attempts, reconcile):
        return dict(**({"actor": str(self.actor)} if self.actor else {}),
                    workspace=str(self.workspace), program=str(self.program), dry_run=True,
                    reconcile=reconcile, attempts=attempts,
                    **{k: job[k] for k in ("job_id", "revision_sha256", "route_pin", "payload")})

    def approval(self, command):
        raw = json.dumps(command, sort_keys=True, separators=(",", ":")).encode()
        digest = sha256(raw).hexdigest()
        return self.project._directory("queue") / f"approval-{digest}.permit", raw

    def approve(self, command):
        path, raw = self.approval(command)
        _write_bytes(path, raw)
        return "salience-project-" + path.stem

    def execute(self, command, stop=None):
        key = UUID(command["job_id"])
        job = self.inspect(key)
        attempts = command["attempts"]
        expected = self.command(job, attempts, command["reconcile"])
        path, raw = self.approval(expected)
        if expected != command or path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("unapproved project command")
        queue = ProjectQueue(self.project)
        if job["attempts"] != attempts or job["status"] in {"succeeded", "cancelled"}:
            return job
        _check_private_directory(self.exchange)
        if self.exchange.resolve() != self.exchange:
            raise ValueError("exchange changed")
        kind = job["payload"].get("kind")
        request = self.exchange / f"{key}.json"
        audio = kind == "speech" or job["payload"]["action"] == "export-audio"
        output = request.with_suffix(".wav" if audio else ".mp4")
        route = None
        if kind and not job["route_pin"]:
            raise ValueError("operator pin required")
        if kind:
            try:
                route = media_route(self.policy, kind, request, job["route_pin"]["provider"])
            except (OSError, ValueError):
                pass  # The queue records missing or mismatched pins as unavailable.
        def cancelled():
            if stop is not None and stop.is_set():
                queue.cancel(key)
            return queue.cancelled(key)

        def dispatch(record):
            self.authorize()
            return dispatch_project_job(self.project, record, route=route, request=request,
                                        output=output, cancelled=cancelled, authorize=self.authorize)

        return queue.run(key, dispatch, retry=attempts > 0, reconcile=command["reconcile"],
                         expected_attempts=attempts, route_pin=route.pin if route else None)


@dataclass(frozen=True)
class ProgramHosts:
    """One effects-disabled workspace with operator-configured program directories."""
    programs: dict[UUID, ProjectHost]
    database_url: str = field(repr=False)

    @classmethod
    def configured(cls):
        from salience.creative.project_generation import _read_json_bytes, _unique_json_keys

        if (os.environ.get("SALIENCE_DEPLOYMENT_MODE") != "fixture"
                or os.environ.get("SALIENCE_EFFECTS_ENABLED") != "false"
                or any(k in os.environ for k in ("SALIENCE_PROJECT_ROOT", "SALIENCE_PROJECT_OWNER_TOKEN",
                                                  "SALIENCE_PROJECT_PROGRAM", "SALIENCE_PROJECT_WORKSPACE",
                                                  "SALIENCE_PROJECT_POLICY", "SALIENCE_PROJECT_EXCHANGE"))):
            raise ValueError("program registry requires dedicated effects-disabled JWT fixture mode")
        workspace = UUID(os.environ["SALIENCE_WORKSPACE_ID"])
        source = Path(os.environ["SALIENCE_PROJECT_REGISTRY"])
        if source.resolve() != source:
            raise ValueError("registry must use a canonical absolute path")
        rows = json.loads(_read_json_bytes(source, operator_owned=True), object_pairs_hook=_unique_json_keys)
        if not isinstance(rows, list) or not rows:
            raise ValueError("expected program registry entries")
        programs = {}
        directories = []
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {"program", "root", "exchange", "policy"}
                    or not all(isinstance(x, str) and x for x in row.values())):
                raise ValueError("invalid program registration")
            program = UUID(row["program"])
            root, exchange, policy = (Path(row[k]) for k in ("root", "exchange", "policy"))
            if program in programs or any(p.resolve() != p for p in (root, exchange, policy)):
                raise ValueError("duplicate program or unsafe path")
            for path in (root, exchange):
                _check_private_directory(path)
                if any(path.is_relative_to(p) or p.is_relative_to(path) for p in directories):
                    raise ValueError("project and exchange directories must be disjoint")
                directories.append(path)
            programs[program] = ProjectHost(Project(root), policy, exchange, workspace, program)
        if any(f.is_relative_to(path) for path in directories for f in [source, *(h.policy for h in programs.values())]):
            raise ValueError("keep operator policy outside project storage")
        for host in programs.values():
            host.bind()
        return cls(programs, os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))

    def authorize(self, host, scope):
        import psycopg
        from psycopg.rows import dict_row
        from salience.creative.avatar_inventory import AvatarInventory

        with psycopg.connect(self.database_url, connect_timeout=3, row_factory=dict_row) as db:
            db.execute("SET LOCAL statement_timeout = '3s'")
            AvatarInventory._require_owner(db, host.workspace, host.program, host.actor, scope)

    def for_actor(self, program, workspace, actor):
        host = self.programs.get(program)
        if host is None or workspace != host.workspace or not isinstance(actor, UUID):
            raise PermissionError("program unavailable")
        return replace(host, actor=actor, authority=self.authorize)

    def execute(self, command, stop=None):
        if not command.get("actor"):
            raise PermissionError("missing actor")
        host = self.for_actor(UUID(command["program"]), UUID(command["workspace"]), UUID(command["actor"]))
        host.authorize()
        return host.execute(command, stop)
