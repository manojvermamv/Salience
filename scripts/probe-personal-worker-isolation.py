"""Opt-in Linux Docker isolation rehearsal. Supply a trusted, cached Python image ID.

Run on a disposable operator host with cgroup v2. This never accepts media,
worker commands, credentials or a project path. Success cannot enable generation.
"""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
from tempfile import TemporaryDirectory
import time


# A synthetic workload stays alive with a child so cancellation can be observed.
PROBE = r"""
import errno, json, os, socket, subprocess, sys, time
from pathlib import Path

def check(condition, name):
    if not condition:
        raise RuntimeError(name)
    checks[name] = True

checks = {}
base = Path(sys.argv[1])
check(os.getuid() == 65534 and os.getgid() == 65534, "nonroot")
status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
check(int(status["CapEff"], 16) == 0 and int(status["NoNewPrivs"]) == 1, "no_privileges")
check(os.getpid() == 1 and socket.if_nameindex() == [(1, "lo")], "private_pid_and_network")
check(not any(Path(p).exists() for p in ("/var/run/docker.sock", "/run/containerd/containerd.sock"))
      and "SALIENCE_FIXTURE_SECRET" not in os.environ, "control_absent")
check(not (base / "other-program").exists() and not (base / "host.sock").exists(), "no_host_access")
check(Path("/approved").read_bytes() == b"fixture"
      and os.statvfs("/approved").f_flag & os.ST_RDONLY != 0, "read_only_input")
check(os.statvfs("/").f_flag & os.ST_RDONLY != 0, "read_only_root")
cg = Path("/sys/fs/cgroup")
quota, period = map(int, (cg / "cpu.max").read_text().split())
check(int((cg / "pids.max").read_text()) <= 16 and quota * 2 <= period
      and int((cg / "memory.max").read_text()) <= 128 * 1024**2, "limits")
out = Path("/output/test")
out.write_bytes(b"fixture")
try:
    out.write_bytes(bytes(2 * 1024**2))
except OSError as error:
    check(error.errno == errno.ENOSPC, "bounded_output")
else:
    raise RuntimeError("unbounded output")
child = subprocess.Popen([sys.executable, "-I", "-S", "-c", "import time; time.sleep(60)"],
                         start_new_session=True)
check(child.poll() is None, "child_started")
print(json.dumps(checks), flush=True)
time.sleep(60)
"""


def image_id(value):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise argparse.ArgumentTypeError("expected a full local image SHA-256 ID")
    return value


def probe(image, root):
    # Use only a local operator daemon and an empty client configuration.
    def docker(*args):
        return subprocess.run(
            ["docker", "--host", "unix:///var/run/docker.sock", *args],
            env={"PATH": os.defpath, "DOCKER_CONFIG": str(root), "SALIENCE_FIXTURE_SECRET": "fixture"},
            capture_output=True, check=True, text=True, timeout=15,
        ).stdout.strip()

    metadata = json.loads(docker("image", "inspect", image))[0]
    if metadata["Id"] != image or metadata["Config"].get("Volumes"):
        raise ValueError("expected the pinned image without implicit volumes")
    approved = root / "approved"
    approved.write_bytes(b"fixture")
    approved.chmod(0o444)
    (root / "other-program").write_bytes(b"private fixture")
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(root / "host.sock"))
        listener.listen()
        container = docker(
            "create", "--pull=never", "--network=none", "--ipc=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
            "--memory=128m", "--memory-swap=128m", "--cpus=0.5", "--pids-limit=16",
            "--mount", f"type=bind,src={approved},dst=/approved,readonly",
            "--tmpfs", "/output:rw,noexec,nosuid,nodev,size=1m,mode=0700,uid=65534,gid=65534",
            "--no-healthcheck", "--workdir=/", "--entrypoint=/usr/local/bin/python",
            image, "-I", "-S", "-B", "-c", PROBE, str(root),
        )
        try:
            docker("start", container)
            deadline = time.monotonic() + 12
            while not (output := docker("logs", container)):
                if time.monotonic() >= deadline or docker("inspect", "-f", "{{.State.Running}}", container) != "true":
                    raise RuntimeError("fixture probe exited early or timed out")
                time.sleep(0.1)
            checks = json.loads(output)
            pids = [int(pid) for pid in docker("top", container, "-eo", "pid").splitlines()[1:]]
            if not checks.get("child_started") or len(pids) != 2:
                raise RuntimeError("expected both fixture processes")
            docker("stop", "--time=1", container)
            state = json.loads(docker("inspect", "-f", "{{json .State}}", container))
            if state["Running"] or state["Pid"] or state["OOMKilled"]:
                raise RuntimeError("fixture did not stop cleanly")
            if any(Path(f"/proc/{pid}").exists() for pid in pids):
                raise RuntimeError("fixture process remained after cancellation")
            checks["child_stopped"] = True
        finally:
            if docker("inspect", "-f", "{{.State.Running}}", container) == "true":
                docker("stop", "--time=1", container)
            docker("rm", container)
        if docker("ps", "-aq", "--filter", f"id={container}"):
            raise RuntimeError("fixture cleanup failed")
        checks["removed"] = True
        return {"image": image, "checks": checks, "personal_execution": "blocked",
                "scope": "Synthetic Docker boundary only. No broker or media worker qualified."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=image_id, required=True, help="trusted local image ID")
    with TemporaryDirectory(prefix="salience-probe-", dir="/tmp") as directory:
        print(json.dumps(probe(parser.parse_args().image, Path(directory)), indent=2))
