"""Operator-approved source material for editable generation plans."""

import subprocess

from salience.creative.project_store import _check_record


def required_inputs(plan, kind, slot):
    """Explicit references are shot-local. Unassigned visuals and sound are lane-wide."""
    if not plan:
        return {}
    scoped = {key for shot in plan.shots for key in shot.asset_ids}
    local = {key for shot in plan.shots if shot.sequence == slot for key in shot.asset_ids}
    return {
        item.id: item.kind for item in plan.asset_requirements
        if (item.id in local and kind == "shot") or (
            item.id not in scoped and (item.kind == "audio") == (kind == "speech")
        )
    }


def verify_inputs(project, manifest):
    plan = project.editable_plan(manifest)
    bindings = manifest.get("inputs", {})
    for requirement in plan.asset_requirements if plan else ():
        if requirement.id not in bindings:
            raise ValueError(f"missing approved input {requirement.id}")
        record = bindings[requirement.id]
        _check_record(record, requirement.kind)
        project.asset(record)


def invalidate_inputs(manifest, old, new, changed):
    """An edit may move a scoped reference into or out of a global lane."""
    def affected(kind, slot):
        before = required_inputs(old, kind, slot)
        after = required_inputs(new, kind, slot)
        return before != after or bool(changed.intersection(after))

    for slot in list(manifest["shots"]):
        if affected("shot", int(slot)):
            del manifest["shots"][slot]
    if affected("speech", None):
        manifest["speech"] = None
        manifest.pop("shot_speech", None)


def inspect_image(path):
    """Restrict still references to local PNG and JPEG, excluding animated containers."""
    try:
        result = subprocess.run([
            "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-protocol_whitelist", "file",
            "-format_whitelist", "png_pipe,jpeg_pipe", "-i", str(path), "-map", "0:v:0",
            "-frames:v", "2", "-f", "framehash", "-",
        ], timeout=15, capture_output=True)
    except subprocess.TimeoutExpired as error:
        raise ValueError("image inspection timed out") from error
    frames = [line for line in result.stdout.splitlines() if line and not line.startswith(b"#")]
    if result.returncode or len(frames) != 1:
        raise ValueError("invalid image input, supply a single PNG or JPEG")


def invalidate_speaking_shots(manifest):
    for slot, record in list(manifest["shots"].items()):
        digest = record.get("speech_sha256")
        if digest is None:
            continue
        track = manifest.get("shot_speech", {}).get(slot, manifest["speech"])
        if not track or track["sha256"] != digest:
            del manifest["shots"][slot]


def candidate_provenance(project, manifest, kind, slot, digest):
    # Keep reading the original private receipt directory for older avatar projects.
    from salience.creative.project_store import _load_json, revision_digest

    selection = manifest.get("avatar_selection")
    selected = ()
    if selection and kind in ("shot", "speech"):
        from salience.creative.project_avatars import bindings, authorize_project_avatars

        _, selected = bindings(project, selection, manifest=manifest, slot=slot, speech=kind == "speech")
    try:
        directory = project._directory("avatar-candidates")
    except FileNotFoundError:
        directory = None
    if directory:
        known = list(directory.glob(f"*-{digest}.json"))
        if known and kind not in ("shot", "speech"):
            raise ValueError("generated candidates cannot be reclassified as named inputs")
        matches = [path for path in known if path.name.endswith(f"-{kind}-{slot or 0}-{digest}.json")]
        if known and not matches:
            raise ValueError("generated candidate belongs to a different kind or slot")
        if matches:
            path = max(matches, key=lambda p: int(p.name.split("-")[0]))
            receipt = _load_json(path)
            origin = project.load(receipt["revision"])
            inputs = required_inputs(project.editable_plan(manifest), kind, slot)
            records = manifest.get("inputs", {})
            speech = receipt.get("generation_recipe", {}).get("speech_sha256")
            track = manifest.get("shot_speech", {}).get(str(slot), manifest["speech"])
            if (
                receipt["plan_sha256"] != manifest["plan_sha256"]
                or receipt["asset_sha256"] != digest or receipt["kind"] != kind or receipt["slot"] != slot
                or origin.get("avatar_selection") != selection
                or (selected and any(
                    project.load(index).get("avatar_selection") != selection
                    for index in range(receipt["revision"] + 1, manifest["revision"])
                ))
                or (selected and receipt.get("avatar_selection") != selection)
                or inputs.keys() - records.keys()
                or receipt.get("input_sha256", {}) != {key: records[key]["sha256"] for key in inputs}
                or any(origin.get("inputs", {}).get(key) != records[key] for key in inputs)
                or (speech and (not track or track["sha256"] != speech))
            ):
                raise ValueError("stale generated candidate, regenerate for the current revision")
            result = {"generation_receipt_sha256": revision_digest(receipt),
                      "generation_revision": receipt["revision"]}
            if speech:
                result["speech_sha256"] = speech
            if selected:
                authorize_project_avatars(project, manifest, purpose="reuse", slot=slot, speech=kind=="speech")
                result["avatar_inputs"] = receipt["avatar_inputs"]
            return result
    if selected:
        raise ValueError("selected avatar media requires an approved generation candidate")
    return {}
