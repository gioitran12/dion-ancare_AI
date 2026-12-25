export type SamplingMethod = 'continuous' | 'fixed' | 'adaptive';

export type ActivityState = 'STATIONARY' | 'WALKING' | 'MOVING_FAST' | 'UNKNOWN';

export type EngineLifecycleState = 'idle' | 'running' | 'paused' | 'stopped';

export interface AdaptiveSamplingConfig {
  /** Used in Method B (Fixed Sampling): 3, 5, 10, 15, or 30 seconds */
  fixedPeriodSec: number;
  /** Method C (Adaptive) target periods per confirmed activity state */
  stationaryPeriodSec: number;
  walkingPeriodSec: number;
  movingFastPeriodSec: number;
  unknownPeriodSec: number;
  minPeriodSec: number;
  maxPeriodSec: number;
  /** Speed thresholds (m/s) for activity classification */
  stationarySpeedMaxMps: number;
  walkingSpeedMaxMps: number;
  /** Maximum GPS accuracy (m) considered reliable for activity classification */
  minConfidenceAccuracyM: number;
  /** Hysteresis: consecutive candidate samples required before switching state */
  confirmationSamples: number;
  /** Geolocation request timeout (ms) */
  timeoutMs: number;
}

export const DEFAULT_ADAPTIVE_CONFIG: AdaptiveSamplingConfig = {
  fixedPeriodSec: 5,
  stationaryPeriodSec: 30,
  walkingPeriodSec: 10,
  movingFastPeriodSec: 5,
  unknownPeriodSec: 10,
  minPeriodSec: 3,
  maxPeriodSec: 60,
  stationarySpeedMaxMps: 0.4,
  walkingSpeedMaxMps: 2.5,
  minConfidenceAccuracyM: 50,
  confirmationSamples: 3,
  timeoutMs: 15000,
};

export interface AdaptiveDeviceInfo {
  iphoneModel: string;
  iosVersion: string;
  networkType: 'wifi' | '4g' | '5g' | 'offline';
  brightnessPct: number | null;
  lowPowerMode: boolean;
  environment: 'indoor' | 'outdoor' | 'mixed';
  userAgent: string;
  notes: string;
}

export interface AdaptiveLabPoint {
  event_id: string;
  index: number;
  recorded_at: string; // ISO UTC
  requested_at: string; // ISO UTC
  latency_ms: number | null;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  altitude_m: number | null;
  speed_mps: number | null;
  derived_speed_mps: number | null;
  speed_source: 'reported' | 'derived' | 'none';
  heading_deg: number | null;
  sampling_interval_sec: number | null;
  distance_from_prev_m: number;
  activity_state: ActivityState;
  candidate_state: ActivityState;
  active_period_sec: number | null;
  source: 'browser_real';
}

export interface ActivityTransitionEvent {
  timestamp: string;
  from_state: ActivityState;
  to_state: ActivityState;
  reason: string;
  sample_index: number;
}

export interface SamplingPeriodChangeEvent {
  timestamp: string;
  from_period_sec: number | null;
  to_period_sec: number;
  activity_state: ActivityState;
  reason: string;
}

export interface AdaptiveLabError {
  timestamp: string;
  code: string;
  message: string;
  is_timeout: boolean;
}

export interface AdaptiveLabSummary {
  total_samples: number;
  samples_per_minute: number;
  duration_sec: number;
  avg_sampling_interval_sec: number | null;
  median_accuracy_m: number | null;
  p95_accuracy_m: number | null;
  total_distance_m: number;
  avg_latency_ms: number | null;
  timeout_count: number;
  error_count: number;
  data_gap_count: number;
  state_change_count: number;
  period_change_count: number;
  battery_consumption_pct: number | null;
  battery_per_hour_pct: number | null;
}

export interface AdaptiveLabSession {
  session_id: string;
  name: string;
  method: SamplingMethod;
  start_time: string;
  end_time: string | null;
  device_info: AdaptiveDeviceInfo;
  battery_start: number | null;
  battery_end: number | null;
  network_type: 'wifi' | '4g' | '5g' | 'offline';
  sampling_config: AdaptiveSamplingConfig;
  location_records: AdaptiveLabPoint[];
  activity_states: ActivityTransitionEvent[];
  sampling_intervals: SamplingPeriodChangeEvent[];
  errors: AdaptiveLabError[];
  summary: AdaptiveLabSummary;
}
