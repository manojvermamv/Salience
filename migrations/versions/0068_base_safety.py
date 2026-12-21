"""Add base safety tables: append-only claim decisions and per-cycle budgets.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0068_base_safety"
down_revision = "0067_base_contract"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    op.execute("""
        CREATE TABLE base_claim_decisions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            approval_id UUID NOT NULL,
            claim_id UUID NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('rejected')),
            decided_by TEXT NOT NULL,
            reason TEXT NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_base_claim_decisions_claim UNIQUE (approval_id, claim_id)
        )
    """)
    op.execute("""
        CREATE FUNCTION base_claim_decisions_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'base_claim_decisions is append-only';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_base_claim_decisions_append_only
        BEFORE UPDATE OR DELETE ON base_claim_decisions
        FOR EACH ROW EXECUTE FUNCTION base_claim_decisions_append_only()
    """)
    op.execute("""
        CREATE TABLE base_cycle_budgets (
            cycle_id UUID PRIMARY KEY REFERENCES base_cycles(id) ON DELETE RESTRICT,
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            budget_id UUID NOT NULL REFERENCES budgets(id) ON DELETE RESTRICT,
            limit_micros BIGINT NOT NULL CHECK (limit_micros >= 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_base_cycle_budgets_goal ON base_cycle_budgets (goal_id)")


def downgrade() -> None:
    op.execute("DROP TABLE base_cycle_budgets")
    op.execute("DROP TRIGGER trg_base_claim_decisions_append_only ON base_claim_decisions")
    op.execute("DROP TABLE base_claim_decisions")
    op.execute("DROP FUNCTION base_claim_decisions_append_only()")
