from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.execute("""
        CREATE TABLE subjects (
            subject_id uuid PRIMARY KEY,
            name text NOT NULL,
            role text NOT NULL DEFAULT 'monitored' CHECK (role IN ('monitored', 'caregiver')),
            color text NOT NULL DEFAULT '#fbbf24',
            active boolean NOT NULL DEFAULT true,
            avatar_jpg bytea NULL,
            daily_body_embedding jsonb NULL,
            daily_body_updated_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE subject_face_samples (
            sample_id uuid PRIMARY KEY,
            subject_id uuid NOT NULL REFERENCES subjects(subject_id) ON DELETE CASCADE,
            embedding jsonb NULL,
            image_jpg bytea NULL,
            source text NOT NULL DEFAULT 'webcam' CHECK (source IN ('webcam', 'upload', 'camera', 'api')),
            quality_score double precision NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX subject_face_samples_subject_idx ON subject_face_samples(subject_id, created_at DESC)")
    op.execute("ALTER TABLE activity_segments ADD COLUMN subject_id uuid REFERENCES subjects(subject_id) ON DELETE SET NULL")
    op.execute("CREATE INDEX activity_subject_time ON activity_segments(subject_id, started_at DESC) WHERE subject_id IS NOT NULL")
    op.execute("ALTER TABLE events ADD COLUMN subject_id uuid REFERENCES subjects(subject_id) ON DELETE SET NULL")
    op.execute("ALTER TABLE events ADD COLUMN subject_name text NULL")
    op.execute("ALTER TABLE cameras ADD COLUMN primary_subject_id uuid REFERENCES subjects(subject_id) ON DELETE SET NULL")
    op.execute("ALTER TABLE cameras ADD COLUMN single_resident_fallback boolean NOT NULL DEFAULT false")


def downgrade():
    op.execute("ALTER TABLE cameras DROP COLUMN IF EXISTS single_resident_fallback")
    op.execute("ALTER TABLE cameras DROP COLUMN IF EXISTS primary_subject_id")
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS subject_name")
    op.execute("ALTER TABLE events DROP COLUMN IF EXISTS subject_id")
    op.execute("DROP INDEX IF EXISTS activity_subject_time")
    op.execute("ALTER TABLE activity_segments DROP COLUMN IF EXISTS subject_id")
    op.execute("DROP INDEX IF EXISTS subject_face_samples_subject_idx")
    op.drop_table("subject_face_samples")
    op.drop_table("subjects")
