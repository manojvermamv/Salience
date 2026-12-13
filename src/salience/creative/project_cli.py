"""Local creative project CLI entry points."""

from pathlib import Path


def add_project_parser(parser):
    from uuid import UUID
    from salience.creative.editable_plan import add_planning_parser

    parser.add_argument("--directory", type=Path, help="private local project directory")
    commands = parser.add_subparsers(dest="project_command", required=True)
    add_planning_parser(commands)
    init = commands.add_parser("init")
    init.add_argument("--plan", type=Path, required=True)
    draft = commands.add_parser("draft")
    draft.add_argument("--brief", type=Path, required=True)
    draft.add_argument("--planner-executable", type=Path, required=True)
    draft.add_argument("--planner-sha256", required=True)
    draft.add_argument("--timeout-seconds", type=int, default=60)
    edit = commands.add_parser("edit-plan")
    edit.add_argument("--plan", type=Path, required=True)
    edit.add_argument("--revision", type=int, required=True)
    commands.add_parser("show")
    identity = commands.add_parser("select-avatars")
    identity.add_argument("--revision", type=int, required=True)
    identity.add_argument("--selection", type=Path, required=True)
    bind = commands.add_parser("bind-asset", help="bind a rights-cleared non-identity generation input")
    bind.add_argument("name")
    bind.add_argument("source", type=Path)
    bind.add_argument("--revision", type=int, required=True)
    bind.add_argument("--rights", required=True)
    bind.add_argument("--attested-by", required=True)
    put = commands.add_parser("put")
    put.add_argument("kind", choices=("shot", "speech", "captions"))
    put.add_argument("source", type=Path)
    put.add_argument("--slot", type=int)
    put.add_argument("--revision", type=int, required=True)
    put.add_argument("--rights", required=True)
    put.add_argument("--attested-by", required=True)
    preflight = commands.add_parser("preflight-generation")
    preflight.add_argument("--revision", type=int, required=True)
    preflight.add_argument("--mode", choices=("ai", "manual"), default="ai")
    preflight.add_argument("--registry", type=Path)
    preflight.add_argument("--shot-provider")
    preflight.add_argument("--speech-provider")
    generate = commands.add_parser("generate")
    generate.add_argument("kind", choices=("shot", "speech"))
    generate.add_argument("--slot", type=int)
    generate.add_argument("--revision", type=int, required=True)
    generate.add_argument("--registry", type=Path, required=True)
    generate.add_argument("--provider", required=True)
    generate.add_argument("--request", type=Path, required=True)
    generate.add_argument("--output", type=Path, required=True)
    for name in ("assemble", "review", "serve"):
        command = commands.add_parser(name)
        command.add_argument("--revision", type=int, required=True)
        if name == "review":
            command.add_argument("--review", type=Path, required=True)
            command.add_argument("--reviewer", required=True)
        if name == "serve":
            command.add_argument("--port", type=int, default=18110)
    check = commands.add_parser("check-export")
    check.add_argument("profile", choices=("youtube-shorts", "instagram-reels", "tiktok"))
    check.add_argument("file", type=Path)
    export = commands.add_parser("export")
    export.add_argument("profile", choices=("youtube-shorts", "instagram-reels", "tiktok"))
    export.add_argument("--revision", type=int, required=True)
    export.add_argument("--output", type=Path, required=True)
    audio = commands.add_parser("export-audio")
    audio.add_argument("--revision", type=int, required=True)
    audio.add_argument("--output", type=Path, required=True)
    enqueue = commands.add_parser("enqueue")
    enqueue.add_argument("action", choices=("generate", "assemble", "export", "export-audio"))
    enqueue.add_argument("--job-id", type=UUID, required=True)
    enqueue.add_argument("--revision", type=int, required=True)
    enqueue.add_argument("--kind", choices=("shot", "speech"))
    enqueue.add_argument("--slot", type=int)
    enqueue.add_argument("--profile", choices=("youtube-shorts", "instagram-reels", "tiktok"))
    status = commands.add_parser("job-status")
    status.add_argument("job_id", type=UUID)
    run = commands.add_parser("run-job")
    run.add_argument("job_id", type=UUID)
    run.add_argument("--retry", action="store_true")
    run.add_argument("--reconcile-interrupted", action="store_true")
    run.add_argument("--registry", type=Path)
    run.add_argument("--provider")
    run.add_argument("--request", type=Path)
    run.add_argument("--output", type=Path)


