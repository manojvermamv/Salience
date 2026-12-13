"""Execute a pinned project operation through the existing media boundaries."""

from pathlib import Path
from shutil import which


def dispatch_project_job(project, job: dict, *, registry: Path | None = None,
                         provider: str | None = None, request: Path | None = None,
                         output: Path | None = None, route=None, problem=None, cancelled=None, authorize=None) -> dict:
    from salience.creative.project_queue import CapabilityUnavailable

    revision = job["revision"]
    command = job["payload"]
    action = command["action"]
    if not which("ffprobe") or ((route is not None or action != "generate") and not which("ffmpeg")):
        raise CapabilityUnavailable("configure the local FFmpeg and FFprobe media tools, then retry")
    if action in {"generate", "assemble", "export-audio"}:
        from salience.creative.project_inputs import required_inputs

        manifest = project.load(revision)
        editable = project.editable_plan(manifest)
        needed = (required_inputs(editable, command["kind"], command.get("slot"))
                  if action == "generate" else
                  {item.id: item.kind for item in editable.asset_requirements} if editable else {})
        absent = sorted(needed.keys() - manifest.get("inputs", {}).keys())
        if absent:
            raise CapabilityUnavailable("use bind-asset for " + ", ".join(absent)
                                        + " and queue the resulting revision")
    if action == "generate":
        from salience.creative.project_generation import (
            generate_candidate, preflight_generation,
        )

        kind = command["kind"]
        if problem:
            raise CapabilityUnavailable(problem)
        if route is not None:
            if job.get("route_pin") != route.pin:
                raise ValueError("generation route differs from job pin")
            if output is None:
                raise CapabilityUnavailable("supply a new output path")
            unsupported = set(needed.values()).difference(route.config.worker.approved_input_kinds)
            if unsupported:
                raise CapabilityUnavailable("select a worker approved for inputs: " + ", ".join(sorted(unsupported)))
            return generate_candidate(project, revision, None, route.provider, kind, request, output,
                                      slot=command.get("slot"), route=route, cancelled=cancelled, authorize_delivery=authorize)
        if "planning" in manifest:
            raise CapabilityUnavailable("supply --config and a reviewed request for this configured project")
        if registry is None or not provider:
            raise CapabilityUnavailable(f"configure an approved {kind} registry and provider, then retry")
        preflight = preflight_generation(
            project, revision, registry=registry,
            shot_provider=provider if kind == "shot" else None,
            speech_provider=provider if kind == "speech" else None,
        )
        lane = preflight["workers"].get(kind)
        if lane is None or lane["status"] != "pinned":
            raise CapabilityUnavailable(
                f"{kind} capability unavailable: verify the registry entry, asset kind and executable pin",
            )
        unsupported = set(needed.values()).difference(lane.get("approved_input_kinds", []))
        if unsupported:
            raise CapabilityUnavailable("select a worker approved for inputs: " + ", ".join(sorted(unsupported)))
        if request is None or output is None:
            raise CapabilityUnavailable("supply an operator-reviewed request and new output path, then retry")
        return generate_candidate(
            project, revision, registry, provider, kind, request, output, slot=command.get("slot"),
            cancelled=cancelled,
        )
    if action in {"assemble", "export-audio"}:
        from salience.creative.project_assembly import missing_composition

        missing = missing_composition(editable)
        if missing:
            raise CapabilityUnavailable("composition support required for: " + ", ".join(missing))
        if manifest["speech"] is None:
            raise CapabilityUnavailable("accept a speech track into a revision before queuing this operation")
        if action == "assemble":
            absent = [
                str(shot.sequence) for shot in project.plan_for(manifest).shots
                if str(shot.sequence) not in manifest["shots"]
            ]
            if absent:
                raise CapabilityUnavailable("accept footage for shot slots " + ", ".join(absent)
                                            + " and queue the resulting revision")
    if action == "assemble":
        from salience.creative.project_assembly import assemble_project

        return assemble_project(project, revision, authorize_delivery=authorize)
    if output is None:
        raise CapabilityUnavailable("provide a new export output path, then retry")
    if action == "export":
        from salience.creative.project_profiles import export_revision

        return export_revision(project, revision, command["profile"], output, authorize_delivery=authorize)
    if action == "export-audio":
        from salience.creative.project_avatars import export_audio

        return export_audio(project, revision, output, authorize_delivery=authorize)
    raise ValueError("unknown project queue action")
