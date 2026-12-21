#!/usr/bin/env python3
"""Authenticate the retained publication-worker artifact before starting it."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from types import MappingProxyType, ModuleType
from typing import TYPE_CHECKING, Mapping, NamedTuple, Protocol
from uuid import UUID

if TYPE_CHECKING:
    from salience.cycles.production_routing import ProductionRouteManifestV1, RouteLease
    from salience.workflows.temporal_readback import WorkerDrainReceipt


CONTROL_LAUNCHER_PATH = Path("/run/salience-control/launch-v4-publication-worker.py")
CONTROL_LOCK_PATH = Path("/run/salience-control/publication-worker-launch-lock.json")
CONTROL_LOCK_DIGEST_PATH = Path("/run/salience-control/publication-worker-launch-lock.sha256")
DEPLOYMENT_LOCK_DIGEST_PATH = Path("/run/salience-deployment/production-launch-lock.sha256")
DEPLOYMENT_ADAPTER_PATH = Path("/run/salience-deployment/publication-route-adapter.py")
DEPLOYMENT_ADAPTER_DIGEST_PATH = Path("/run/salience-deployment/publication-route-adapter.sha256")
_DEPLOYMENT_COMPOSITION_SOURCE = "src/salience/workflows/publication_deployment.py"
_DEPLOYMENT_COMPOSITION_MODULE = "salience.workflows.publication_deployment"
RETAINED_WHEEL_PATH = Path("/opt/salience-artifacts/salience.whl")
RETAINED_WHEEL_ARTIFACT_PATH = "/opt/salience-artifacts/salience.whl"
FIXED_INTERPRETER_PATH = "/usr/local/bin/python"
FIXED_RUNTIME_ROOT = Path("/usr/local/lib/python3.13/site-packages")
_HEX_40 = re.compile(r"^[0-9a-f]{40}$")
_HEX_64 = re.compile(r"^[0-9a-f]{64}$")
_PRODUCTION_MIGRATION_HEAD = "0051_p1_recovery_rollback_v2"
_ROLLBACK_VERIFIER_ABI_V2 = "salience.p1-recovery-rollback-verifier.v2"
_PRODUCTION_LIFECYCLE_HEAD = "0053_p1_recovery_rollback_v3"
_PRODUCTION_OPENING_HEAD = "0055_p1_recovery_open_rollback_v4"
_PRODUCTION_PRECLAIM_HEAD = "0058_p1_preclaim_rollback_v5"
_PRODUCTION_RESERVED_HEAD = "0059_p1_claimed_reserved_opening"
_PRODUCTION_CLAIMED_FENCE_HEAD = "0060_p1_claimed_reissue_fence"
_PRODUCTION_CLAIMED_CLOSURE_HEAD = "0061_p1_claimed_closure_evidence"
_PRODUCTION_CLAIMED_STAGE_HEAD = "0062_p1_claimed_successor_stage"
_PRODUCTION_CLAIMED_ISSUE_HEAD = "0063_p1_claimed_successor_issue"
_PRODUCTION_SUCCESSOR_CLAIM_HEAD = "0064_p1_claimed_successor_claim"
_PRODUCTION_SUCCESSOR_SEND_HEAD = "0065_p1_claimed_successor_send"
_PRODUCTION_AVATAR_HEAD = "0066_avatar_inventory"
_PRODUCTION_BASE_CONTRACT_HEAD = "0067_base_contract"
_ROLLBACK_VERIFIER_ABIS = {
    _PRODUCTION_MIGRATION_HEAD: _ROLLBACK_VERIFIER_ABI_V2,
    _PRODUCTION_LIFECYCLE_HEAD: "salience.p1-recovery-rollback-verifier.v3",
    _PRODUCTION_OPENING_HEAD: "salience.p1-recovery-rollback-verifier.v4",
    _PRODUCTION_PRECLAIM_HEAD: "salience.p1-recovery-rollback-verifier.v5",
    _PRODUCTION_RESERVED_HEAD: "salience.p1-recovery-rollback-verifier.v6",
    _PRODUCTION_CLAIMED_FENCE_HEAD: "salience.p1-recovery-rollback-verifier.v7",
    _PRODUCTION_CLAIMED_CLOSURE_HEAD: "salience.p1-recovery-rollback-verifier.v8",
    _PRODUCTION_CLAIMED_STAGE_HEAD: "salience.p1-recovery-rollback-verifier.v9",
    _PRODUCTION_CLAIMED_ISSUE_HEAD: "salience.p1-recovery-rollback-verifier.v10",
    _PRODUCTION_SUCCESSOR_CLAIM_HEAD: "salience.p1-recovery-rollback-verifier.v11",
    _PRODUCTION_SUCCESSOR_SEND_HEAD: "salience.p1-recovery-rollback-verifier.v12",
    _PRODUCTION_AVATAR_HEAD: "salience.p1-recovery-rollback-verifier.v13",
    _PRODUCTION_BASE_CONTRACT_HEAD: "salience.p1-recovery-rollback-verifier.v14",
}
_PRODUCTION_LOCK_QUALIFICATION = "development-only"
_REQUIRED_SOURCE_PATHS = {
    "scripts/launch-v4-publication-worker.py",
    "src/salience/cycles/publication_recovery_compatibility.py",
    "src/salience/cycles/legacy_runtime.py",
    "src/salience/cycles/legacy_publication_runtime.py",
    "src/salience/cycles/publication_recovery.py",
    "src/salience/cycles/legacy_publication.py",
    "src/salience/workflows/worker.py",
    "src/salience/workflows/publication.py",
    "src/salience/workflows/persistence.py",
    "src/salience/publication/repository.py",
    "migrations/versions/0042_legacy_publication_recovery_holds.py",
}
_REQUIRED_PRODUCTION_V2_SOURCE_PATHS = {
    "migrations/versions/0051_p1_recovery_rollback_v2.py",
    "src/salience/cycles/p1_recovery_rollback.py",
    "src/salience/cycles/p1_recovery_rollback_fixtures.py",
    "src/salience/workflows/temporal_readback.py",
}
_REQUIRED_PRODUCTION_V3_SOURCE_PATHS = {
    "migrations/versions/0052_p1_recovery_case_commands.py",
    "migrations/versions/0053_p1_recovery_rollback_v3.py",
    "src/salience/cycles/_production_recovery_case_commands.py",
    "src/salience/cycles/_production_recovery_control.py",
}
_REQUIRED_PRODUCTION_V4_SOURCE_PATHS = _REQUIRED_PRODUCTION_V3_SOURCE_PATHS | {
    "migrations/versions/0054_p1_recovery_case_opening.py",
    "migrations/versions/0055_p1_recovery_open_rollback_v4.py",
    "src/salience/cycles/_production_recovery_case_opening.py",
}
_REQUIRED_PRODUCTION_V5_SOURCE_PATHS = _REQUIRED_PRODUCTION_V4_SOURCE_PATHS | {
    "migrations/versions/0056_p1_preclaim_permit_resume.py",
    "migrations/versions/0057_p1_preclaim_case_opening.py",
    "migrations/versions/0058_p1_preclaim_rollback_v5.py",
    "src/salience/cycles/production_dispatch.py",
}
_REQUIRED_PRODUCTION_V6_SOURCE_PATHS = _REQUIRED_PRODUCTION_V5_SOURCE_PATHS | {
    "migrations/versions/0059_p1_claimed_reserved_opening.py",
}
_REQUIRED_PRODUCTION_V7_SOURCE_PATHS = _REQUIRED_PRODUCTION_V6_SOURCE_PATHS | {
    "migrations/versions/0060_p1_claimed_reissue_fence.py",
    "src/salience/cycles/_production_recovery_coordinator.py",
    "src/salience/governance/cost_repository.py",
}
_REQUIRED_PRODUCTION_V8_SOURCE_PATHS = _REQUIRED_PRODUCTION_V7_SOURCE_PATHS | {
    "migrations/versions/0061_p1_claimed_closure_evidence.py",
    "src/salience/cycles/_production_recovery_closure.py",
    "src/salience/fixtures/publication_send_barrier.py",
}
_REQUIRED_PRODUCTION_V9_SOURCE_PATHS = _REQUIRED_PRODUCTION_V8_SOURCE_PATHS | {
    "migrations/versions/0062_p1_claimed_successor_stage.py",
    "src/salience/cycles/_claimed_publication_successor_stage.py",
}
_REQUIRED_PRODUCTION_V10_SOURCE_PATHS = _REQUIRED_PRODUCTION_V9_SOURCE_PATHS | {
    "migrations/versions/0063_p1_claimed_successor_issue.py",
    "src/salience/cycles/_claimed_publication_successor_issue.py",
}
_REQUIRED_PRODUCTION_V11_SOURCE_PATHS = _REQUIRED_PRODUCTION_V10_SOURCE_PATHS | {
    "migrations/versions/0064_p1_claimed_successor_claim.py",
    "src/salience/cycles/_claimed_publication_successor_claim.py",
}
_REQUIRED_PRODUCTION_V12_SOURCE_PATHS = _REQUIRED_PRODUCTION_V11_SOURCE_PATHS | {
    "migrations/versions/0065_p1_claimed_successor_send.py",
    "src/salience/cycles/_claimed_publication_successor_send.py",
    "src/salience/cycles/_claimed_publication_successor_settlement.py",
    "src/salience/fixtures/publication_send_barrier.py",
    "src/salience/governance/cost_repository.py",
    "src/salience/publication/repository.py",
    "src/salience/workflows/persistence.py",
    "src/salience/workflows/publication.py",
}
_REQUIRED_PRODUCTION_V13_SOURCE_PATHS = _REQUIRED_PRODUCTION_V12_SOURCE_PATHS | {
    "migrations/versions/0066_avatar_inventory.py",
}
_RECOVERY_SOURCE_PATHS_BY_HEAD = {
    _PRODUCTION_LIFECYCLE_HEAD: _REQUIRED_PRODUCTION_V3_SOURCE_PATHS,
    _PRODUCTION_OPENING_HEAD: _REQUIRED_PRODUCTION_V4_SOURCE_PATHS,
    _PRODUCTION_PRECLAIM_HEAD: _REQUIRED_PRODUCTION_V5_SOURCE_PATHS,
    _PRODUCTION_RESERVED_HEAD: _REQUIRED_PRODUCTION_V6_SOURCE_PATHS,
    _PRODUCTION_CLAIMED_FENCE_HEAD: _REQUIRED_PRODUCTION_V7_SOURCE_PATHS,
    _PRODUCTION_CLAIMED_CLOSURE_HEAD: _REQUIRED_PRODUCTION_V8_SOURCE_PATHS,
    _PRODUCTION_CLAIMED_STAGE_HEAD: _REQUIRED_PRODUCTION_V9_SOURCE_PATHS,
    _PRODUCTION_CLAIMED_ISSUE_HEAD: _REQUIRED_PRODUCTION_V10_SOURCE_PATHS,
    _PRODUCTION_SUCCESSOR_CLAIM_HEAD: _REQUIRED_PRODUCTION_V11_SOURCE_PATHS,
    _PRODUCTION_SUCCESSOR_SEND_HEAD: _REQUIRED_PRODUCTION_V12_SOURCE_PATHS,
    _PRODUCTION_AVATAR_HEAD: _REQUIRED_PRODUCTION_V13_SOURCE_PATHS,
    _PRODUCTION_BASE_CONTRACT_HEAD: _REQUIRED_PRODUCTION_V13_SOURCE_PATHS | {
        "migrations/versions/0067_base_contract.py",
    },
}
_REQUIRED_IMPORT_MODULES = {
    "salience.cycles.publication_recovery_compatibility",
    "salience.cycles.legacy_runtime",
    "salience.cycles.legacy_publication_runtime",
    "salience.cycles.publication_recovery",
    "salience.cycles.legacy_publication",
    "salience.workflows.worker",
    "salience.workflows.publication",
    "salience.workflows.persistence",
    "salience.publication.repository",
}
_REQUIRED_PRODUCTION_V2_IMPORT_MODULES = {
    "salience.cycles.p1_recovery_rollback",
    "salience.cycles.p1_recovery_rollback_fixtures",
    "salience.workflows.temporal_readback",
}
_PREFLIGHT = r"""
import json, sys
from uuid import UUID
payload = json.load(sys.stdin)
sys.path.insert(0, payload["runtime_root"])
from salience.cycles.publication_recovery_compatibility import (
    _launch_lock_from_json,
    require_publication_worker_compatibility,
)
lock = _launch_lock_from_json(payload["launch_lock"])
if (
    payload["launch_lock"].get("schema_version")
    == "salience.publication-worker-launch-lock.v2"
):
    from salience.cycles.publication_recovery_compatibility import (
        require_production_worker_compatibility,
    )
    require_production_worker_compatibility(
        payload["database_url"],
        launch_lock=lock,
        observed_launch_lock_sha256=payload["lock_sha256"],
        expected_launch_lock_sha256=payload["expected_launch_lock_sha256"],
        route_id=UUID(payload["route_id"]),
    )