def run_project_command(args):
    operation = args.project_command
    if operation in {"plan-schema", "validate-plan"}:
        from salience.creative.editable_plan import run_planning_command

        return run_planning_command(args)
    if operation == "check-export":
        from salience.creative.project_profiles import check_export

        result = check_export(args.profile, args.file)
        if result["violations"]:
            import json

            print(json.dumps(result, sort_keys=True))
            raise SystemExit(1)
        return result

    from salience.creative.project_store import Project

    if args.directory is None:
        raise ValueError("--directory is required before the project command")
    project = Project(args.directory)
    if operation == "draft":
        from salience.creative.project_planner import draft_project

        return draft_project(
            project, args.brief, executable=args.planner_executable,
            executable_sha256=args.planner_sha256, timeout_seconds=args.timeout_seconds,
        )
    if operation in {"enqueue", "job-status", "run-job"}:
        return _run_queue(project, args)
    if operation == "init":
        return project.init(args.plan)
    if operation == "edit-plan":
        return project.edit_plan(args.plan, args.revision)
    if operation == "show":
        return project.show()
    if operation == "select-avatars":
        import json
        from salience.creative.project_avatars import select_avatars

        return select_avatars(project, args.revision, json.loads(args.selection.read_bytes()))
    if operation == "bind-asset":
        return project.bind_asset(args.name, args.source, expected_revision=args.revision,
                                  rights=args.rights, attested_by=args.attested_by)
    if operation == "put":
        return project.put(
            args.kind, args.source, expected_revision=args.revision, slot=args.slot,
            rights=args.rights, attested_by=args.attested_by,
        )
    if operation == "preflight-generation":
        from salience.creative.project_generation import preflight_generation

        result = preflight_generation(
            project, args.revision, mode=args.mode, registry=args.registry,
            shot_provider=args.shot_provider, speech_provider=args.speech_provider,
        )
        if result["status"] == "configuration_blocked":
            import json

            print(json.dumps(result, sort_keys=True))
            raise SystemExit(1)
        return result
    if operation == "generate":
        from salience.creative.project_generation import generate_candidate

        return generate_candidate(
            project, args.revision, args.registry, args.provider,
            args.kind, args.request, args.output, slot=args.slot,
        )
    if operation == "export":
        from salience.creative.project_profiles import export_revision

        return export_revision(project, args.revision, args.profile, args.output)
    if operation == "export-audio":
        from salience.creative.project_avatars import export_audio

        return export_audio(project, args.revision, args.output)
    if operation == "assemble":
        from salience.creative.project_assembly import assemble_project

        return assemble_project(project, args.revision)

    from salience.creative.project_review import record_review, serve_review

    if operation == "review":
        return record_review(project, args.revision, args.review, reviewer=args.reviewer)
    serve_review(project, args.revision, port=args.port)
    return None


def _run_queue(project, args):
    from functools import partial
    from salience.creative.project_dispatch import dispatch_project_job
    from salience.creative.project_queue import AssembleJob, ExportAudioJob, ExportJob, GenerateJob, ProjectQueue

    queue = ProjectQueue(project)
    if args.project_command == "job-status":
        return queue.status(args.job_id)
    if args.project_command == "enqueue":
        if args.action == "generate" and args.kind and args.profile is None:
            payload = GenerateJob(kind=args.kind, slot=args.slot)
        elif args.action == "export" and args.profile and args.kind is None and args.slot is None:
            payload = ExportJob(profile=args.profile)
        elif args.action in {"assemble", "export-audio"} and all(
            value is None for value in (args.kind, args.slot, args.profile)
        ):
            payload = AssembleJob() if args.action == "assemble" else ExportAudioJob()
        else:
            raise ValueError("generate requires --kind, and destination export requires --profile")
        return queue.enqueue(args.job_id, args.revision, payload)
    dispatch = partial(
        dispatch_project_job, project, registry=args.registry, provider=args.provider,
        request=args.request, output=args.output,
    )
    return queue.run(args.job_id, dispatch, retry=args.retry, reconcile=args.reconcile_interrupted)
