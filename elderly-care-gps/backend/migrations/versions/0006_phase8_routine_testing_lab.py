"""Phase 8 Routine Testing Lab isolated tables.

Revision ID: 0006_phase8_routine_testing_lab
Revises: 0005_phase7_smart_routine
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa


revision = "0006_phase8_routine_testing_lab"
down_revision = "0005_phase7_smart_routine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "simulation_profiles",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("code", sa.String(length=48), nullable=False, unique=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("region", sa.String(length=120), nullable=False, server_default="Hà Nội"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("home_latitude", sa.Float(), nullable=False),
        sa.Column("home_longitude", sa.Float(), nullable=False),
        sa.Column("home_radius_m", sa.Float(), nullable=False, server_default="80"),
        sa.Column("avg_walking_speed_kmh", sa.Float(), nullable=False, server_default="3.8"),
        sa.Column("typical_exit_min", sa.Integer(), nullable=False, server_default="390"),
        sa.Column("typical_return_min", sa.Integer(), nullable=False, server_default="630"),
        sa.Column("schedule_stability", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column("active_weekdays_json", sa.Text(), nullable=False, server_default="[0,1,2,3,4,5,6]"),
        sa.Column("places_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_by_user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "simulation_schedules",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("simulation_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("creation_mode", sa.String(length=24), nullable=False, server_default="AUTO"),
        sa.Column("total_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("start_date_vn", sa.String(length=16), nullable=False, server_default="2026-11-01"),
        sa.Column("seed", sa.Integer(), nullable=False, server_default="42"),
        sa.Column("train_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("val_days", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("test_days", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("noise_config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sim_schedule_profile", "simulation_schedules", ["profile_id"])

    op.create_table(
        "simulation_days",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("schedule_id", sa.String(length=36), sa.ForeignKey("simulation_schedules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_index", sa.Integer(), nullable=False),
        sa.Column("virtual_date_vn", sa.String(length=16), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("split_role", sa.String(length=16), nullable=False, server_default="TRAIN"),
        sa.Column("is_rest_day", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("activities_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("anomalies_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sim_day_schedule_idx", "simulation_days", ["schedule_id", "day_index"], unique=True)

    op.create_table(
        "simulation_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("profile_id", sa.String(length=36), sa.ForeignKey("simulation_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("schedule_id", sa.String(length=36), sa.ForeignKey("simulation_schedules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False, server_default="42"),
        sa.Column("speed_multiplier", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="COMPLETED"),
        sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("current_day_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_gt_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_raw_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("runtime_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("noise_config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("learned_routine_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sim_run_schedule", "simulation_runs", ["schedule_id"])

    op.create_table(
        "simulation_ground_truth",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("simulation_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_index", sa.Integer(), nullable=False),
        sa.Column("virtual_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("speed_mps", sa.Float(), nullable=False, server_default="0"),
        sa.Column("heading_deg", sa.Float(), nullable=True),
        sa.Column("activity_state", sa.String(length=24), nullable=False, server_default="STATIONARY"),
        sa.Column("place_label", sa.String(length=120), nullable=True),
        sa.Column("anomaly_label", sa.String(length=48), nullable=False, server_default="NORMAL"),
    )
    op.create_index("ix_sim_gt_run_day_ts", "simulation_ground_truth", ["run_id", "day_index", "virtual_ts"])

    op.create_table(
        "simulation_gps_records",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("simulation_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_index", sa.Integer(), nullable=False),
        sa.Column("virtual_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("accuracy_m", sa.Float(), nullable=False, server_default="8"),
        sa.Column("speed_mps", sa.Float(), nullable=True),
        sa.Column("heading_deg", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="routine_lab_sim"),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_outlier", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("anomaly_tag", sa.String(length=48), nullable=True),
    )
    op.create_index("ix_sim_gps_run_day_ts", "simulation_gps_records", ["run_id", "day_index", "virtual_ts"])

    op.create_table(
        "simulation_evaluation_results",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("simulation_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("config_name", sa.String(length=80), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("tp", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fp", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("precision", sa.Float(), nullable=False, server_default="0"),
        sa.Column("recall", sa.Float(), nullable=False, server_default="0"),
        sa.Column("f1_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fpr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fnr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("avg_detection_latency_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("false_alerts_per_day", sa.Float(), nullable=False, server_default="0"),
        sa.Column("place_recognition_accuracy", sa.Float(), nullable=False, server_default="0"),
        sa.Column("route_recognition_accuracy", sa.Float(), nullable=False, server_default="0"),
        sa.Column("unknown_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("runtime_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sim_eval_run", "simulation_evaluation_results", ["run_id"])


def downgrade() -> None:
    op.drop_table("simulation_evaluation_results")
    op.drop_table("simulation_gps_records")
    op.drop_table("simulation_ground_truth")
    op.drop_table("simulation_runs")
    op.drop_table("simulation_days")
    op.drop_table("simulation_schedules")
    op.drop_table("simulation_profiles")
