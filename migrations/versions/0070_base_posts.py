"""Add the tables for posts: one row for each video and place, what their numbers were, and what was tried.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0070_base_posts"
down_revision = "0069_base_studio"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    op.execute("""
        CREATE TABLE base_posts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            cycle_id UUID NOT NULL REFERENCES base_cycles(id) ON DELETE RESTRICT,
            place_id TEXT NOT NULL,
            account TEXT NOT NULL,
            post_sha256 TEXT NOT NULL,
            video_sha256 TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE,
            post JSONB NOT NULL,
            state TEXT NOT NULL CHECK (state IN (
                'planned', 'sending', 'delivered', 'live', 'refused', 'unknown', 'removing', 'removed', 'cancelled'
            )),
            handle TEXT,
            address TEXT,
            who_can_see TEXT,
            reason TEXT,
            again TEXT,
            remark TEXT,
            told TEXT,
            planned_at TIMESTAMPTZ NOT NULL,
            send_at TIMESTAMPTZ,
            tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
            looks INTEGER NOT NULL DEFAULT 0 CHECK (looks >= 0),
            faults INTEGER NOT NULL DEFAULT 0 CHECK (faults >= 0),
            next_look_at TIMESTAMPTZ,
            loan BIGINT NOT NULL DEFAULT 0,
            taken_until TIMESTAMPTZ,
            under_way BOOLEAN NOT NULL DEFAULT false,
            key_since TIMESTAMPTZ,
            sent_at TIMESTAMPTZ,
            delivered_at TIMESTAMPTZ,
            not_yet_at TIMESTAMPTZ,
            live_at TIMESTAMPTZ,
            seq BIGINT GENERATED ALWAYS AS IDENTITY,
            notes JSONB NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT uq_base_posts_post UNIQUE (cycle_id, place_id, post_sha256)
        )
    """)
    # The promise of one post for each video and place, kept by the database itself.
    op.execute("""
        CREATE UNIQUE INDEX uq_base_posts_active ON base_posts (place_id, video_sha256)
        WHERE state IN ('sending', 'delivered', 'live', 'unknown', 'removing')
    """)
    op.execute("CREATE INDEX ix_base_posts_due ON base_posts (next_look_at) WHERE next_look_at IS NOT NULL")
    op.execute("CREATE INDEX ix_base_posts_sent ON base_posts (place_id, sent_at)")
    op.execute("CREATE INDEX ix_base_posts_goal ON base_posts (goal_id, seq)")
    # One row for each post and age. Until it was read it only holds the tries that failed.
    op.execute("""
        CREATE TABLE base_post_numbers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            post_id UUID NOT NULL REFERENCES base_posts(id) ON DELETE RESTRICT,
            age_hours INTEGER NOT NULL CHECK (age_hours > 0),
            read_at TIMESTAMPTZ,
            numbers JSONB,
            failures INTEGER NOT NULL DEFAULT 0 CHECK (failures >= 0),
            last_failed_at TIMESTAMPTZ,
            CONSTRAINT uq_base_post_numbers_age UNIQUE (post_id, age_hours),
            CONSTRAINT ck_base_post_numbers_read CHECK ((read_at IS NULL) = (numbers IS NULL)),
            CONSTRAINT ck_base_post_numbers_failed CHECK ((failures = 0) = (last_failed_at IS NULL))
        )
    """)
    # `opening` is empty when none was tried, and `pace` when the goal fixed it. `post_id` is the post whose numbers decide, and is empty while there is
    # none, or when the video turned out other than was chosen.
    op.execute("""
        CREATE TABLE base_choices (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
            cycle_id UUID NOT NULL UNIQUE REFERENCES base_cycles(id) ON DELETE RESTRICT,
            number INTEGER NOT NULL CHECK (number >= 1),
            opening TEXT CHECK (opening IN ('question', 'fact', 'scene')),
            pace TEXT CHECK (pace IN ('calm', 'steady', 'brisk')),
            why TEXT NOT NULL,
            made_at TIMESTAMPTZ NOT NULL,
            post_id UUID UNIQUE REFERENCES base_posts(id) ON DELETE RESTRICT,
            standing DOUBLE PRECISION,
            standing_at TIMESTAMPTZ,
            CONSTRAINT uq_base_choices_number UNIQUE (goal_id, number),
            CONSTRAINT ck_base_choices_standing CHECK ((standing IS NULL) = (standing_at IS NULL))
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE base_choices")
    op.execute("DROP TABLE base_post_numbers")
    op.execute("DROP TABLE base_posts")
