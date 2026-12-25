from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        ALTER TABLE cameras
            ADD COLUMN zones jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN immobility_seconds integer NOT NULL DEFAULT 30
                CHECK (immobility_seconds >= 5 AND immobility_seconds <= 3600)
    """)


def downgrade():
    op.execute("""
        ALTER TABLE cameras
            DROP COLUMN immobility_seconds,
            DROP COLUMN zones
    """)
