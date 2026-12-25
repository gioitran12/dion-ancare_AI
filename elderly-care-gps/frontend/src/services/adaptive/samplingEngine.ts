import {
  ActivityState,
  ActivityTransitionEvent,
  AdaptiveLabError,
  AdaptiveLabPoint,
  AdaptiveSamplingConfig,
  EngineLifecycleState,
  SamplingMethod,
  SamplingPeriodChangeEvent,
} from '../../types/adaptiveLab';
import { ActivityDetector } from './activityDetector';

export interface AdaptiveEngineCallbacks {
  onPoint: (point: AdaptiveLabPoint) => void;
  onStateTransition: (ev: ActivityTransitionEvent) => void;
  onPeriodChange: (ev: SamplingPeriodChangeEvent) => void;
  onError: (err: AdaptiveLabError) => void;
  onLifecycleChange: (state: EngineLifecycleState) => void;
}

/**
 * Independent Adaptive GPS Sampling Engine supporting 3 mutually-exclusive methods:
 * - Method A ('continuous'): navigator.geolocation.watchPosition()
 * - Method B ('fixed'): navigator.geolocation.getCurrentPosition() on fixed period
 * - Method C ('adaptive'): ActivityDetector + dynamic sampling period adjustment
 *
 * Guarantees:
 * - Never creates duplicate watchers or duplicate timers.
 * - Never fires overlapping getCurrentPosition requests.
 * - Properly releases all watchers & timers on stop() / dispose().
 */
export class AdaptiveSamplingEngine {
  private method: SamplingMethod = 'adaptive';
  private config: AdaptiveSamplingConfig;
  private detector: ActivityDetector;
  private callbacks: AdaptiveEngineCallbacks;

  private lifecycle: EngineLifecycleState = 'idle';
  private watchId: number | null = null;
  private timerId: ReturnType<typeof setTimeout> | null = null;
  private inFlight = false;
  private sampleIndex = 0;
  private lastSampleMs: number | null = null;
  private currentPeriodSec: number | null = null;
  private lastWatchRequestIso: string | null = null;

  constructor(config: AdaptiveSamplingConfig, callbacks: AdaptiveEngineCallbacks) {
    this.config = { ...config };
    this.detector = new ActivityDetector(this.config);
    this.callbacks = callbacks;
  }

  getLifecycle(): EngineLifecycleState {
    return this.lifecycle;
  }

  getCurrentPeriodSec(): number | null {
    return this.currentPeriodSec;
  }

  getCurrentActivityState(): ActivityState {
    return this.detector.getState();
  }

  hasActiveWatcher(): boolean {
    return this.watchId !== null;
  }

  hasActiveTimer(): boolean {
    return this.timerId !== null;
  }

  isRequestInFlight(): boolean {
    return this.inFlight;
  }

  updateConfig(config: AdaptiveSamplingConfig): void {
    this.config = { ...config };
    this.detector.updateConfig(this.config);
    if (this.lifecycle === 'running' && this.method === 'fixed') {
      const clamped = this.clampPeriod(this.config.fixedPeriodSec);
      if (clamped !== this.currentPeriodSec) {
        this.recordPeriodChange(clamped, this.detector.getState(), 'Người dùng thay đổi chu kỳ cố định');
      }
    }
  }

  private clampPeriod(sec: number): number {
    return Math.max(this.config.minPeriodSec, Math.min(this.config.maxPeriodSec, Math.round(sec)));
  }

  private periodForActivity(state: ActivityState): number {
    switch (state) {
      case 'STATIONARY':
        return this.clampPeriod(this.config.stationaryPeriodSec);
      case 'WALKING':
        return this.clampPeriod(this.config.walkingPeriodSec);
      case 'MOVING_FAST':
        return this.clampPeriod(this.config.movingFastPeriodSec);
      default:
        return this.clampPeriod(this.config.unknownPeriodSec);
    }
  }

  private recordPeriodChange(newPeriod: number, state: ActivityState, reason: string): void {
    const prev = this.currentPeriodSec;
    this.currentPeriodSec = newPeriod;
    if (prev !== newPeriod) {
      this.callbacks.onPeriodChange({
        timestamp: new Date().toISOString(),
        from_period_sec: prev,
        to_period_sec: newPeriod,
        activity_state: state,
        reason,
      });
    }
  }

