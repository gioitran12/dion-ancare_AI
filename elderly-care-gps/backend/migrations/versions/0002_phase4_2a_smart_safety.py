"""Phase 4.2A: Smart Safety Monitoring tables (absence_sessions, alerts, alert_recipients, push_subscriptions) and geofences HOME columns."""
from alembic import op
import sqlalchemy as sa

revision = "0002_phase4_2a_smart_safety"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "geofences" in existing_tables:
        gf_cols = {c["name"] for c in insp.get_columns("geofences")}
        if "is_primary_home" not in gf_cols:
            op.add_column("geofences", sa.Column("is_primary_home", sa.Boolean(), nullable=False, server_default=sa.false()))
        if "prolonged_absence_enabled" not in gf_cols:
            op.add_column("geofences", sa.Column("prolonged_absence_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        if "max_absence_minutes" not in gf_cols:
            op.add_column("geofences", sa.Column("max_absence_minutes", sa.Integer(), nullable=False, server_default="180"))
        if "signal_lost_alert_enabled" not in gf_cols:
            op.add_column("geofences", sa.Column("signal_lost_alert_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))

    if "absence_sessions" not in existing_tables:
        op.create_table(
            "absence_sessions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("elderly_id", sa.String(128), nullable=True),
            sa.Column("device_id", sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("home_geofence_id", sa.String(36), sa.ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True),
            sa.Column("trigger_event_id", sa.String(128), unique=True, nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
            sa.Column("last_valid_location_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("alert_created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("actual_absence_minutes", sa.Float(), nullable=True),
            sa.Column("notes", sa.String(512), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_absence_sessions_device_status", "absence_sessions", ["device_id", "status"])

    if "alerts" not in existing_tables:
        op.create_table(
            "alerts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("event_id", sa.String(160), unique=True, nullable=False),
            sa.Column("elderly_id", sa.String(128), nullable=True),
            sa.Column("device_id", sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("geofence_id", sa.String(36), sa.ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True),
            sa.Column("absence_session_id", sa.String(36), sa.ForeignKey("absence_sessions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("source_type", sa.String(32), nullable=False),
            sa.Column("alert_type", sa.String(40), nullable=False),
            sa.Column("severity", sa.String(16), nullable=False, server_default="INFO"),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("message", sa.String(1000), nullable=False),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("accuracy_m", sa.Float(), nullable=True),
            sa.Column("location_recorded_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(24), nullable=False, server_default="NEW"),
            sa.Column("created_by", sa.String(64), nullable=True),
            sa.Column("acknowledged_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolution_note", sa.String(1000), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_alerts_device_created", "alerts", ["device_id", "created_at"])

    if "alert_recipients" not in existing_tables:
        op.create_table(
            "alert_recipients",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("alert_id", sa.String(36), sa.ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("delivery_status", sa.String(32), nullable=False, server_default="IN_APP_ONLY"),
            sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_alert_recipients_user_alert", "alert_recipients", ["user_id", "alert_id"], unique=True)

    if "push_subscriptions" not in existing_tables:
        op.create_table(
            "push_subscriptions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("endpoint", sa.String(1024), unique=True, nullable=False),
            sa.Column("public_key", sa.String(256), nullable=False),
            sa.Column("auth_key", sa.String(128), nullable=False),
            sa.Column("user_agent", sa.String(255), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("last_status", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("push_subscriptions")
    op.drop_table("alert_recipients")
    op.drop_table("alerts")
    op.drop_table("absence_sessions")
