import {
  FamiliarPlaceItem,
  FeedbackAction,
  RoutineAlertSettingItem,
  RoutineAnomalyItem,
  RoutineOverviewResponse,
  RoutineProfileItem,
} from '../types/routine';
import {
  CurrentActivityResponse,
  DailyActivitySummaryResponse,
  PlaceType,
  SavedPlaceItem,
  StayPointItem,
  WeeklyActivitySummaryResponse,
} from '../types/activity';
import {
  AbsenceSessionItem,
  AbsenceStatusInfo,
  AlertItem,
  AlertSeverity,
  AlertStats,
  AlertStatus,
  AlertType,
  AlgorithmKey,
  AnalysisCompareResponse,
  AnalysisParams,
  Device,
  ExternalDatasetParseResponse,
  ExternalGpsRecord,
  GeofenceCreatePayload,
  GeofenceEventItem,
  GeofenceEventType,
  GeofenceSummary,
  GeofenceUpdatePayload,
  GeofenceZone,
  LocationHistoryResponse,
  LocationIngestPayload,
  LocationIngestResponse,
  LocationRecord,
  LocationSummary,
  PushConfigInfo,
  TokenResponse,
  TrackingSession,
  User,
} from '../types/gps';

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api/v1';
const USER_TOKEN_KEY = 'gps_user_token';
const DEVICE_TOKEN_KEY = 'gps_device_sender_token';
const DEVICE_PAIRED_ID_KEY = 'gps_device_paired_id';

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function getUserToken(): string | null {
  return localStorage.getItem(USER_TOKEN_KEY);
}

export function setUserToken(token: string | null): void {
  if (token) localStorage.setItem(USER_TOKEN_KEY, token);
  else localStorage.removeItem(USER_TOKEN_KEY);
}

export function getDeviceSenderToken(): string | null {
  return localStorage.getItem(DEVICE_TOKEN_KEY);
}

export function setDeviceSenderToken(token: string | null, deviceId?: string | null): void {
  if (token) {
    localStorage.setItem(DEVICE_TOKEN_KEY, token);
    if (deviceId) localStorage.setItem(DEVICE_PAIRED_ID_KEY, deviceId);
  } else {
    localStorage.removeItem(DEVICE_TOKEN_KEY);
    localStorage.removeItem(DEVICE_PAIRED_ID_KEY);
  }
}

