import { ApiError, getUserToken } from './api';

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api/v1';

async function labReq<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getUserToken();
  const res = await fetch(`${API_BASE}/routine-lab${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    let msg = `Lỗi Routine Lab API (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') msg = body.detail;
    } catch {
      // ignore
    }
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

export interface LabProfilePlace {
  id: string;
  name: string;
  category: string;
  latitude: number;
  longitude: number;
  stay_min: number;
  visit_prob: number;
  preferred_start_min: number;
}

export interface LabProfile {
  id: string;
  code: string;
  name: string;
  region: string;
  description: string | null;
  home_latitude: number;
  home_longitude: number;
  home_radius_m: number;
  avg_walking_speed_kmh: number;
  typical_exit_min: number;
  typical_return_min: number;
  schedule_stability: number;
  active_weekdays: number[];
  places: LabProfilePlace[];
  created_at: string;
}

export interface LabNoiseConfig {
  noise_level: 'none' | 'low' | 'medium' | 'high';
  gps_drift_enabled: boolean;
  outlier_jump_enabled: boolean;
  signal_loss_enabled: boolean;
  duplicate_enabled: boolean;
  out_of_order_enabled: boolean;
  accuracy_m: number;
  sampling_interval_sec: number;
}

export interface LabDayActivity {
  id: string;
  start_min: number;
  duration_min: number;
  activity_state: 'STATIONARY' | 'WALKING' | 'FAST_MOVING';
  place_name: string;
  place_category: string;
  start_lat: number;
  start_lon: number;
  end_lat: number;
  end_lon: number;
  waypoints: [number, number][];
  speed_kmh: number;
  is_alternative_route: boolean;
  anomaly_label: string;
}

export interface LabInjectedAnomaly {
  scenario_code: string;
  expected_alert: boolean;
  trigger_min: number;
  duration_min: number;
  latitude?: number | null;
  longitude?: number | null;
  note?: string | null;
}

export interface LabDay {
  id: string;
  schedule_id: string;
  day_index: number;
  virtual_date_vn: string;
  weekday: number;
  split_role: 'TRAIN' | 'VAL' | 'TEST';
  is_rest_day: boolean;
  activities: LabDayActivity[];
  anomalies: LabInjectedAnomaly[];
}

export interface LabSchedule {
  id: string;
  profile_id: string;
  name: string;
  creation_mode: string;
  total_days: number;
  start_date_vn: string;
  seed: number;
  train_days: number;
  val_days: number;
  test_days: number;
  noise_config: LabNoiseConfig;
  days: LabDay[];
  created_at: string;
}

export interface LabRun {
  id: string;
  profile_id: string;
  schedule_id: string;
  seed: number;
  speed_multiplier: number;
  status: string;
  progress_pct: number;
  current_day_index: number;
  total_days: number;
  total_gt_points: number;
  total_raw_points: number;
  runtime_ms: number;
  noise_config: LabNoiseConfig;
  learned_routine: {
    status?: string;
    train_days_used?: number;
    typical_exit_str?: string | null;
    typical_return_str?: string | null;
    familiar_places?: Array<{
      id: string;
      name: string;
      category: string;
      lat: number;
      lon: number;
      radius_m: number;
      visits: number;
      distinct_days: number;
      status: string;
    }>;
    familiar_routes?: Array<{
      origin_id: string;
      dest_id: string;
      polyline: [number, number][];
      usage_count: number;
      is_alternative: boolean;
    }>;
  };
  created_at: string;
}

export interface LabDayTimelineItem {
  id: string;
  start_time: string;
  end_time: string;
  duration_min: number;
  activity_state: string;
  place_name: string;
  place_category: string;
  anomaly_label: string;
  is_alternative_route?: boolean;
  expected_alert?: boolean;
}

export interface LabDayStream {
  run_id: string;
  day_index: number;
  virtual_date_vn: string;
  split_role?: 'TRAIN' | 'VAL' | 'TEST';
  ground_truth: Array<{
    virtual_ts: string;
    latitude: number;
    longitude: number;
    speed_mps: number;
    heading_deg: number | null;
    activity_state: string;
    place_label: string | null;
    anomaly_label: string;
  }>;
  simulated_raw: Array<{
    virtual_ts: string;
    latitude: number;
    longitude: number;
    accuracy_m: number;
    speed_mps: number | null;
    heading_deg: number | null;
    is_outlier: boolean;
    anomaly_tag: string | null;
  }>;
  timeline?: LabDayTimelineItem[];
}

export interface LabEvaluation {
  id: string;
  run_id: string;
  config_name: string;
  config: Record<string, unknown>;
  tp: number;
  fp: number;
  tn: number;
  fn: number;
  precision: number;
  recall: number;
  f1_score: number;
  fpr: number;
  fnr: number;
  avg_detection_latency_sec: number;
  false_alerts_per_day: number;
  place_recognition_accuracy: number;
  route_recognition_accuracy: number;
  unknown_rate: number;
  runtime_ms: number;
  details: {
    target_split?: 'VAL' | 'TEST';
    profile_status_after_train?: string;
    test_days_count?: number;
    train_days_count?: number;
    val_days_count?: number;
    p90_detection_latency_sec?: number;
    detected_alerts?: Array<{
      day_index: number;
      virtual_date_vn: string;
      alert_type: string;
      score: number;
      latitude: number;
      longitude: number;
      title_vi?: string;
      explanation_vi: string;
      gt_scenario: string;
      detected_at?: string;
      detection_latency_sec?: number;
      is_false_positive?: boolean;
    }>;
    silent_new_places?: Array<{
      day_index: number;
      virtual_date_vn: string;
      detected_at: string;
      latitude: number;
      longitude: number;
      title_vi: string;
      alert_triggered: boolean;
    }>;
    missed_events?: Array<{
      day_index: number;
      virtual_date_vn: string;
      gt_scenario: string;
      gt_start_ts?: string;
      reason: string;
    }>;
    scenario_breakdown?: Record<string, { tp: number; fp: number; tn: number; fn: number }>;
    data_leakage_check?: {
      temporal_split_valid: boolean;
      train_anomalies_injected: number;
      ground_truth_used_in_learning: boolean;
      isolated_sandbox_used: boolean;
      production_services_invoked: string[];
    };
  };
  created_at: string;
}

export const routineLabApi = {
  listProfiles: () => labReq<LabProfile[]>('/profiles'),
  createProfile: (payload: Partial<LabProfile>) =>
    labReq<LabProfile>('/profiles', { method: 'POST', body: JSON.stringify(payload) }),
  duplicateProfile: (profileId: string) =>
    labReq<LabProfile>(`/profiles/${profileId}/duplicate`, { method: 'POST' }),
  deleteProfile: (profileId: string) =>
    labReq<{ deleted: boolean }>(`/profiles/${profileId}`, { method: 'DELETE' }),

  listSchedules: (profileId?: string) =>
    labReq<LabSchedule[]>(`/schedules${profileId ? `?profile_id=${profileId}` : ''}`),
  autoGenerateSchedule: (payload: {
    profile_id: string;
    name?: string;
    total_days: number;
    start_date_vn: string;
    seed: number;
    train_days?: number;
    val_days?: number;
    noise_config: LabNoiseConfig;
    auto_inject_test_anomalies: boolean;
    selected_scenarios?: string[];
  }) =>
    labReq<LabSchedule>('/schedules/auto-generate', { method: 'POST', body: JSON.stringify(payload) }),
  getSchedule: (scheduleId: string) => labReq<LabSchedule>(`/schedules/${scheduleId}`),
  deleteSchedule: (scheduleId: string) =>
    labReq<{ deleted: boolean; schedule_id: string }>(`/schedules/${scheduleId}`, { method: 'DELETE' }),
  updateDay: (
    dayId: string,
    payload: { is_rest_day?: boolean; activities?: LabDayActivity[]; anomalies?: LabInjectedAnomaly[] }
  ) => labReq<LabDay>(`/days/${dayId}`, { method: 'PATCH', body: JSON.stringify(payload) }),

  runSimulation: (
    scheduleId: string,
    payload: { speed_multiplier: number; day_start?: number; day_end?: number; noise_config?: LabNoiseConfig }
  ) => labReq<LabRun>(`/schedules/${scheduleId}/run`, { method: 'POST', body: JSON.stringify(payload) }),
  listRuns: (scheduleId?: string) =>
    labReq<LabRun[]>(`/runs${scheduleId ? `?schedule_id=${scheduleId}` : ''}`),
  deleteRun: (runId: string) =>
    labReq<{ deleted: boolean; run_id: string }>(`/runs/${runId}`, { method: 'DELETE' }),
  deleteAllSimulationData: () =>
    labReq<Record<string, number>>('/all-simulation-data', { method: 'DELETE' }),
  getDayStream: (runId: string, dayIndex: number) =>
    labReq<LabDayStream>(`/runs/${runId}/days/${dayIndex}/stream`),

  evaluateRun: (
    runId: string,
    payload: {
      config_name: string;
      target_split?: 'VAL' | 'TEST';
      new_place_long_stay_minutes: number;
      route_deviation_distance_m: number;
      route_deviation_min_samples: number;
      late_return_grace_minutes?: number;
      max_accuracy_m?: number;
    }
  ) => labReq<LabEvaluation>(`/runs/${runId}/evaluate`, { method: 'POST', body: JSON.stringify(payload) }),
  listEvaluations: (runId: string) => labReq<LabEvaluation[]>(`/runs/${runId}/evaluations`),
  exportEvaluationsBlob: async (runId: string, fmt: 'csv' | 'json'): Promise<Blob> => {
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/routine-lab/runs/${runId}/export?fmt=${fmt}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, 'Không thể xuất báo cáo.');
    return res.blob();
  },
  syncDemoDevice: (runId: string) =>
    labReq<{
      device_id: string;
      device_name: string;
      places_synced: number;
      routes_synced: number;
      anomalies_synced: number;
      routine_url: string;
    }>(`/runs/${runId}/sync-demo-device`, { method: 'POST' }),
  getDemoDevice: () =>
    labReq<{ device_id: string; device_name: string; is_simulated: boolean }>('/demo-device'),
  quickSeedRoutine: (deviceId: string, payload: { total_days: number; seed?: number }) =>
    labReq<{
      device_id: string;
      device_name: string;
      total_days: number;
      profile_status: string;
      places_synced: number;
      routes_synced: number;
      anomalies_synced: number;
      typical_exit_str: string | null;
      typical_return_str: string | null;
    }>(`/devices/${deviceId}/quick-seed-routine`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  emitDemoAlert: (payload: {
    device_id?: string;
    alert_type: string;
    severity?: string;
    title: string;
    message: string;
    latitude?: number;
    longitude?: number;
    deviation_polyline?: [number, number][];
  }) =>
    labReq<{ ok: boolean; alert_id: string; device_id: string }>('/demo-stream/alert', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Phase 8.1 – Real GPS Dataset Manager, Replay, Fault Injection & Shadow Mode
  listRealGpsDatasets: () =>
    labReq<{
      datasets: Array<{
        dataset_id: string;
        label: string;
        source: string;
        format: string;
        available: boolean;
        start_day: string;
        end_day: string;
      }>;
    }>('/real-gps/datasets'),

  runRealGpsReplay: (payload: {
    dataset_id: string;
    max_days?: number;
    train_days?: number;
    val_days?: number;
    replay_mode?: string;
    min_interval_sec?: number;
    include_controlled_eval_events?: boolean;
    fault_config?: {
      enabled: boolean;
      seed?: number;
      position_noise_m?: number;
      stationary_drift_m?: number;
      jump_rate?: number;
      jump_distance_m?: number;
      signal_loss_gap_minutes?: number;
      downsample_step?: number;
      uneven_drop_rate?: number;
      out_of_order_rate?: number;
      duplicate_event_rate?: number;
      strip_accuracy?: boolean;
      strip_speed?: boolean;
      strip_heading?: boolean;
      simulate_backend_restart?: boolean;
    };
  }) =>
    labReq<Record<string, any>>('/real-gps/replay', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  evaluateShadowMode: (payload: { device_id: string; lookback_hours?: number }) =>
    labReq<{
      shadow_mode: boolean;
      device_id: string;
      device_name: string;
      profile_status: string;
      points_inspected: number;
      caregiver_alerts_sent: number;
      web_push_sent: number;
      predictions: Array<{
        prediction_id: string;
        device_id: string;
        anomaly_type: string;
        predicted_at: string;
        latitude: number;
        longitude: number;
        accuracy_m: number | null;
        detail: string;
        caregiver_notified: boolean;
        web_push_sent: boolean;
      }>;
    }>('/shadow-mode/evaluate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  submitShadowFeedback: (payload: {
    prediction_id: string;
    device_id: string;
    anomaly_type: string;
    verdict: 'TRUE_POSITIVE' | 'FALSE_POSITIVE' | 'UNCERTAIN';
    notes?: string;
  }) =>
    labReq<{ ok: boolean }>('/shadow-mode/feedback', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
