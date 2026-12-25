export type ActivityType = 'STATIONARY' | 'WALKING' | 'FAST_MOVING' | 'UNKNOWN' | 'SIGNAL_LOST';

export type PlaceType =
  | 'HOME'
  | 'PARK'
  | 'MARKET'
  | 'HOSPITAL'
  | 'PHARMACY'
  | 'RELATIVE_HOME'
  | 'CUSTOM'
  | 'UNKNOWN';

export interface CurrentActivityResponse {
  device_id: string;
  elderly_id: string | null;
  device_name: string;
  activity_type: ActivityType;
  activity_label_vi: string;
  last_known_activity: ActivityType | null;
  is_signal_lost: boolean;
  speed_kmh: number | null;
  speed_source: 'reported' | 'derived' | 'none';
  duration_sec: number;
  distance_m: number;
  started_at: string | null;
  last_recorded_at: string | null;
  seconds_since_last_update: number | null;
  location_label: string;
  geofence_status_label: string;
  latitude: number | null;
  longitude: number | null;
  data_quality_score: number;
  data_source: string;
  session_id: string | null;
}

export interface ActivitySessionItem {
  id: string;
  elderly_id: string | null;
  device_id: string;
  activity_type: ActivityType;
  activity_label_vi: string;
  started_at: string;
  ended_at: string | null;
  is_ongoing: boolean;
  duration_sec: number;
  distance_m: number;
  average_speed_kmh: number;
  data_quality_score: number;
  start_latitude: number | null;
  start_longitude: number | null;
  end_latitude: number | null;
  end_longitude: number | null;
  sample_count: number;
  data_source: string;
}

export interface SavedPlaceItem {
  id: string;
  elderly_id: string | null;
  device_id: string;
  name: string;
  location_type: PlaceType;
  latitude: number;
  longitude: number;
  radius_m: number;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface StayPointItem {
  id: string;
  elderly_id: string | null;
  device_id: string;
  latitude: number;
  longitude: number;
  radius_m: number;
  arrival_time: string;
  departure_time: string | null;
  is_ongoing: boolean;
  duration_sec: number;
  observed_duration_sec: number;
  signal_gap_sec: number;
  location_name: string;
  location_type: PlaceType;
  geofence_id: string | null;
  saved_place_id: string | null;
  data_quality_score: number;
  sample_count: number;
  data_source: string;
}

export interface TimelineEntryItem {
  id: string;
  entry_type: 'ACTIVITY' | 'STAY_POINT' | 'SIGNAL_LOST';
  activity_type: ActivityType;
  title_vi: string;
  subtitle_vi: string;
  started_at: string;
  ended_at: string | null;
  is_ongoing: boolean;
  duration_sec: number;
  observed_duration_sec: number;
  distance_m: number;
  average_speed_kmh: number | null;
  latitude: number | null;
  longitude: number | null;
  location_name: string | null;
  location_type: PlaceType | null;
  stay_point_id: string | null;
  data_quality_score: number;
}

export interface MotionDistribution {
  walking_sec: number;
  fast_moving_sec: number;
  stationary_sec: number;
  unknown_sec: number;
  signal_lost_sec: number;
}

export interface LocationDistribution {
  at_home_sec: number;
  outside_home_sec: number;
  unknown_sec: number;
}

export interface DailyActivitySummaryResponse {
  date_vn: string;
  timezone_name: string;
  device_id: string;
  elderly_id: string | null;
  total_distance_m: number;
  motion_distribution: MotionDistribution;
  location_distribution: LocationDistribution;
  home_exits_count: number;
  home_returns_count?: number;
  has_data?: boolean;
  visited_places_count: number;
  stay_points_count: number;
  longest_stay: StayPointItem | null;
  reliable_tracking_ratio: number;
  timeline: TimelineEntryItem[];
  stay_points: StayPointItem[];
  multi_device_deduplicated: boolean;
  data_source: string;
}

export interface WeeklyDayMetric {
  date_vn: string;
  weekday_vi: string;
  has_data?: boolean;
  total_distance_m: number;
  walking_min: number;
  fast_moving_min: number;
  stationary_min: number;
  at_home_min: number;
  outside_home_min: number;
  stay_points_count: number;
  home_exits_count?: number;
  reliable_tracking_ratio: number;
}

export interface WeeklyActivitySummaryResponse {
  end_date_vn: string;
  device_id: string;
  elderly_id: string | null;
  days: WeeklyDayMetric[];
  active_days_count?: number;
  total_distance_m: number;
  total_walking_min: number;
  total_active_min?: number;
  total_stay_points?: number;
  total_home_exits?: number;
  avg_daily_distance_m: number;
}

export interface ActivityClassMetrics {
  label: string;
  precision: number;
  recall: number;
  f1: number;
  support: number;
}

export interface ActivityGroundTruthEvalResponse {
  run_id: string;
  total_evaluated_points: number;
  point_accuracy: number;
  macro_f1: number;
  per_class: ActivityClassMetrics[];
  confusion_matrix: Record<string, Record<string, number>>;
  stationary_false_movement_rate: number;
  avg_transition_latency_sec: number;
  unknown_rate: number;
  gt_distance_m: number;
  estimated_distance_m: number;
  distance_error_m: number;
  gt_stay_points_count: number;
  detected_stay_points_count: number;
  avg_stay_duration_error_sec: number | null;
  avg_stay_position_error_m: number | null;
  disclaimer: string;
}
