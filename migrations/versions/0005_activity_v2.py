from alembic import op

revision = "0005"
down_revision = "0004"

ACTIVITIES_V2 = "('standing', 'walking', 'sitting', 'bending', 'lying', 'resting')"
ACTIVITIES_V1 = "('standing', 'walking', 'sitting', 'lying')"


def upgrade():
    op.execute("ALTER TABLE activity_segments DROP CONSTRAINT IF EXISTS activity_segments_activity_check")
    op.execute("ALTER TABLE activity_segments DROP CONSTRAINT IF EXISTS activity_segments_transition_from_check")
    op.execute(f"ALTER TABLE activity_segments ADD CONSTRAINT activity_segments_activity_check CHECK (activity IN {ACTIVITIES_V2})")
    op.execute(
        f"ALTER TABLE activity_segments ADD CONSTRAINT activity_segments_transition_from_check "
        f"CHECK (transition_from IS NULL OR transition_from IN {ACTIVITIES_V2})"
    )


def downgrade():
    op.execute("UPDATE activity_segments SET activity='lying' WHERE activity='resting'")
    op.execute("UPDATE activity_segments SET activity='sitting' WHERE activity='bending'")
    op.execute("UPDATE activity_segments SET transition_from='lying' WHERE transition_from='resting'")
    op.execute("UPDATE activity_segments SET transition_from='sitting' WHERE transition_from='bending'")
    op.execute("ALTER TABLE activity_segments DROP CONSTRAINT IF EXISTS activity_segments_activity_check")
    op.execute("ALTER TABLE activity_segments DROP CONSTRAINT IF EXISTS activity_segments_transition_from_check")
    op.execute(f"ALTER TABLE activity_segments ADD CONSTRAINT activity_segments_activity_check CHECK (activity IN {ACTIVITIES_V1})")
    op.execute(
        f"ALTER TABLE activity_segments ADD CONSTRAINT activity_segments_transition_from_check "
        f"CHECK (transition_from IS NULL OR transition_from IN {ACTIVITIES_V1})"
    )
