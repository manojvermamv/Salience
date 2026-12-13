FROM python@sha256:4c2cf9917bd1cbacc5e9b07320025bdb7cdf2df7b0ceaccb55e9dd7e30987419

ARG SALIENCE_WHEEL_FILE

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY ${SALIENCE_WHEEL_FILE} /opt/salience-artifacts/salience.whl
RUN python - /opt/salience-artifacts/salience.whl <<'PY'
import re
import subprocess
import sys
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

from pip._vendor.packaging.version import Version

artifact = Path(sys.argv[1])
with ZipFile(artifact) as wheel:
    metadata_path, = [p for p in wheel.namelist() if p.endswith(".dist-info/METADATA")]
    wheel_path, = [p for p in wheel.namelist() if p.endswith(".dist-info/WHEEL")]
    metadata = BytesParser().parsebytes(wheel.read(metadata_path))
    headers = BytesParser().parsebytes(wheel.read(wheel_path))

name, = metadata.get_all("Name", [])
version, = metadata.get_all("Version", [])
tag, = headers.get_all("Tag", [])
if name.lower() != "salience" or str(Version(version)) != version:
    raise ValueError("Expected a Salience wheel with a canonical version")
stem = f"salience-{version}"
if (metadata_path, wheel_path) != (f"{stem}.dist-info/METADATA", f"{stem}.dist-info/WHEEL"):
    raise ValueError("Wheel paths disagree with Salience metadata")
if not re.fullmatch(r"[A-Za-z0-9_.]+-[A-Za-z0-9_.]+-[A-Za-z0-9_.]+", tag):
    raise ValueError("Invalid wheel compatibility tag")

alias = artifact.with_name(f"{stem}-{tag}.whl")
alias.symlink_to(artifact)
try:
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--no-compile", str(alias)], check=True)
finally:
    alias.unlink()
PY
COPY alembic.ini /usr/local/lib/python3.13/site-packages/alembic.ini
COPY migrations /usr/local/lib/python3.13/site-packages/migrations

CMD ["/usr/local/bin/python", "-I", "-B", "-S", "/run/salience-control/launch-v4-publication-worker.py", "--mode", "current", "--worker-kind", "deployable"]
