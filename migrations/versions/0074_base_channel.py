"""Let a goal choose its own topics: whose idea each is, and what was chosen for each cycle and how it did.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0074_base_channel"
down_revision = "0073_base_talk"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    # An idea with a goal is part of that channel's backlog. `seen` is how many publishers or people it came from.
    op.execute("""
        ALTER TABLE base_ideas
            ADD COLUMN goal_id UUID REFERENCES base_goals(id) ON DELETE RESTRICT,
            ADD COLUMN source TEXT NOT NULL DEFAULT 'person' CHECK (source IN ('person', 'news', 'question')),
            ADD COLUMN seen INTEGER NOT NULL DEFAULT 1 CHECK (seen >= 1),
            DROP CONSTRAINT base_ideas_state_check
    """)
    # `past` is news that nobody took up in time.
    op.execute("""
        ALTER TABLE base_ideas ADD CONSTRAINT base_ideas_state_check
            CHECK (state IN ('open', 'being_made', 'used', 'dropped', 'past'))
    """)
    op.execute("CREATE INDEX ix_base_ideas_goal ON base_ideas (goal_id, state) WHERE goal_id IS NOT NULL")
    op.execute("""
        CREATE TABLE base_plans (
            cycle_id UUID PRIMARY KEY REFERENCES base_cycles(id) ON DELETE RESTRICT,
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            number INTEGER NOT NULL CHECK (number >= 1),
            topics_before INTEGER NOT NULL DEFAULT 0 CHECK (topics_before >= 0),
            about TEXT NOT NULL,
            topic TEXT NOT NULL,
            is_owners BOOLEAN NOT NULL,
            idea_id UUID REFERENCES base_ideas(id) ON DELETE RESTRICT,
            form TEXT NOT NULL CHECK (form IN ('video', 'post', 'thread')),
            send_at TEXT,
            time_zone TEXT,
            why TEXT NOT NULL,
            made_at TIMESTAMPTZ NOT NULL,
            made TEXT CHECK (made IN ('video', 'post', 'thread')),
            on_time BOOLEAN NOT NULL DEFAULT true,
            post_id UUID REFERENCES base_posts(id) ON DELETE RESTRICT,
            standing DOUBLE PRECISION,
            standing_at TIMESTAMPTZ,
            CONSTRAINT uq_base_plans_number UNIQUE (goal_id, number),
            CONSTRAINT ck_base_plans_standing CHECK ((standing IS NULL) = (standing_at IS NULL))
        )
    """)
    op.execute("CREATE INDEX ix_base_plans_post ON base_plans (post_id) WHERE post_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP TABLE base_plans")
    op.execute("UPDATE base_ideas SET state = 'dropped' WHERE state = 'past'")
    op.execute("""
        ALTER TABLE base_ideas
            DROP CONSTRAINT base_ideas_state_check,
            ADD CONSTRAINT base_ideas_state_check CHECK (state IN ('open', 'being_made', 'used', 'dropped'))
    """)
    op.execute("ALTER TABLE base_ideas DROP COLUMN seen, DROP COLUMN source, DROP COLUMN goal_id")
