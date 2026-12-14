import json
from pathlib import Path
import subprocess

import pytest

from salience.creative.project_store import Project


def test_named_sources_are_scoped_attested_and_revisioned(tmp_path, capsys):
    from salience.cli import main
    from salience.creative.project_inputs import required_inputs, verify_inputs

    doc = json.loads((Path(__file__).parents[1] / "fixtures/editable_plans/seed-short.json").read_bytes())
    doc["asset_requirements"] = [
        {"id": "pot", "kind": "image", "description": "Unbranded ceramic pot"},
        {"id": "room", "kind": "audio", "description": "Room tone"},
    ]
    doc["shots"][1]["asset_ids"] = ["pot"]
    source = tmp_path / "source.json"
    source.write_text(json.dumps(doc))
    project = Project(tmp_path / "private")
    first = project.init(source)
    plan = project.editable_plan(first)
    assert required_inputs(plan, "shot", 1) == {}
    assert required_inputs(plan, "shot", 2) == {"pot": "image"}
    assert required_inputs(plan, "speech", None) == {"room": "audio"}
    with pytest.raises(ValueError, match="missing"):
        verify_inputs(project, first)
    picture, sound, clip = (tmp_path / name for name in ("fixture.png", "tone.wav", "clip.mp4"))
    for file, signal in [(picture, "color=red:s=64x64"), (sound, "sine"), (clip, "testsrc2=s=64x64")]:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", signal, "-threads", "1",
                        *(["-frames:v", "1"] if file == picture else ["-t", "1"]), str(file)], check=True)
    auth = dict(rights="fixture only", attested_by="tester")
    with pytest.raises(ValueError):
        project.bind_asset("pot", sound, expected_revision=1, **auth)
    with pytest.raises(ValueError):
        project.bind_asset("room", picture, expected_revision=1, **auth)
    with pytest.raises(ValueError):
        project.bind_asset("unknown", picture, expected_revision=1, **auth)
    with pytest.raises(ValueError):
        project.bind_asset("pot", picture, expected_revision=1, rights="", attested_by="tester")
    pair = tmp_path / "pair.png"
    pair.write_bytes(picture.read_bytes() * 2)
    with pytest.raises(ValueError, match="image"):
        project.bind_asset("pot", pair, expected_revision=1, **auth)
    main(["creative", "project", "--directory", str(project.root), "bind-asset", "pot", str(picture),
          "--revision", "1", "--rights", "fixture", "--attested-by", "tester"])
    second = json.loads(capsys.readouterr().out)
    assert second["inputs"]["pot"]["rights"] == "fixture"
    with pytest.raises(ValueError, match="stale"):
        project.bind_asset("room", sound, expected_revision=1, **auth)
    third = project.bind_asset("room", sound, expected_revision=2, **auth)
    verify_inputs(project, third)
    for i in (1, 2):
        project.put("shot", clip, slot=i, expected_revision=i+2, **auth)
    project.put("speech", sound, expected_revision=5, **auth)
    doc["asset_requirements"][0]["description"] = "Blue pot"
    source.write_text(json.dumps(doc))
    edited = project.edit_plan(source, 6)
    assert set(edited["inputs"]) == {"room"}
    assert set(edited["shots"]) == {"1"} and edited["speech"]
    assert set(project.load(6)["shots"]) == {"1", "2"}
    path = project.asset(third["inputs"]["room"])
    path.chmod(0o600)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        verify_inputs(project, third)
