import {
  ActivityTransitionEvent,
  AdaptiveLabError,
  AdaptiveLabPoint,
  AdaptiveLabSession,
  AdaptiveLabSummary,
  SamplingPeriodChangeEvent,
} from '../../types/adaptiveLab';

const DB_NAME = 'elderly_care_adaptive_lab_v1';
const DB_VERSION = 1;
const STORE_NAME = 'lab_sessions';
const FALLBACK_KEY = 'elderly_care_adaptive_lab_sessions_fallback';

function openLabDb(): Promise<IDBDatabase | null> {
  return new Promise((resolve) => {
    if (typeof indexedDB === 'undefined') {
      resolve(null);
      return;
    }
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME, { keyPath: 'session_id' });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

function readFallback(): AdaptiveLabSession[] {
  try {
    const raw = localStorage.getItem(FALLBACK_KEY);
    return raw ? (JSON.parse(raw) as AdaptiveLabSession[]) : [];
  } catch {
    return [];
  }
}

function writeFallback(list: AdaptiveLabSession[]): void {
  try {
    localStorage.setItem(FALLBACK_KEY, JSON.stringify(list));
  } catch {
    // ignore quota errors
  }
}

export async function saveLabSession(session: AdaptiveLabSession): Promise<void> {
  const db = await openLabDb();
  if (!db) {
    const existing = readFallback().filter((s) => s.session_id !== session.session_id);
    existing.unshift(session);
    writeFallback(existing);
    return;
  }
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    tx.objectStore(STORE_NAME).put(session);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function listLabSessions(): Promise<AdaptiveLabSession[]> {
  const db = await openLabDb();
  if (!db) {
    return readFallback().sort((a, b) => Date.parse(b.start_time) - Date.parse(a.start_time));
  }
  return new Promise<AdaptiveLabSession[]>((resolve) => {
    const tx = db.transaction(STORE_NAME, 'readonly');
    const req = tx.objectStore(STORE_NAME).getAll();
    req.onsuccess = () => {
      const list = (req.result as AdaptiveLabSession[]) || [];
      list.sort((a, b) => Date.parse(b.start_time) - Date.parse(a.start_time));
      resolve(list);
    };
    req.onerror = () => resolve([]);
  });
}

export async function deleteLabSession(sessionId: string): Promise<void> {
  const db = await openLabDb();
  if (!db) {
    writeFallback(readFallback().filter((s) => s.session_id !== sessionId));
    return;
  }
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    tx.objectStore(STORE_NAME).delete(sessionId);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

function percentile(sorted: number[], p: number): number | null {
  if (!sorted.length) return null;
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return Number(sorted[idx].toFixed(2));
}

export function computeSessionSummary(params: {
  startTimeIso: string;
  endTimeIso: string | null;
  points: AdaptiveLabPoint[];
  transitions: ActivityTransitionEvent[];
  periodChanges: SamplingPeriodChangeEvent[];
  errors: AdaptiveLabError[];
  batteryStart: number | null;
  batteryEnd: number | null;
}): AdaptiveLabSummary {
  const { startTimeIso, endTimeIso, points, transitions, periodChanges, errors, batteryStart, batteryEnd } = params;
  const startMs = Date.parse(startTimeIso);
  const endMs = endTimeIso ? Date.parse(endTimeIso) : Date.now();
  const durationSec = Math.max(0, Math.round((endMs - startMs) / 1000));
  const durationMin = durationSec / 60;
  const durationHours = durationSec / 3600;

  const accuracies = points
    .map((p) => p.accuracy_m)
    .filter((v): v is number => v !== null && Number.isFinite(v))
    .sort((a, b) => a - b);

  const intervals = points
    .map((p) => p.sampling_interval_sec)
    .filter((v): v is number => v !== null && Number.isFinite(v));

  const latencies = points
    .map((p) => p.latency_ms)
    .filter((v): v is number => v !== null && Number.isFinite(v));

  const totalDist = points.reduce((acc, p) => acc + (p.distance_from_prev_m || 0), 0);
  const dataGapCount = intervals.filter((dt) => dt > 30).length;

  const medianAcc =
    accuracies.length > 0
      ? Number(
          (accuracies.length % 2 === 1
            ? accuracies[Math.floor(accuracies.length / 2)]
            : (accuracies[accuracies.length / 2 - 1] + accuracies[accuracies.length / 2]) / 2
          ).toFixed(2)
        )
      : null;

  const p95Acc = percentile(accuracies, 95);
  const avgInterval =
    intervals.length > 0 ? Number((intervals.reduce((a, b) => a + b, 0) / intervals.length).toFixed(2)) : null;
  const avgLatency =
    latencies.length > 0 ? Number((latencies.reduce((a, b) => a + b, 0) / latencies.length).toFixed(1)) : null;

  let batteryConsumption: number | null = null;
  let batteryPerHour: number | null = null;
  if (batteryStart !== null && batteryEnd !== null && Number.isFinite(batteryStart) && Number.isFinite(batteryEnd)) {
    batteryConsumption = Number((batteryStart - batteryEnd).toFixed(2));
    if (durationHours >= 1 / 120) {
      // At least 30 seconds before extrapolating hourly rate
      batteryPerHour = Number((batteryConsumption / durationHours).toFixed(2));
    }
  }

  return {
    total_samples: points.length,
    samples_per_minute: durationMin > 0 ? Number((points.length / durationMin).toFixed(2)) : 0,
    duration_sec: durationSec,
    avg_sampling_interval_sec: avgInterval,
    median_accuracy_m: medianAcc,
    p95_accuracy_m: p95Acc,
    total_distance_m: Number(totalDist.toFixed(2)),
    avg_latency_ms: avgLatency,
    timeout_count: errors.filter((e) => e.is_timeout).length,
    error_count: errors.length,
    data_gap_count: dataGapCount,
    state_change_count: transitions.length,
    period_change_count: periodChanges.length,
    battery_consumption_pct: batteryConsumption,
    battery_per_hour_pct: batteryPerHour,
  };
}

export function buildSessionCsv(session: AdaptiveLabSession): string {
  const header = [
    'session_id',
    'method',
    'index',
    'recorded_at_utc',
    'requested_at_utc',
    'latency_ms',
    'latitude',
    'longitude',
    'accuracy_m',
    'altitude_m',
    'speed_mps',
    'derived_speed_mps',
    'speed_source',
    'heading_deg',
    'sampling_interval_sec',
    'distance_from_prev_m',
    'activity_state',
    'candidate_state',
    'active_period_sec',
  ].join(',');

  const rows = session.location_records.map((p) =>
    [
      session.session_id,
      session.method,
      p.index,
      p.recorded_at,
      p.requested_at,
      p.latency_ms ?? '',
      p.latitude,
      p.longitude,
      p.accuracy_m ?? '',
      p.altitude_m ?? '',
      p.speed_mps ?? '',
      p.derived_speed_mps ?? '',
      p.speed_source,
      p.heading_deg ?? '',
      p.sampling_interval_sec ?? '',
      p.distance_from_prev_m,
      p.activity_state,
      p.candidate_state,
      p.active_period_sec ?? '',
    ].join(',')
  );

  return `\ufeff${header}\n${rows.join('\n')}`;
}

export function triggerFileDownload(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
