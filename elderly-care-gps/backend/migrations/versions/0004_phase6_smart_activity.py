"""Phase 6: Smart Activity Monitoring tables (activity_sessions, saved_places, stay_points)."""
from alembic import op
import sqlalchemy as sa

revision = "0004_phase6_smart_activity"
down_revision = "0003_phase5_scenario_builder"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "activity_sessions" not in existing:
        op.create_table(
            "activity_sessions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("elderly_id", sa.String(120), nullable=True),
            sa.Column("device_id", sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("activity_type", sa.String(32), nullable=False, server_default="UNKNOWN"),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_ongoing", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("duration_sec", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("distance_m", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("average_speed_mps", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("data_quality_score", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("start_latitude", sa.Float(), nullable=True),
            sa.Column("start_longitude", sa.Float(), nullable=True),
            sa.Column("end_latitude", sa.Float(), nullable=True),
            sa.Column("end_longitude", sa.Float(), nullable=True),
            sa.Column("sample_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("data_source", sa.String(32), nullable=False, server_default="real"),
            sa.Column("last_event_id", sa.String(128), nullable=True),
            sa.Column("candidate_activity", sa.String(32), nullable=True),
            sa.Column("candidate_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("candidate_since", sa.DateTime(timezone=True), nullable=True),
            sa.Column("notes", sa.String(500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_act_sess_device_start", "activity_sessions", ["device_id", "started_at"])
        op.create_index("ix_act_sess_elderly_start", "activity_sessions", ["elderly_id", "started_at"])
        op.create_index("ix_act_sess_device_ongoing", "activity_sessions", ["device_id", "is_ongoing"])

    if "saved_places" not in existing:
        op.create_table(
            "saved_places",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("elderly_id", sa.String(120), nullable=True),
            sa.Column("device_id", sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("location_type", sa.String(32), nullable=False, server_default="CUSTOM"),
            sa.Column("latitude", sa.Float(), nullable=False),
            sa.Column("longitude", sa.Float(), nullable=False),
            sa.Column("radius_m", sa.Float(), nullable=False, server_default="50.0"),
            sa.Column("notes", sa.String(500), nullable=True),
            sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_saved_place_device", "saved_places", ["device_id"])
        op.create_index("ix_saved_place_elderly", "saved_places", ["elderly_id"])

    if "stay_points" not in existing:
        op.create_table(
            "stay_points",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("elderly_id", sa.String(120), nullable=True),
            sa.Column("device_id", sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
            sa.Column("latitude", sa.Float(), nullable=False),
            sa.Column("longitude", sa.Float(), nullable=False),
            sa.Column("radius_m", sa.Float(), nullable=False, server_default="40.0"),
            sa.Column("arrival_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("departure_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_ongoing", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("duration_sec", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("observed_duration_sec", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("signal_gap_sec", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("location_name", sa.String(160), nullable=True),
            sa.Column("location_type", sa.String(32), nullable=False, server_default="UNKNOWN"),
            sa.Column("geofence_id", sa.String(36), sa.ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True),
            sa.Column("saved_place_id", sa.String(36), sa.ForeignKey("saved_places.id", ondelete="SET NULL"), nullable=True),
            sa.Column("data_quality_score", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("sample_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("data_source", sa.String(32), nullable=False, server_default="real"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_stay_device_arrival", "stay_points", ["device_id", "arrival_time"])
        op.create_index("ix_stay_elderly_arrival", "stay_points", ["elderly_id", "arrival_time"])
        op.create_index("ix_stay_device_ongoing", "stay_points", ["device_id", "is_ongoing"])


def downgrade() -> None:
    op.drop_table("stay_points")
    op.drop_table("saved_places")
    op.drop_table("activity_sessions")
