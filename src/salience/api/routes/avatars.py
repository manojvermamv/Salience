"""Owner-scoped controls for existing avatar references and protected role media."""

import re
from dataclasses import replace
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from salience.contracts.storage import ObjectIntegrityError, ObjectNotFound
from salience.creative.avatar_inventory import (
    AuthorizedAvatar,
    AvatarConflict,
    AvatarDenied,
    AvatarInventory,
    AvatarRef,
    AvatarRevision,
    AvatarRoleAsset,
)

router = APIRouter(prefix="/v1/programs/{program_id}/avatars", tags=["avatars"])

Role = Literal["likeness", "voice"]
UsePurpose = Literal["select", "generate", "reuse", "retry", "deliver"]
MAX_REVISION = 2_147_483_647
MAX_MEDIA_BYTES = 100_000_000
Revision = Annotated[int, Field(ge=1, le=MAX_REVISION)]
RevisionPath = Annotated[int, Path(ge=1, le=MAX_REVISION)]
Channel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Territory = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
_MEDIA_TYPE = re.compile(r"(?:image|audio|video)/[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]*", re.ASCII)


class RoleAssetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: UUID
    identity_id: UUID

    def to_ref(self) -> AvatarRoleAsset:
        return AvatarRoleAsset(str(self.asset_id), str(self.identity_id))


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    likeness: RoleAssetBody | None = None
    voice: RoleAssetBody | None = None

    @model_validator(mode="after")
    def require_role(self):
        if self.likeness is None and self.voice is None:
            raise ValueError("supply at least one avatar role")
        return self

    def roles(self) -> dict[str, AvatarRoleAsset | None]:
        return {
            "likeness": self.likeness.to_ref() if self.likeness else None,
            "voice": self.voice.to_ref() if self.voice else None,
        }


class ReviseBody(RevisionBody):
    expected_revision: Revision


class RevokeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role
    revision: Revision


class UseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: UsePurpose
    channel: Channel
    territory: Territory
    commercial_use: StrictBool
    job_id: UUID | None = None


def _call(request: Request, program_id: UUID, method, *args, **kwargs):
    principal = request.state.principal
    inventory: AvatarInventory = request.app.state.avatar_inventory
    try:
        return method(
            inventory, str(principal.workspace_id), str(program_id), str(principal.subject_id),
            *args, **kwargs,
        )
    except AvatarDenied:
        raise HTTPException(403, "avatar access denied") from None
    except AvatarConflict:
        raise HTTPException(409, "avatar revision conflict") from None


def _role(asset: AvatarRoleAsset | None) -> dict | None:
    if asset is None:
        return None
    return {"asset_id": asset.asset_id, "identity_id": asset.identity_id}


def _revision(result: AvatarRevision) -> dict:
    return {
        "artifact_id": result.artifact_id,
        "revision": result.revision,
        "label": result.label,
        "likeness": _role(result.likeness),
        "voice": _role(result.voice),
        "revoked_roles": sorted(result.revoked_roles),
    }


def _receipt(result: AuthorizedAvatar) -> dict:
    return {
        "artifact_id": result.ref.artifact_id,
        "revision": result.ref.revision,
        "role": result.role,
        "asset_id": result.asset_id,
        "identity_id": result.identity_id,
        "consent_record_id": result.consent_record_id,
        "content_hash": result.content_hash,
        "media_type": result.media_type,
        "byte_size": result.byte_size,
        "expires_at": result.expires_at,
    }


@router.get("")
def list_avatars(program_id: UUID, request: Request):
    return {"avatars": [_revision(item) for item in _call(request, program_id, AvatarInventory.list)]}


@router.post("", status_code=201)
def create_avatar(program_id: UUID, request: Request, body: RevisionBody):
    return _revision(_call(request, program_id, AvatarInventory.create, label=body.label, **body.roles()))


@router.get("/{artifact_id}")
def inspect_avatar(
    program_id: UUID, artifact_id: UUID, request: Request,
    revision: Annotated[int | None, Query(ge=1, le=MAX_REVISION)] = None,
):
    return _revision(_call(request, program_id, AvatarInventory.inspect, str(artifact_id), revision))


@router.post("/{artifact_id}/revisions", status_code=201)
def revise_avatar(program_id: UUID, artifact_id: UUID, request: Request, body: ReviseBody):
    return _revision(_call(
        request, program_id, AvatarInventory.revise, str(artifact_id),
        expected_revision=body.expected_revision, label=body.label, **body.roles(),
    ))


@router.post("/{artifact_id}/revoke")
def revoke_avatar(program_id: UUID, artifact_id: UUID, request: Request, body: RevokeBody):
    _call(request, program_id, AvatarInventory.revoke, str(artifact_id), role=body.role, revision=body.revision)
    return {"artifact_id": artifact_id, "revision": body.revision, "role": body.role, "revoked": True}


@router.post("/{artifact_id}/revisions/{revision}/{role}/authorize")
def authorize_avatar(
    program_id: UUID, artifact_id: UUID, revision: RevisionPath, role: Role, request: Request, body: UseBody,
):
    return _receipt(_call(
        request, program_id, AvatarInventory.authorize_use,
        AvatarRef(str(artifact_id), revision), role=role, **body.model_dump(mode="json", exclude_none=True),
    ))


@router.get("/{artifact_id}/revisions/{revision}/{role}/media")
def avatar_media(
    program_id: UUID, artifact_id: UUID, revision: RevisionPath, role: Role, request: Request,
    purpose: Literal["retrieve"], channel: Channel, territory: Territory, commercial_use: bool,
):
    ref = AvatarRef(str(artifact_id), revision)
    context = {"role": role, "purpose": purpose, "channel": channel, "territory": territory, "commercial_use": commercial_use}
    granted = _call(request, program_id, AvatarInventory.authorize_use, ref, **context)
    if granted.byte_size > MAX_MEDIA_BYTES:
        raise HTTPException(413, "protected media exceeds byte limit")
    store = request.app.state.avatar_object_store
    if store is None:
        raise HTTPException(503, "protected media storage unavailable")
    if not _MEDIA_TYPE.fullmatch(granted.media_type):
        raise HTTPException(502, "protected media failed verification")
    try:
        data = store.get(granted.storage_key).data
    except (ObjectIntegrityError, ObjectNotFound):
        raise HTTPException(502, "protected media failed verification") from None
    except (BotoCoreError, ClientError, OSError):
        raise HTTPException(503, "protected media storage unavailable") from None
    if len(data) != granted.byte_size or sha256(data).hexdigest() != granted.content_hash:
        raise HTTPException(502, "protected media failed verification")
    current = _call(request, program_id, AvatarInventory.authorize_use, ref, **context)
    if replace(current, expires_at=granted.expires_at) != granted:
        raise HTTPException(403, "avatar access changed")
    return Response(
        data, media_type=granted.media_type,
        headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"},
    )
