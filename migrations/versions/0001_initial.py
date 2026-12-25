from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
        CREATE TABLE cameras (
            camera_id text PRIMARY KEY, source_ref text NOT NULL,
            enabled boolean NOT NULL, version integer NOT NULL DEFAULT 1,
            status text NOT NULL DEFAULT 'offline', last_frame_at timestamptz,
            last_error text
        )
    """)
    op.execute("""
        CREATE TABLE events (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id uuid UNIQUE NOT NULL, camera_id text NOT NULL REFERENCES cameras,
            event_type text NOT NULL, occurred_at timestamptz NOT NULL,
            detected_at timestamptz NOT NULL, model_version text NOT NULL
        )
    """)
    op.execute("CREATE INDEX events_camera_seq ON events(camera_id, seq)")
    op.execute("""
        CREATE TABLE event_feedback (
            event_id uuid PRIMARY KEY REFERENCES events(event_id),
            verdict text NOT NULL CHECK (verdict IN ('confirmed','false_alarm','uncertain')),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE webhook_deliveries (
            event_id uuid PRIMARY KEY REFERENCES events(event_id),
            attempts integer NOT NULL DEFAULT 0, due_at timestamptz NOT NULL DEFAULT now(),
            sent_at timestamptz
        )
    """)
    op.execute("CREATE INDEX delivery_due ON webhook_deliveries(due_at) WHERE sent_at IS NULL")


def downgrade():
    for table in ("webhook_deliveries", "event_feedback", "events", "cameras"):
        op.drop_table(table)
