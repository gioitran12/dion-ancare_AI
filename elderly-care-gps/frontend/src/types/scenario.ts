import { AlgorithmKey } from './gps';

export type MovementProfile = 'walking' | 'cycling' | 'motorbike' | 'car' | 'stationary';
export type DurationMode = 'per_segment' | 'total';
export type NoiseLevel = 'low' | 'medium' | 'high' | 'custom';
export type RoutingProviderPreference = 'auto' | 'local_osm' | 'osrm';

export interface WaypointItem {
  order: number;
  latitude: number;
  longitude: number;
  name?: string | null;
  stop_duration_sec: number;
}

export interface NoiseConfig {
  noise_level: NoiseLevel;
  custom_sigma_m?: number | null;
  custom_accuracy_m?: number | null;
  signal_loss_enabled: boolean;
  signal_loss_start_pct: number;
  signal_loss_duration_sec: number;
  enable_drift: boolean;
  enable_jump_outlier: boolean;
  outlier_count: number;
  outlier_magnitude_m: number;
  inject_duplicate_event: boolean;
  inject_out_of_order: boolean;
  altitude_base_m: number;
}

export interface RouteAlternative {
  route_index: number;
  label: string;
  geometry: [number, number][];
  total_distance_m: number;
  segment_distances_m: number[];
  segment_geometries: [number, number][][];
}

export interface RouteSnapResponse {
  status: 'ROUTED' | 'NO_ROUTE' | 'PROVIDER_UNAVAILABLE';
  provider_used: string;
  message: string;
  geometry: [number, number][];
  total_distance_m: number;
  segment_distances_m: number[];
  segment_geometries: [number, number][][];
  waypoint_snap_distances_m?: number[];
  snapped_waypoints?: [number, number][];
  alternatives: RouteAlternative[];
}

export interface ScenarioItem {
  id: string;
  name: string;
  description: string | null;
  movement_profile: MovementProfile;
  duration_mode: DurationMode;
  total_duration_sec: number;
  sampling_interval_sec: number;
  seed: number;
  waypoints: WaypointItem[];
  route_geometry: [number, number][];
  segment_durations_sec: number[];
  noise_config: NoiseConfig;
  speed_warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface GroundTruthPoint {
  index: number;
  timestamp: string;
  latitude: number;
  longitude: number;
  segment_index: number;
  speed_mps: number;
  heading_deg: number;
  is_stop: boolean;
}

export interface SimulatedGpsPoint {
  event_id: string;
  scenario_id: string;
  simulation_run_id: string;
  source: 'simulated';
  is_simulated: boolean;
  timestamp: string;
  latitude: number;
  longitude: number;
  accuracy_m: number;
  speed_mps: number | null;
  heading_deg: number | null;
  altitude_m: number | null;
  gt_index: number;
  anomaly_tag: string | null;
}

export interface ScenarioRunDetail {
  id: string;
  scenario_id: string;
  scenario_name: string | null;
  seed: number;
  sampling_interval_sec: number;
  is_simulated: boolean;
  sandbox_only: boolean;
  point_count: number;
  total_distance_m: number;
  total_duration_sec: number;
  speed_warnings: string[];
  ground_truth: GroundTruthPoint[];
  simulated_raw: SimulatedGpsPoint[];
  summary: Record<string, unknown>;
  created_at: string;
}

export interface GroundTruthAlgoMetric {
  algorithm: AlgorithmKey;
  label: string;
  rmse_m: number;
  mae_m: number;
  p95_error_m: number;
  max_error_m: number;
  gt_distance_m: number;
  estimated_distance_m: number;
  distance_error_m: number;
  mean_turn_angle_deg: number | null;
  processing_time_ms: number;
  points_retained: number;
  points_dropped: number;
}

export interface ScenarioCompareResponse {
  run_id: string;
  scenario_id: string;
  is_simulated: boolean;
  has_ground_truth: boolean;
  gt_distance_m: number;
  metrics: GroundTruthAlgoMetric[];
  trajectories: Record<string, [number, number][]>;
}

export interface SandboxSafetyEvent {
  timestamp: string;
  event_type: string;
  zone_name: string | null;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  geofence_state: string;
  alert_status: string;
  confirmation_sec: number;
  reason: string;
}

export interface SandboxSafetyResponse {
  run_id: string;
  sandbox_only: boolean;
  real_notifications_sent: boolean;
  events: SandboxSafetyEvent[];
  summary: Record<string, number>;
}
