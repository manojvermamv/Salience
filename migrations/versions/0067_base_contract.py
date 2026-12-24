"""Add the base contract: goals, cycles, append-only events, members and notifications."""

from alembic import op


revision = "0067_base_contract"
down_revision = "0066_avatar_inventory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE base_goals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            spec JSONB NOT NULL,
            stopped BOOLEAN NOT NULL DEFAULT false,
            revision INTEGER NOT NULL DEFAULT 1
        )
    """)
    op.execute("CREATE INDEX ix_base_goals_workspace ON base_goals (workspace_id)")
    op.execute("""
        CREATE TABLE base_cycles (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            state TEXT NOT NULL,
            stage TEXT NOT NULL,
            data JSONB NOT NULL DEFAULT '{}'::jsonb,
            revision INTEGER NOT NULL DEFAULT 1,
            pending_approval_id UUID REFERENCES approval_requests(id) ON DELETE SET NULL
        )
    """)
    op.execute("CREATE INDEX ix_base_cycles_goal ON base_cycles (goal_id)")
    op.execute("CREATE INDEX ix_base_cycles_state ON base_cycles (state)")
    op.execute("""
        CREATE TABLE base_cycle_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            cycle_id UUID NOT NULL REFERENCES base_cycles(id) ON DELETE RESTRICT,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT uq_base_cycle_events_seq UNIQUE (cycle_id, seq)
        )
    """)
    op.execute("""
        CREATE FUNCTION base_cycle_events_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'base_cycle_events is append-only';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_base_cycle_events_append_only
        BEFORE UPDATE OR DELETE ON base_cycle_events
        FOR EACH ROW EXECUTE FUNCTION base_cycle_events_append_only()
    """)
    op.execute("""
        CREATE TABLE base_members (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            name TEXT NOT NULL,
            token_sha256 TEXT NOT NULL UNIQUE,
            CONSTRAINT uq_base_members_workspace_name UNIQUE (workspace_id, name)
        )
    """)
    op.execute("""
        CREATE TABLE base_notifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            cycle_id UUID REFERENCES base_cycles(id) ON DELETE RESTRICT,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb,
            delivered_at TIMESTAMPTZ,
            attempts INTEGER NOT NULL DEFAULT 0
        )
    """)
    op.execute(
        "CREATE INDEX ix_base_notifications_undelivered ON base_notifications (created_at) "
        "WHERE delivered_at IS NULL"
    )


def downgrade() -> None:
    # Older code does not know these requests, and nothing would come of an answer.
    op.execute("""
        UPDATE approval_requests
        SET status = 'cancelled', decided_by = 'system', decided_at = clock_timestamp(), updated_at = clock_timestamp(),
            decision_reason = 'The base was taken out of this database.'
        WHERE status = 'pending' AND request_context->>'schema_version' = 'salience.base-approval.v1'
    """)
    op.execute("DROP TABLE base_notifications")
    op.execute("DROP TABLE base_members")
    op.execute("DROP TRIGGER trg_base_cycle_events_append_only ON base_cycle_events")
    op.execute("DROP TABLE base_cycle_events")
    op.execute("DROP FUNCTION base_cycle_events_append_only()")
    op.execute("DROP TABLE base_cycles")
    op.execute("DROP TABLE base_goals")
