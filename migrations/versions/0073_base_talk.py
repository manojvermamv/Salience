"""Add what people write under posts, what is answered, and ideas; and let replies be allowed ahead of time.

Base-only: it touches only base_* tables, so rollback verifier v14 stays the last.
"""

from alembic import op


revision = "0073_base_talk"
down_revision = "0072_base_delivery"
branch_labels = None
depends_on = None
base_only = True


def upgrade() -> None:
    op.execute("""
        CREATE TABLE base_comments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            post_id UUID NOT NULL REFERENCES base_posts(id) ON DELETE RESTRICT,
            comment_id TEXT NOT NULL,
            comment JSONB NOT NULL,
            seen_at TIMESTAMPTZ NOT NULL,
            set_aside_by TEXT,
            CONSTRAINT uq_base_comments_comment UNIQUE (post_id, comment_id)
        )
    """)
    # When the comments of a post are read next, and why the last time did not work.
    op.execute("""
        CREATE TABLE base_comment_reads (
            post_id UUID PRIMARY KEY REFERENCES base_posts(id) ON DELETE RESTRICT,
            next_at TIMESTAMPTZ NOT NULL,
            trouble TEXT
        )
    """)
    op.execute("""
        CREATE TABLE base_replies (
            id UUID PRIMARY KEY,
            heard_id UUID NOT NULL REFERENCES base_comments(id) ON DELETE RESTRICT,
            post_id UUID NOT NULL REFERENCES base_posts(id) ON DELETE RESTRICT,
            text TEXT NOT NULL,
            written_by TEXT NOT NULL,
            state TEXT NOT NULL CHECK (
                state IN ('proposed', 'approved', 'sending', 'sent', 'unknown', 'refused', 'dropped')
            ),
            made_at TIMESTAMPTZ NOT NULL,
            yes_by TEXT,
            by_permission BOOLEAN NOT NULL DEFAULT false,
            reason TEXT,
            tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
            next_try_at TIMESTAMPTZ,
            sent_at TIMESTAMPTZ,
            comment_id TEXT,
            CONSTRAINT ck_base_replies_have_a_yes CHECK (
                state NOT IN ('approved', 'sending', 'sent', 'unknown') OR yes_by IS NOT NULL
            )
        )
    """)
    # One reply at a time for each comment, kept by the database itself.
    op.execute("""
        CREATE UNIQUE INDEX uq_base_replies_open ON base_replies (heard_id)
        WHERE state IN ('proposed', 'approved', 'sending', 'unknown')
    """)
    op.execute("CREATE INDEX ix_base_replies_post ON base_replies (post_id)")
    op.execute("""
        CREATE TABLE base_ideas (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            text TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            heard_id UUID REFERENCES base_comments(id) ON DELETE RESTRICT,
            added_by TEXT NOT NULL,
            added_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'being_made', 'used', 'dropped')),
            cycle_id UUID REFERENCES base_cycles(id) ON DELETE RESTRICT,
            CONSTRAINT ck_base_ideas_used CHECK ((state = 'used') = (cycle_id IS NOT NULL))
        )
    """)
    # Whether the owner gave a planned post its time in person.
    op.execute("ALTER TABLE base_posts ADD COLUMN moved BOOLEAN NOT NULL DEFAULT false")
    op.execute("""
        ALTER TABLE base_permissions
            DROP CONSTRAINT base_permissions_gate_check, DROP CONSTRAINT ck_base_permissions_places
    """)
    op.execute("""
        ALTER TABLE base_permissions
            ADD CONSTRAINT base_permissions_gate_check CHECK (gate IN ('create', 'publish', 'reply')),
            ADD CONSTRAINT ck_base_permissions_places CHECK ((gate = 'create') = (cardinality(places) = 0))
    """)


def downgrade() -> None:
    op.execute("DELETE FROM base_permission_uses u USING base_permissions p WHERE p.id = u.permission_id AND p.gate = 'reply'")
    op.execute("DELETE FROM base_permissions WHERE gate = 'reply'")
    op.execute("""
        ALTER TABLE base_permissions
            DROP CONSTRAINT base_permissions_gate_check, DROP CONSTRAINT ck_base_permissions_places
    """)
    op.execute("""
        ALTER TABLE base_permissions
            ADD CONSTRAINT base_permissions_gate_check CHECK (gate IN ('create', 'publish')),
            ADD CONSTRAINT ck_base_permissions_places CHECK ((gate = 'publish') = (cardinality(places) > 0))
    """)
    op.execute("ALTER TABLE base_posts DROP COLUMN moved")
    op.execute("DROP TABLE base_ideas")
    op.execute("DROP TABLE base_replies")
    op.execute("DROP TABLE base_comment_reads")
    op.execute("DROP TABLE base_comments")
