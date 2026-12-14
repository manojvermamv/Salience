"""Add trusted program ownership and immutable personal avatar evidence."""

from alembic import op


revision = "0066_avatar_inventory"
down_revision = "0065_p1_claimed_successor_send"
branch_labels = None
depends_on = None


_SCOPED_IDENTITIES = (
    ("content_programs", "workspace_id, id"),
    ("identity_subjects", "workspace_id, id"),
    ("assets", "workspace_id, content_program_id, id"),
    ("likeness_identities", "workspace_id, id"),
    ("voice_identities", "workspace_id, id"),
)
_APPEND_ONLY = (
    "avatar_inventory_entries",
    "avatar_inventory_revisions",
    "avatar_inventory_revocations",
)


def upgrade() -> None:
    for table, columns in _SCOPED_IDENTITIES:
        op.execute(f"CREATE UNIQUE INDEX uq_avatar_scope_{table} ON {table} ({columns})")
    op.execute("""
        CREATE TABLE avatar_program_owners (
            workspace_id UUID NOT NULL,
            program_id UUID NOT NULL PRIMARY KEY,
            actor_id UUID NOT NULL,
            active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY (workspace_id, program_id)
                REFERENCES content_programs(workspace_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, actor_id)
                REFERENCES identity_subjects(workspace_id, id) ON DELETE RESTRICT
        );

    """)
    op.execute("""
        CREATE FUNCTION public.avatar_lock_program_owner(
            expected_workspace UUID, expected_program UUID, expected_actor UUID
        ) RETURNS TABLE(expires_at TIMESTAMPTZ)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT actor.expires_at FROM public.avatar_program_owners AS owner
            JOIN public.content_programs AS program ON program.id=owner.program_id
            JOIN public.workspaces AS workspace ON workspace.id=owner.workspace_id
            JOIN public.identity_subjects AS actor ON actor.id=owner.actor_id
            WHERE owner.workspace_id=expected_workspace
              AND owner.program_id=expected_program AND owner.actor_id=expected_actor
              AND owner.active AND program.status='active' AND workspace.status='active'
              AND actor.enabled AND actor.expires_at > clock_timestamp()
            FOR SHARE OF owner, program, workspace
        $$;
    """)
    op.execute("REVOKE ALL ON FUNCTION public.avatar_lock_program_owner(uuid,uuid,uuid) FROM PUBLIC")
    op.execute("""
        CREATE TABLE avatar_inventory_entries (
            workspace_id UUID NOT NULL,
            program_id UUID NOT NULL,
            artifact_id UUID NOT NULL DEFAULT gen_random_uuid(),
            PRIMARY KEY (workspace_id, program_id, artifact_id),
            FOREIGN KEY (workspace_id, program_id)
                REFERENCES content_programs(workspace_id, id) ON DELETE RESTRICT
        );

    """)
    op.execute("""
        CREATE TABLE avatar_inventory_revisions (
            workspace_id UUID NOT NULL,
            program_id UUID NOT NULL,
            artifact_id UUID NOT NULL,
            revision INTEGER NOT NULL CHECK (revision > 0),
            label TEXT NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
            likeness_asset_id UUID,
            likeness_identity_id UUID,
            likeness_hash TEXT CHECK (likeness_hash ~ '^[0-9a-f]{64}$'),
            voice_asset_id UUID,
            voice_identity_id UUID,
            voice_hash TEXT CHECK (voice_hash ~ '^[0-9a-f]{64}$'),
            created_by UUID NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, program_id, artifact_id, revision),
            CHECK (num_nonnulls(likeness_asset_id, likeness_identity_id, likeness_hash) IN (0, 3)),
            CHECK (num_nonnulls(voice_asset_id, voice_identity_id, voice_hash) IN (0, 3)),
            CHECK (num_nonnulls(likeness_asset_id, voice_asset_id) > 0),
            FOREIGN KEY (workspace_id, program_id, artifact_id)
                REFERENCES avatar_inventory_entries ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, created_by)
                REFERENCES identity_subjects(workspace_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, program_id, likeness_asset_id)
                REFERENCES assets(workspace_id, content_program_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, program_id, voice_asset_id)
                REFERENCES assets(workspace_id, content_program_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, likeness_identity_id)
                REFERENCES likeness_identities(workspace_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, voice_identity_id)
                REFERENCES voice_identities(workspace_id, id) ON DELETE RESTRICT
        );

    """)
    op.execute("""
        CREATE TABLE avatar_inventory_revocations (
            workspace_id UUID NOT NULL,
            program_id UUID NOT NULL,
            artifact_id UUID NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('likeness', 'voice')),
            revision INTEGER NOT NULL,
            revoked_by UUID NOT NULL,
            revoked_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, program_id, artifact_id, role),
            FOREIGN KEY (workspace_id, program_id, artifact_id, revision)
                REFERENCES avatar_inventory_revisions ON DELETE RESTRICT,
            FOREIGN KEY (workspace_id, revoked_by)
                REFERENCES identity_subjects(workspace_id, id) ON DELETE RESTRICT
        );

    """)
    op.execute("""
        CREATE FUNCTION prevent_avatar_history_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'avatar inventory evidence is append-only';
        END;
        $$;

    """)
    op.execute("""
        CREATE TRIGGER avatar_audit_immutable BEFORE UPDATE OR DELETE ON audit_events
            FOR EACH ROW WHEN (OLD.resource_type = 'avatar_inventory')
            EXECUTE FUNCTION prevent_avatar_history_mutation();
    """)
    for table in _APPEND_ONLY:
        op.execute(f"""
            CREATE TRIGGER avatar_history_immutable BEFORE UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION prevent_avatar_history_mutation();
        """)
        op.execute(f"""
            CREATE TRIGGER avatar_history_no_truncate BEFORE TRUNCATE ON {table}
                FOR EACH STATEMENT EXECUTE FUNCTION prevent_avatar_history_mutation();
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE avatar_program_owners, avatar_inventory_entries, avatar_inventory_revisions,
            avatar_inventory_revocations, audit_events IN ACCESS EXCLUSIVE MODE;
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM avatar_program_owners)
                OR EXISTS (SELECT 1 FROM avatar_inventory_entries)
                OR EXISTS (SELECT 1 FROM audit_events WHERE resource_type = 'avatar_inventory')
            THEN
                RAISE EXCEPTION 'preserve populated avatar inventory and audit evidence';
            END IF;
        END $$;
    """)
    op.execute("DROP TRIGGER avatar_audit_immutable ON audit_events")
    op.execute("DROP FUNCTION public.avatar_lock_program_owner(uuid,uuid,uuid)")
    for table in (*reversed(_APPEND_ONLY), "avatar_program_owners"):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION prevent_avatar_history_mutation()")
    for table, _ in _SCOPED_IDENTITIES:
        op.execute(f"DROP INDEX uq_avatar_scope_{table}")