else:
    require_publication_worker_compatibility(
        payload["database_url"],
        start_mode=payload["mode"],
        launch_lock=lock,
        observed_launch_lock_sha256=payload["lock_sha256"],
        rollback_workspace_id=payload.get("workspace_id"),
        rollback_operation_ids=payload.get("operation_ids"),
    )
"""
_WORKER_BOOTSTRAP = r"""
import runpy, sys
runtime_root, module, *module_args = sys.argv[1:]
sys.path.insert(0, runtime_root)
sys.argv = [module, *module_args]
runpy.run_module(module, run_name="__main__", alter_sys=True)
"""


class LauncherError(RuntimeError):
    """The external worker launch did not satisfy its fixed trust contract."""


class AuthenticatedDeployableExecution:
    __slots__ = (
        "_interpreter_path",
        "_command",
        "_environment",
        "_runtime_root",
        "_workspace_id",
        "_launch_lock_sha256",
    )

    def __init__(
        self,
        *,
        interpreter_path: str,
        command: tuple[str, ...],
        environment: Mapping[str, str],
        runtime_root: str,
        workspace_id: UUID,
        launch_lock_sha256: str,
    ) -> None:
        self._interpreter_path = interpreter_path
        self._command = tuple(command)
        self._environment = MappingProxyType(dict(environment))
        self._runtime_root = runtime_root
        self._workspace_id = workspace_id
        self._launch_lock_sha256 = launch_lock_sha256

    @property
    def interpreter_path(self) -> str:
        return self._interpreter_path

    @property
    def command(self) -> tuple[str, ...]:
        return self._command

    @property
    def environment(self) -> Mapping[str, str]:
        return self._environment

    @property
    def runtime_root(self) -> str:
        return self._runtime_root

    @property
    def workspace_id(self) -> UUID:
        return self._workspace_id

    @property
    def launch_lock_sha256(self) -> str:
        return self._launch_lock_sha256


class AuthenticatedDeployableExecutor(Protocol):
    def __call__(self, execution: AuthenticatedDeployableExecution) -> object: ...


class AuthenticatedCurrentRouteExecution(NamedTuple):
    route: ProductionRouteManifestV1
    lease: RouteLease
    launch_lock_bytes: bytes
    expected_launch_lock_sha256: str
    database_url: str
    runtime_root: str
    interpreter_path: str


class CurrentRouteExecutor(Protocol):
    def __call__(self, execution: AuthenticatedCurrentRouteExecution, /) -> WorkerDrainReceipt: ...


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _require_isolated_startup() -> None:
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site):
        raise LauncherError("publication worker launcher requires Python -I -B -S startup")


def _read_fixed_control_file(path: Path, description: str) -> bytes:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise LauncherError(f"fixed {description} is unavailable") from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise LauncherError(f"fixed {description} is not a regular file")
    try:
        return path.read_bytes()
    except OSError as error:
        raise LauncherError(f"fixed {description} is unavailable") from error


def _read_deployment_digest(path: Path, description: str) -> str:
    raw = _read_fixed_control_file(path, description)
    if re.fullmatch(rb"[a-f0-9]{64}\n", raw) is None:
        raise LauncherError(f"fixed {description} is malformed")
    return raw[:-1].decode("ascii")


def _compose_deployment(runtime_root: Path, *, rollback: bool = False):
    digest = _read_deployment_digest(DEPLOYMENT_ADAPTER_DIGEST_PATH, "deployment adapter digest")
    source = _read_fixed_control_file(DEPLOYMENT_ADAPTER_PATH, "deployment route adapter")
    if hashlib.sha256(source).hexdigest() != digest:
        raise LauncherError("deployment route adapter differs from its independent digest")
    sys.path.insert(0, str(runtime_root))
    try:
        if not rollback:
            from salience.workflows.publication_deployment import compose_current_route

        adapter = ModuleType("salience_deployment_route_adapter")
        adapter.__file__ = str(DEPLOYMENT_ADAPTER_PATH)
        if adapter.__name__ in sys.modules:
            raise LauncherError("deployment route adapter is already loaded")
        sys.modules[adapter.__name__] = adapter
        try:
            exec(compile(source, adapter.__file__, "exec"), vars(adapter))
            if rollback:
                return _compose_rollback_adapter(adapter)
            return compose_current_route(adapter.build_adapter())
        except BaseException:
            sys.modules.pop(adapter.__name__, None)
            raise
    except Exception as error:
        if rollback and isinstance(error, LauncherError):
            raise
        raise LauncherError("deployment route adapter could not be composed") from None


def _compose_rollback_adapter(module: ModuleType):
    factory = getattr(module, "build_rollback_adapter", None)
    if not callable(factory):
        raise LauncherError("deployment rollback adapter requires build_rollback_adapter")
    adapter = factory()
    if getattr(adapter, "effects_enabled", None) is not False:
        raise LauncherError("deployment rollback adapter must explicitly disable effects")
    route_authority = getattr(adapter, "route_authority", None)
    if (
        getattr(route_authority, "protocol_version", None) != "salience.p1-route-fence.v1"
        or not callable(getattr(route_authority, "read_slot", None))
    ):
        raise LauncherError("deployment rollback adapter requires a route authority with slot readback")
    temporal_readback = getattr(adapter, "temporal_readback", None)
    if not callable(getattr(temporal_readback, "read_worker", None)):
        raise LauncherError("deployment rollback adapter requires Temporal worker readback")
    deployable_executor = getattr(adapter, "deployable_executor", None)
    if not callable(deployable_executor):
        raise LauncherError("deployment rollback adapter requires an authenticated deployable executor")
    return route_authority, temporal_readback, deployable_executor


def _git_blob(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def _inside(path: Path, root: Path) -> Path:
    root = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise LauncherError(f"pinned file escapes authenticated runtime root: {path}") from error
    if not resolved.is_file():
        raise LauncherError(f"pinned file is not regular: {path}")
    return resolved


def _source_path(source: str, runtime_root: Path) -> Path:
    if source == "scripts/launch-v4-publication-worker.py":
        return CONTROL_LAUNCHER_PATH
    relative = Path(source)
    if relative.is_absolute() or ".." in relative.parts:
        raise LauncherError("source manifest contains an unsafe path")
    if source.startswith("src/"):
        relative = Path(*relative.parts[1:])
    return runtime_root / relative


def _interpreter_installation_prefix() -> Path:
    try:
        installation_prefix = (
            Path(FIXED_INTERPRETER_PATH).absolute().parent.parent.resolve(strict=True)
        )
    except OSError as error:
        raise LauncherError("fixed interpreter installation prefix is unavailable") from error
    if not installation_prefix.is_dir():
        raise LauncherError("fixed interpreter installation prefix is not a directory")
    return installation_prefix


def _verify_record(pin: dict, root: Path) -> set[str]:
    record_path = _inside(Path(pin["distribution_record_path"]), root)
    if _sha256(record_path) != pin["distribution_record_sha256"]:
        raise LauncherError("installed distribution RECORD digest mismatch")
    installation_prefix = _interpreter_installation_prefix()
    try:
        rows = list(csv.reader(io.StringIO(record_path.read_text(encoding="utf-8"))))
    except (OSError, UnicodeError, csv.Error) as error:
        raise LauncherError("installed distribution RECORD is invalid") from error
    seen_paths = set()
    seen_targets = set()
    normalized_root = root.resolve(strict=True)
    record_relative = str(record_path.relative_to(normalized_root))
    for row in rows:
        if len(row) != 3:
            raise LauncherError("installed distribution RECORD row is malformed")
        relative, encoded_hash, size = row
        item = Path(relative)
        if not relative or item.is_absolute() or relative in seen_paths:
            raise LauncherError("installed distribution RECORD path is unsafe or duplicated")
        seen_paths.add(relative)
        is_record_self = relative == record_relative
        if is_record_self:
            if encoded_hash or size:
                raise LauncherError("installed distribution RECORD self entry must be unhashed")
            actual_path = record_path
        else:
            if (
                not encoded_hash.startswith("sha256=")
                or not size.isascii()
                or not size.isdecimal()
            ):
                raise LauncherError("installed distribution RECORD file hash or size is missing")
            try:
                actual_path = (root / item).resolve(strict=True)
            except OSError as error:
                raise LauncherError(
                    f"installed distribution RECORD file is unavailable: {relative}"
                ) from error
            try:
                actual_path.relative_to(installation_prefix)
            except ValueError as error:
                raise LauncherError(
                    f"installed distribution RECORD path escapes interpreter prefix: {relative}"
                ) from error
            if not actual_path.is_file():
                raise LauncherError(f"installed distribution RECORD path is not a file: {relative}")
            if actual_path == record_path:
                raise LauncherError("installed distribution RECORD path aliases its self entry")
        normalized_target = str(actual_path)
        if normalized_target in seen_targets:
            raise LauncherError("installed distribution RECORD contains a duplicate normalized target")
        seen_targets.add(normalized_target)
        content = actual_path.read_bytes()
        if is_record_self:
            continue
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
        if encoded_hash[7:] != digest or size != str(len(content)):
            raise LauncherError(f"installed distribution RECORD file mismatch: {relative}")
    if record_relative not in seen_paths:
        raise LauncherError("installed distribution RECORD omits itself")
    return seen_paths


def _verify_authenticated_lock(raw: bytes, trusted_digest: str) -> tuple[dict, str]:
    if not _HEX_64.fullmatch(trusted_digest):
        raise LauncherError("independent launch-lock digest is malformed")
    actual_digest = hashlib.sha256(raw).hexdigest()
    if actual_digest != trusted_digest:
        raise LauncherError("launch-lock bytes do not match independent trust root")
    try:
        lock = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LauncherError("launch-lock JSON is invalid") from error
    if not isinstance(lock, dict):
        raise LauncherError("launch-lock root must be an object")
    canonical = (json.dumps(lock, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if canonical != raw:
        raise LauncherError("launch-lock bytes are not canonical")
    if lock.get("schema_version") not in {
        "salience.publication-worker-launch-lock.v1",
        "salience.publication-worker-launch-lock.v2",
    }:
        raise LauncherError("launch-lock schema is unsupported")
    return lock, actual_digest


def _verify_pin(lock: dict) -> Path:
    if lock.get("schema_version") == "salience.publication-worker-launch-lock.v2":
        production = lock.get("production")
        if not isinstance(production, dict) or set(production) != {
            "schema_version",
            "migration_head",
            "rollback_verifier_abi",
            "qualification",
            "workflow_allowlist",
            "activity_allowlist",
            "route_bundle",
        }:
            raise LauncherError("production v2 launch payload is missing or open-ended")
        if (
            production.get("schema_version")
            != "salience.p1-production-worker-launch.v2"
            or not isinstance(production.get("migration_head"), str)
            or production["migration_head"] not in _ROLLBACK_VERIFIER_ABIS
            or production.get("rollback_verifier_abi") != _ROLLBACK_VERIFIER_ABIS[production["migration_head"]]
            or production.get("qualification") != _PRODUCTION_LOCK_QUALIFICATION
            or not isinstance(production.get("workflow_allowlist"), list)
            or not isinstance(production.get("activity_allowlist"), list)
            or not isinstance(production.get("route_bundle"), dict)
        ):
            raise LauncherError("production v2 launch payload does not pin exact ABI and head")
    pin = lock.get("pin")
    if not isinstance(pin, dict) or pin.get("schema_version") != "salience.publication-worker-pin.v1":
        raise LauncherError("publication worker pin is missing or unsupported")
    if pin.get("eligible_anchor") != "69d7ab5da02cc9b8013f17b3e9aed3f7edb758a6":
        raise LauncherError("publication worker pin is not tied to the eligible anchor")
    if not _HEX_40.fullmatch(pin.get("application_commit", "")):
        raise LauncherError("publication worker application commit is malformed")
    if pin["application_commit"] in {
        "039ddf39cb9b846c205f352e083293fbec6f9fc5",
        "a4b2368cdb463939d093020224a5b5667392aee6",
    }:
        raise LauncherError("publication worker application commit is prohibited")
    if pin.get("artifact_path") != RETAINED_WHEEL_ARTIFACT_PATH:
        raise LauncherError("publication worker artifact path is not retained")
    if _sha256(RETAINED_WHEEL_PATH) != pin.get("artifact_sha256"):
        raise LauncherError("retained publication worker wheel hash mismatch")

    interpreter = lock.get("interpreter_path")
    if interpreter != FIXED_INTERPRETER_PATH:
        raise LauncherError("publication worker interpreter path is not fixed")
    if _sha256(Path(interpreter)) != lock.get("interpreter_sha256"):
        raise LauncherError("publication worker interpreter hash mismatch")
    root_value = lock.get("runtime_root")
    if root_value != str(FIXED_RUNTIME_ROOT):
        raise LauncherError("publication worker runtime root does not match the fixed root")
    root = Path(root_value)
    if root.is_symlink():
        raise LauncherError("publication worker runtime root must not be a symlink")
    try:
        fixed_root = FIXED_RUNTIME_ROOT.resolve(strict=True)
        root = root.resolve(strict=True)
    except OSError as error:
        raise LauncherError("publication worker runtime root is unavailable") from error
    if root != fixed_root:
        raise LauncherError("publication worker runtime root does not match the fixed root")
    if not root.is_dir():
        raise LauncherError("publication worker runtime root is not a directory")

    source_files = pin.get("source_files")
    if not isinstance(source_files, list):
        raise LauncherError("publication worker source manifest is invalid")
    source_names = [item.get("path") for item in source_files]
    required_source_paths = set(_REQUIRED_SOURCE_PATHS)
    required_import_modules = set(_REQUIRED_IMPORT_MODULES)
    if lock.get("schema_version") == "salience.publication-worker-launch-lock.v2":
        required_source_paths.update(_REQUIRED_PRODUCTION_V2_SOURCE_PATHS)
        required_import_modules.update(_REQUIRED_PRODUCTION_V2_IMPORT_MODULES)
        required_source_paths.update(_RECOVERY_SOURCE_PATHS_BY_HEAD.get(production["migration_head"], ()))
    if len(source_names) != len(set(source_names)) or not required_source_paths <= set(source_names):
        raise LauncherError("publication worker source manifest is incomplete")
    source_manifest = (json.dumps(source_files, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if hashlib.sha256(source_manifest).hexdigest() != pin.get("source_manifest_sha256"):
        raise LauncherError("publication worker source manifest digest mismatch")
    for item in source_files:
        source_name = item["path"]
        source_path = _source_path(source_name, root)
        if source_name != "scripts/launch-v4-publication-worker.py":
            source_path = _inside(source_path, root)
        content = source_path.read_bytes()
        if _sha256(source_path) != item.get("sha256") or _git_blob(content) != item.get("git_blob"):
            raise LauncherError(f"publication worker source pin mismatch: {source_name}")

    record_paths = _verify_record(pin, root)
    imports = pin.get("runtime_imports")
    import_names = [item.get("module") for item in imports] if isinstance(imports, list) else []
    if len(import_names) != len(set(import_names)) or not required_import_modules <= set(import_names):
        raise LauncherError("publication worker runtime import manifest is incomplete")
    for item in imports:
        module = item["module"]
        wheel_path = item["wheel_path"]
        relative = Path(wheel_path)
        if relative.is_absolute() or ".." in relative.parts or wheel_path != module.replace(".", "/") + ".py":
            raise LauncherError(f"publication worker import path is unsafe: {module}")
        resolved = _inside(root / relative, root)
        if wheel_path not in record_paths or str(resolved) != str(Path(item["observed_path"]).resolve(strict=True)):
            raise LauncherError(f"publication worker import path does not match its RECORD pin: {module}")
        if _sha256(resolved) != item.get("sha256"):
            raise LauncherError(f"publication worker import hash mismatch: {module}")

    expected_workers = {
        "deployable": {"module": "salience.workflows.worker", "argv": []},
        "legacy-fixture": {"module": "salience.cycles.legacy_runtime", "argv": []},
    }
    if lock.get("workers") != expected_workers:
        raise LauncherError("publication worker entrypoint is not a closed pin")
    launcher_hash = lock.get("launcher_sha256")
    launcher_bytes = _read_fixed_control_file(CONTROL_LAUNCHER_PATH, "control launcher")
    if not _HEX_64.fullmatch(launcher_hash or "") or hashlib.sha256(launcher_bytes).hexdigest() != launcher_hash:
        raise LauncherError("publication worker launcher source hash mismatch")
    _reject_bytecode_cache(root)
    return root


def _reject_bytecode_cache(runtime_root: Path) -> None:
    """Reject cache entries before any application or third-party import."""
    resolved_root = runtime_root.resolve(strict=True)
    pending = [resolved_root]
    visited: set[tuple[int, int]] = set()
    while pending:
        directory = pending.pop()
        try:
            metadata = directory.stat()
        except OSError as error:
            raise LauncherError("authenticated runtime root cannot be scanned") from error
        identity = (metadata.st_dev, metadata.st_ino)
        if identity in visited:
            continue
        visited.add(identity)
        try:
            entries = list(os.scandir(directory))
        except OSError as error:
            raise LauncherError("authenticated runtime root cannot be scanned") from error
        for entry in entries:
            path = Path(entry.path)
            if entry.name.endswith(".pyc"):
                raise LauncherError(f"authenticated runtime root contains a .pyc entry: {path}")
            try:
                if entry.is_symlink():
                    target = path.resolve(strict=True)
                    if target.suffix == ".pyc":
                        raise LauncherError(
                            f"authenticated runtime root contains a symlink to .pyc: {path}"
                        )
                    if target.is_dir():
                        try:
                            target.relative_to(resolved_root)
                        except ValueError as error:
                            raise LauncherError(
                                "authenticated runtime root contains a directory symlink escape"
                            ) from error
                        pending.append(target)
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(path)
            except OSError as error:
                raise LauncherError("authenticated runtime root cannot be scanned") from error


def _environment_for_child(
    mode: str,
    workspace: str | None,
    expired: str | None,
    cancelled: str | None,
    lock_digest: str,
) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("PYTHON")
        and not key.startswith("SALIENCE_PUBLICATION_")
        and not key.startswith("SALIENCE_PRODUCTION_ROUTE_")
    }
    environment["SALIENCE_PUBLICATION_WORKER_START_MODE"] = mode
    environment["SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK"] = str(CONTROL_LOCK_PATH)
    environment["SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256"] = lock_digest
    if mode == "rollback-restart":
        environment["SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID"] = workspace
        environment["SALIENCE_PUBLICATION_EXPIRED_HOLD_OPERATION_ID"] = expired
        environment["SALIENCE_PUBLICATION_CANCEL_HOLD_OPERATION_ID"] = cancelled
    elif mode == "rollback-restart-v2":
        environment["SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID"] = workspace
        environment.pop("TEST_DATABASE_URL", None)
    return environment


def _claim_authenticated_route(
    lock: dict,
    lock_digest: str,
    runtime_root: Path,
    *,
    route_id: UUID,
    slot_id: UUID,
    owner_id: UUID,
    route_authority,
) -> tuple[ProductionRouteManifestV1, RouteLease]:
    """Resolve and claim one route only after the outer lock and preflight pass."""
    if getattr(route_authority, "protocol_version", None) != "salience.p1-route-fence.v1":
        raise LauncherError("production route lease authority version is unsupported")
    sys.path.insert(0, str(runtime_root))
    try:
        from salience.cycles.production_routing import (
            RouteLease,
            RouteLeaseClaim,
            parse_route_bundle,
            route_manifest_sha256,
        )

        routes = parse_route_bundle(
            lock["production"]["route_bundle"],
            expected_lock_sha256=lock_digest,
        )
        selected = tuple(route for route in routes if route.route_id == route_id)
        if len(selected) != 1:
            raise LauncherError(
                "requested route is absent or ambiguous in the authenticated bundle"
            )
        route = selected[0]
        if route.route_tuple.producer_bindings:
            raise LauncherError("routed worker rehearsal requires an authenticated route without producers")
        if route.route_tuple.compatibility_mode != "exact-head":
            raise LauncherError("routed worker rehearsal requires exact-head compatibility")
        if slot_id not in route.slots:
            raise LauncherError("requested slot is absent from the authenticated route")
        expected_manifest_digest = route_manifest_sha256(route)
        lease = route_authority.claim_slot(
            RouteLeaseClaim(
                route_id=route.route_id,
                route_manifest_sha256=expected_manifest_digest,
                artifact_lock_sha256=lock_digest,
                slot_id=slot_id,
                owner_id=owner_id,
                build_id=route.worker_build_id,
            )
        )
        if (
            not isinstance(lease, RouteLease)
            or lease.route_id != route.route_id
            or lease.slot_id != slot_id
            or lease.owner_id != owner_id
            or lease.route_manifest_sha256 != expected_manifest_digest
            or lease.artifact_lock_sha256 != lock_digest
            or lease.expires_at <= datetime.now(timezone.utc)
        ):
            raise LauncherError("route authority returned a mismatched one-use lease identity")
        readback = route_authority.read_slot(route.route_id, slot_id)
        if (
            not readback.available
            or readback.state != "leased"
            or readback.lease != lease
        ):
            raise LauncherError("route authority did not read back its claimed slot")
        return route, lease
    except LauncherError:
        raise
    except Exception as error:
        raise LauncherError("production route lease claim was denied") from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--mode", choices=("current", "rollback-restart"), required=True)
    parser.add_argument("--worker-kind", choices=("deployable", "legacy-fixture"), required=True)
    parser.add_argument("--workspace-id")
    parser.add_argument("--expired-hold-operation-id")
    parser.add_argument("--cancel-hold-operation-id")
    parser.add_argument("--route-id")
    parser.add_argument("--slot-id")
    parser.add_argument("--owner-id")
    parser.add_argument("--deployment-wiring", action="store_true")
    return parser


def _verified_rollback_digest(
    result: object, workspace_id: UUID, migration_head: str,
) -> str:
    if (
        getattr(result, "workspace_id", None) != workspace_id
        or getattr(result, "migration_head", None) != migration_head
    ):
        raise LauncherError("rollback verifier returned a mismatched workspace or migration head")
    digest = getattr(result, "digest", None)
    if not isinstance(digest, str) or not _HEX_64.fullmatch(digest):
        raise LauncherError("rollback verifier returned an invalid complete-inventory digest")
    return digest


def _verified_rollback_readback_digest(result: object) -> str:
    digest = getattr(result, "readback_digest", None)
    if not isinstance(digest, str) or not _HEX_64.fullmatch(digest):
        raise LauncherError("rollback verifier returned an invalid route/readback digest")
    return digest


def _validate_rollback_v2_scope(
    workspace_value: str | None,
    expired_operation_value: str | None,
    cancelled_operation_value: str | None,
    route_values: tuple[str | None, str | None, str | None],
) -> UUID:
    if not workspace_value:
        raise LauncherError("v2 rollback requires workspace scope")
    if expired_operation_value or cancelled_operation_value:
        raise LauncherError("v2 rollback accepts workspace scope only; caller hold IDs are rejected")
    if any(route_values):
        raise LauncherError("v2 rollback accepts workspace scope only; caller route IDs are rejected")
    try:
        return UUID(workspace_value)
    except ValueError as error:
        raise LauncherError("v2 rollback requires a valid workspace UUID") from error


def _run_rollback_restart_v2(
    workspace_id: UUID,
    *,
    verifier,
    deployable_executor: AuthenticatedDeployableExecutor,
    execution: AuthenticatedDeployableExecution,
    migration_head: str = _PRODUCTION_MIGRATION_HEAD,
) -> int:
    """Fence the authenticated deployable handoff with stable v2 readbacks."""
    if not isinstance(workspace_id, UUID) or migration_head not in _ROLLBACK_VERIFIER_ABIS:
        raise LauncherError("rollback v2 accepts one workspace UUID scope")
    if not callable(verifier) or not callable(deployable_executor):
        raise LauncherError("rollback v2 requires verifier and authenticated deployable executor")
    if (
        not isinstance(execution, AuthenticatedDeployableExecution)
        or execution.workspace_id != workspace_id
        or not _HEX_64.fullmatch(execution.launch_lock_sha256)
    ):
        raise LauncherError("rollback v2 deployable handoff is not authenticated for this workspace")
    expected_command = (
        execution.interpreter_path,
        "-I",
        "-B",
        "-S",
        "-c",
        _WORKER_BOOTSTRAP,
        execution.runtime_root,
        "salience.workflows.worker",
    )
    if execution.command != expected_command:
        raise LauncherError("rollback v2 handoff is not the pinned deployable worker command")
    if (
        execution.environment.get("SALIENCE_PUBLICATION_WORKER_START_MODE")
        != "rollback-restart-v2"
        or execution.environment.get("SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID")
        != str(workspace_id)
        or execution.environment.get("SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256")
        != execution.launch_lock_sha256
        or not execution.environment.get("DATABASE_URL")
        or "TEST_DATABASE_URL" in execution.environment
        or any(key.startswith("SALIENCE_PRODUCTION_ROUTE_") for key in execution.environment)
    ):
        raise LauncherError("rollback v2 handoff environment is not workspace-scoped and authenticated")
    try:
        before = verifier(workspace_id)
    except Exception as error:
        raise LauncherError("pre-process rollback v2 readback failed closed") from error
    before_digests = (
        _verified_rollback_digest(before, workspace_id, migration_head),
        _verified_rollback_readback_digest(before),
    )

    process_result = None
    process_error: Exception | None = None
    try:
        process_result = deployable_executor(execution)
    except Exception as error:
        process_error = error

    try:
        after = verifier(workspace_id)
    except Exception as error:
        raise LauncherError("post-process rollback v2 readback failed closed") from error
    after_digests = (
        _verified_rollback_digest(after, workspace_id, migration_head),
        _verified_rollback_readback_digest(after),
    )
    if after_digests != before_digests:
        raise LauncherError(
            "complete rollback v2 inventory or readback changed around prior-code process"
        )
    if process_error is not None:
        raise LauncherError("prior-code process failed after rollback v2 post-readback") from process_error
    if isinstance(process_result, subprocess.CompletedProcess):
        process_result = process_result.returncode
    if type(process_result) is not int:
        raise LauncherError("prior-code executor did not return an exit status")
    if process_result != 0:
        raise LauncherError(f"prior-code process exited with status {process_result}")
    return 0


def main(
    argv: list[str] | None = None,
    *,
    route_authority=None,
    temporal_readback=None,
    current_route_executor: CurrentRouteExecutor | None = None,
    rollback_verifier=None,
    prior_code_process=None,
    deployable_executor: AuthenticatedDeployableExecutor | None = None,
    external_production_trust_digest: str | None = None,
) -> int:
    """Keep routed trust an explicit input from the launcher composition."""
    _require_isolated_startup()
    arguments = _parser().parse_args(argv)
    if arguments.deployment_wiring:
        if (
            arguments.worker_kind != "deployable"
            or os.environ.get("SALIENCE_DEPLOYMENT_MODE") != "production"
            or os.environ.get("SALIENCE_EFFECTS_ENABLED") != "false"
            or any(value is not None for value in (
                route_authority, temporal_readback, current_route_executor, rollback_verifier,
                prior_code_process, deployable_executor, external_production_trust_digest,
            ))
        ):
            raise LauncherError("deployment wiring requires an effects-disabled deployable worker and fixed trust inputs")
        external_production_trust_digest = _read_deployment_digest(
            DEPLOYMENT_LOCK_DIGEST_PATH, "deployment launch lock digest",
        )
    rollback_values = (
        arguments.workspace_id,
        arguments.expired_hold_operation_id,
        arguments.cancel_hold_operation_id,
    )
    if arguments.mode == "current" and any(rollback_values):
        raise LauncherError("current mode rejects rollback verification arguments")
    if arguments.mode == "rollback-restart":
        if not arguments.workspace_id:
            raise LauncherError("rollback-restart requires workspace scope")
        if any((arguments.expired_hold_operation_id, arguments.cancel_hold_operation_id)) and not all(
            (arguments.expired_hold_operation_id, arguments.cancel_hold_operation_id)
        ):
            raise LauncherError("v1 rollback-restart requires both hold operation IDs")
        try:
            UUID(arguments.workspace_id)
            expired_id = (
                UUID(arguments.expired_hold_operation_id)
                if arguments.expired_hold_operation_id
                else None
            )
            cancel_id = (
                UUID(arguments.cancel_hold_operation_id)
                if arguments.cancel_hold_operation_id
                else None
            )
        except ValueError as error:
            raise LauncherError("rollback-restart requires valid workspace and operation UUIDs") from error
        if expired_id is not None and expired_id == cancel_id:
            raise LauncherError("rollback-restart operation IDs must be distinct")
    else:
        expired_id = cancel_id = None
    route_values = (arguments.route_id, arguments.slot_id, arguments.owner_id)
    if any(route_values) and not all(route_values):
        raise LauncherError("routed startup requires route, slot, and owner UUIDs")
    if all(route_values):
        try:
            requested_route_id = UUID(arguments.route_id)
            requested_slot_id = UUID(arguments.slot_id)
            requested_owner_id = UUID(arguments.owner_id)
        except ValueError as error:
            raise LauncherError(
                "routed startup requires valid route, slot, and owner UUIDs"
            ) from error
    else:
        requested_route_id = requested_slot_id = requested_owner_id = None

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise LauncherError("DATABASE_URL is required for publication worker compatibility")
    try:
        raw_lock = _read_fixed_control_file(CONTROL_LOCK_PATH, "launch lock")
        raw_digest = _read_fixed_control_file(CONTROL_LOCK_DIGEST_PATH, "launch-lock digest")
        digest_text = raw_digest.decode("ascii")
    except (OSError, UnicodeError) as error:
        raise LauncherError("fixed publication worker control bundle is unavailable") from error
    if not digest_text.endswith("\n") or not _HEX_64.fullmatch(digest_text[:-1]):
        raise LauncherError("independent launch-lock digest is malformed")
    lock, lock_digest = _verify_authenticated_lock(raw_lock, digest_text[:-1])
    is_routed = lock["schema_version"] == "salience.publication-worker-launch-lock.v2"
    if arguments.deployment_wiring and not is_routed:
        raise LauncherError("deployment wiring requires an authenticated routed launch lock")
    if is_routed:
        if external_production_trust_digest is None:
            raise LauncherError(
                "external production trust digest is unprovisioned; production route startup remains disabled"
            )
        if (
            not isinstance(external_production_trust_digest, str)
            or not _HEX_64.fullmatch(external_production_trust_digest)
            or lock_digest != external_production_trust_digest
        ):
            raise LauncherError(
                "launch lock does not match the externally qualified production trust digest"
            )
    is_rollback_v2 = is_routed and arguments.mode == "rollback-restart"
    if arguments.worker_kind == "legacy-fixture" and not is_rollback_v2:
        test_database_url = os.environ.get("TEST_DATABASE_URL")
        if not test_database_url or test_database_url != database_url:
            raise LauncherError(
                "legacy fixture TEST_DATABASE_URL must match the checked DATABASE_URL"
            )
    try:
        runtime_root = _verify_pin(lock)
    except LauncherError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise LauncherError("publication worker launch pin is invalid") from error
    if arguments.deployment_wiring and not is_rollback_v2 and (
        not any(item["path"] == _DEPLOYMENT_COMPOSITION_SOURCE for item in lock["pin"]["source_files"])
        or not any(item["module"] == _DEPLOYMENT_COMPOSITION_MODULE for item in lock["pin"]["runtime_imports"])
    ):
        raise LauncherError("deployment composition is missing from the authenticated source and runtime pins")
    if not _HEX_64.fullmatch(lock.get("launcher_sha256", "")):
        raise LauncherError("publication worker launcher hash is malformed")
    if not is_routed and arguments.mode == "rollback-restart" and not all(rollback_values):
        raise LauncherError(
            "v1 rollback-restart requires workspace and both hold operation IDs"
        )
    if is_rollback_v2:
        rollback_workspace_id = _validate_rollback_v2_scope(
            arguments.workspace_id,
            arguments.expired_hold_operation_id,
            arguments.cancel_hold_operation_id,
            route_values,
        )
        if arguments.worker_kind != "deployable":
            raise LauncherError("v2 rollback restart requires the authenticated deployable worker")
        if deployable_executor is None and not arguments.deployment_wiring:
            raise LauncherError(
                "v2 rollback restart requires an authenticated deployable executor"
            )
        if prior_code_process is not None:
            raise LauncherError(
                "v2 rollback restart rejects unauthenticated prior-code process callbacks"
            )
        if (route_authority is None or temporal_readback is None) and not arguments.deployment_wiring:
            raise LauncherError("v2 rollback requires live route and Temporal readback authorities")
        if current_route_executor is not None:
            raise LauncherError("v2 rollback restart rejects a current route executor")
    if is_routed and not is_rollback_v2:
        if arguments.mode != "current" or arguments.worker_kind != "deployable":
            raise LauncherError("production route startup requires current deployable worker mode")
        if requested_route_id is None or requested_slot_id is None or requested_owner_id is None:
            raise LauncherError("production route startup requires route, slot, and owner UUIDs")
        if route_authority is None and not arguments.deployment_wiring:
            raise LauncherError(
                "production route startup requires an injected route lease authority"
            )
        if not callable(current_route_executor) and not arguments.deployment_wiring:
            raise LauncherError("production route child handoff requires an injected executor")
    elif not is_routed and (any(route_values) or route_authority is not None or current_route_executor is not None):
        raise LauncherError("v1 fixture launch rejects production route inputs")
    worker = lock["workers"][arguments.worker_kind]
    interpreter = lock["interpreter_path"]
    child_mode = "rollback-restart-v2" if is_rollback_v2 else arguments.mode
    environment = _environment_for_child(
        child_mode,
        str(rollback_workspace_id) if is_rollback_v2 else arguments.workspace_id,
        str(expired_id) if expired_id else None,
        str(cancel_id) if cancel_id else None,
        lock_digest,
    )
    payload = {
        "launch_lock": lock,
        "lock_sha256": lock_digest,
        "runtime_root": str(runtime_root),
        "database_url": database_url,
        "mode": arguments.mode,
        "workspace_id": str(arguments.workspace_id) if arguments.workspace_id else None,
        "operation_ids": (
            {
                "expired_permit_receipt": str(expired_id),
                "published_during_cancel": str(cancel_id),
            }
            if expired_id and cancel_id
            else None
        ),
        "route_id": str(requested_route_id) if requested_route_id else None,
    }
    if is_routed and not is_rollback_v2:
        payload["expected_launch_lock_sha256"] = external_production_trust_digest
    if not is_rollback_v2:
        try:
            result = subprocess.run(
                [interpreter, "-I", "-B", "-S", "-c", _PREFLIGHT],
                cwd=runtime_root,
                env=environment,
                input=json.dumps(payload, sort_keys=True, separators=(",", ":")),
                text=True,
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise LauncherError("publication worker compatibility preflight did not complete") from error
        if result.returncode != 0:
            detail = result.stderr.strip() or "publication worker compatibility preflight failed"
            raise LauncherError(detail[-4000:])

    if is_routed and not is_rollback_v2:
        if arguments.deployment_wiring:
            route_authority, current_route_executor = _compose_deployment(runtime_root)
        route, lease = _claim_authenticated_route(
            lock,
            lock_digest,
            runtime_root,
            route_id=requested_route_id,
            slot_id=requested_slot_id,
            owner_id=requested_owner_id,
            route_authority=route_authority,
        )
        execution = AuthenticatedCurrentRouteExecution(
            route=route,
            lease=lease,
            launch_lock_bytes=raw_lock,
            expected_launch_lock_sha256=external_production_trust_digest,
            database_url=database_url,
            runtime_root=str(runtime_root),
            interpreter_path=interpreter,
        )
        from salience.workflows.temporal_readback import WorkerDrainReceipt

        launched_at = datetime.now(timezone.utc)
        try:
            drain = current_route_executor(execution)
        except Exception:
            if not arguments.deployment_wiring:
                raise
            raise LauncherError("deployment worker stopped without verified drain evidence") from None
        if (
            not isinstance(drain, WorkerDrainReceipt)
            or drain.status != "stopped"
            or drain.route_id != route.route_id
            or drain.slot_id != lease.slot_id
            or drain.owner_id != lease.owner_id
            or drain.fencing_epoch != lease.fencing_epoch
            or drain.route_manifest_sha256 != lease.route_manifest_sha256
            or drain.artifact_lock_sha256 != lease.artifact_lock_sha256
            or drain.route_tuple_sha256 != route.route_tuple_sha256
            or not (
                launched_at <= drain.boundary_at <= drain.readback_observed_at
                <= datetime.now(timezone.utc)
            )
        ):
            raise LauncherError("injected current route executor did not return a bound stopped drain receipt")
        return 0

    if is_rollback_v2:
        if arguments.deployment_wiring:
            route_authority, temporal_readback, deployable_executor = _compose_deployment(
                runtime_root, rollback=True,
            )
        if rollback_verifier is None:
            sys.path.insert(0, str(runtime_root))
            try:
                from salience.cycles.publication_recovery_compatibility import (
                    _launch_lock_from_json,
                    require_production_rollback_compatibility,
                )

                typed_lock = _launch_lock_from_json(lock)
                rollback_verifier = lambda workspace: require_production_rollback_compatibility(
                    database_url,
                    launch_lock=typed_lock,
                    observed_launch_lock_sha256=lock_digest,
                    workspace_id=workspace,
                    route_authority=route_authority,
                    temporal_readback=temporal_readback,
                )
            except Exception as error:
                raise LauncherError("v2 rollback verifier is unavailable") from error
        environment["DATABASE_URL"] = database_url
        command = (
            interpreter,
            "-I",
            "-B",
            "-S",
            "-c",
            _WORKER_BOOTSTRAP,
            str(runtime_root),
            worker["module"],
            *worker["argv"],
        )
        execution = AuthenticatedDeployableExecution(
            interpreter_path=interpreter,
            command=command,
            environment=MappingProxyType(dict(environment)),
            runtime_root=str(runtime_root),
            workspace_id=rollback_workspace_id,
            launch_lock_sha256=lock_digest,
        )
        return _run_rollback_restart_v2(
            rollback_workspace_id,
            verifier=rollback_verifier,
            deployable_executor=deployable_executor,
            execution=execution,
            migration_head=lock["production"]["migration_head"],
        )

    environment["DATABASE_URL"] = database_url
    os.chdir(runtime_root)
    command = [
        interpreter,
        "-I",
        "-B",
        "-S",
        "-c",
        _WORKER_BOOTSTRAP,
        str(runtime_root),
        worker["module"],
        *worker["argv"],
    ]
    try:
        os.execve(interpreter, command, environment)
    except OSError as error:
        raise LauncherError("publication worker execve failed") from error
    raise LauncherError("publication worker execve returned unexpectedly")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LauncherError as error:
        print(f"publication worker launch denied: {error}", file=sys.stderr)
        raise SystemExit(78) from error
