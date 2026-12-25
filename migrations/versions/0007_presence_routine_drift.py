from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade():
    op.execute("""
        ALTER TABLE subjects
        ADD COLUMN presence_state text NOT NULL DEFAULT 'unknown'
            CHECK (presence_state IN ('at_home', 'just_arrived', 'away', 'unknown')),
        ADD COLUMN presence_source text NULL,
        ADD COLUMN presence_confidence double precision NULL,
        ADD COLUMN presence_updated_at timestamptz NULL,
        ADD COLUMN presence_expires_at timestamptz NULL
    """)
    op.execute("ALTER TABLE events ALTER COLUMN camera_id DROP NOT NULL")
    op.execute("""
        CREATE TABLE subject_daily_profiles (
            subject_id uuid NOT NULL REFERENCES subjects(subject_id) ON DELETE CASCADE,
            day date NOT NULL,
            tz_offset_minutes integer NOT NULL DEFAULT 420,
            active_s double precision NOT NULL DEFAULT 0,
            walking_s double precision NOT NULL DEFAULT 0,
            standing_s double precision NOT NULL DEFAULT 0,
            sitting_s double precision NOT NULL DEFAULT 0,
            bending_s double precision NOT NULL DEFAULT 0,
            resting_s double precision NOT NULL DEFAULT 0,
            floor_lying_s double precision NOT NULL DEFAULT 0,
            observed_s double precision NOT NULL DEFAULT 0,
            first_active_minute integer NULL,
            last_active_minute integer NULL,
            sit_to_stand_count integer NOT NULL DEFAULT 0,
            fall_events integer NOT NULL DEFAULT 0,
            immobility_events integer NOT NULL DEFAULT 0,
            hourly_active_s jsonb NOT NULL DEFAULT '[]'::jsonb,
            hourly_sedentary_s jsonb NOT NULL DEFAULT '[]'::jsonb,
            computed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (subject_id, day)
        )
    """)
    op.execute("CREATE INDEX subject_daily_profiles_day_idx ON subject_daily_profiles(day DESC)")
    op.execute("""
        CREATE TABLE behavior_drift_alerts (
            drift_id uuid PRIMARY KEY,
            subject_id uuid NOT NULL REFERENCES subjects(subject_id) ON DELETE CASCADE,
            day date NOT NULL,
            metric text NOT NULL,
            severity text NOT NULL CHECK (severity IN ('info', 'warning', 'high')),
            title text NOT NULL,
            summary text NOT NULL,
            baseline_value double precision NULL,
            observed_value double precision NULL,
            delta_pct double precision NULL,
            evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
            event_id uuid NULL REFERENCES events(event_id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (subject_id, day, metric)
        )
    """)
    op.execute("CREATE INDEX behavior_drift_subject_day_idx ON behavior_drift_alerts(subject_id, day DESC)")


def downgrade():
    op.execute("DROP INDEX IF EXISTS behavior_drift_subject_day_idx")
    op.drop_table("behavior_drift_alerts")
    op.execute("DROP INDEX IF EXISTS subject_daily_profiles_day_idx")
    op.drop_table("subject_daily_profiles")
    op.execute("DELETE FROM events WHERE camera_id IS NULL")
    op.execute("ALTER TABLE events ALTER COLUMN camera_id SET NOT NULL")
    op.execute("""
        ALTER TABLE subjects
        DROP COLUMN IF EXISTS presence_expires_at,
        DROP COLUMN IF EXISTS presence_updated_at,
        DROP COLUMN IF EXISTS presence_confidence,
        DROP COLUMN IF EXISTS presence_source,
        DROP COLUMN IF EXISTS presence_state
    """)
