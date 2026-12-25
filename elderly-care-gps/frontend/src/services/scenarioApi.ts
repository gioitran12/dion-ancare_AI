import { ApiError, getUserToken } from './api';
import { ActivityGroundTruthEvalResponse } from '../types/activity';
import { AlgorithmKey } from '../types/gps';
import {
  DurationMode,
  MovementProfile,
  NoiseConfig,
  RouteSnapResponse,
  RoutingProviderPreference,
  SandboxSafetyResponse,
  ScenarioCompareResponse,
  ScenarioItem,
  ScenarioRunDetail,
  WaypointItem,
} from '../types/scenario';

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api/v1';

async function req<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getUserToken();
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    let msg = `Lỗi API (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') msg = body.detail;
    } catch {
      // ignore
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const scenarioApi = {
  snapRoute: (payload: {
    waypoints: WaypointItem[];
    movement_profile: MovementProfile;
    provider: RoutingProviderPreference;
    freehand: boolean;
    request_alternatives?: boolean;
  }) =>
    req<RouteSnapResponse>('/scenarios/route', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listScenarios: () => req<ScenarioItem[]>('/scenarios'),

  createScenario: (payload: {
    name: string;
    description?: string | null;
    movement_profile: MovementProfile;
    duration_mode: DurationMode;
    total_duration_sec: number;
    sampling_interval_sec: number;
    seed: number;
    waypoints: WaypointItem[];
    route_geometry: [number, number][];
    segment_durations_sec: number[];
    noise_config: NoiseConfig;
  }) =>
    req<ScenarioItem>('/scenarios', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateScenario: (
    scenarioId: string,
    payload: {
      name: string;
      description?: string | null;
      movement_profile: MovementProfile;
      duration_mode: DurationMode;
      total_duration_sec: number;
      sampling_interval_sec: number;
      seed: number;
      waypoints: WaypointItem[];
      route_geometry: [number, number][];
      segment_durations_sec: number[];
      noise_config: NoiseConfig;
    }
  ) =>
    req<ScenarioItem>(`/scenarios/${scenarioId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  duplicateScenario: (scenarioId: string) =>
    req<ScenarioItem>(`/scenarios/${scenarioId}/duplicate`, { method: 'POST' }),

  deleteScenario: (scenarioId: string) =>
    req<void>(`/scenarios/${scenarioId}`, { method: 'DELETE' }),

  purgeAllScenarios: () =>
    req<{ deleted_scenarios: number; deleted_runs: number; real_gps_affected: number }>('/scenarios/all', {
      method: 'DELETE',
    }),

  generateRun: (
    scenarioId: string,
    payload: { seed?: number; sampling_interval_sec?: number; noise_config?: NoiseConfig } = {}
  ) =>
    req<ScenarioRunDetail>(`/scenarios/${scenarioId}/generate`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  compareRun: (runId: string, algorithms?: AlgorithmKey[]) =>
    req<ScenarioCompareResponse>(`/scenarios/runs/${runId}/compare`, {
      method: 'POST',
      body: JSON.stringify(algorithms ? { algorithms } : {}),
    }),

  runSandboxSafety: (
    runId: string,
    payload: {
      zones: Array<{
        name: string;
        category: 'HOME' | 'HOSPITAL' | 'PARK' | 'FAMILY' | 'CUSTOM';
        center_latitude: number;
        center_longitude: number;
        radius_m: number;
        is_primary_home: boolean;
        prolonged_absence_enabled: boolean;
        max_absence_minutes: number;
      }>;
      stationary_dwell_alert_minutes?: number | null;
    }
  ) =>
    req<SandboxSafetyResponse>(`/scenarios/runs/${runId}/sandbox-safety`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  exportRunBlob: async (runId: string, format: 'csv' | 'json' | 'gpx'): Promise<Blob> => {
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/scenarios/runs/${runId}/export?format=${format}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, `Không thể xuất dữ liệu (${res.status}).`);
    return res.blob();
  },

  evaluateRunActivity: (runId: string) =>
    req<ActivityGroundTruthEvalResponse>(`/scenarios/runs/${runId}/evaluate-activity`, {
      method: 'POST',
    }),
};
