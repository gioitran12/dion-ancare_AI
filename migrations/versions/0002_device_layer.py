from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.execute("ALTER TABLE cameras ALTER COLUMN source_ref DROP NOT NULL")
    op.execute("""
        ALTER TABLE cameras
            ADD COLUMN device_mode text NOT NULL DEFAULT 'stream_pull'
                CHECK (device_mode IN ('stream_pull', 'edge_push')),
            ADD COLUMN protocol text,
            ADD COLUMN vendor text,
            ADD COLUMN display_name text
    """)


def downgrade():
    op.execute("""
        ALTER TABLE cameras
            DROP COLUMN display_name,
            DROP COLUMN vendor,
            DROP COLUMN protocol,
            DROP COLUMN device_mode
    """)
    op.execute("UPDATE cameras SET source_ref = '' WHERE source_ref IS NULL")
    op.execute("ALTER TABLE cameras ALTER COLUMN source_ref SET NOT NULL")
