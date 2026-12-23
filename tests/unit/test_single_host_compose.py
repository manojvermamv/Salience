import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
IMAGE = "salience-single-host:config-test"
POSTGRES_PASSWORD = "0123456789abcdef0123456789abcdef"
CONTROL_TOKEN = "single-host-config-test-token"


@pytest.fixture(scope="module")
def compose_command() -> list[str]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose is unavailable")
    version = subprocess.run(["docker", "compose", "version"], capture_output=True)
    if version.returncode != 0:
        pytest.skip("Docker Compose is unavailable")
    return [
        "docker", "compose",
        "--env-file", os.devnull,
        "-p", "single-host-config-test",
        "-f", "compose.yaml",
        "-f", "deployment/v4/compose.single-host.yaml",
        "--profile", "application",
        "config", "--format", "json",
    ]


@pytest.fixture
def compose_environment(tmp_path: Path) -> dict[str, str]:
    control_dir = tmp_path / "control bundle"
    control_dir.mkdir()
    for name in (
        "launch-v4-publication-worker.py",
        "publication-worker-launch-lock.json",
        "publication-worker-launch-lock.sha256",
    ):
        (control_dir / name).touch()
    return {
        name: value for name, value in os.environ.items()
        if not name.startswith(("COMPOSE_", "SELF_HOST_")) and name != "WORKER_TASK_QUEUE"
    } | {
        "SELF_HOST_IMAGE": IMAGE,
        "SELF_HOST_CONTROL_DIR": str(control_dir),
        "SELF_HOST_POSTGRES_PASSWORD": POSTGRES_PASSWORD,
        "CONTROL_PLANE_TOKEN": CONTROL_TOKEN,
    }


def compose_config(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=ROOT, env=environment, capture_output=True, text=True, timeout=30,
    )


def render_services(command: list[str], environment: dict[str, str]) -> dict:
    result = compose_config(command, environment)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["services"]


@pytest.mark.parametrize(
    ("settings", "port", "root_path"),
    [
        ({}, "18081", ""),
        ({"SELF_HOST_API_PORT": "28081", "SELF_HOST_ROOT_PATH": "/salience"}, "28081", "/salience"),
    ],
    ids=["defaults", "configured"],
)
def test_single_host_only_publishes_api_on_loopback(
    compose_command, compose_environment, settings, port, root_path
):
    services = render_services(compose_command, compose_environment | settings)
    assert {name for name, service in services.items() if service.get("ports")} == {"api"}
    assert all(service.get("network_mode") != "host" for service in services.values())
    assert len(services["api"]["ports"]) == 1
    binding = services["api"]["ports"][0]
    assert (binding["host_ip"], binding["published"], binding["target"], binding["protocol"]) == (
        "127.0.0.1", port, 8000, "tcp",
    )
    command = services["api"]["command"]
    assert command[command.index("--root-path") + 1] == root_path


def test_single_host_runs_the_prebuilt_image_with_a_read_only_launch_bundle(
    compose_command, compose_environment
):
    services = render_services(compose_command, compose_environment)
    for name in ("api", "worker", "migrate", "mock-effect-provider"):
        service = services[name]
        assert service["image"] == IMAGE
        assert "build" not in service
        assert service["environment"]["SALIENCE_DEPLOYMENT_MODE"] == "fixture"
        assert service["environment"]["SALIENCE_EFFECTS_ENABLED"] == "false"

    worker = services["worker"]
    assert worker["read_only"] is True
    assert worker["volumes"] == [{
        "type": "bind",
        "source": compose_environment["SELF_HOST_CONTROL_DIR"],
        "target": "/run/salience-control",
        "read_only": True,
        "bind": {"create_host_path": False},
    }]


