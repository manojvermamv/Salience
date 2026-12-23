"""Add the studio's tables: videos, their changes, takes and finished files, and which tools are resting.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0069_base_studio"
down_revision = "0068_base_safety"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    op.execute("""
        CREATE TABLE base_productions (
            id UUID PRIMARY KEY,
            workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            content_program_id UUID NOT NULL REFERENCES content_programs(id) ON DELETE RESTRICT,
            cycle_id UUID REFERENCES base_cycles(id) ON DELETE RESTRICT,
            budget_id UUID REFERENCES budgets(id) ON DELETE RESTRICT,
            document JSONB NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            doing TEXT NOT NULL DEFAULT '',
            progress_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("CREATE INDEX ix_base_productions_cycle ON base_productions (cycle_id)")
    op.execute("""
        CREATE TABLE base_production_changes (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            production_id UUID NOT NULL REFERENCES base_productions(id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL,
            document JSONB NOT NULL,
            changed_by TEXT NOT NULL,
            changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_base_production_changes_revision UNIQUE (production_id, revision)
        )
    """)
    op.execute("""
        CREATE FUNCTION base_production_changes_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'base_production_changes is append-only';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_base_production_changes_append_only
        BEFORE UPDATE OR DELETE ON base_production_changes
        FOR EACH ROW EXECUTE FUNCTION base_production_changes_append_only()
    """)
    # run_job_id names a row of the canonical jobs table. It has no foreign key, since a base table may not depend on
    # that table.
    op.execute("""
        CREATE TABLE base_takes (
            id UUID PRIMARY KEY,
            production_id UUID NOT NULL REFERENCES base_productions(id) ON DELETE RESTRICT,
            part TEXT NOT NULL,
            recipe TEXT NOT NULL CHECK (recipe ~ '^[0-9a-f]{64}$'),
            try_number INTEGER NOT NULL CHECK (try_number >= 1),
            state TEXT NOT NULL CHECK (
                state IN ('starting', 'working', 'ready', 'refused', 'failed', 'cancelled', 'unknown')
            ),
            job_id TEXT,
            run_job_id UUID,
            budget_id UUID REFERENCES budgets(id) ON DELETE RESTRICT,
            price_micros BIGINT NOT NULL CHECK (price_micros >= 0),
            charged_micros BIGINT CHECK (charged_micros >= 0),
            charge_is_estimate BOOLEAN NOT NULL DEFAULT false,
            document JSONB NOT NULL,
            made_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_base_takes_try UNIQUE (production_id, part, recipe, try_number),
            CONSTRAINT ck_base_takes_working_has_a_job CHECK (state <> 'working' OR job_id IS NOT NULL),
            CONSTRAINT ck_base_takes_ended_is_settled CHECK (
                (state IN ('starting', 'working', 'unknown')) = (charged_micros IS NULL)
            )
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_base_takes_unfinished ON base_takes (production_id, part, recipe)
        WHERE state IN ('starting', 'working', 'unknown')
    """)
    op.execute("""
        CREATE TABLE base_renders (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            production_id UUID NOT NULL REFERENCES base_productions(id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL,
            file_sha256 TEXT NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
            document JSONB NOT NULL,
            made_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_base_renders_file UNIQUE (production_id, revision, file_sha256)
        )
    """)
    op.execute("""
        CREATE TABLE base_tool_rests (
            tool_id TEXT PRIMARY KEY,
            failures INTEGER NOT NULL DEFAULT 0 CHECK (failures >= 0),
            resting_until TIMESTAMPTZ,
            asked_until TIMESTAMPTZ
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE base_tool_rests")
    op.execute("DROP TABLE base_renders")
    op.execute("DROP TABLE base_takes")
    op.execute("DROP TRIGGER trg_base_production_changes_append_only ON base_production_changes")
    op.execute("DROP TABLE base_production_changes")
    op.execute("DROP FUNCTION base_production_changes_append_only()")
    op.execute("DROP TABLE base_productions")
