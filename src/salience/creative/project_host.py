"""One operator-bound project shared by the preview API and its local worker."""
from dataclasses import dataclass
from functools import partial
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

    @classmethod
    def configured(cls):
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
        _check_private_directory(exchange)
        project = Project(root)
        project.show()
        host = cls(project, policy, exchange, UUID(os.environ["SALIENCE_PROJECT_WORKSPACE"]),
                   UUID(os.environ["SALIENCE_PROJECT_PROGRAM"]))
        with project._lock():
            binding = root / ".host-owner"
            if not os.path.lexists(binding):
                _write_bytes(binding, host.owner)
            host.check_owner()
        return host

    @property
    def owner(self):
        return f"{self.workspace}/{self.program}".encode()

    def check_owner(self):
        binding = self.project.root / ".host-owner"
        if binding.resolve() != binding or binding.read_bytes() != self.owner:
            raise ValueError("project already bound to a different owner")

    def inspect(self, key):
        self.check_owner()
        job = ProjectQueue(self.project).status(key)
        if job["payload"]["action"] == "generate" and not (job["route_pin"] or job["pending_request_sha256"]):
            raise ValueError("operator pin required")
        if "avatar_selection" in self.project.load(job["revision"]):
            raise ValueError("personal projects are unavailable on this worker")
        return job

    def command(self, job, attempts, reconcile):
        return dict(workspace=str(self.workspace), program=str(self.program), dry_run=True,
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

        dispatch = partial(dispatch_project_job, self.project, route=route, request=request,
                           output=output, cancelled=cancelled)
        return queue.run(key, dispatch, retry=attempts > 0, reconcile=command["reconcile"],
                         expected_attempts=attempts, route_pin=route.pin if route else None)
