"""Try notifications again for days, and say what a reviewer's yes counts for.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0072_base_delivery"
down_revision = "0071_base_steady"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    # NULL once a notification was delivered or given up. Older code gave up after five tries.
    op.execute("ALTER TABLE base_notifications ADD COLUMN next_try_at TIMESTAMPTZ DEFAULT clock_timestamp()")
    op.execute("UPDATE base_notifications SET next_try_at = NULL WHERE delivered_at IS NOT NULL OR attempts >= 5")
    # Whoever was invited before keeps what they could do. Whoever is invited from now on is told what they may do.
    op.execute("""
        ALTER TABLE base_members
            ADD COLUMN may_spend BOOLEAN NOT NULL DEFAULT true,
            ADD COLUMN may_publish BOOLEAN NOT NULL DEFAULT true
    """)
    op.execute("""
        ALTER TABLE base_members
            ALTER COLUMN may_spend SET DEFAULT false,
            ALTER COLUMN may_publish SET DEFAULT false
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE base_members DROP COLUMN may_publish, DROP COLUMN may_spend")
    op.execute("ALTER TABLE base_notifications DROP COLUMN next_try_at")
