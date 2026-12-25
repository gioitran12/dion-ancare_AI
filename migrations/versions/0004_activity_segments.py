from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.execute("""
        CREATE TABLE activity_segments (
            segment_id uuid PRIMARY KEY,
            camera_id text NOT NULL REFERENCES cameras,
            track_number integer NOT NULL,
            activity text NOT NULL CHECK (activity IN ('standing', 'walking', 'sitting', 'lying')),
            in_rest_zone boolean NOT NULL DEFAULT false,
            started_at timestamptz NOT NULL,
            ended_at timestamptz NOT NULL,
            duration_s double precision NOT NULL CHECK (duration_s >= 0),
            transition_from text CHECK (
                transition_from IS NULL OR transition_from IN ('standing', 'walking', 'sitting', 'lying')
            ),
            model_version text NOT NULL
        )
    """)
    op.execute("CREATE INDEX activity_camera_time ON activity_segments(camera_id, started_at DESC)")


def downgrade():
    op.drop_table("activity_segments")