def test_single_host_initializes_postgres_before_starting_application(
    compose_command, compose_environment
):
    services = render_services(compose_command, compose_environment)
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD"] == POSTGRES_PASSWORD
    assert services["temporal"]["environment"]["POSTGRES_PWD"] == POSTGRES_PASSWORD
    assert services["migrate"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    for name in ("api", "worker", "migrate"):
        environment = services[name]["environment"]
        assert environment["DATABASE_URL"] == (
            f"postgresql+asyncpg://salience:{POSTGRES_PASSWORD}@postgres:5432/salience"
        )
    assert services["api"]["environment"]["CONTROL_PLANE_TOKEN"] == CONTROL_TOKEN
    for name, service in services.items():
        if name != "api":
            assert "CONTROL_PLANE_TOKEN" not in service.get("environment", {})
    for name in ("api", "worker"):
        dependency = services[name]["depends_on"]["migrate"]
        assert dependency["condition"] == "service_completed_successfully"
    for name in ("api", "worker", "mock-effect-provider", "postgres", "temporal"):
        assert services[name]["restart"] == "unless-stopped"
    assert services["migrate"].get("restart", "no") == "no"


def test_single_host_waits_for_temporal_namespace_and_a_serving_api(
    compose_command, compose_environment
):
    services = render_services(compose_command, compose_environment)
    assert services["temporal"]["healthcheck"]["test"] == [
        "CMD", "temporal", "operator", "namespace", "describe",
        "--namespace", "default", "--address", "temporal:7233",
    ]
    for name in ("api", "worker"):
        assert services[name]["depends_on"]["temporal"]["condition"] == "service_healthy"
    assert "http://127.0.0.1:8000/health/live" in " ".join(
        services["api"]["healthcheck"]["test"]
    )


def test_single_host_gates_api_on_worker_poller_health(compose_command, compose_environment):
    services = render_services(compose_command, compose_environment)
    worker_dependency = services["api"]["depends_on"].get("worker")
    assert worker_dependency and worker_dependency["condition"] == "service_healthy"
    probe = services["worker"]["healthcheck"]
    assert probe["test"][:3] == ["CMD", "python", "-c"]
    assert probe["timeout"] == "6s"
    assert probe["start_period"] in {"60s", "1m", "1m0s"}
    compile(probe["test"][3], "worker readiness probe", "exec")


def test_worker_health_rejects_cached_pollers_from_before_pid_one_started(
    compose_command, compose_environment
):
    services = render_services(compose_command, compose_environment)
    source = services["worker"]["healthcheck"]["test"][3]
    probe = {"__name__": "worker_readiness_probe"}
    exec(compile(source, "worker readiness probe", "exec"), probe)
    is_current = probe["poller_is_current"]
    identity = "1@worker"
    started_at = 10_000_000_500

    cached = SimpleNamespace(identity=identity, last_access_time=SimpleNamespace(seconds=10, nanos=499))
    fresh = SimpleNamespace(identity=identity, last_access_time=SimpleNamespace(seconds=10, nanos=500))
    foreign = SimpleNamespace(identity="1@old-worker", last_access_time=fresh.last_access_time)

    assert not is_current(cached, identity, started_at)
    assert not is_current(foreign, identity, started_at)
    assert is_current(fresh, identity, started_at)


@pytest.mark.parametrize("name", [
    "SELF_HOST_IMAGE", "SELF_HOST_CONTROL_DIR", "SELF_HOST_POSTGRES_PASSWORD", "CONTROL_PLANE_TOKEN",
])
@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_single_host_config_requires_nonempty_inputs(compose_command, compose_environment, name, value):
    if value is None:
        del compose_environment[name]
    else:
        compose_environment[name] = value
    result = compose_config(compose_command, compose_environment)
    assert result.returncode != 0
    assert name in result.stderr


def test_optional_garage_bind_requires_an_existing_config(compose_command, compose_environment):
    command = compose_command[:]
    command[command.index("config"):command.index("config")] = ["--profile", "storage"]
    config = "/operator/path/to/garage.toml"
    services = render_services(command, compose_environment | {"GARAGE_CONFIG_PATH": config})
    mount = next(mount for mount in services["garage"]["volumes"]
                 if mount["target"] == "/etc/garage.toml")
    assert mount == {
        "type": "bind", "source": config, "target": "/etc/garage.toml", "read_only": True,
        "bind": {"create_host_path": False},
    }


@pytest.mark.parametrize(("port", "published"), [("", "18081"), ("28082", "28082")])
def test_saved_wrapper_keeps_preview_separate_from_shell_credentials(
    tmp_path, compose_command, compose_environment, port, published
):
    state = tmp_path / "saved fixture"
    (state / "deployment/v4").mkdir(parents=True)
    for name in ("compose.yaml", "deployment/v4/compose.single-host.yaml"):
        shutil.copy(ROOT / name, state / name)
    shutil.copytree(compose_environment["SELF_HOST_CONTROL_DIR"], state / "control")
    project = "salience-local-0123456789abcdef"
    (state / "compose-project").write_text(project)
    (state / "deployment.env").write_text(
        f"SELF_HOST_IMAGE={IMAGE}\nSELF_HOST_POSTGRES_PASSWORD={POSTGRES_PASSWORD}\n"
        f"CONTROL_PLANE_TOKEN={CONTROL_TOKEN}\nSELF_HOST_API_PORT={port}\n"
        "WORKER_TASK_QUEUE=saved-queue\n"
        "RESEARCH_ALLOWED_DOMAINS=feed.example.invalid\n"
        "RELEVANCE_JUDGE_COMMAND=/opt/saved/judge\n"
    )
    shell = compose_environment | {
        "CONTROL_PLANE_TOKEN": "other-fixture",
        "SELF_HOST_API_PORT": "29999",
        "WORKER_TASK_QUEUE": "other-queue",
        "SALIENCE_PROJECT_OWNER_TOKEN": "private-owner",
        "SALIENCE_PROJECT_REGISTRY": "/unrelated/registry",
        "RESEARCH_ALLOWED_DOMAINS": "other.example.invalid",
        "RELEVANCE_JUDGE_COMMAND": "/opt/other/judge",
        "COMPOSE_PROFILES": "storage",
    }
    command = ["scripts/self-host.sh", "compose", str(state)]
    result = compose_config([*command, "config", "--format", "json"], shell)
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)
    assert config["name"] == project
    services = config["services"]
    assert "garage" not in services
    assert services["api"]["ports"][0]["published"] == published
    assert services["api"]["environment"]["CONTROL_PLANE_TOKEN"] == CONTROL_TOKEN
    assert services["worker"]["environment"]["WORKER_TASK_QUEUE"] == "saved-queue"
    assert services["worker"]["environment"]["RESEARCH_ALLOWED_DOMAINS"] == "feed.example.invalid"
    assert services["worker"]["environment"]["RELEVANCE_JUDGE_COMMAND"] == "/opt/saved/judge"
    assert all(not key.startswith("SALIENCE_PROJECT_") for service in services.values()
               for key in service.get("environment", {}))
    assert compose_config([*command, "--project-name", "other", "config"], shell).returncode != 0


