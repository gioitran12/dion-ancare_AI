"""Phase 5: Isolated GPS Scenario Builder tables (scenarios, scenario_runs)."""
from alembic import op
import sqlalchemy as sa

revision = "0003_phase5_scenario_builder"
down_revision = "0002_phase4_2a_smart_safety"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "scenarios" not in existing:
        op.create_table(
            "scenarios",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("description", sa.String(1000), nullable=True),
            sa.Column("movement_profile", sa.String(32), nullable=False, server_default="walking"),
            sa.Column("duration_mode", sa.String(32), nullable=False, server_default="per_segment"),
            sa.Column("total_duration_sec", sa.Float(), nullable=False, server_default="600.0"),
            sa.Column("sampling_interval_sec", sa.Float(), nullable=False, server_default="5.0"),
            sa.Column("seed", sa.Integer(), nullable=False, server_default="42"),
            sa.Column("waypoints_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("route_geometry_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("segment_durations_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("noise_config_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "scenario_runs" not in existing:
        op.create_table(
            "scenario_runs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("scenario_id", sa.String(36), sa.ForeignKey("scenarios.id", ondelete="CASCADE"), nullable=False),
            sa.Column("seed", sa.Integer(), nullable=False, server_default="42"),
            sa.Column("sampling_interval_sec", sa.Float(), nullable=False, server_default="5.0"),
            sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("sandbox_only", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("point_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_distance_m", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("total_duration_sec", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("ground_truth_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("simulated_raw_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("summary_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_scenario_runs_scenario_id", "scenario_runs", ["scenario_id"])


def downgrade() -> None:
    op.drop_table("scenario_runs")
    op.drop_table("scenarios")