  private clearHandles(): void {
    if (this.watchId !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      navigator.geolocation.clearWatch(this.watchId);
      this.watchId = null;
    }
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    this.inFlight = false;
  }

  private setLifecycle(next: EngineLifecycleState): void {
    this.lifecycle = next;
    this.callbacks.onLifecycleChange(next);
  }

  start(method: SamplingMethod, config?: AdaptiveSamplingConfig): boolean {
    // Strictly stop any previous watcher/timer so only 1 method can ever run at a time
    this.clearHandles();
    if (config) {
      this.config = { ...config };
      this.detector.updateConfig(this.config);
    }
    this.method = method;
    this.detector.reset();
    this.sampleIndex = 0;
    this.lastSampleMs = null;
    this.currentPeriodSec = null;

    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      this.callbacks.onError({
        timestamp: new Date().toISOString(),
        code: 'GEOLOCATION_UNSUPPORTED',
        message: 'Trình duyệt không hỗ trợ HTML5 Geolocation API.',
        is_timeout: false,
      });
      this.setLifecycle('idle');
      return false;
    }

    this.setLifecycle('running');
    this.beginCollectionLoop();
    return true;
  }

  pause(): void {
    if (this.lifecycle !== 'running') return;
    this.clearHandles();
    this.setLifecycle('paused');
  }

  resume(): void {
    if (this.lifecycle !== 'paused') return;
    this.setLifecycle('running');
    this.beginCollectionLoop();
  }

  stop(): void {
    this.clearHandles();
    this.setLifecycle('stopped');
  }

  reset(): void {
    this.clearHandles();
    this.detector.reset();
    this.sampleIndex = 0;
    this.lastSampleMs = null;
    this.currentPeriodSec = null;
    this.setLifecycle('idle');
  }

  dispose(): void {
    this.clearHandles();
    this.lifecycle = 'stopped';
  }

  private beginCollectionLoop(): void {
    this.clearHandles();
    if (this.method === 'continuous') {
      this.currentPeriodSec = null;
      this.lastWatchRequestIso = new Date().toISOString();
      this.watchId = navigator.geolocation.watchPosition(
        (pos) => this.handlePosition(pos, this.lastWatchRequestIso || new Date().toISOString(), true),
        (err) => this.handleGeoError(err),
        {
          enableHighAccuracy: true,
          maximumAge: 0,
          timeout: this.config.timeoutMs,
        }
      );
      return;
    }

    if (this.method === 'fixed') {
      const period = this.clampPeriod(this.config.fixedPeriodSec);
      this.recordPeriodChange(period, this.detector.getState(), `Khởi tạo chu kỳ cố định ${period}s`);
    } else {
      const initPeriod = this.periodForActivity(this.detector.getState());
      this.recordPeriodChange(initPeriod, this.detector.getState(), `Khởi tạo chu kỳ thích ứng (${this.detector.getState()}: ${initPeriod}s)`);
    }

    // Immediate first sample, then schedule subsequent single-flight timers
    this.triggerSingleSample();
  }

  private scheduleNextPoll(): void {
    if (this.lifecycle !== 'running' || this.method === 'continuous') return;
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    const periodSec =
      this.method === 'fixed'
        ? this.clampPeriod(this.config.fixedPeriodSec)
        : this.currentPeriodSec ?? this.periodForActivity(this.detector.getState());
    this.timerId = setTimeout(() => {
      this.timerId = null;
      this.triggerSingleSample();
    }, periodSec * 1000);
  }

  private triggerSingleSample(): void {
    if (this.lifecycle !== 'running' || this.inFlight) return;
    this.inFlight = true;
    const requestedAtIso = new Date().toISOString();

    navigator.geolocation.getCurrentPosition(
      (pos) => {
        this.inFlight = false;
        if (this.lifecycle !== 'running') return;
        this.handlePosition(pos, requestedAtIso, false);
        this.scheduleNextPoll();
      },
      (err) => {
        this.inFlight = false;
        if (this.lifecycle !== 'running') return;
        this.handleGeoError(err);
        // Stop automatically if permission was explicitly denied; otherwise retry on next cycle
        if (err.code === 1) {
          this.stop();
        } else {
          this.scheduleNextPoll();
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 0,
        timeout: this.config.timeoutMs,
      }
    );
  }

  private handlePosition(pos: GeolocationPosition, requestedAtIso: string, isWatch: boolean): void {
    const nowMs = Date.now();
    const recMs = Number.isFinite(pos.timestamp) && pos.timestamp > 0 ? pos.timestamp : nowMs;
    const reqMs = Date.parse(requestedAtIso);
    const latencyMs = !isWatch && Number.isFinite(reqMs) ? Math.max(0, nowMs - reqMs) : null;

    const samplingIntervalSec =
      this.lastSampleMs !== null ? Number(Math.max(0, (recMs - this.lastSampleMs) / 1000).toFixed(2)) : null;
    this.lastSampleMs = recMs;

    const prevState = this.detector.getState();
    const detection = this.detector.processSample({
      latitude: pos.coords.latitude,
      longitude: pos.coords.longitude,
      accuracy_m: Number.isFinite(pos.coords.accuracy) ? pos.coords.accuracy : null,
      speed_mps: pos.coords.speed !== null && Number.isFinite(pos.coords.speed) ? pos.coords.speed : null,
      heading_deg: pos.coords.heading !== null && Number.isFinite(pos.coords.heading) ? pos.coords.heading : null,
      timestampMs: recMs,
    });

    this.sampleIndex += 1;

    if (detection.stateChanged) {
      this.callbacks.onStateTransition({
        timestamp: new Date(recMs).toISOString(),
        from_state: prevState,
        to_state: detection.confirmedState,
        reason: detection.reason,
        sample_index: this.sampleIndex,
      });

      if (this.method === 'adaptive') {
        const nextPeriod = this.periodForActivity(detection.confirmedState);
        this.recordPeriodChange(
          nextPeriod,
          detection.confirmedState,
          `Trạng thái đổi ${prevState} → ${detection.confirmedState} (${detection.reason})`
        );
      }
    }

    const point: AdaptiveLabPoint = {
      event_id: `lab-${recMs}-${this.sampleIndex}`,
      index: this.sampleIndex,
      recorded_at: new Date(recMs).toISOString(),
      requested_at: requestedAtIso,
      latency_ms: latencyMs,
      latitude: pos.coords.latitude,
      longitude: pos.coords.longitude,
      accuracy_m: Number.isFinite(pos.coords.accuracy) ? pos.coords.accuracy : null,
      altitude_m: pos.coords.altitude !== null && Number.isFinite(pos.coords.altitude) ? pos.coords.altitude : null,
      speed_mps: pos.coords.speed !== null && Number.isFinite(pos.coords.speed) ? pos.coords.speed : null,
      derived_speed_mps: detection.derivedSpeedMps,
      speed_source: detection.speedSource,
      heading_deg: pos.coords.heading !== null && Number.isFinite(pos.coords.heading) ? pos.coords.heading : null,
      sampling_interval_sec: samplingIntervalSec,
      distance_from_prev_m: detection.distanceFromPrevM,
      activity_state: detection.confirmedState,
      candidate_state: detection.candidateState,
      active_period_sec: this.currentPeriodSec,
      source: 'browser_real',
    };

    this.callbacks.onPoint(point);
    if (isWatch) {
      this.lastWatchRequestIso = new Date().toISOString();
    }
  }

  private handleGeoError(err: GeolocationPositionError): void {
    let code = 'GEO_UNKNOWN';
    let message = err.message || 'Lỗi định vị Geolocation.';
    let isTimeout = false;

    if (err.code === 1) {
      code = 'PERMISSION_DENIED';
      message = 'Người dùng đã từ chối quyền truy cập vị trí trên trình duyệt.';
    } else if (err.code === 2) {
      code = 'POSITION_UNAVAILABLE';
      message = 'Không thể xác định vị trí (mất tín hiệu GPS/Wi-Fi).';
    } else if (err.code === 3) {
      code = 'TIMEOUT';
      message = `Hết thời gian chờ định vị (${Math.round(this.config.timeoutMs / 1000)}s).`;
      isTimeout = true;
    }

    this.callbacks.onError({
      timestamp: new Date().toISOString(),
      code,
      message,
      is_timeout: isTimeout,
    });
  }
}
