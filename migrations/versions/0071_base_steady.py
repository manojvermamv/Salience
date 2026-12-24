"""Add what goals need to go on by themselves: tries, a timetable, what was allowed ahead of time, and the record.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0071_base_steady"
down_revision = "0070_base_posts"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    # Why a cycle is held, and when it is looked at again by itself. A cycle that was held by older code has neither, and
    # waits for its owner.
    op.execute("""
        ALTER TABLE base_cycles
            ADD COLUMN hold_cause TEXT CHECK (hold_cause IN ('passing', 'needs_setup', 'needs_owner')),
            ADD COLUMN retry_at TIMESTAMPTZ
    """)
    op.execute("CREATE INDEX ix_base_cycles_retry ON base_cycles (retry_at) WHERE retry_at IS NOT NULL")
    op.execute("""
        ALTER TABLE base_goals
            ADD COLUMN next_start_at TIMESTAMPTZ,
            ADD COLUMN timetable_paused_reason TEXT,
            ADD COLUMN last_starts JSONB NOT NULL DEFAULT '[]'::jsonb,
            -- Rises whenever something changes that a yes to paying rests on: the settings, or what is allowed ahead.
            -- Answered requests keep the number they were given with, also when this column is removed and made again. So
            -- it begins at the time in millionths of a second, and none of them can match it.
            ADD COLUMN terms BIGINT NOT NULL DEFAULT (extract(epoch FROM clock_timestamp()) * 1000000)::bigint
    """)
    op.execute("""
        CREATE TABLE base_permissions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            gate TEXT NOT NULL CHECK (gate IN ('create', 'publish')),
            most_micros BIGINT NOT NULL CHECK (most_micros >= 0),
            uses INTEGER NOT NULL CHECK (uses >= 1),
            used INTEGER NOT NULL DEFAULT 0,
            until TIMESTAMPTZ NOT NULL,
            places TEXT[] NOT NULL,
            goal_sha256 TEXT NOT NULL,
            given_by TEXT NOT NULL,
            given_at TIMESTAMPTZ NOT NULL,
            taken_back_at TIMESTAMPTZ,
            CONSTRAINT ck_base_permissions_used CHECK (used BETWEEN 0 AND uses),
            -- 90 days in hours, because a day in a zone where the clocks change can be longer or shorter.
            CONSTRAINT ck_base_permissions_until
                CHECK (until > given_at AND until <= given_at + interval '2160 hours'),
            CONSTRAINT ck_base_permissions_places CHECK ((gate = 'publish') = (cardinality(places) > 0))
        )
    """)
    # One at a time for each goal and gate, also when two are given at the same moment.
    op.execute("""
        CREATE UNIQUE INDEX uq_base_permissions_standing ON base_permissions (goal_id, gate)
        WHERE taken_back_at IS NULL
    """)
    op.execute("CREATE INDEX ix_base_permissions_goal ON base_permissions (goal_id, given_at)")
    # A request is counted once, however often it comes. `used` is how many there are.
    op.execute("""
        CREATE TABLE base_permission_uses (
            permission_id UUID NOT NULL REFERENCES base_permissions(id) ON DELETE RESTRICT,
            request_id TEXT NOT NULL,
            used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (permission_id, request_id)
        )
    """)
    # `detail` is JSON and not JSONB, which writes some numbers in another way than they were hashed.
    op.execute("""
        CREATE TABLE base_record (
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            seq BIGINT NOT NULL CHECK (seq >= 1),
            at TIMESTAMPTZ NOT NULL,
            kind TEXT NOT NULL,
            who TEXT NOT NULL,
            says TEXT NOT NULL,
            detail JSON NOT NULL,
            before_sha256 TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            PRIMARY KEY (workspace_id, seq)
        )
    """)
    # The newest entry of each chain. Writers take turns on this row, and it shows when the end of a chain was removed.
    op.execute("""
        CREATE TABLE base_record_heads (
            workspace_id UUID PRIMARY KEY REFERENCES workspaces(id) ON DELETE RESTRICT,
            seq BIGINT NOT NULL,
            sha256 TEXT NOT NULL
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE base_record_heads")
    op.execute("DROP TABLE base_record")
    op.execute("DROP TABLE base_permission_uses")
    op.execute("DROP TABLE base_permissions")
    op.execute("ALTER TABLE base_goals DROP COLUMN terms, DROP COLUMN last_starts, DROP COLUMN timetable_paused_reason, DROP COLUMN next_start_at")
    op.execute("DROP INDEX ix_base_cycles_retry")
    op.execute("ALTER TABLE base_cycles DROP COLUMN retry_at, DROP COLUMN hold_cause")
