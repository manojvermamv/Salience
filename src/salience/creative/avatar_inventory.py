"""Program-owned avatar revisions and live authorization for protected assets."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from salience.creative.governance import RightsPolicy


AvatarRole = Literal["likeness", "voice"]
_ROLES: tuple[AvatarRole, ...] = ("likeness", "voice")
_PURPOSES = frozenset({"select", "generate", "reuse", "retry", "deliver", "retrieve"})
_SCOPE = sql.SQL("workspace_id=%s AND program_id=%s AND artifact_id=%s")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ASSET_STATUSES = frozenset({"approved", "cleared"})
_MAX_ACCESS = timedelta(seconds=30)


class AvatarDenied(PermissionError):
    """The actor cannot access or use this avatar selection."""

    def __init__(self, code: str = "avatar_unavailable") -> None:
        super().__init__("avatar unavailable")
        self.code = code


class AvatarConflict(RuntimeError):
    """The expected revision differs from the latest revision."""


@dataclass(frozen=True)
class AvatarRef:
    artifact_id: str
    revision: int


@dataclass(frozen=True)
class AvatarRoleAsset:
    asset_id: str
    identity_id: str


@dataclass(frozen=True)
class AvatarRevision:
    artifact_id: str
    revision: int
    label: str
    likeness: AvatarRoleAsset | None
    voice: AvatarRoleAsset | None
    revoked_roles: tuple[AvatarRole, ...]


@dataclass(frozen=True)
class AuthorizedAvatar:
    ref: AvatarRef
    role: AvatarRole
    asset_id: str
    identity_id: str
    consent_record_id: str
    storage_key: str = field(repr=False)
    content_hash: str
    media_type: str
    byte_size: int
    expires_at: datetime


class AvatarInventory:
    """Use canonical subjects, grants and consent with explicitly prebound owners."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        self._rights = RightsPolicy()

    def create(
        self, workspace_id, program_id, actor_id, *, label: str,
        likeness: AvatarRoleAsset | None = None, voice: AvatarRoleAsset | None = None,
    ) -> AvatarRevision:
        artifact_id = uuid4()
        with self._operation(workspace_id, program_id, actor_id, "create", artifact_id) as (db, facts, _):
            db.execute(
                "INSERT INTO avatar_inventory_entries (workspace_id, program_id, artifact_id) VALUES (%s, %s, %s)",
                (workspace_id, program_id, artifact_id),
            )
            result = self._append_revision(db, workspace_id, program_id, artifact_id, 1, actor_id, label, likeness, voice)
            facts["revision"] = 1
        return result

    def list(self, workspace_id, program_id, actor_id) -> list[AvatarRevision]:
        with self._operation(workspace_id, program_id, actor_id, "list") as (db, _, _limits):
            rows = db.execute(
                """SELECT DISTINCT ON (artifact_id) * FROM avatar_inventory_revisions
                   WHERE workspace_id=%s AND program_id=%s ORDER BY artifact_id, revision DESC""",
                (workspace_id, program_id),
            ).fetchall()
            revoked = db.execute(
                """SELECT artifact_id, role FROM avatar_inventory_revocations
                   WHERE workspace_id=%s AND program_id=%s ORDER BY role""",
                (workspace_id, program_id),
            ).fetchall()
            roles: dict[UUID, list[AvatarRole]] = {}
            for row in revoked:
                roles.setdefault(row["artifact_id"], []).append(row["role"])
            return [_revision(row, tuple(roles.get(row["artifact_id"], ()))) for row in rows]

    def inspect(self, workspace_id, program_id, actor_id, artifact_id, revision: int | None = None) -> AvatarRevision:
        with self._operation(
            workspace_id, program_id, actor_id, "inspect", artifact_id, revision=revision,
        ) as (db, facts, _):
            scope = _entry_scope(workspace_id, program_id, artifact_id)
            row = self._find_revision(db, scope, revision)
            facts["revision"] = row["revision"]
            return _revision(row, self._revoked_roles(db, scope))

    def revise(
        self, workspace_id, program_id, actor_id, artifact_id, *,
        expected_revision: int, label: str, likeness: AvatarRoleAsset | None = None,
        voice: AvatarRoleAsset | None = None,
    ) -> AvatarRevision:
        with self._operation(
            workspace_id, program_id, actor_id, "revise", artifact_id, expected_revision=expected_revision,
        ) as (db, facts, _):
            scope = _entry_scope(workspace_id, program_id, artifact_id)
            self._lock_entry(db, scope, changing=True)
            previous = self._find_revision(db, scope, None)
            if _number(expected_revision) != previous["revision"] or expected_revision == 2147483647:
                raise AvatarConflict("avatar revision changed")
            result = self._append_revision(
                db, *scope, expected_revision + 1, actor_id, label, likeness, voice,
            )
            facts["revision"] = result.revision
        return result

    def revoke(self, workspace_id, program_id, actor_id, artifact_id, *, role: AvatarRole, revision: int) -> AvatarRevision:
        with self._operation(
            workspace_id, program_id, actor_id, "revoke", artifact_id, role=role, revision=revision,
        ) as (db, _, _limits):
            role = _role(role)
            scope = _entry_scope(workspace_id, program_id, artifact_id)
            self._lock_entry(db, scope, changing=True)
            row = self._find_revision(db, scope, _number(revision))
            if row[f"{role}_asset_id"] is None:
                raise AvatarDenied()
            db.execute(
                """INSERT INTO avatar_inventory_revocations
                   (workspace_id, program_id, artifact_id, role, revision, revoked_by)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (*scope, role, revision, actor_id),
            )
            return _revision(row, self._revoked_roles(db, scope))

    def authorize_use(
        self, workspace_id, program_id, actor_id, ref: AvatarRef, *, role: AvatarRole,
        purpose: str, channel: str, territory: str, commercial_use: bool, job_id: str | None = None,
    ) -> AuthorizedAvatar:
        """Check one explicit selection and log its decision in the same transaction."""
        if purpose not in _PURPOSES:
            raise AvatarDenied("purpose_not_permitted")
        if not _valid_text(channel, 128) or not _valid_text(territory, 64) or type(commercial_use) is not bool:
            raise AvatarDenied("invalid_use_scope")
        if job_id is not None and not _valid_text(job_id, 255):
            raise AvatarDenied("invalid_job_id")
        with self._operation(
            workspace_id, program_id, actor_id, purpose, ref.artifact_id,
            role=role, revision=ref.revision, channel=channel, territory=territory,
            commercial_use=commercial_use, job_id=job_id,
        ) as (db, facts, expires_at):
            role = _role(role)
            if channel == "audio" and role == "likeness":
                raise AvatarDenied("role_not_permitted_for_channel")
            scope = _entry_scope(workspace_id, program_id, ref.artifact_id)
            self._lock_entry(db, scope)
            row = self._find_revision(db, scope, _number(ref.revision))
            asset_id, identity_id = row[f"{role}_asset_id"], row[f"{role}_identity_id"]
            if not asset_id or role in self._revoked_roles(db, scope):
                raise AvatarDenied()
            asset = self._lock_asset(db, scope[:2], asset_id)
            if asset["content_hash"] != row[f"{role}_hash"]:
                raise AvatarDenied("asset_changed")
            self._require_eligible_asset(asset, role)
            consent = self._lock_identity_consent(db, workspace_id, role, identity_id)
            now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            expires_at = min(expires_at, now + _MAX_ACCESS)
            expires_at = self._authorize_consent(consent, role, channel, territory, commercial_use, now, expires_at)
            expires_at = self._authorize_asset_rights(
                db, scope[:2], asset_id, role, identity_id, channel, territory, commercial_use, now, expires_at,
            )
            if db.execute("SELECT clock_timestamp() AS now").fetchone()["now"] >= expires_at:
                raise AvatarDenied("authority_expired")
            facts.update(asset_id=str(asset_id), identity_id=str(identity_id), consent_record_id=str(consent["id"]))
            return AuthorizedAvatar(
                AvatarRef(str(scope[2]), ref.revision), role, str(asset_id), str(identity_id),
                str(consent["id"]), asset["storage_key"], asset["content_hash"],
                asset["media_type"], asset["byte_size"], expires_at,
            )

    @contextmanager
    def _operation(self, workspace_id, program_id, actor_id, action, artifact_id=None, **facts) -> Iterator:
        workspace_id, program_id, actor_id = map(_uuid, (workspace_id, program_id, actor_id))
        resource = str(_uuid(artifact_id)) if artifact_id is not None else None
        scope_name = "avatars:write" if action in {"create", "revise", "revoke"} else "avatars:read"
        error = None
        with psycopg.connect(self._database_url, connect_timeout=3, row_factory=dict_row) as db:
            db.execute("SET LOCAL statement_timeout = '5s'")
            try:
                with db.transaction():
                    expires_at = self._require_owner(db, workspace_id, program_id, actor_id, scope_name)
                    yield db, facts, expires_at
            except (AvatarDenied, AvatarConflict) as exc:
                error = exc
                facts["reason"] = exc.code if isinstance(exc, AvatarDenied) else "revision_conflict"
            # A denied transaction still records the attempted scope for a known subject.
            audit_id = uuid4().hex
            audit_details = {"program_id": str(program_id), **facts}
            db.execute(
                """INSERT INTO audit_events
                       (workspace_id, run_id, sequence_no, actor_kind, actor_id, action,
                        resource_type, resource_id, outcome, trace_id, details)
                   SELECT subject.workspace_id, %s, 1, 'identity', subject.id::text, %s,
                          'avatar_inventory', %s, %s, %s, %s
                   FROM identity_subjects AS subject WHERE id=%s AND workspace_id=%s""",
                (audit_id, action, resource, "deny" if error else "allow", audit_id,
                 Jsonb(audit_details), actor_id, workspace_id),
            )
        if error is not None:
            raise error

    @staticmethod
    def _require_owner(db, workspace_id, program_id, actor_id, scope):
        actor = db.execute(
            """SELECT issuer, subject, expires_at FROM identity_subjects WHERE id=%s AND workspace_id=%s""",
            (actor_id, workspace_id),
        ).fetchone()
        if not actor or not db.execute(
            "SELECT id FROM public.p0_lock_identity(%s,%s,%s)",
            (actor["issuer"], actor["subject"], workspace_id),
        ).fetchone():
            raise AvatarDenied()
        # Grant writes serialize on the identity row locked by p0_lock_identity.
        grant = db.execute(
            """SELECT expires_at FROM permission_grants
               WHERE workspace_id=%s AND principal_type='identity' AND principal_id=%s
                 AND scope=%s AND effect='allow' AND constraints='{}'::jsonb
                 AND expires_at > clock_timestamp()""",
            (workspace_id, str(actor_id), scope),
        ).fetchone()
        owner = db.execute(
            "SELECT expires_at FROM public.avatar_lock_program_owner(%s,%s,%s)",
            (workspace_id, program_id, actor_id),
        ).fetchone()
        if not grant or not owner:
            raise AvatarDenied()
        return min(owner["expires_at"], grant["expires_at"])

    @staticmethod
    def _lock_entry(db, scope, *, changing=False):
        lock = sql.SQL("FOR UPDATE") if changing else sql.SQL("FOR SHARE")
        if not db.execute(
            sql.SQL("SELECT 1 FROM avatar_inventory_entries WHERE {} {}").format(_SCOPE, lock), scope,
        ).fetchone():
            raise AvatarDenied()

    @staticmethod
    def _find_revision(db, scope, revision):
        query = sql.SQL("SELECT * FROM avatar_inventory_revisions WHERE {}").format(_SCOPE)
        if revision is None:
            row = db.execute(query + sql.SQL(" ORDER BY revision DESC LIMIT 1"), scope).fetchone()
        else:
            row = db.execute(query + sql.SQL(" AND revision=%s"), (*scope, _number(revision))).fetchone()
        if row is None:
            raise AvatarDenied()
        return row

    @staticmethod
    def _revoked_roles(db, scope):
        rows = db.execute(
            sql.SQL("SELECT role FROM avatar_inventory_revocations WHERE {} ORDER BY role").format(_SCOPE),
            scope,
        ).fetchall()
        return tuple(row["role"] for row in rows)

    def _append_revision(self, db, workspace_id, program_id, artifact_id, revision, actor_id, label, likeness, voice):
        if not _valid_text(label, 120) or not (likeness or voice):
            raise AvatarDenied("invalid_revision")
        scope = (workspace_id, program_id, artifact_id)
        revoked = self._revoked_roles(db, scope)
        slots: list[object] = []
        for role, source in (("likeness", likeness), ("voice", voice)):
            if source is None:
                slots.extend((None, None, None))
                continue
            if role in revoked or not isinstance(source, AvatarRoleAsset):
                raise AvatarDenied()
            asset_id, identity_id = _uuid(source.asset_id), _uuid(source.identity_id)
            asset = self._lock_asset(db, scope[:2], asset_id)
            self._require_eligible_asset(asset, role)
            self._lock_identity_consent(db, workspace_id, role, identity_id)
            slots.extend((asset_id, identity_id, asset["content_hash"]))
        row = db.execute(
            """INSERT INTO avatar_inventory_revisions
               (workspace_id, program_id, artifact_id, revision, label, created_by,
                likeness_asset_id, likeness_identity_id, likeness_hash, voice_asset_id, voice_identity_id, voice_hash)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (*scope, revision, label.strip(), actor_id, *slots),
        ).fetchone()
        return _revision(row, revoked)

    @staticmethod
    def _lock_asset(db, scope, asset_id):
        asset = db.execute(
            """SELECT storage_key, content_hash, media_type, byte_size, rights_status FROM assets
               WHERE workspace_id=%s AND content_program_id=%s AND id=%s FOR UPDATE""",
            (*scope, asset_id),
        ).fetchone()
        if asset is None:
            raise AvatarDenied()
        return asset

    @staticmethod
    def _require_eligible_asset(asset, role):
        category, delimiter, subtype = asset["media_type"].partition("/")
        valid_types = {"image", "video"} if role == "likeness" else {"audio"}
        if (
            asset["rights_status"] not in _ASSET_STATUSES
            or not _SHA256.fullmatch(asset["content_hash"])
            or asset["byte_size"] <= 0
            or not asset["storage_key"]
            or category not in valid_types
            or not delimiter
            or not subtype
        ):
            raise AvatarDenied("asset_ineligible")

    @staticmethod
    def _lock_identity_consent(db, workspace_id, role, identity_id):
        table = sql.Identifier(f"{role}_identities")
        consent = db.execute(
            sql.SQL("""
                SELECT consent.id, consent.status, consent.permitted_channels, consent.territories,
                       consent.commercial_use, consent.expires_at, consent.revoked_at
                FROM {} AS identity
                JOIN consent_records AS consent
                  ON consent.id=identity.consent_record_id AND consent.workspace_id=identity.workspace_id
                WHERE identity.workspace_id=%s AND identity.id=%s AND identity.status='active'
                FOR SHARE OF identity, consent
            """).format(table),
            (workspace_id, identity_id),
        ).fetchone()
        if consent is None:
            raise AvatarDenied()
        return consent

    def _authorize_consent(self, consent, role, channel, territory, commercial_use, now, expires_at):
        decision = self._rights.authorize(
            uses_real_likeness=role == "likeness", uses_voice_clone=role == "voice",
            consent=consent, channel=channel, territory=territory, commercial_use=commercial_use, now=now,
        )
        if not decision.allowed:
            raise AvatarDenied(decision.blocker_codes[0])
        return min(expires_at, consent["expires_at"], consent["revoked_at"] or expires_at)

    def _authorize_asset_rights(
        self, db, scope, asset_id, role, identity_id, channel, territory, commercial_use, now, expires_at,
    ):
        # The asset write lock serializes new policy links, licenses and restrictions against this read.
        links = db.execute(
            """SELECT consent_record_id, likeness_identity_id, voice_identity_id, asset_license_id,
                      usage_restriction_id, reference_asset_id
               FROM asset_rights_links WHERE asset_id=%s ORDER BY id FOR SHARE""",
            (asset_id,),
        ).fetchall()
        for link in links:
            for link_role in _ROLES:
                linked_identity = link[f"{link_role}_identity_id"]
                if linked_identity and (link_role != role or linked_identity != identity_id):
                    linked_consent = self._lock_identity_consent(db, scope[0], link_role, linked_identity)
                    expires_at = self._authorize_consent(
                        linked_consent, link_role, channel, territory, commercial_use, now, expires_at,
                    )
                    if link_role == role:
                        raise AvatarDenied("asset_identity_mismatch")
            if link["consent_record_id"]:
                consent = db.execute(
                    "SELECT * FROM consent_records WHERE id=%s AND workspace_id=%s FOR SHARE",
                    (link["consent_record_id"], scope[0]),
                ).fetchone()
                expires_at = self._authorize_consent(
                    consent, role, channel, territory, commercial_use, now, expires_at,
                )
            # Canonical links may carry rights attached to this asset only.
            for table, column in (("asset_licenses", "asset_license_id"), ("usage_restrictions", "usage_restriction_id")):
                if link[column] and not db.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE id=%s AND asset_id=%s FOR SHARE").format(sql.Identifier(table)),
                    (link[column], asset_id),
                ).fetchone():
                    raise AvatarDenied("asset_rights_mismatch")
            if link["reference_asset_id"]:
                # The protected slot cannot stand in for separately authorized personal source material.
                raise AvatarDenied("asset_reference_requires_authorization")
        licenses = db.execute(
            "SELECT * FROM asset_licenses WHERE asset_id=%s ORDER BY id FOR SHARE", (asset_id,),
        ).fetchall()
        for license_facts in licenses:
            terms = license_facts["terms"]
            if (
                license_facts["status"] != "active" or not isinstance(terms, Mapping)
                or commercial_use and not license_facts["commercial_use"]
                or not _allowed_scope(terms.get("permitted_channels"), channel)
                or not _allowed_scope(terms.get("territories"), territory)
            ):
                raise AvatarDenied("license_not_permitted")
            expires_at = min(expires_at, license_facts["expires_at"] or expires_at)
        restrictions = db.execute(
            "SELECT document FROM usage_restrictions WHERE asset_id=%s AND status='active' ORDER BY id FOR SHARE",
            (asset_id,),
        ).fetchall()
        for row in restrictions:
            document = row["document"]
            if (
                not isinstance(document, Mapping)
                or not _allowed_scope(document.get("prohibited_channels"), channel, prohibited=True)
                or not _allowed_scope(document.get("prohibited_territories"), territory, prohibited=True)
                or commercial_use and document.get("commercial_use_prohibited") is True
            ):
                raise AvatarDenied("usage_restricted")
        return expires_at


def _allowed_scope(value: object, actual: str, *, prohibited: bool = False) -> bool:
    if value is None or value == []:
        return True
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        return False
    return (actual in value) != prohibited


def _uuid(value) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise AvatarDenied() from exc


def _entry_scope(workspace_id, program_id, artifact_id):
    return _uuid(workspace_id), _uuid(program_id), _uuid(artifact_id)


def _number(value) -> int:
    if type(value) is not int or not 1 <= value <= 2147483647:
        raise AvatarDenied()
    return value


def _role(value) -> AvatarRole:
    if value == "likeness":
        return "likeness"
    if value == "voice":
        return "voice"
    raise AvatarDenied()


def _valid_text(value, limit: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and "\x00" not in value


def _revision(row: Mapping[str, Any], revoked_roles: tuple[AvatarRole, ...]) -> AvatarRevision:
    likeness = row["likeness_asset_id"]
    voice = row["voice_asset_id"]
    return AvatarRevision(
        str(row["artifact_id"]), row["revision"], row["label"],
        AvatarRoleAsset(str(likeness), str(row["likeness_identity_id"])) if likeness else None,
        AvatarRoleAsset(str(voice), str(row["voice_identity_id"])) if voice else None,
        revoked_roles,
    )
