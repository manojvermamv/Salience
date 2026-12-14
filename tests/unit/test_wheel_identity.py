"""Exercise the image's wheel staging step without running Docker or installing packages."""

import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest


def stage_wheel(monkeypatch, artifact):
    dockerfile = (Path(__file__).parents[2] / "Dockerfile").read_text()
    _, marker, body = dockerfile.partition("RUN python - /opt/salience-artifacts/salience.whl <<'PY'\n")
    assert marker, "image needs a wheel identity check before installation"
    monkeypatch.setattr(sys, "argv", ["-", str(artifact)])
    exec(body.split("\nPY\n", 1)[0], {})


def test_install_uses_retained_wheel_with_its_own_version(tmp_path, monkeypatch):
    artifact = tmp_path / "salience.whl"
    with ZipFile(artifact, "w") as wheel:
        wheel.writestr("salience-4.2rc1.dist-info/METADATA", "Name: salience\nVersion: 4.2rc1\n")
        wheel.writestr("salience-4.2rc1.dist-info/WHEEL", "Tag: py3-none-any\n")
    original = artifact.read_bytes()
    installed = []

    def inspect_install(command, *, check):
        assert check
        assert command[:4] == [sys.executable, "-m", "pip", "install"]
        alias = Path(command[-1])
        assert alias.samefile(artifact)
        installed.append(alias.name)

    monkeypatch.setattr(subprocess, "run", inspect_install)
    stage_wheel(monkeypatch, artifact)
    assert installed == ["salience-4.2rc1-py3-none-any.whl"]
    assert list(tmp_path.iterdir()) == [artifact]
    assert artifact.read_bytes() == original


@pytest.mark.parametrize(
    ("stem", "name", "version", "tag"),
    [
        ("../salience-2", "salience", "2", "py3-none-any"),
        ("other-2", "other", "2", "py3-none-any"),
        ("salience-2", "other", "2", "py3-none-any"),
        ("salience-2", "salience", "3", "py3-none-any"),
        ("salience-bad", "salience", "bad", "py3-none-any"),
        ("salience-2", "salience", "2", "../../bad"),
    ],
)
def test_invalid_wheel_identity_never_reaches_pip(tmp_path, monkeypatch, stem, name, version, tag):
    artifact = tmp_path / "salience.whl"
    with ZipFile(artifact, "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", f"Name: {name}\nVersion: {version}\n")
        wheel.writestr(f"{stem}.dist-info/WHEEL", f"Tag: {tag}\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected install"))
    with pytest.raises(ValueError):
        stage_wheel(monkeypatch, artifact)
    assert list(tmp_path.iterdir()) == [artifact]
