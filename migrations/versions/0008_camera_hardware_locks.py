from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade():
    op.get_bind().exec_driver_sql("""
        ALTER TABLE cameras
        ADD COLUMN hardware_locks jsonb NOT NULL
        DEFAULT '{"audio": false, "light": false, "strobe": false, "siren": true, "auto_on_fall": false}'::jsonb
    """)


def downgrade():
    op.get_bind().exec_driver_sql("ALTER TABLE cameras DROP COLUMN IF EXISTS hardware_locks")
