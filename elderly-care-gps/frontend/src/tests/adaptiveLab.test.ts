import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ActivityDetector } from '../services/adaptive/activityDetector';
import { computeSessionSummary } from '../services/adaptive/labStorage';
import { AdaptiveSamplingEngine } from '../services/adaptive/samplingEngine';
import { DEFAULT_ADAPTIVE_CONFIG } from '../types/adaptiveLab';

function makePos(lat: number, lon: number, acc: number, speed: number | null, tsMs: number): GeolocationPosition {
  return {
    coords: {
      latitude: lat,
      longitude: lon,
      accuracy: acc,
      altitude: 10,
      altitudeAccuracy: null,
      heading: null,
      speed,
      toJSON: () => ({}),
    },
    timestamp: tsMs,
    toJSON: () => ({}),
  };
}

describe('Phase 3 – ActivityDetector (Hysteresis & Reliability)', () => {
  it('classifies UNKNOWN on first sample and on poor accuracy (>50m)', () => {
    const det = new ActivityDetector(DEFAULT_ADAPTIVE_CONFIG);
    const r1 = det.processSample({ latitude: 21.01, longitude: 105.78, accuracy_m: 8, speed_mps: 1.2, heading_deg: null, timestampMs: 1000 });
    expect(r1.confirmedState).toBe('UNKNOWN');

    const r2 = det.processSample({ latitude: 21.0101, longitude: 105.78, accuracy_m: 85, speed_mps: 1.2, heading_deg: null, timestampMs: 6000 });
    expect(r2.candidateState).toBe('UNKNOWN');
    expect(r2.confirmedState).toBe('UNKNOWN');
  });

  it('requires consecutive hysteresis samples and resists single-sample noise', () => {
    const det = new ActivityDetector({ ...DEFAULT_ADAPTIVE_CONFIG, confirmationSamples: 3 });
    let t = 10000;
    // Feed 1 initial point
    det.processSample({ latitude: 21.01, longitude: 105.78, accuracy_m: 6, speed_mps: 1.2, heading_deg: null, timestampMs: t });

    // 2 walking samples -> still pending (not yet 3)
    t += 5000;
    let res = det.processSample({ latitude: 21.01006, longitude: 105.78, accuracy_m: 6, speed_mps: 1.2, heading_deg: null, timestampMs: t });
    expect(res.confirmedState).toBe('UNKNOWN');
    t += 5000;
    res = det.processSample({ latitude: 21.01012, longitude: 105.78, accuracy_m: 6, speed_mps: 1.2, heading_deg: null, timestampMs: t });
    expect(res.confirmedState).toBe('UNKNOWN');
    // 3rd walking sample -> confirms WALKING!
    t += 5000;
    res = det.processSample({ latitude: 21.01018, longitude: 105.78, accuracy_m: 6, speed_mps: 1.3, heading_deg: null, timestampMs: t });
    expect(res.confirmedState).toBe('WALKING');
    expect(res.stateChanged).toBe(true);

    // Single noisy fast spike should NOT flip out of WALKING
    t += 5000;
    const spike = det.processSample({ latitude: 21.0106, longitude: 105.78, accuracy_m: 8, speed_mps: 7.0, heading_deg: null, timestampMs: t });
    expect(spike.confirmedState).toBe('WALKING');
    expect(spike.stateChanged).toBe(false);
  });

  it('never treats speed=null as stationary when coordinates are moving (uses derived speed)', () => {
    const det = new ActivityDetector({ ...DEFAULT_ADAPTIVE_CONFIG, confirmationSamples: 2 });
    let lat = 21.01;
    let t = 10000;
    det.processSample({ latitude: lat, longitude: 105.78, accuracy_m: 5, speed_mps: null, heading_deg: null, timestampMs: t });
    for (let i = 0; i < 3; i++) {
      lat += 0.00045; // ~50m in 5s => ~10 m/s
      t += 5000;
      const r = det.processSample({ latitude: lat, longitude: 105.78, accuracy_m: 5, speed_mps: null, heading_deg: null, timestampMs: t });
      expect(r.speedSource).toBe('derived');
      expect(r.derivedSpeedMps).toBeGreaterThan(5);
    }
    expect(det.getState()).toBe('MOVING_FAST');
  });
});