export function getPairedDeviceId(): string | null {
  return localStorage.getItem(DEVICE_PAIRED_ID_KEY);
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  tokenOverride?: string | null
): Promise<T> {
  const token = tokenOverride !== undefined ? tokenOverride : getUserToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
    });
  } catch (networkErr) {
    const reason = networkErr instanceof Error ? networkErr.message : String(networkErr);
    throw new ApiError(
      0,
      `Không thể kết nối tới máy chủ API (${reason}). Kiểm tra Backend đang chạy và chứng chỉ HTTPS đã được tin cậy.`
    );
  }

  if (!res.ok) {
    let msg = `Lỗi máy chủ (HTTP ${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') {
        msg = `${body.detail} (HTTP ${res.status})`;
      } else if (Array.isArray(body.detail) && body.detail.length > 0) {
        const first = body.detail[0];
        const field = Array.isArray(first.loc) ? first.loc.slice(1).join('.') : '';
        msg = `Dữ liệu không hợp lệ${field ? ` (${field})` : ''}: ${first.msg || 'sai định dạng'} (HTTP ${res.status})`;
      } else if (body.error?.message) {
        msg = `${body.error.message} (HTTP ${res.status})`;
      }
    } catch {
      const text = await res.text().catch(() => '');
      if (text) msg = `Lỗi máy chủ (HTTP ${res.status}): ${text.slice(0, 120)}`;
    }
    throw new ApiError(res.status, msg);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; database: string; service: string; timestamp_utc: string }>('/gps/health', {}, null),

  login: (username: string, password: string) =>
    request<TokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }, null),

  loginByRole: (role: 'caregiver' | 'elderly' | 'admin') =>
    request<TokenResponse>('/auth/demo-role', {
      method: 'POST',
      body: JSON.stringify({ role }),
    }, null),

  logout: () => request<{ message: string }>('/auth/logout', { method: 'POST' }),

  me: () => request<User>('/auth/me'),

  getWsTicket: (device_id: string) =>
    request<{ ticket: string; expires_in: number; device_id: string }>('/auth/ws-ticket', {
      method: 'POST',
      body: JSON.stringify({ device_id }),
    }),

  listDevices: (isSimulated?: boolean) => {
    const q = isSimulated === undefined ? '' : `?is_simulated=${isSimulated}`;
    return request<Device[]>(`/gps/devices${q}`);
  },

  snapSimulationRoute: (payload: {
    waypoints: Array<{ order: number; latitude: number; longitude: number; name?: string | null; stop_duration_sec?: number }>;
    movement_profile: 'walking' | 'cycling' | 'motorbike' | 'car' | 'stationary';
    provider?: 'auto' | 'local_osm' | 'osrm';
  }) =>
    request<{
      status: 'ROUTED' | 'NO_ROUTE' | 'PROVIDER_UNAVAILABLE';
      provider_used: string;
      message: string;
      geometry: [number, number][];
      total_distance_m: number;
      waypoint_snap_distances_m?: number[];
    }>('/gps/simulation/route', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  createDevice: (data: {
    device_name: string;
    external_device_id?: string | null;
    device_type?: string;
    source_type?: string;
    is_simulated?: boolean;
  }) =>
    request<Device>('/gps/devices', {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  updateDevice: (deviceId: string, data: { device_name?: string; is_active?: boolean }) =>
    request<Device>(`/gps/devices/${deviceId}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),

  deleteDevice: (deviceId: string) =>
    request<{ deleted: boolean; message: string }>(`/gps/devices/${deviceId}`, {
      method: 'DELETE',
    }),

  generatePairingCode: (deviceId: string) =>
    request<{ pairing_code: string; expires_at: string; message: string }>(`/gps/devices/${deviceId}/pair`, {
      method: 'POST',
      body: JSON.stringify({ mode: 'generate' }),
    }),

  claimPairingCode: (deviceId: string, pairingCode: string) =>
    request<{ device_id: string; device_token: string; message: string }>(
      `/gps/devices/${deviceId}/pair`,
      {
        method: 'POST',
        body: JSON.stringify({ mode: 'claim', pairing_code: pairingCode }),
      },
      null
    ),

  grantDeviceUser: (deviceId: string, targetUsername: string, accessRole: 'viewer' | 'sender' | 'manager') =>
    request<{ message: string }>(`/gps/devices/${deviceId}/pair`, {
      method: 'POST',
      body: JSON.stringify({
        mode: 'grant_user',
        target_username: targetUsername,
        access_role: accessRole,
      }),
    }),

  revokeDevice: (deviceId: string, revokeDeviceTokens = true) =>
    request<{ message: string; revoked_access_count: number }>(`/gps/devices/${deviceId}/revoke`, {
      method: 'POST',
      body: JSON.stringify({ revoke_device_tokens: revokeDeviceTokens }),
    }),

  sendHeartbeat: (deviceId: string, trackingStatus?: string, tokenOverride?: string | null) =>
    request<{ connection_status: string; tracking_status: string; location_status: string }>(
      `/gps/devices/${deviceId}/heartbeat`,
      {
        method: 'POST',
        body: JSON.stringify({ tracking_status: trackingStatus }),
      },
      tokenOverride
    ),

  startTracking: (deviceId: string, tokenOverride?: string | null) =>
    request<TrackingSession>(
      '/gps/tracking/start',
      {
        method: 'POST',
        body: JSON.stringify({ device_id: deviceId }),
      },
      tokenOverride
    ),

  stopTracking: (deviceId: string, sessionId?: string | null, tokenOverride?: string | null) =>
    request<TrackingSession>(
      '/gps/tracking/stop',
      {
        method: 'POST',
        body: JSON.stringify({ device_id: deviceId, session_id: sessionId || null }),
      },
      tokenOverride
    ),

  ingestLocation: (payload: LocationIngestPayload, tokenOverride?: string | null) =>
    request<LocationIngestResponse>(
      '/gps/locations',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      tokenOverride
    ),

  ingestLocationBatch: (
    deviceId: string,
    records: LocationIngestPayload[],
    tokenOverride?: string | null
  ) =>
    request<{
      total: number;
      accepted_count: number;
      duplicate_count: number;
      rejected_count: number;
      results: Array<{ event_id: string; status: string; error?: string }>;
    }>(
      '/gps/locations/batch',
      {
        method: 'POST',
        body: JSON.stringify({ device_id: deviceId, records }),
      },
      tokenOverride
    ),

  getLatestLocation: (deviceId: string) =>
    request<LocationRecord | null>(`/gps/devices/${deviceId}/locations/latest`),

  getHistory: (
    deviceId: string,
    params: { from?: string; to?: string; mode?: 'raw' | 'filtered'; page?: number; page_size?: number } = {}
  ) => {
    const q = new URLSearchParams();
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    if (params.mode) q.set('mode', params.mode);
    if (params.page) q.set('page', String(params.page));
    if (params.page_size) q.set('page_size', String(params.page_size));
    return request<LocationHistoryResponse>(`/gps/devices/${deviceId}/locations/history?${q.toString()}`);
  },

  getSummary: (deviceId: string, params: { from?: string; to?: string } = {}) => {
    const q = new URLSearchParams();
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    const qs = q.toString();
    return request<LocationSummary>(`/gps/devices/${deviceId}/locations/summary${qs ? `?${qs}` : ''}`);
  },

  deleteDeviceLocations: (deviceId: string) =>
    request<{ deleted: boolean; deleted_count: number; message: string }>(
      `/gps/devices/${deviceId}/locations`,
      { method: 'DELETE' }
    ),

  exportCsvBlob: async (
    deviceId: string,
    params: { from?: string; to?: string; mode?: 'raw' | 'filtered' } = {}
  ): Promise<Blob> => {
    const q = new URLSearchParams();
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    if (params.mode) q.set('mode', params.mode);
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/gps/devices/${deviceId}/locations/export?${q.toString()}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, 'Không thể xuất file CSV.');
    return res.blob();
  },

  compareAnalysis: (payload: {
    device_id: string;
    from?: string;
    to?: string;
    algorithms: AlgorithmKey[];
    params?: Partial<AnalysisParams>;
  }) =>
    request<AnalysisCompareResponse>('/gps/analysis/compare', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  exportAnalysisBlob: async (payload: {
    device_id: string;
    from?: string;
    to?: string;
    algorithms: AlgorithmKey[];
    params: AnalysisParams;
    format: 'csv' | 'json';
  }): Promise<Blob> => {
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/gps/analysis/export`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new ApiError(res.status, `Không thể xuất kết quả so sánh (${res.status}).`);
    return res.blob();
  },

  parseExternalDataset: async (file: File): Promise<ExternalDatasetParseResponse> => {
    const token = getUserToken();
    const form = new FormData();
    form.append('file', file);
    const res = await fetch(`${API_BASE}/gps/analysis/external/parse`, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) {
      let msg = `Không thể đọc file dữ liệu GPS (${res.status}).`;
      try {
        const errObj = await res.json();
        if (errObj?.detail) msg = String(errObj.detail);
      } catch {
        // ignore parse error
      }
      throw new ApiError(res.status, msg);
    }
    return res.json();
  },

  compareExternalDataset: (payload: {
    dataset_name: string;
    records: ExternalGpsRecord[];
    algorithms: AlgorithmKey[];
    params?: Partial<AnalysisParams>;
  }) =>
    request<AnalysisCompareResponse>('/gps/analysis/external/compare', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  exportExternalDatasetBlob: async (payload: {
    dataset_name: string;
    records: ExternalGpsRecord[];
    algorithms: AlgorithmKey[];
    params?: Partial<AnalysisParams>;
    format: 'csv' | 'json';
  }): Promise<Blob> => {
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/gps/analysis/external/export`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new ApiError(res.status, `Không thể xuất kết quả phân tích (${res.status}).`);
    return res.blob();
  },

  // --- Phase 4.1: Geofencing & Safe Zone Management ---
  listGeofences: (deviceId?: string) => {
    const q = new URLSearchParams();
    if (deviceId) q.set('device_id', deviceId);
    const qs = q.toString();
    return request<GeofenceZone[]>(`/gps/geofences${qs ? `?${qs}` : ''}`);
  },

  getGeofenceSummary: (deviceId: string) =>
    request<GeofenceSummary>(`/gps/geofences/summary/${deviceId}`),

  createGeofence: (payload: GeofenceCreatePayload) =>
    request<GeofenceZone>('/gps/geofences', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateGeofence: (geofenceId: string, payload: GeofenceUpdatePayload) =>
    request<GeofenceZone>(`/gps/geofences/${geofenceId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  toggleGeofence: (geofenceId: string, isActive: boolean) =>
    request<GeofenceZone>(`/gps/geofences/${geofenceId}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ is_active: isActive }),
    }),

  deleteGeofence: (geofenceId: string) =>
    request<void>(`/gps/geofences/${geofenceId}`, {
      method: 'DELETE',
    }),

  listGeofenceEvents: (
    params: {
      device_id?: string;
      geofence_id?: string;
      event_type?: GeofenceEventType;
      from?: string;
      to?: string;
      unacknowledged_only?: boolean;
      limit?: number;
    } = {}
  ) => {
    const q = new URLSearchParams();
    if (params.device_id) q.set('device_id', params.device_id);
    if (params.geofence_id) q.set('geofence_id', params.geofence_id);
    if (params.event_type) q.set('event_type', params.event_type);
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    if (params.unacknowledged_only) q.set('unacknowledged_only', 'true');
    if (params.limit) q.set('limit', String(params.limit));
    const qs = q.toString();
    return request<GeofenceEventItem[]>(`/gps/geofences/events${qs ? `?${qs}` : ''}`);
  },

  acknowledgeGeofenceEvent: (eventRowId: string) =>
    request<GeofenceEventItem>(`/gps/geofences/events/${eventRowId}/acknowledge`, {
      method: 'PATCH',
    }),

  exportGeofenceEventsCsvBlob: async (
    params: {
      device_id?: string;
      geofence_id?: string;
      event_type?: GeofenceEventType;
      from?: string;
      to?: string;
    } = {}
  ): Promise<Blob> => {
    const q = new URLSearchParams();
    if (params.device_id) q.set('device_id', params.device_id);
    if (params.geofence_id) q.set('geofence_id', params.geofence_id);
    if (params.event_type) q.set('event_type', params.event_type);
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/gps/geofences/events/export?${q.toString()}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, 'Không thể xuất file CSV sự kiện vùng an toàn.');
    return res.blob();
  },

  // --- Phase 4.2A: Smart Safety Monitoring, Central Alert Center & Web Push ---
  getAbsenceStatus: (deviceId: string) =>
    request<AbsenceStatusInfo>(`/gps/absence/${deviceId}/status`),

  updateAbsenceConfig: (
    deviceId: string,
    payload: {
      home_geofence_id?: string;
      prolonged_absence_enabled?: boolean;
      max_absence_minutes?: number;
      alert_on_exit?: boolean;
      alert_on_enter?: boolean;
      signal_lost_alert_enabled?: boolean;
    }
  ) =>
    request<AbsenceStatusInfo>(`/gps/absence/${deviceId}/config`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  listAbsenceSessions: (deviceId: string) =>
    request<AbsenceSessionItem[]>(`/gps/absence/${deviceId}/sessions`),

  getAlertStats: () => request<AlertStats>('/gps/alerts/stats'),

  listAlerts: (
    params: {
      device_id?: string;
      elderly_id?: string;
      alert_type?: AlertType;
      severity?: AlertSeverity;
      status?: AlertStatus;
      q?: string;
      from?: string;
      to?: string;
      limit?: number;
    } = {}
  ) => {
    const q = new URLSearchParams();
    if (params.device_id) q.set('device_id', params.device_id);
    if (params.elderly_id) q.set('elderly_id', params.elderly_id);
    if (params.alert_type) q.set('alert_type', params.alert_type);
    if (params.severity) q.set('severity', params.severity);
    if (params.status) q.set('status', params.status);
    if (params.q) q.set('q', params.q);
    if (params.from) q.set('from', params.from);
    if (params.to) q.set('to', params.to);
    if (params.limit) q.set('limit', String(params.limit));
    const qs = q.toString();
    return request<AlertItem[]>(`/gps/alerts${qs ? `?${qs}` : ''}`);
  },

  markAlertRead: (alertId: string) =>
    request<AlertItem>(`/gps/alerts/${alertId}/read`, { method: 'PATCH' }),

  acknowledgeAlert: (alertId: string) =>
    request<AlertItem>(`/gps/alerts/${alertId}/acknowledge`, { method: 'PATCH' }),

  resolveAlert: (alertId: string, resolutionNote?: string) =>
    request<AlertItem>(`/gps/alerts/${alertId}/resolve`, {
      method: 'PATCH',
      body: JSON.stringify({ resolution_note: resolutionNote || null }),
    }),

  exportAlertsCsvBlob: async (params: { device_id?: string; alert_type?: AlertType; status?: AlertStatus } = {}): Promise<Blob> => {
    const q = new URLSearchParams();
    if (params.device_id) q.set('device_id', params.device_id);
    if (params.alert_type) q.set('alert_type', params.alert_type);
    if (params.status) q.set('status', params.status);
    const token = getUserToken();
    const res = await fetch(`${API_BASE}/gps/alerts/export?${q.toString()}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, 'Không thể xuất file CSV cảnh báo.');
    return res.blob();
  },

  getPushConfig: () => request<PushConfigInfo>('/gps/push/config'),

  subscribePush: (payload: { endpoint: string; p256dh: string; auth: string; user_agent?: string }) =>
    request('/gps/push/subscribe', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  unsubscribePush: (endpoint: string) =>
    request(`/gps/push/unsubscribe?endpoint=${encodeURIComponent(endpoint)}`, {
      method: 'POST',
    }),

  togglePush: (isActive: boolean) =>
    request('/gps/push/toggle', {
      method: 'PATCH',
      body: JSON.stringify({ is_active: isActive }),
    }),

  // --- Phase 6: Smart Activity Monitoring ---
  getCurrentActivity: (deviceId: string) =>
    request<CurrentActivityResponse>(`/gps/activity/devices/${deviceId}/current`),

  getDailyActivity: (deviceId: string, params: { date?: string; deduplicate_elderly?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (params.date) q.set('date_vn', params.date);
    if (params.deduplicate_elderly) q.set('include_elderly_devices', 'true');
    const qs = q.toString();
    return request<DailyActivitySummaryResponse>(
      `/gps/activity/devices/${deviceId}/daily${qs ? `?${qs}` : ''}`
    );
  },

  getWeeklyActivity: (deviceId: string, params: { end_date?: string } = {}) => {
    const q = new URLSearchParams();
    if (params.end_date) q.set('end_date_vn', params.end_date);
    const qs = q.toString();
    return request<WeeklyActivitySummaryResponse>(
      `/gps/activity/devices/${deviceId}/weekly${qs ? `?${qs}` : ''}`
    );
  },

  listStayPoints: (deviceId: string, params: { date?: string } = {}) => {
    const q = new URLSearchParams();
    if (params.date) q.set('date_vn', params.date);
    const qs = q.toString();
    return request<StayPointItem[]>(`/gps/activity/devices/${deviceId}/stay-points${qs ? `?${qs}` : ''}`);
  },

  updateStayPoint: (
    stayPointId: string,
    payload: {
      location_name: string;
      location_type: PlaceType;
      save_as_familiar_place?: boolean;
      place_radius_m?: number;
    }
  ) =>
    request<StayPointItem>(`/gps/activity/stay-points/${stayPointId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  listSavedPlaces: (deviceId: string) =>
    request<SavedPlaceItem[]>(`/gps/activity/devices/${deviceId}/places`),

  createSavedPlace: (payload: {
    device_id: string;
    name: string;
    location_type: PlaceType;
    latitude: number;
    longitude: number;
    radius_m?: number;
    notes?: string | null;
  }) =>
    request<SavedPlaceItem>('/gps/activity/places', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteSavedPlace: (placeId: string) =>
    request<{ deleted: boolean; id: string }>(`/gps/activity/places/${placeId}`, {
      method: 'DELETE',
    }),

  // --- Phase 7: Smart Routine & Location Intelligence ---
  getRoutineOverview: (deviceId: string, refresh = false) =>
    request<RoutineOverviewResponse>(
      `/gps/routine/devices/${deviceId}/overview${refresh ? '?refresh=true' : ''}`
    ),

  recomputeRoutine: (deviceId: string, lookbackDays = 30) =>
    request<RoutineProfileItem>(
      `/gps/routine/devices/${deviceId}/recompute?lookback_days=${lookbackDays}`,
      { method: 'POST' }
    ),

  updateFamiliarPlace: (
    placeId: string,
    payload: {
      name?: string;
      category?: string;
      status?: 'CONFIRMED_PLACE' | 'IGNORED_PLACE' | 'FAMILIAR_PLACE' | 'LEARNING_PLACE';
      radius_m?: number;
    }
  ) =>
    request<FamiliarPlaceItem>(`/gps/routine/places/${placeId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  submitAnomalyFeedback: (
    anomalyId: string,
    payload: { action: FeedbackAction; note?: string; place_name?: string; place_category?: string }
  ) =>
    request<RoutineAnomalyItem>(`/gps/routine/anomalies/${anomalyId}/feedback`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateRoutineSettings: (deviceId: string, payload: Partial<RoutineAlertSettingItem>) =>
    request<RoutineAlertSettingItem>(`/gps/routine/devices/${deviceId}/settings`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
};