@pytest.mark.parametrize("queue", [None, "", "recovery-test"])
def test_settings_and_compose_share_queue_selection(compose_command, compose_environment, queue):
    from salience.config import Settings

    if queue is not None:
        compose_environment["WORKER_TASK_QUEUE"] = queue
    expected = queue or "salience-phase-one"
    assert Settings.from_mapping(compose_environment).worker_task_queue == expected
    services = render_services(compose_command, compose_environment)
    for name in ("api", "worker", "migrate"):
        assert services[name]["environment"]["WORKER_TASK_QUEUE"] == expected


@pytest.mark.parametrize("override", ["override-queue", ""])
def test_restart_queue_uses_rendered_worker_override(tmp_path, compose_command, monkeypatch, override):
    from salience.workflows import worker

    monkeypatch.setenv("WORKER_TASK_QUEUE", "ambient")
    monkeypatch.delenv("COMPOSE_FILE", raising=False)
    shutil.copy(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    (tmp_path / "compose.override.yaml").write_text(
        f"services:\n  worker:\n    environment:\n      WORKER_TASK_QUEUE: {json.dumps(override)}\n"
    )
    assert worker._compose_worker_queue(
        project_directory=tmp_path, project_name="restart-config-test"
    ) == (override or worker.Settings.from_mapping({"CONTROL_PLANE_TOKEN": CONTROL_TOKEN}).worker_task_queue)


def test_research_limits_come_from_saved_compose_defaults(compose_command, compose_environment):
    from salience.config import Settings

    example = dict(line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines()
                   if line and not line.startswith("#"))
    keys = ("RESEARCH_REQUEST_TIMEOUT_SECONDS", "RESEARCH_MAX_RESPONSE_BYTES")
    for key in keys:
        compose_environment.pop(key, None)
    settings = Settings.from_mapping(compose_environment)
    wrapper = (ROOT / "scripts/self-host.sh").read_text()
    for overrides in ({}, dict.fromkeys(keys, ""), dict(zip(keys, ("8", "150000")))):
        worker = render_services(compose_command, compose_environment | overrides)["worker"]
        for key in keys:
            default = str(getattr(settings, key.lower()))
            assert example[key] == default
            assert worker["environment"][key] == (overrides.get(key) or default)
            assert f"{key}:-{default}" not in wrapper


def test_every_research_setting_of_the_worker_is_saved_and_kept_from_the_shell():
    # Read as text, so it also runs without Docker. A setting missed in one of these places is silently lost.
    worker = (ROOT / "compose.yaml").read_text().split("\n  worker:\n")[1].split("\n  migrate:\n")[0]
    names = re.findall(r"^ {6}((?:RESEARCH|RELEVANCE|CLAIM)_\w+): \$\{\1:-", worker, re.MULTILINE)
    assert {"RELEVANCE_JUDGE_COMMAND", "CLAIM_JUDGE_COMMAND", "RESEARCH_READ_ARTICLES"} < set(names) and len(names) == 8
    wrapper = (ROOT / "scripts/self-host.sh").read_text()
    smoke = (ROOT / "scripts/smoke-single-host.sh").read_text()
    for name in names:
        assert f'write_env_value {name} "${{{name}:-}}"' in wrapper
        assert f"-u {name} " in wrapper
        # Read back from the worker, after being set to one value and then to another that must be ignored.
        assert f'"{name}"' in smoke
        assert len(re.findall(rf"^export (?:.* )?{name}=", smoke, re.MULTILINE)) == 2
