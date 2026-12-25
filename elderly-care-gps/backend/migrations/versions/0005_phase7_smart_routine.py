"""Phase 7 Smart Routine & Location Intelligence tables.

Revision ID: 0005_phase7_smart_routine
Revises: 0004_phase6_smart_activity
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa


revision = "0005_phase7_smart_routine"
down_revision = "0004_phase6_smart_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "routine_profiles",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("elderly_id", sa.String(length=120), nullable=True),
        sa.Column("device_id", sa.String(length=36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="COLLECTING"),
        sa.Column("days_with_data", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valid_trips_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valid_visits_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gps_completeness_ratio", sa.Float(), nullable=False, server_default="0"),
        sa.Column("schedule_stability_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("avg_daily_distance_m", sa.Float(), nullable=False, server_default="0"),
        sa.Column("typical_home_exit_min", sa.Integer(), nullable=True),
        sa.Column("typical_home_exit_std_min", sa.Float(), nullable=True),
        sa.Column("typical_home_return_min", sa.Integer(), nullable=True),
        sa.Column("typical_home_return_std_min", sa.Float(), nullable=True),
        sa.Column("typical_walking_hours_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("min_days_learning", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("min_days_active", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("stability_window_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("last_learned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_routine_profile_device", "routine_profiles", ["device_id"])
    op.create_index("ix_routine_profile_elderly", "routine_profiles", ["elderly_id"])

    op.create_table(
        "routine_patterns",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("start_minute", sa.Integer(), nullable=False),
        sa.Column("end_minute", sa.Integer(), nullable=False),
        sa.Column("pattern_type", sa.String(length=32), nullable=False),
        sa.Column("familiar_place_id", sa.String(length=36), nullable=True),
        sa.Column("label_vi", sa.String(length=160), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("avg_duration_min", sa.Float(), nullable=False, server_default="0"),
        sa.Column("stability_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_routine_pattern_profile_day", "routine_patterns", ["profile_id", "weekday"])

    op.create_table(
        "familiar_places",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("elderly_id", sa.String(length=120), nullable=True),
        sa.Column("device_id", sa.String(length=36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="UNKNOWN"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="NEW_PLACE"),
        sa.Column("center_latitude", sa.Float(), nullable=False),
        sa.Column("center_longitude", sa.Float(), nullable=False),
        sa.Column("radius_m", sa.Float(), nullable=False, server_default="55"),
        sa.Column("visit_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("distinct_days_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("avg_duration_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("typical_arrival_min", sa.Integer(), nullable=True),
        sa.Column("typical_arrival_std_min", sa.Float(), nullable=True),
        sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0.2"),
        sa.Column("geofence_id", sa.String(length=36), sa.ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True),
        sa.Column("saved_place_id", sa.String(length=36), sa.ForeignKey("saved_places.id", ondelete="SET NULL"), nullable=True),
        sa.Column("osm_label", sa.String(length=160), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_familiar_place_profile_status", "familiar_places", ["profile_id", "status"])
    op.create_index("ix_familiar_place_device", "familiar_places", ["device_id"])

    op.create_table(
        "place_visits",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("familiar_place_id", sa.String(length=36), sa.ForeignKey("familiar_places.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stay_point_id", sa.String(length=36), sa.ForeignKey("stay_points.id", ondelete="SET NULL"), nullable=True, unique=True),
        sa.Column("device_id", sa.String(length=36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("arrival_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("departure_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("observed_duration_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("signal_gap_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("data_quality_score", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_place_visit_place_arrival", "place_visits", ["familiar_place_id", "arrival_time"])
    op.create_index("ix_place_visit_profile_arrival", "place_visits", ["profile_id", "arrival_time"])

    op.create_table(
        "familiar_routes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("elderly_id", sa.String(length=120), nullable=True),
        sa.Column("device_id", sa.String(length=36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("origin_place_id", sa.String(length=36), sa.ForeignKey("familiar_places.id", ondelete="SET NULL"), nullable=True),
        sa.Column("destination_place_id", sa.String(length=36), sa.ForeignKey("familiar_places.id", ondelete="SET NULL"), nullable=True),
        sa.Column("origin_name", sa.String(length=120), nullable=False, server_default="Điểm đi"),
        sa.Column("destination_name", sa.String(length=120), nullable=False, server_default="Điểm đến"),
        sa.Column("polyline_json", sa.Text(), nullable=False),
        sa.Column("corridor_width_m", sa.Float(), nullable=False, server_default="65"),
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("distinct_days_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("avg_distance_m", sa.Float(), nullable=False, server_default="0"),
        sa.Column("avg_duration_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("typical_start_min", sa.Integer(), nullable=True),
        sa.Column("is_alternative", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_familiar", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_familiar_route_profile", "familiar_routes", ["profile_id"])

    op.create_table(
        "routine_anomalies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("dedup_key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("elderly_id", sa.String(length=120), nullable=True),
        sa.Column("device_id", sa.String(length=36), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("anomaly_type", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="INFO"),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("alert_triggered", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("alert_id", sa.String(length=36), sa.ForeignKey("alerts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("familiar_place_id", sa.String(length=36), sa.ForeignKey("familiar_places.id", ondelete="SET NULL"), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("accuracy_m", sa.Float(), nullable=True),
        sa.Column("title_vi", sa.String(length=200), nullable=False),
        sa.Column("explanation_vi", sa.Text(), nullable=False),
        sa.Column("signals_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="OPEN"),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_routine_anomaly_profile_detected", "routine_anomalies", ["profile_id", "detected_at"])

    op.create_table(
        "routine_alert_settings",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("routine_profiles.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("new_place_long_stay_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("route_deviation_distance_m", sa.Float(), nullable=False, server_default="180"),
        sa.Column("route_deviation_min_samples", sa.Integer(), nullable=False, server_default="4"),
        sa.Column("late_return_grace_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("familiar_min_visits", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("familiar_min_days", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("min_anomaly_score_to_alert", sa.Integer(), nullable=False, server_default="65"),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("max_accuracy_m", sa.Float(), nullable=False, server_default="50"),
        sa.Column("alert_unusual_long_stay", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("alert_routine_deviation", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("alert_route_deviation", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("alert_unusual_return", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "anomaly_feedback",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("anomaly_id", sa.String(length=36), sa.ForeignKey("routine_anomalies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_anomaly_feedback_anomaly", "anomaly_feedback", ["anomaly_id"])


def downgrade() -> None:
    op.drop_table("anomaly_feedback")
    op.drop_table("routine_alert_settings")
    op.drop_table("routine_anomalies")
    op.drop_table("familiar_routes")
    op.drop_table("place_visits")
    op.drop_table("familiar_places")
    op.drop_table("routine_patterns")
    op.drop_table("routine_profiles")
