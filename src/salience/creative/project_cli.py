"""Local creative project CLI entry points."""

from pathlib import Path


def add_project_parser(parser):
    parser.add_argument("--directory", type=Path, help="private local project directory")
    commands = parser.add_subparsers(dest="project_command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--plan", type=Path, required=True)
    commands.add_parser("show")
    put = commands.add_parser("put")
    put.add_argument("kind", choices=("shot", "speech", "captions"))
    put.add_argument("source", type=Path)
    put.add_argument("--slot", type=int)
    put.add_argument("--revision", type=int, required=True)
    put.add_argument("--rights", required=True)
    put.add_argument("--attested-by", required=True)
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


def run_project_command(args):
    operation = args.project_command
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
    if operation == "init":
        return project.init(args.plan)
    if operation == "show":
        return project.show()
    if operation == "put":
        return project.put(
            args.kind, args.source, expected_revision=args.revision, slot=args.slot,
            rights=args.rights, attested_by=args.attested_by,
        )
    if operation == "generate":
        from salience.creative.project_generation import generate_candidate

        return generate_candidate(
            project, args.revision, args.registry, args.provider,
            args.kind, args.request, args.output, slot=args.slot,
        )
    if operation == "export":
        from salience.creative.project_profiles import export_revision

        return export_revision(project, args.revision, args.profile, args.output)
    if operation == "assemble":
        from salience.creative.project_assembly import assemble_project

        return assemble_project(project, args.revision)

    from salience.creative.project_review import record_review, serve_review

    if operation == "review":
        return record_review(project, args.revision, args.review, reviewer=args.reviewer)
    serve_review(project, args.revision, port=args.port)
    return None