describe('Phase 3 – AdaptiveSamplingEngine (Lifecycle, No Duplicates, Errors, Isolation)', () => {
  const watchMock = vi.fn();
  const clearWatchMock = vi.fn();
  const getCurrentMock = vi.fn();
  const fetchSpy = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    watchMock.mockReset().mockReturnValue(42);
    clearWatchMock.mockReset();
    getCurrentMock.mockReset();
    fetchSpy.mockReset();
    vi.stubGlobal('fetch', fetchSpy);
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        watchPosition: watchMock,
        clearWatch: clearWatchMock,
        getCurrentPosition: getCurrentMock,
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('prevents duplicate watchers and cleans up properly on stop()', () => {
    const engine = new AdaptiveSamplingEngine(DEFAULT_ADAPTIVE_CONFIG, {
      onPoint: vi.fn(),
      onStateTransition: vi.fn(),
      onPeriodChange: vi.fn(),
      onError: vi.fn(),
      onLifecycleChange: vi.fn(),
    });

    engine.start('continuous');
    expect(watchMock).toHaveBeenCalledTimes(1);
    expect(engine.hasActiveWatcher()).toBe(true);

    // Starting again clears previous watch first (no duplicate watcher!)
    engine.start('continuous');
    expect(clearWatchMock).toHaveBeenCalledWith(42);
    expect(watchMock).toHaveBeenCalledTimes(2);

    engine.stop();
    expect(clearWatchMock).toHaveBeenCalledTimes(2);
    expect(engine.hasActiveWatcher()).toBe(false);
    // Strict production isolation: zero backend fetch calls made
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('prevents overlapping getCurrentPosition requests and handles timeout & permission denial', () => {
    const onError = vi.fn();
    let pendingSuccess: ((p: GeolocationPosition) => void) | undefined;
    let pendingError: ((e: GeolocationPositionError) => void) | undefined;

    getCurrentMock.mockImplementation((ok: (p: GeolocationPosition) => void, err: (e: GeolocationPositionError) => void) => {
      pendingSuccess = ok;
      pendingError = err;
    });

    const engine = new AdaptiveSamplingEngine({ ...DEFAULT_ADAPTIVE_CONFIG, fixedPeriodSec: 5 }, {
      onPoint: vi.fn(),
      onStateTransition: vi.fn(),
      onPeriodChange: vi.fn(),
      onError,
      onLifecycleChange: vi.fn(),
    });

    engine.start('fixed');
    expect(getCurrentMock).toHaveBeenCalledTimes(1);
    expect(engine.isRequestInFlight()).toBe(true);

    // Even if 10 seconds pass while request is still in-flight, no overlapping request is fired
    vi.advanceTimersByTime(10000);
    expect(getCurrentMock).toHaveBeenCalledTimes(1);

    // Simulate timeout error (code 3) -> logs timeout and schedules next poll after 5s
    (pendingError as ((e: GeolocationPositionError) => void) | undefined)?.({
      code: 3,
      message: 'Timeout expired',
      PERMISSION_DENIED: 1,
      POSITION_UNAVAILABLE: 2,
      TIMEOUT: 3,
    });
    expect(onError).toHaveBeenCalledWith(expect.objectContaining({ code: 'TIMEOUT', is_timeout: true }));
    expect(engine.getLifecycle()).toBe('running');

    vi.advanceTimersByTime(5000);
    expect(getCurrentMock).toHaveBeenCalledTimes(2);

    // Simulate permission denied (code 1) -> stops engine cleanly
    (pendingError as ((e: GeolocationPositionError) => void) | undefined)?.({
      code: 1,
      message: 'Denied',
      PERMISSION_DENIED: 1,
      POSITION_UNAVAILABLE: 2,
      TIMEOUT: 3,
    });
    expect(onError).toHaveBeenCalledWith(expect.objectContaining({ code: 'PERMISSION_DENIED' }));
    expect(engine.getLifecycle()).toBe('stopped');
    expect(pendingSuccess).toBeDefined();
  });

  it('adjusts sampling period dynamically in adaptive mode when state transitions', () => {
    const onPeriodChange = vi.fn();
    let idx = 0;
    const baseTs = 1700000000000;
    getCurrentMock.mockImplementation((ok: (p: GeolocationPosition) => void) => {
      idx += 1;
      // Moving fast ~10 m/s
      ok(makePos(21.01 + idx * 0.0005, 105.78, 5, 8.5, baseTs + idx * 5000));
    });

    const engine = new AdaptiveSamplingEngine(
      { ...DEFAULT_ADAPTIVE_CONFIG, confirmationSamples: 2, unknownPeriodSec: 10, movingFastPeriodSec: 5 },
      {
        onPoint: vi.fn(),
        onStateTransition: vi.fn(),
        onPeriodChange,
        onError: vi.fn(),
        onLifecycleChange: vi.fn(),
      }
    );

    engine.start('adaptive');
    expect(engine.getCurrentPeriodSec()).toBe(10); // initial UNKNOWN period

    // Advance 2 polls (10s each) so 3 samples arrive -> confirms MOVING_FAST -> period drops to 5s
    vi.advanceTimersByTime(10000);
    vi.advanceTimersByTime(10000);
    expect(engine.getCurrentActivityState()).toBe('MOVING_FAST');
    expect(engine.getCurrentPeriodSec()).toBe(5);
    expect(onPeriodChange).toHaveBeenCalledWith(expect.objectContaining({ to_period_sec: 5, activity_state: 'MOVING_FAST' }));

    engine.dispose();
    expect(engine.hasActiveTimer()).toBe(false);
  });

  it('computes battery consumption accurately and returns null when battery inputs are absent', () => {
    const s1 = computeSessionSummary({
      startTimeIso: '2026-12-14T00:00:00Z',
      endTimeIso: '2026-12-14T00:30:00Z',
      points: [],
      transitions: [],
      periodChanges: [],
      errors: [],
      batteryStart: 90,
      batteryEnd: 86,
    });
    expect(s1.battery_consumption_pct).toBe(4);
    expect(s1.battery_per_hour_pct).toBe(8);

    const s2 = computeSessionSummary({
      startTimeIso: '2026-12-14T00:00:00Z',
      endTimeIso: '2026-12-14T00:30:00Z',
      points: [],
      transitions: [],
      periodChanges: [],
      errors: [],
      batteryStart: null,
      batteryEnd: null,
    });
    expect(s2.battery_consumption_pct).toBeNull();
    expect(s2.battery_per_hour_pct).toBeNull();
  });
});
