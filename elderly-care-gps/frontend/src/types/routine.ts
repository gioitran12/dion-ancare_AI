export type ProfileStatus = 'COLLECTING' | 'LEARNING' | 'ACTIVE' | 'INSUFFICIENT_DATA';

export type FamiliarPlaceStatus =
  | 'NEW_PLACE'
  | 'CANDIDATE_PLACE'
  | 'LEARNING_PLACE'
  | 'FAMILIAR_PLACE'
  | 'CONFIRMED_PLACE'
  | 'IGNORED_PLACE';

export type AnomalyType =
  | 'NEW_LOCATION_RECORDED'
  | 'UNUSUAL_LONG_STAY'
  | 'ROUTINE_DEVIATION'
  | 'FAMILIAR_ROUTE_DEVIATION'
  | 'UNUSUAL_RETURN_TIME';

export type AnomalyStatus = 'OPEN' | 'NORMAL_CONFIRMED' | 'FALSE_ALARM' | 'MONITORING' | 'RESOLVED';

export type FeedbackAction = 'CONFIRM_NORMAL' | 'MARK_FAMILIAR' | 'FALSE_ALARM' | 'KEEP_MONITORING';

export interface RoutinePatternItem {
  id: string;
  weekday: number;
  weekday_vi: string;
  start_minute: number;
  end_minute: number;
  time_range_vi: string;
  pattern_type: string;
  familiar_place_id: string | null;
  label_vi: string;
  occurrence_count: number;
  avg_duration_min: number;
  stability_score: number;
}

export interface RoutineProfileItem {
  id: string;
  profile_key: string;
  elderly_id: string | null;
  device_id: string;
  is_simulated: boolean;
  status: ProfileStatus;
  status_label_vi: string;
  days_with_data: number;
  valid_trips_count: number;
  valid_visits_count: number;
  gps_completeness_ratio: number;
  schedule_stability_score: number;
  avg_daily_distance_m: number;
  typical_home_exit_min: number | null;
  typical_home_exit_str: string | null;
  typical_home_exit_std_min: number | null;
  typical_home_return_min: number | null;
  typical_home_return_str: string | null;
  typical_home_return_std_min: number | null;
  typical_walking_hours: number[];
  min_days_learning: number;
  min_days_active: number;
  stability_window_days: number;
  last_learned_at: string | null;
  patterns: RoutinePatternItem[];
}

export interface FamiliarPlaceItem {
  id: string;
  profile_id: string;
  elderly_id: string | null;
  device_id: string;
  name: string;
  category: string;
  status: FamiliarPlaceStatus;
  status_label_vi: string;
  center_latitude: number;
  center_longitude: number;
  radius_m: number;
  visit_count: number;
  distinct_days_count: number;
  avg_duration_sec: number;
  typical_arrival_min: number | null;
  typical_arrival_str: string | null;
  confidence_score: number;
  geofence_id: string | null;
  saved_place_id: string | null;
  osm_label: string | null;
  first_seen_at: string;
  last_seen_at: string;
  is_simulated: boolean;
}

export interface PlaceVisitItem {
  id: string;
  familiar_place_id: string;
  place_name: string;
  stay_point_id: string | null;
  device_id: string;
  arrival_time: string;
  departure_time: string | null;
  observed_duration_sec: number;
  signal_gap_sec: number;
  weekday: number;
  data_quality_score: number;
}

export interface FamiliarRouteItem {
  id: string;
  profile_id: string;
  elderly_id: string | null;
  device_id: string;
  name: string;
  origin_place_id: string | null;
  destination_place_id: string | null;
  origin_name: string;
  destination_name: string;
  polyline: [number, number][];
  corridor_width_m: number;
  usage_count: number;
  distinct_days_count: number;
  avg_distance_m: number;
  avg_duration_sec: number;
  typical_start_min: number | null;
  typical_start_str: string | null;
  is_alternative: boolean;
  is_familiar: boolean;
  is_simulated: boolean;
  last_used_at: string;
}

export interface RoutineAnomalyItem {
  id: string;
  dedup_key: string;
  profile_id: string;
  elderly_id: string | null;
  device_id: string;
  anomaly_type: AnomalyType;
  severity: string;
  score: number;
  alert_triggered: boolean;
  alert_id: string | null;
  familiar_place_id: string | null;
  latitude: number | null;
  longitude: number | null;
  accuracy_m: number | null;
  title_vi: string;
  explanation_vi: string;
  signals: Record<string, unknown>;
  status: AnomalyStatus;
  detected_at: string;
  is_simulated: boolean;
}

export interface RoutineAlertSettingItem {
  profile_id: string;
  new_place_long_stay_minutes: number;
  route_deviation_distance_m: number;
  route_deviation_min_samples: number;
  late_return_grace_minutes: number;
  familiar_min_visits: number;
  familiar_min_days: number;
  min_anomaly_score_to_alert: number;
  cooldown_minutes: number;
  max_accuracy_m: number;
  alert_unusual_long_stay: boolean;
  alert_routine_deviation: boolean;
  alert_route_deviation: boolean;
  alert_unusual_return: boolean;
}

export interface RoutineOverviewResponse {
  profile: RoutineProfileItem;
  settings: RoutineAlertSettingItem;
  familiar_places: FamiliarPlaceItem[];
  new_places: FamiliarPlaceItem[];
  familiar_routes: FamiliarRouteItem[];
  recent_anomalies: RoutineAnomalyItem[];
  recent_visits: PlaceVisitItem[];
}
