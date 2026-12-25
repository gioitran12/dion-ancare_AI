import { ActivityState, AdaptiveSamplingConfig } from '../../types/adaptiveLab';

export interface ActivitySampleInput {
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  timestampMs: number;
}

export interface ActivityDetectionResult {
  confirmedState: ActivityState;
  candidateState: ActivityState;
  derivedSpeedMps: number | null;
  effectiveSpeedMps: number | null;
  speedSource: 'reported' | 'derived' | 'none';
  distanceFromPrevM: number;
  dtSec: number | null;
  stateChanged: boolean;
  reason: string;
}

const EARTH_RADIUS_M = 6371000.0;

export function haversineMeters(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

/**
 * Modular Activity Detector with multi-sample smoothing and hysteresis.
 * - Never classifies from a single isolated point.
 * - Checks GPS accuracy reliability before classifying (falls back to UNKNOWN if poor).
 * - Never assumes speed === null means STATIONARY; computes derived speed from Haversine/dt
 *   and explicitly marks speedSource = 'derived'.
 * - Requires `confirmationSamples` consecutive matching candidates before switching state.
 */
export class ActivityDetector {
  private config: AdaptiveSamplingConfig;
  private confirmedState: ActivityState = 'UNKNOWN';
  private pendingCandidate: ActivityState | null = null;
  private pendingCount = 0;
  private window: ActivitySampleInput[] = [];
  private readonly maxWindowSize = 5;

  constructor(config: AdaptiveSamplingConfig) {
    this.config = { ...config };
  }

  updateConfig(config: AdaptiveSamplingConfig): void {
    this.config = { ...config };
  }

  reset(): void {
    this.confirmedState = 'UNKNOWN';
    this.pendingCandidate = null;
    this.pendingCount = 0;
    this.window = [];
  }

  getState(): ActivityState {
    return this.confirmedState;
  }

  processSample(sample: ActivitySampleInput): ActivityDetectionResult {
    const prev = this.window.length > 0 ? this.window[this.window.length - 1] : null;
    let distanceFromPrevM = 0;
    let dtSec: number | null = null;
    let derivedSpeedMps: number | null = null;

    if (prev) {
      distanceFromPrevM = haversineMeters(prev.latitude, prev.longitude, sample.latitude, sample.longitude);
      const dt = (sample.timestampMs - prev.timestampMs) / 1000;
      if (dt > 0) {
        dtSec = Number(dt.toFixed(3));
        derivedSpeedMps = Number((distanceFromPrevM / dt).toFixed(3));
      }
    }

    this.window.push(sample);
    if (this.window.length > this.maxWindowSize) {
      this.window.shift();
    }

    // Determine effective speed without ever assuming null === 0 (stationary)
    let effectiveSpeedMps: number | null = null;
    let speedSource: 'reported' | 'derived' | 'none' = 'none';
    if (sample.speed_mps !== null && Number.isFinite(sample.speed_mps) && sample.speed_mps >= 0) {
      effectiveSpeedMps = sample.speed_mps;
      speedSource = 'reported';
    } else if (derivedSpeedMps !== null && Number.isFinite(derivedSpeedMps)) {
      effectiveSpeedMps = derivedSpeedMps;
      speedSource = 'derived';
    }

    // 1. Accuracy & sample-count reliability guard
    let candidateState: ActivityState = 'UNKNOWN';
    let candidateReason = 'Chưa đủ số mẫu liên tiếp để phân loại tin cậy';

    if (sample.accuracy_m !== null && sample.accuracy_m > this.config.minConfidenceAccuracyM) {
      candidateState = 'UNKNOWN';
      candidateReason = `Sai số GPS lớn (${sample.accuracy_m.toFixed(1)}m > ${this.config.minConfidenceAccuracyM}m) — không đủ tin cậy`;
    } else if (this.window.length < 2) {
      candidateState = 'UNKNOWN';
      candidateReason = 'Mới nhận mẫu đầu tiên — cần tối thiểu 2 mẫu liên tiếp';
    } else if (effectiveSpeedMps === null) {
      candidateState = 'UNKNOWN';
      candidateReason = 'Không có tốc độ thiết bị và không thể suy ra tốc độ từ timestamp';
    } else {
      // Compute multi-sample window speed & net displacement to suppress single-point GPS drift
      const oldest = this.window[0];
      const winDt = (sample.timestampMs - oldest.timestampMs) / 1000;
      const netDisp = haversineMeters(oldest.latitude, oldest.longitude, sample.latitude, sample.longitude);
      const winAvgSpeed = winDt > 0 ? netDisp / winDt : effectiveSpeedMps;

      // Blend instantaneous effective speed with multi-sample net speed
      const blendedSpeed =
        speedSource === 'reported'
          ? 0.65 * effectiveSpeedMps + 0.35 * winAvgSpeed
          : 0.4 * effectiveSpeedMps + 0.6 * winAvgSpeed;

      // Also guard stationary drift: if net displacement across window < max(4m, 0.5*accuracy) & blendedSpeed <= stationary threshold
      const driftFloorM = Math.max(4.0, (sample.accuracy_m ?? 10) * 0.45);
      if (
        blendedSpeed <= this.config.stationarySpeedMaxMps ||
        (winDt >= 6 && netDisp <= driftFloorM && effectiveSpeedMps <= this.config.stationarySpeedMaxMps * 1.5)
      ) {
        candidateState = 'STATIONARY';
        candidateReason = `Tốc độ ước tính thấp (${blendedSpeed.toFixed(2)} m/s, dịch chuyển cửa sổ ${netDisp.toFixed(1)}m)`;
      } else if (blendedSpeed <= this.config.walkingSpeedMaxMps) {
        candidateState = 'WALKING';
        candidateReason = `Tốc độ vùng đi bộ (${blendedSpeed.toFixed(2)} m/s, nguồn: ${speedSource === 'reported' ? 'thiết bị' : 'suy ra'})`;
      } else {
        candidateState = 'MOVING_FAST';
        candidateReason = `Tốc độ di chuyển nhanh (${blendedSpeed.toFixed(2)} m/s > ${this.config.walkingSpeedMaxMps} m/s)`;
      }
    }

    // 2. Hysteresis confirmation: require `confirmationSamples` consecutive matching candidates
    let stateChanged = false;
    let reason = candidateReason;
    const needed = Math.max(1, Math.round(this.config.confirmationSamples));

    if (candidateState === this.confirmedState) {
      this.pendingCandidate = null;
      this.pendingCount = 0;
    } else {
      if (this.pendingCandidate === candidateState) {
        this.pendingCount += 1;
      } else {
        this.pendingCandidate = candidateState;
        this.pendingCount = 1;
      }
      if (this.pendingCount >= needed) {
        const prevState = this.confirmedState;
        this.confirmedState = candidateState;
        this.pendingCandidate = null;
        this.pendingCount = 0;
        stateChanged = true;
        reason = `Xác nhận chuyển ${prevState} → ${candidateState} sau ${needed} mẫu liên tiếp (${candidateReason})`;
      } else {
        reason = `Đang chờ xác nhận ${candidateState} (${this.pendingCount}/${needed} mẫu) — giữ ${this.confirmedState}`;
      }
    }

    return {
      confirmedState: this.confirmedState,
      candidateState,
      derivedSpeedMps,
      effectiveSpeedMps,
      speedSource,
      distanceFromPrevM: Number(distanceFromPrevM.toFixed(2)),
      dtSec,
      stateChanged,
      reason,
    };
  }
}
