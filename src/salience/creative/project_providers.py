"""Operator-controlled local routes. Briefs and model output never choose a runtime."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.creative.project_generation import (
    _Provider, _Request, _read_json_bytes, _stage_worker, _unique_json_keys,
)
from salience.creative.project_queue import CapabilityUnavailable

Capability = Literal["planning", "research", "footage", "speech", "lip_sync"]
CAPABILITIES = ("planning", "research", "footage", "speech", "lip_sync")
Name = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")]
Model = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_./:@+-]{0,127}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True, frozen=True)


class _Registration(_Strict):
    enabled: bool = False
    approved: bool = False
    cost_micros: int = Field(ge=0)
    model: Model


class LocalModel(_Registration):
    adapter: Literal["openai-compatible"]
    capabilities: list[Literal["planning", "research"]] = Field(min_length=1)
    credential_env: str = Field(pattern=r"^SALIENCE_PROVIDER_[A-Z0-9_]{1,80}$")
    base_url: str = Field(pattern=r"^http://127\.0\.0\.1:[0-9]{1,5}/v1/?$")
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    max_input_bytes: int = Field(default=1048576, ge=1, le=1048576)

    @model_validator(mode="after")
    def local_endpoint(self):
        if not urlsplit(self.base_url).port:
            raise ValueError("invalid endpoint port")
        return self


class LocalWorker(_Registration):
    adapter: Literal["local-worker"]
    capabilities: list[Literal["footage", "speech", "lip_sync"]] = Field(min_length=1)
    worker: _Provider
    max_duration_seconds: int = Field(ge=1, le=86400)

    @model_validator(mode="after")
    def approved_contract(self):
        required = {"speech" if cap == "speech" else "shot" for cap in self.capabilities}
        if not Path(self.worker.executable).is_absolute() or not required.issubset(self.worker.kinds):
            raise ValueError("incompatible local worker")
        if self.worker.local_avatar_inputs or not self.worker.approved_recipes or any(
            recipe.model != self.model for recipe in self.worker.approved_recipes
        ):
            raise ValueError("worker requires matching fictional recipes")
        return self


class Policy(_Strict):
    providers: dict[Name, Annotated[LocalModel | LocalWorker, Field(discriminator="adapter")]]
    defaults: dict[Capability, Name] = Field(default_factory=dict)
    overrides: dict[Capability, list[Name]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def references(self):
        for capability in CAPABILITIES:
            allowed = self.overrides.get(capability, [])
            if capability in self.defaults:
                allowed = [self.defaults[capability], *allowed]
            if len(set(allowed)) != len(allowed) or any(
                name not in self.providers or capability not in self.providers[name].capabilities
                for name in allowed
            ):
                raise ValueError("invalid provider selection")
        return self


@dataclass(frozen=True)
class Route:
    provider: str
    capability: Capability
    config: LocalModel | LocalWorker
    policy_path: Path
    override: str | None = None
    request_sha256: str | None = None

    def authorize(self):
        """Re-read operator policy immediately before dispatch, including override grants."""
        if not self.config.enabled or not self.config.approved or self.config.cost_micros:
            raise CapabilityUnavailable("provider disabled by approval or cost policy")
        current = resolve(self.policy_path, self.capability, self.override)
        if (self.provider, self.config) != (current.provider, current.config):
            raise CapabilityUnavailable("provider route changed since selection")

    @property
    def pin(self):
        raw = json.dumps(self.config.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        pin = {"provider": self.provider, "capability": self.capability, "model": self.config.model,
               "route_sha256": sha256(raw.encode()).hexdigest()}
        if isinstance(self.config, LocalWorker):
            pin["worker_sha256"] = self.config.worker.sha256
        if self.request_sha256:
            pin["request_sha256"] = self.request_sha256
        return pin


def _load(path: Path) -> Policy:
    try:
        data = _read_json_bytes(path, operator_owned=True)
        return Policy.model_validate(json.loads(data, object_pairs_hook=_unique_json_keys))
    except (ValueError, OSError, RecursionError):
        raise ValueError("invalid provider configuration or unsafe file permissions") from None


def _status(config):
    if not config.enabled or not config.approved or config.cost_micros:
        return "disabled"
    if isinstance(config, LocalModel):
        return "available" if os.environ.get(config.credential_env, "").strip() else "unconfigured"
    try:
        with TemporaryDirectory() as staging:
            _stage_worker(config.worker, Path(staging) / "worker")
    except (OSError, ValueError):
        return "unconfigured"
    return "available"


def discover(path: Path) -> dict:
    policy = _load(path)
    states = {key: _status(config) for key, config in policy.providers.items()}
    result = {}
    for capability in CAPABILITIES:
        default = policy.defaults.get(capability)
        options = policy.overrides.get(capability, [])
        result[capability] = {
            "status": states.get(default, "unconfigured"), "default": default,
            "providers": [
                {"provider": key, "model": config.model, "status": states[key],
                 "override_allowed": key in options}
                for key, config in policy.providers.items() if capability in config.capabilities
            ],
        }
    return result


def resolve(path: Path, capability: Capability, override: str | None = None) -> Route:
    policy = _load(path)
    name = policy.defaults.get(capability)
    if override is not None and override != name:
        if override not in policy.overrides.get(capability, []):
            raise CapabilityUnavailable("provider override is not permitted for this capability")
        name = override
    if name is None:
        raise CapabilityUnavailable(f"{capability} unconfigured: select an approved default provider")
    config = policy.providers[name]
    status = _status(config)
    if status != "available":
        raise CapabilityUnavailable(f"{capability} {status}: check approval, zero cost and local runtime")
    return Route(name, capability, config, path.absolute(), override)


def media_route(path: Path, kind: str, request: Path, override: str | None = None) -> Route:
    if request is None:
        raise CapabilityUnavailable("supply a reviewed media request to select a capability")
    try:
        data = _read_json_bytes(request)
        payload = json.loads(data, object_pairs_hook=_unique_json_keys)
        conditioned = (payload.get("generation_recipe") or {}).get("speech_sha256") is not None
    except (ValueError, AttributeError, OSError, RecursionError):
        raise CapabilityUnavailable("supply a readable reviewed media request") from None
    capability = "speech" if kind == "speech" else "lip_sync" if conditioned else "footage"
    route = resolve(path, capability, override)
    try:
        reviewed = _Request.model_validate_json(data)
    except ValueError:
        raise CapabilityUnavailable("supply a valid typed generation request") from None
    recipe = reviewed.generation_recipe
    if (reviewed.provider != route.provider or reviewed.kind != kind
            or recipe is None or recipe.model != route.config.model):
        raise CapabilityUnavailable("select the reviewed provider, capability and recipe model")
    if not any(recipe.model_dump(exclude={"speech_sha256"}) == approved.model_dump()
               for approved in route.config.worker.approved_recipes):
        raise CapabilityUnavailable("select a worker approved for the reviewed recipe")
    return replace(route, request_sha256=sha256(data).hexdigest())
