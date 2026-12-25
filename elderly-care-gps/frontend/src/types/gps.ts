export interface User {
  id: string;
  username: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface DeviceStatusSummary {
  connection_status: 'ONLINE' | 'OFFLINE' | 'UNKNOWN' | string;
  tracking_status: 'ACTIVE' | 'PAUSED' | 'STOPPED' | 'UNKNOWN' | string;
  location_status: 'FRESH' | 'STALE' | 'POOR_ACCURACY' | 'UNAVAILABLE' | string;
  last_location_at: string | null;
  last_heartbeat_at: string | null;
  updated_at: string | null;
}

export interface Device {
  id: string;
  external_device_id: string | null;
  device_name: string;
  device_type: string;
  source_type: string;
  created_at: string;
  updated_at: string;
  last_seen_at: string | null;
  is_active: boolean;
  is_simulated: boolean;
  my_roles: string[];
  status: DeviceStatusSummary | null;
}

export interface LocationIngestPayload {
  schema_version: number;
  event_id: string;
  device_id: string;
  session_id: string | null;
  source: 'browser_real' | 'simulated' | 'android_native' | 'ios_native' | 'smartwatch' | 'gps_tracker';
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  altitude_m: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string;
}

export interface LocationRecord extends LocationIngestPayload {
  id: string;
  received_at: string;
  quality_status: 'EXCELLENT' | 'GOOD' | 'MEDIUM' | 'POOR' | 'VERY_POOR' | 'UNKNOWN' | string;
  is_outlier: boolean;
  rejection_reason: string | null;
  is_simulated: boolean;
}

export interface LocationIngestResponse {
  accepted: boolean;
  duplicate: boolean;
  is_latest: boolean;
  record: LocationRecord | null;
  message: string;
}

export interface HistoryGapItem {
  from_event_id: string;
  to_event_id: string;
  from_lat: number;
  from_lon: number;
  to_lat: number;
  to_lon: number;
  gap_seconds: number;
  straight_line_m: number;
}

export interface LocationHistoryResponse {
  device_id: string;
  mode: 'raw' | 'filtered';
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  segment_gap_seconds: number;
  items: LocationRecord[];
  segments: string[][];
  gaps?: HistoryGapItem[];
}

export interface LocationSummary {
  device_id: string;
  is_simulated: boolean;
  total_records: number;
  valid_records: number;
  outlier_count: number;
  low_quality_count: number;
  estimated_distance_m: number;
  mean_accuracy_m: number | null;
  median_accuracy_m: number | null;
  first_recorded_at: string | null;
  last_recorded_at: string | null;
  segment_count: number;
  distance_disclaimer: string;
}

export interface TrackingSession {
  id: string;
  device_id: string;
  started_at: string;
  stopped_at: string | null;
  status: string;
}

export interface WsEventEnvelope {
  event_id: string;
  event_type:
    | 'LOCATION_UPDATED'
    | 'DEVICE_STATUS_CHANGED'
    | 'TRACKING_STARTED'
    | 'TRACKING_STOPPED'
    | 'CONNECTION_STATUS_CHANGED'
    | 'GEOFENCE_ENTER'
    | 'GEOFENCE_EXIT'
    | 'ALERT_CREATED'
    | 'ACTIVITY_UPDATED';
  schema_version: number;
  device_id: string;
  timestamp: string;
  payload: Record<string, unknown>;
}

export type AlgorithmKey =
  | 'raw'
  | 'phase1_rules'
  | 'moving_average'
  | 'median'
  | 'kalman_standard'
  | 'kalman_adaptive'
  | 'kalman_adaptive_drift'
  | 'kalman_rts_smoother'
  | 'map_matching'
  | 'kalman_adaptive_map_matching'
  | 'kalman_adaptive_drift_map_matching';

export interface AnalysisParams {
  ma_window: number;
  ma_weighted: boolean;
  median_window: number;
  max_window_sec: number;
  process_noise_a: number;
  standard_r_m: number;
  adaptive_r_scale: number;
  min_r_m: number;
  max_r_m: number;
  default_r_m: number;
  gap_reset_sec: number;
  stationary_drift_suppression: boolean;
  drift_radius_m: number;
  drift_speed_threshold_mps: number;
}

export interface AnalysisPoint {
  event_id: string;
  recorded_at: string;
  raw_latitude: number;
  raw_longitude: number;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  speed_mps: number | null;
  quality_status: string;
  is_outlier: boolean;
  was_modified: boolean;
  was_dropped: boolean;
  displacement_from_raw_m: number;
  segment_index: number;
  dt_sec: number | null;
  derived_speed_mps: number | null;
  note: string | null;
}

export interface AlgorithmMetrics {
  algorithm: AlgorithmKey;
  label: string;
  is_causal: boolean;
  stationary_drift_suppression: boolean;
  total_distance_m: number;
  unobserved_gap_distance_m: number;
  stationary_drift_distance_m: number;
  stationary_max_radius_m: number;
  mean_displacement_from_raw_m: number;
  max_displacement_from_raw_m: number;
  p95_displacement_from_raw_m: number;
  mean_turn_angle_deg: number | null;
  points_total: number;
  points_retained: number;
  points_modified: number;
  points_dropped: number;
  processing_time_ms: number;
  algorithmic_lag_samples: number;
  irregular_dt_note: string;
  map_match_confidence?: number | null;
  map_match_status?: string | null;
  matched_route_distance_m?: number | null;
}

export interface DataGapItem {
  from_event_id: string;
  to_event_id: string;
  from_lat: number;
  from_lon: number;
  to_lat: number;
  to_lon: number;
  gap_seconds: number;
  triggered_reset: boolean;
}

export interface AlgorithmResult {
  algorithm: AlgorithmKey;
  label: string;
  metrics: AlgorithmMetrics;
  points: AnalysisPoint[];
  segments: string[][];
  matched_route_polylines?: [number, number][][];
}

export interface AnalysisCompareResponse {
  device_id: string;
  device_name: string;
  is_simulated: boolean;
  has_ground_truth: boolean;
  ground_truth_notice: string;
  record_count: number;
  data_gaps: DataGapItem[];
  stationary_window_count: number;
  results: Record<string, AlgorithmResult>;
}

export interface ExternalGpsRecord {
  event_id: string;
  index: number;
  recorded_at: string;
  latitude: number;
  longitude: number;
  altitude_m: number | null;
  accuracy_m: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  hdop: number | null;
  derived_speed_mps: number | null;
  quality_status: string;
  is_outlier: boolean;
  source: string;
}

export interface ExternalDatasetParseResponse {
  dataset_name: string;
  file_format: string;
  total_raw_points: number;
  valid_points_count: number;
  rejected_points_count: number;
  rejection_reasons: string[];
  duplicate_timestamps_count: number;
  out_of_order_count: number;
  duplicate_coords_count: number;
  missing_accuracy_count: number;
  missing_speed_count: number;
  missing_altitude_count: number;
  bbox: number[] | null;
  start_time: string | null;
  end_time: string | null;
  raw_distance_m: number;
  isolation_notice: string;
  records: ExternalGpsRecord[];
}

export type GeofenceCategory = 'HOME' | 'HOSPITAL' | 'PARK' | 'FAMILY' | 'CUSTOM';
export type GeofenceZoneState = 'INSIDE' | 'OUTSIDE' | 'UNCERTAIN' | 'UNKNOWN';
export type GeofenceEventType = 'GEOFENCE_ENTER' | 'GEOFENCE_EXIT';

export interface GeofenceStateInfo {
  geofence_id: string;
  device_id: string;
  current_state: GeofenceZoneState;
  effective_state: GeofenceZoneState;
  is_stale: boolean;
  stale_reason: string | null;
  candidate_state: GeofenceZoneState | null;
  confirmation_count: number;
  last_distance_m: number | null;
  last_accuracy_m: number | null;
  last_location_at: string | null;
  last_transition_at: string | null;
  last_evaluated_at: string | null;
}

export interface GeofenceZone {
  id: string;
  device_id: string;
  device_name: string | null;
  name: string;
  description: string | null;
  category: GeofenceCategory;
  center_latitude: number;
  center_longitude: number;
  radius_m: number;
  area_m2: number;
  alert_on_enter: boolean;
  alert_on_exit: boolean;
  is_active: boolean;
  is_primary_home?: boolean;
  prolonged_absence_enabled?: boolean;
  max_absence_minutes?: number;
  signal_lost_alert_enabled?: boolean;
  elderly_id?: string | null;
  entry_buffer_m: number | null;
  exit_buffer_m: number | null;
  effective_entry_buffer_m: number;
  effective_exit_buffer_m: number;
  enter_confirm_samples: number;
  exit_confirm_samples: number;
  confirm_duration_sec: number;
  max_accuracy_m: number;
  stale_timeout_sec: number;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  created_at: string;
  updated_at: string;
  state: GeofenceStateInfo | null;
}

export interface GeofenceCreatePayload {
  device_id: string;
  name: string;
  description?: string | null;
  category: GeofenceCategory;
  center_latitude: number;
  center_longitude: number;
  radius_m: number;
  alert_on_enter?: boolean;
  alert_on_exit?: boolean;
  is_active?: boolean;
  is_primary_home?: boolean;
  prolonged_absence_enabled?: boolean;
  max_absence_minutes?: number;
  signal_lost_alert_enabled?: boolean;
  entry_buffer_m?: number | null;
  exit_buffer_m?: number | null;
  enter_confirm_samples?: number;
  exit_confirm_samples?: number;
  confirm_duration_sec?: number;
  max_accuracy_m?: number;
  stale_timeout_sec?: number;
}

export interface GeofenceUpdatePayload {
  name?: string;
  description?: string | null;
  category?: GeofenceCategory;
  center_latitude?: number;
  center_longitude?: number;
  radius_m?: number;
  alert_on_enter?: boolean;
  alert_on_exit?: boolean;
  is_active?: boolean;
  is_primary_home?: boolean;
  prolonged_absence_enabled?: boolean;
  max_absence_minutes?: number;
  signal_lost_alert_enabled?: boolean;
  entry_buffer_m?: number | null;
  exit_buffer_m?: number | null;
  enter_confirm_samples?: number;
  exit_confirm_samples?: number;
  confirm_duration_sec?: number;
  max_accuracy_m?: number;
  stale_timeout_sec?: number;
}

export interface GeofenceEventItem {
  id: string;
  event_id: string;
  geofence_id: string;
  geofence_name: string | null;
  geofence_category: string | null;
  device_id: string;
  device_name: string | null;
  location_event_id: string | null;
  event_type: GeofenceEventType;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  distance_to_center_m: number;
  confidence_status: string;
  confirmation_details: string | null;
  recorded_at: string;
  created_at: string;
  acknowledged: boolean;
  acknowledged_at: string | null;
  acknowledged_by_user_id: string | null;
}

export interface GeofenceSummary {
  device_id: string;
  total_zones: number;
  active_zones: number;
  inside_count: number;
  outside_count: number;
  uncertain_count: number;
  unknown_count: number;
  unacknowledged_alerts: number;
  last_location_at: string | null;
  is_signal_stale: boolean;
  zones: GeofenceZone[];
}

export type AlertType =
  | 'GEOFENCE_EXIT'
  | 'GEOFENCE_ENTER'
  | 'PROLONGED_ABSENCE'
  | 'GPS_SIGNAL_LOST'
  | 'GPS_SIGNAL_RECOVERED'
  | 'EMERGENCY_SOS'
  | 'UNUSUAL_ACTIVITY'
  | 'ROUTE_DEVIATION';

export type AlertSeverity = 'INFO' | 'WARNING' | 'CRITICAL';
export type AlertStatus = 'NEW' | 'ACKNOWLEDGED' | 'RESOLVED' | 'CANCELLED';
export type AbsenceStatus = 'ACTIVE' | 'OVERDUE_ALERTED' | 'PENDING_VERIFICATION' | 'RETURNED' | 'CANCELLED';

export interface AbsenceSessionItem {
  id: string;
  elderly_id: string | null;
  device_id: string;
  device_name: string | null;
  home_geofence_id: string | null;
  home_geofence_name: string | null;
  started_at: string;
  due_at: string;
  returned_at: string | null;
  status: AbsenceStatus;
  last_valid_location_at: string | null;
  alert_created_at: string | null;
  actual_absence_minutes: number | null;
  elapsed_minutes: number;
  remaining_minutes: number | null;
  notes: string | null;
  created_at: string;
}

export interface AbsenceStatusInfo {
  device_id: string;
  elderly_id: string | null;
  device_name: string;
  home_geofence_id: string | null;
  home_geofence_name: string | null;
  home_radius_m: number | null;
  prolonged_absence_enabled: boolean;
  max_absence_minutes: number;
  alert_on_exit: boolean;
  alert_on_enter: boolean;
  signal_lost_alert_enabled: boolean;
  presence_status: 'AT_HOME' | 'AWAY_FROM_HOME' | 'UNKNOWN';
  gps_signal_status: 'UPDATING' | 'STALE' | 'NO_DATA';
  last_valid_location_at: string | null;
  signal_age_minutes: number | null;
  active_session: AbsenceSessionItem | null;
}

export interface AlertRecipientInfo {
  user_id: string;
  username: string | null;
  delivery_status: string;
  read_at: string | null;
  acknowledged_at: string | null;
}

export interface AlertItem {
  id: string;
  event_id: string;
  elderly_id: string | null;
  device_id: string;
  device_name: string | null;
  geofence_id: string | null;
  geofence_name: string | null;
  absence_session_id: string | null;
  source_type: string;
  alert_type: AlertType;
  severity: AlertSeverity;
  title: string;
  message: string;
  latitude: number | null;
  longitude: number | null;
  accuracy_m: number | null;
  location_recorded_at: string | null;
  status: AlertStatus;
  created_by: string | null;
  acknowledged_by_user_id: string | null;
  acknowledged_by_username: string | null;
  resolved_by_user_id: string | null;
  resolved_by_username: string | null;
  resolution_note: string | null;
  created_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  is_read_by_me: boolean;
  my_delivery_status: string | null;
  recipients: AlertRecipientInfo[];
}

export interface AlertStats {
  total: number;
  new_count: number;
  unacknowledged_count: number;
  acknowledged_count: number;
  resolved_count: number;
  unread_count: number;
}

export interface PushConfigInfo {
  vapid_public_key: string | null;
  web_push_supported_by_server: boolean;
  active_subscriptions_count: number;
  subscriptions: Array<{
    id: string;
    user_id: string;
    endpoint: string;
    is_active: boolean;
    last_status: string | null;
    created_at: string;
    updated_at: string;
  }>;
  ios_safari_note: string;
}
