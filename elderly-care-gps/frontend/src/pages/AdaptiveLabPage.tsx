import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  BookOpen,
  CheckSquare,
  Download,
  Eye,
  Gauge,
  Pause,
  Play,
  RotateCcw,
  Sliders,
  Square,
  Trash2,
  Wifi,
  WifiOff,
  Zap,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import {
  buildSessionCsv,
  computeSessionSummary,
  deleteLabSession,
  listLabSessions,
  saveLabSession,
  triggerFileDownload,
} from '../services/adaptive/labStorage';
import { AdaptiveSamplingEngine } from '../services/adaptive/samplingEngine';
import {
  ActivityState,
  ActivityTransitionEvent,
  AdaptiveDeviceInfo,
  AdaptiveLabError,
  AdaptiveLabPoint,
  AdaptiveLabSession,
  AdaptiveSamplingConfig,
  DEFAULT_ADAPTIVE_CONFIG,
  EngineLifecycleState,
  SamplingMethod,
  SamplingPeriodChangeEvent,
} from '../types/adaptiveLab';
import { LocationRecord } from '../types/gps';
import { formatCoordinate, formatDistance, formatVietnamTime } from '../utils/format';

const METHOD_META: Record<SamplingMethod, { title: string; subtitle: string; badge: string }> = {
  continuous: {
    title: 'Phương pháp A — Continuous GPS',
    subtitle: 'navigator.geolocation.watchPosition() (đối chứng)',
    badge: 'Continuous',
  },
  fixed: {
    title: 'Phương pháp B — Fixed Sampling',
    subtitle: 'getCurrentPosition() theo chu kỳ cố định (3–30s)',
    badge: 'Fixed',
  },
  adaptive: {
    title: 'Phương pháp C — Adaptive Sampling',
    subtitle: 'Tự động điều chỉnh chu kỳ theo trạng thái di chuyển',
    badge: 'Adaptive',
  },
};

const ACTIVITY_META: Record<ActivityState, { label: string; numeric: number; badgeClass: string }> = {
  UNKNOWN: { label: 'Không xác định', numeric: 0, badgeClass: 'bg-slate-100 text-slate-700 border-slate-300' },
  STATIONARY: { label: 'Đứng yên', numeric: 1, badgeClass: 'bg-teal-50 text-teal-800 border-teal-300' },
  WALKING: { label: 'Đi bộ', numeric: 2, badgeClass: 'bg-blue-50 text-blue-800 border-blue-300' },
  MOVING_FAST: { label: 'Di chuyển nhanh', numeric: 3, badgeClass: 'bg-purple-50 text-purple-800 border-purple-300' },
};

const FIXED_PERIOD_OPTIONS = [3, 5, 10, 15, 30];

function classifyQuality(acc: number | null): string {
  if (acc === null) return 'UNKNOWN';
  if (acc <= 10) return 'EXCELLENT';
  if (acc <= 30) return 'GOOD';
  if (acc <= 50) return 'MEDIUM';
  if (acc <= 100) return 'POOR';
  return 'VERY_POOR';
}

function toLocationRecords(points: AdaptiveLabPoint[]): LocationRecord[] {
  return points.map((p) => ({
    id: String(p.index),
    event_id: p.event_id,
    device_id: 'adaptive-lab-local',
    session_id: 'adaptive-lab-session',
    schema_version: 1,
    source: 'browser_real',
    latitude: p.latitude,
    longitude: p.longitude,
    accuracy_m: p.accuracy_m,
    altitude_m: p.altitude_m,
    speed_mps: p.speed_mps,
    heading_deg: p.heading_deg,
    recorded_at: p.recorded_at,
    received_at: p.recorded_at,
    quality_status: classifyQuality(p.accuracy_m),
    is_outlier: false,
    rejection_reason: null,
    is_simulated: false,
  }));
}

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}p ${s.toString().padStart(2, '0')}s`;
}

export const AdaptiveLabPage: React.FC = () => {
  const { addToast } = useAuth();

  // Experiment configuration
  const [method, setMethod] = useState<SamplingMethod>('adaptive');
  const [sessionName, setSessionName] = useState('Thử nghiệm iPhone');
  const [config, setConfig] = useState<AdaptiveSamplingConfig>(DEFAULT_ADAPTIVE_CONFIG);
  const [showConfig, setShowConfig] = useState(false);
  const [showGuide, setShowGuide] = useState(false);

  // Live session state
  const [lifecycle, setLifecycle] = useState<EngineLifecycleState>('idle');
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [startTimeIso, setStartTimeIso] = useState<string | null>(null);
  const [endTimeIso, setEndTimeIso] = useState<string | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [isOnline, setIsOnline] = useState(() => (typeof navigator !== 'undefined' ? navigator.onLine : true));

  const [points, setPoints] = useState<AdaptiveLabPoint[]>([]);
  const [transitions, setTransitions] = useState<ActivityTransitionEvent[]>([]);
  const [periodChanges, setPeriodChanges] = useState<SamplingPeriodChangeEvent[]>([]);
  const [errors, setErrors] = useState<AdaptiveLabError[]>([]);
  const [currentActivity, setCurrentActivity] = useState<ActivityState>('UNKNOWN');
  const [currentPeriodSec, setCurrentPeriodSec] = useState<number | null>(null);

  // Manual Battery & Device Environment Monitoring (never fabricated!)
  const [batteryStart, setBatteryStart] = useState<string>('');
  const [batteryEnd, setBatteryEnd] = useState<string>('');
  const [deviceInfo, setDeviceInfo] = useState<AdaptiveDeviceInfo>({
    iphoneModel: 'iPhone',
    iosVersion: '',
    networkType: 'wifi',
    brightnessPct: 50,
    lowPowerMode: false,
    environment: 'outdoor',
    userAgent: typeof navigator !== 'undefined' ? navigator.userAgent : '',
    notes: '',
  });

  // Saved sessions & multi-session comparison
  const [savedSessions, setSavedSessions] = useState<AdaptiveLabSession[]>([]);
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [viewingSessionId, setViewingSessionId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const engineRef = useRef<AdaptiveSamplingEngine | null>(null);

  // Online/offline listener
  useEffect(() => {
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  // Load saved sessions from isolated IndexedDB
  const reloadSessions = async () => {
    const list = await listLabSessions();
    setSavedSessions(list);
    setCompareIds((prev) => {
      const valid = prev.filter((id) => list.some((s) => s.session_id === id));
      return valid.length > 0 ? valid : list.slice(0, 3).map((s) => s.session_id);
    });
  };

  useEffect(() => {
    void reloadSessions();
  }, []);

  // Live elapsed timer while running
  useEffect(() => {
    if (lifecycle !== 'running' || !startTimeIso) return;
    const id = setInterval(() => {
      setElapsedSec(Math.max(0, Math.round((Date.now() - Date.parse(startTimeIso)) / 1000)));
    }, 1000);
    return () => clearInterval(id);
  }, [lifecycle, startTimeIso]);

  // Cleanup watcher & timer strictly on unmount
  useEffect(() => {
    return () => {
      engineRef.current?.dispose();
      engineRef.current = null;
    };
  }, []);

  const parseBatteryNum = (raw: string): number | null => {
    if (raw.trim() === '') return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
  };

  const batStartNum = parseBatteryNum(batteryStart);
  const batEndNum = parseBatteryNum(batteryEnd);

  const liveSummary = useMemo(
    () =>
      computeSessionSummary({
        startTimeIso: startTimeIso || new Date().toISOString(),
        endTimeIso: endTimeIso || (lifecycle === 'running' ? null : startTimeIso),
        points,
        transitions,
        periodChanges,
        errors,
        batteryStart: batStartNum,
        batteryEnd: batEndNum,
      }),
    [startTimeIso, endTimeIso, lifecycle, points, transitions, periodChanges, errors, batStartNum, batEndNum, elapsedSec]
  );

  const handleStart = () => {
    engineRef.current?.dispose();
    const sid = `lab-${Date.now()}`;
    const nowIso = new Date().toISOString();
    setViewingSessionId(null);
    setActiveSessionId(sid);
    setStartTimeIso(nowIso);
    setEndTimeIso(null);
    setElapsedSec(0);
    setPoints([]);
    setTransitions([]);
    setPeriodChanges([]);
    setErrors([]);
    setCurrentActivity('UNKNOWN');
    setCurrentPeriodSec(method === 'continuous' ? null : method === 'fixed' ? config.fixedPeriodSec : config.unknownPeriodSec);

    const engine = new AdaptiveSamplingEngine(config, {
      onPoint: (pt) => {
        setPoints((prev) => [...prev, pt]);
        setCurrentActivity(pt.activity_state);
        setCurrentPeriodSec(pt.active_period_sec);
      },
      onStateTransition: (ev) => {
        setTransitions((prev) => [...prev, ev]);
      },
      onPeriodChange: (ev) => {
        setPeriodChanges((prev) => [...prev, ev]);
        setCurrentPeriodSec(ev.to_period_sec);
      },
      onError: (err) => {
        setErrors((prev) => [...prev, err]);
        addToast('error', `${err.code}: ${err.message}`);
      },
      onLifecycleChange: (st) => {
        setLifecycle(st);
      },
    });
    engineRef.current = engine;
    const ok = engine.start(method, config);
    if (ok) {
      addToast('success', `Đã bắt đầu ${METHOD_META[method].badge} GPS Lab (tách biệt hoàn toàn khỏi DB production).`);
    }
  };

  const handlePause = () => {
    engineRef.current?.pause();
    addToast('info', 'Đã tạm dừng thu thập GPS (watcher/timer đã giải phóng).');
  };

  const handleResume = () => {
    engineRef.current?.resume();
    addToast('info', 'Đã tiếp tục thu thập GPS.');
  };

  const buildCurrentSessionObject = (finalEndIso: string): AdaptiveLabSession => {
    const sid = activeSessionId || `lab-${Date.now()}`;
    const stIso = startTimeIso || finalEndIso;
    const summary = computeSessionSummary({
      startTimeIso: stIso,
      endTimeIso: finalEndIso,
      points,
      transitions,
      periodChanges,
      errors,
      batteryStart: batStartNum,
      batteryEnd: batEndNum,
    });
    return {
      session_id: sid,
      name: sessionName.trim() || `${METHOD_META[method].badge} ${formatVietnamTime(stIso)}`,
      method,
      start_time: stIso,
      end_time: finalEndIso,
      device_info: deviceInfo,
      battery_start: batStartNum,
      battery_end: batEndNum,
      network_type: deviceInfo.networkType,
      sampling_config: { ...config },
      location_records: points,
      activity_states: transitions,
      sampling_intervals: periodChanges,
      errors,
      summary,
    };
  };

  const handleStopAndSave = async () => {
    engineRef.current?.stop();
    const nowIso = new Date().toISOString();
    setEndTimeIso(nowIso);
    const sessionObj = buildCurrentSessionObject(nowIso);
    await saveLabSession(sessionObj);
    await reloadSessions();
    addToast('success', `Đã kết thúc & lưu phiên "${sessionObj.name}" (${sessionObj.location_records.length} điểm) vào IndexedDB riêng.`);
  };

  const handleUpdateSavedBattery = async () => {
    if (!activeSessionId || !startTimeIso) return;
    const sessionObj = buildCurrentSessionObject(endTimeIso || new Date().toISOString());
    await saveLabSession(sessionObj);
    await reloadSessions();
    addToast('success', 'Đã cập nhật thông số pin & môi trường cho phiên hiện tại.');
  };

  const handleReset = () => {
    engineRef.current?.reset();
    setActiveSessionId(null);
    setViewingSessionId(null);
    setStartTimeIso(null);
    setEndTimeIso(null);
    setElapsedSec(0);
    setPoints([]);
    setTransitions([]);
    setPeriodChanges([]);
    setErrors([]);
    setCurrentActivity('UNKNOWN');
    setCurrentPeriodSec(null);
  };

  const handleLoadSession = (s: AdaptiveLabSession) => {
    if (lifecycle === 'running') {
      addToast('error', 'Vui lòng dừng phiên đang chạy trước khi xem lại phiên khác.');
      return;
    }
    setViewingSessionId(s.session_id);
    setActiveSessionId(s.session_id);
    setSessionName(s.name);
    setMethod(s.method);
    setConfig(s.sampling_config);
    setStartTimeIso(s.start_time);
    setEndTimeIso(s.end_time);
    setElapsedSec(s.summary.duration_sec);
    setPoints(s.location_records);
    setTransitions(s.activity_states);
    setPeriodChanges(s.sampling_intervals);
    setErrors(s.errors);
    setBatteryStart(s.battery_start !== null ? String(s.battery_start) : '');
    setBatteryEnd(s.battery_end !== null ? String(s.battery_end) : '');
    setDeviceInfo(s.device_info);
    setCurrentActivity(s.location_records[s.location_records.length - 1]?.activity_state || 'UNKNOWN');
    setCurrentPeriodSec(s.location_records[s.location_records.length - 1]?.active_period_sec ?? null);
    setLifecycle('stopped');
  };

  const handleDeleteSession = async (id: string) => {
    await deleteLabSession(id);
    setConfirmDeleteId(null);
    if (viewingSessionId === id) handleReset();
    await reloadSessions();
    addToast('success', 'Đã xóa phiên thử nghiệm khỏi IndexedDB.');
  };

  const handleExport = (session: AdaptiveLabSession, fmt: 'csv' | 'json') => {
    const safeName = session.name.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 40) || session.session_id;
    if (fmt === 'csv') {
      triggerFileDownload(`${safeName}.csv`, buildSessionCsv(session), 'text/csv;charset=utf-8');
    } else {
      triggerFileDownload(`${safeName}.json`, JSON.stringify(session, null, 2), 'application/json;charset=utf-8');
    }
  };

  const latestPoint = points.length > 0 ? points[points.length - 1] : null;
  const mapRecords = useMemo(() => toLocationRecords(points), [points]);

  // Chart series for current / viewed session
  const timeSeriesData = useMemo(
    () =>
      points.map((p) => ({
        idx: p.index,
        time: formatVietnamTime(p.recorded_at).slice(0, 8),
        accuracy: p.accuracy_m,
        interval: p.sampling_interval_sec,
        speed: p.speed_mps ?? p.derived_speed_mps,
        activityNum: ACTIVITY_META[p.activity_state].numeric,
        activityLabel: ACTIVITY_META[p.activity_state].label,
      })),
    [points]
  );

  // Comparison chart data across selected saved sessions
  const comparedSessions = useMemo(
    () => savedSessions.filter((s) => compareIds.includes(s.session_id)),
    [savedSessions, compareIds]
  );

  const comparisonBarData = useMemo(
    () =>
      comparedSessions.map((s) => ({
        name: `${s.name.slice(0, 16)} (${METHOD_META[s.method].badge})`,
        samples: s.summary.total_samples,
        batteryPct: s.summary.battery_consumption_pct ?? 0,
        batteryPerHr: s.summary.battery_per_hour_pct ?? 0,
      })),
    [comparedSessions]
  );

  const toggleCompare = (id: string) => {
    setCompareIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="space-y-5">
      {/* Header & Scientific Disclaimers */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base sm:text-lg font-bold text-slate-900 flex items-center gap-2">
              <Zap className="h-5 w-5 text-blue-600" />
              Adaptive GPS & Energy Optimization Lab (Phase 3)
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Phòng thí nghiệm so sánh Continuous GPS, Fixed Sampling và Adaptive Sampling trên Safari iOS / Web.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border ${
                isOnline
                  ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                  : 'bg-amber-50 text-amber-800 border-amber-300'
              }`}
            >
              {isOnline ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              {isOnline ? 'Trực tuyến' : 'Ngoại tuyến (lưu cục bộ IndexedDB)'}
            </span>
            <button
              type="button"
              onClick={() => setShowGuide((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700"
            >
              <BookOpen className="h-3.5 w-3.5" />
              {showGuide ? 'Ẩn kịch bản iPhone' : 'Kịch bản thử iPhone'}
            </button>
          </div>
        </div>

        <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900 flex items-start gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <div>
              <strong>Lưu ý khoa học (Safari iOS & HTML5 Geolocation):</strong> Adaptive Sampling chỉ điều chỉnh tần suất
              ứng dụng gọi yêu cầu vị trí — trình duyệt không điều khiển trực tiếp công suất chip GNSS và không bảo đảm chạy nền khi khóa màn hình.
            </div>
            <div>
              <strong>Cô lập dữ liệu:</strong> Mọi phiên thử nghiệm chỉ lưu vào IndexedDB riêng của phòng thí nghiệm,{' '}
              <strong>không ghi vào bảng GPS production</strong> và không tự tạo số liệu pin giả.
            </div>
          </div>
        </div>
      </div>

      {/* Collapsible iPhone Safari Field Testing Guide */}
      {showGuide && (
        <div className="bg-white rounded-2xl border border-blue-200 p-4 shadow-sm space-y-3 text-xs text-slate-700">
          <div className="font-bold text-sm text-blue-900">Hướng dẫn 3 kịch bản kiểm thử thực tế trên iPhone Safari</div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
              <div className="font-bold text-slate-900">Kịch bản 1: Đứng yên (5–10 phút)</div>
              <p>Đặt iPhone cố định ngoài trời hoặc cạnh cửa sổ. Chạy lần lượt A, B (5s), C (Adaptive). Kiểm tra GPS drift, số mẫu và trạng thái <code>STATIONARY (30s)</code>.</p>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
              <div className="font-bold text-slate-900">Kịch bản 2: Đi bộ (10–15 phút)</div>
              <p>Đi bộ trên cùng 1 tuyến đường cho cả 3 phương pháp. Kiểm tra nhận diện <code>WALKING (10s)</code>, hình dạng hành trình và số lần đổi chu kỳ.</p>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
              <div className="font-bold text-slate-900">Kịch bản 3: Phương tiện (10–15 phút)</div>
              <p>Di chuyển xe máy/ô tô trên cùng tuyến đường. Kiểm tra chuyển sang <code>MOVING_FAST (5s)</code> và đo mức giảm pin thực tế.</p>
            </div>
          </div>
          <div className="text-[11px] text-slate-600">
            <strong>Quy tắc kiểm soát biến:</strong> Chạy riêng từng phương pháp (không chạy song song), lặp lại 3 lần nếu có thể, giữ tương đồng model iPhone, độ sáng màn hình, mạng (Wi-Fi/4G), Low Power Mode và tuyến đường.
          </div>
        </div>
      )}

      {/* A. Control Panel + E. Manual Battery Monitoring */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2 bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-slate-900">A. Điều khiển phiên thử nghiệm (Chỉ chạy 1 phương pháp/lần)</h3>
            <button
              type="button"
              onClick={() => setShowConfig((v) => !v)}
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-blue-600 hover:underline"
            >
              <Sliders className="h-3.5 w-3.5" />
              {showConfig ? 'Ẩn tham số Adaptive' : 'Cấu hình tham số'}
            </button>
          </div>

          {/* Method Selection (mutually exclusive) */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            {(['continuous', 'fixed', 'adaptive'] as SamplingMethod[]).map((m) => {
              const active = method === m;
              const disabled = lifecycle === 'running' || lifecycle === 'paused';
              return (
                <button
                  key={m}
                  type="button"
                  disabled={disabled}
                  onClick={() => setMethod(m)}
                  className={`p-3 rounded-xl border text-left transition disabled:opacity-60 ${
                    active
                      ? 'bg-blue-50 border-blue-600 ring-1 ring-blue-600'
                      : 'bg-slate-50 border-slate-200 hover:bg-slate-100'
                  }`}
                >
                  <div className="text-xs font-bold text-slate-900">{METHOD_META[m].title}</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">{METHOD_META[m].subtitle}</div>
                </button>
              );
            })}
          </div>

          {/* Session Name + Fixed Period Selector */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label htmlFor="lab-session-name" className="block text-xs font-semibold text-slate-700 mb-1">
                Tên phiên thử nghiệm
              </label>
              <input
                id="lab-session-name"
                type="text"
                value={sessionName}
                onChange={(e) => setSessionName(e.target.value)}
                placeholder="VD: Đứng yên 10p - Adaptive"
                className="w-full px-3 py-2 text-xs bg-slate-50 border border-slate-300 rounded-lg"
              />
            </div>

            {method === 'fixed' && (
              <div>
                <span className="block text-xs font-semibold text-slate-700 mb-1">Chu kỳ lấy mẫu cố định (Phương pháp B)</span>
                <div className="flex flex-wrap gap-1.5">
                  {FIXED_PERIOD_OPTIONS.map((sec) => (
                    <button
                      key={sec}
                      type="button"
                      disabled={lifecycle === 'running'}
                      onClick={() => setConfig((c) => ({ ...c, fixedPeriodSec: sec }))}
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
                        config.fixedPeriodSec === sec
                          ? 'bg-blue-600 text-white border-blue-700'
                          : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
                      }`}
                    >
                      {sec}s
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Adaptive Config Drawer */}
          {showConfig && (
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
              <div>
                <label className="block text-slate-600 mb-1">Đứng yên (s)</label>
                <input
                  type="number"
                  min={3}
                  max={120}
                  value={config.stationaryPeriodSec}
                  onChange={(e) => setConfig((c) => ({ ...c, stationaryPeriodSec: Number(e.target.value) || 30 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Đi bộ (s)</label>
                <input
                  type="number"
                  min={3}
                  max={60}
                  value={config.walkingPeriodSec}
                  onChange={(e) => setConfig((c) => ({ ...c, walkingPeriodSec: Number(e.target.value) || 10 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Đi nhanh (s)</label>
                <input
                  type="number"
                  min={2}
                  max={30}
                  value={config.movingFastPeriodSec}
                  onChange={(e) => setConfig((c) => ({ ...c, movingFastPeriodSec: Number(e.target.value) || 5 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Không rõ (s)</label>
                <input
                  type="number"
                  min={3}
                  max={60}
                  value={config.unknownPeriodSec}
                  onChange={(e) => setConfig((c) => ({ ...c, unknownPeriodSec: Number(e.target.value) || 10 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Ngưỡng đứng yên (m/s)</label>
                <input
                  type="number"
                  step={0.1}
                  min={0.1}
                  max={1.5}
                  value={config.stationarySpeedMaxMps}
                  onChange={(e) => setConfig((c) => ({ ...c, stationarySpeedMaxMps: Number(e.target.value) || 0.4 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Ngưỡng đi bộ (m/s)</label>
                <input
                  type="number"
                  step={0.1}
                  min={0.8}
                  max={5.0}
                  value={config.walkingSpeedMaxMps}
                  onChange={(e) => setConfig((c) => ({ ...c, walkingSpeedMaxMps: Number(e.target.value) || 2.5 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Sai số tin cậy ≤ (m)</label>
                <input
                  type="number"
                  min={10}
                  max={200}
                  value={config.minConfidenceAccuracyM}
                  onChange={(e) => setConfig((c) => ({ ...c, minConfidenceAccuracyM: Number(e.target.value) || 50 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Mẫu xác nhận (Hysteresis)</label>
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={config.confirmationSamples}
                  onChange={(e) => setConfig((c) => ({ ...c, confirmationSamples: Number(e.target.value) || 3 }))}
                  className="w-full px-2 py-1 border border-slate-300 rounded bg-white"
                />
              </div>
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {(lifecycle === 'idle' || lifecycle === 'stopped') && (
              <button
                type="button"
                onClick={handleStart}
                className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold shadow-sm"
              >
                <Play className="h-4 w-4" /> Bắt đầu thử nghiệm
              </button>
            )}
            {lifecycle === 'running' && (
              <button
                type="button"
                onClick={handlePause}
                className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold shadow-sm"
              >
                <Pause className="h-4 w-4" /> Tạm dừng
              </button>
            )}
            {lifecycle === 'paused' && (
              <button
                type="button"
                onClick={handleResume}
                className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold shadow-sm"
              >
                <Play className="h-4 w-4" /> Tiếp tục
              </button>
            )}
            {(lifecycle === 'running' || lifecycle === 'paused') && (
              <button
                type="button"
                onClick={() => void handleStopAndSave()}
                className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-red-600 hover:bg-red-700 text-white text-xs font-bold shadow-sm"
              >
                <Square className="h-4 w-4" /> Kết thúc & Lưu phiên
              </button>
            )}
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset
            </button>
            {activeSessionId && points.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() => handleExport(buildCurrentSessionObject(endTimeIso || new Date().toISOString()), 'csv')}
                  className="inline-flex items-center gap-1 px-3 py-2 rounded-xl bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold"
                >
                  <Download className="h-3.5 w-3.5" /> CSV
                </button>
                <button
                  type="button"
                  onClick={() => handleExport(buildCurrentSessionObject(endTimeIso || new Date().toISOString()), 'json')}
                  className="inline-flex items-center gap-1 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-900 text-white text-xs font-semibold"
                >
                  <Download className="h-3.5 w-3.5" /> JSON
                </button>
              </>
            )}
          </div>
        </div>

        {/* E. Manual Battery & Device Environment Panel */}
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
              <BatteryCharging className="h-4 w-4 text-emerald-600" /> Ghi nhận Pin thủ công (iPhone)
            </h3>
            {lifecycle === 'stopped' && activeSessionId && (
              <button
                type="button"
                onClick={() => void handleUpdateSavedBattery()}
                className="text-[11px] font-semibold text-blue-600 hover:underline"
              >
                Lưu lại pin
              </button>
            )}
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs">
            <div>
              <label className="block text-slate-600 mb-0.5">Pin trước (%)</label>
              <input
                type="number"
                min={0}
                max={100}
                placeholder="VD: 85"
                value={batteryStart}
                onChange={(e) => setBatteryStart(e.target.value)}
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Pin sau (%)</label>
              <input
                type="number"
                min={0}
                max={100}
                placeholder="VD: 81"
                value={batteryEnd}
                onChange={(e) => setBatteryEnd(e.target.value)}
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Model iPhone</label>
              <input
                type="text"
                value={deviceInfo.iphoneModel}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, iphoneModel: e.target.value }))}
                placeholder="VD: iPhone 14 Pro"
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Phiên bản iOS</label>
              <input
                type="text"
                value={deviceInfo.iosVersion}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, iosVersion: e.target.value }))}
                placeholder="VD: iOS 18.2"
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Kết nối mạng</label>
              <select
                value={deviceInfo.networkType}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, networkType: e.target.value as AdaptiveDeviceInfo['networkType'] }))}
                className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              >
                <option value="wifi">Wi-Fi</option>
                <option value="4g">4G</option>
                <option value="5g">5G</option>
                <option value="offline">Offline</option>
              </select>
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Môi trường</label>
              <select
                value={deviceInfo.environment}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, environment: e.target.value as AdaptiveDeviceInfo['environment'] }))}
                className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              >
                <option value="outdoor">Ngoài trời</option>
                <option value="indoor">Trong nhà</option>
                <option value="mixed">Hỗn hợp</option>
              </select>
            </div>
            <div>
              <label className="block text-slate-600 mb-0.5">Độ sáng (%)</label>
              <input
                type="number"
                min={0}
                max={100}
                value={deviceInfo.brightnessPct ?? ''}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, brightnessPct: e.target.value ? Number(e.target.value) : null }))}
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-slate-50"
              />
            </div>
            <label className="flex items-center gap-2 pt-4 text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={deviceInfo.lowPowerMode}
                onChange={(e) => setDeviceInfo((d) => ({ ...d, lowPowerMode: e.target.checked }))}
                className="rounded border-slate-300"
              />
              <span>Low Power Mode</span>
            </label>
          </div>

          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200 text-xs space-y-1">
            <div className="flex justify-between">
              <span className="text-slate-500">Pin tiêu thụ (toàn thiết bị):</span>
              <span className="font-bold text-slate-900">
                {liveSummary.battery_consumption_pct !== null ? `${liveSummary.battery_consumption_pct}%` : 'N/A'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Mức giảm pin / giờ:</span>
              <span className="font-bold text-slate-900">
                {liveSummary.battery_per_hour_pct !== null ? `${liveSummary.battery_per_hour_pct}%/giờ` : 'N/A'}
              </span>
            </div>
            <div className="text-[10px] text-slate-500">
              Lưu ý: Chỉ số phản ánh mức giảm pin của toàn thiết bị, không tách riêng điện năng chip GNSS.
            </div>
          </div>
        </div>
      </div>

      {/* B. Live GPS Monitoring Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
            <Gauge className="h-4 w-4 text-blue-600" /> B. Giám sát GPS thời gian thực
          </h3>
          <div className="flex items-center gap-2">
            <span className={`px-2.5 py-1 rounded-full text-xs font-bold border ${ACTIVITY_META[currentActivity].badgeClass}`}>
              Trạng thái: {ACTIVITY_META[currentActivity].label} ({currentActivity})
            </span>
            <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-900 text-white">
              Chu kỳ hiện tại: {currentPeriodSec !== null ? `${currentPeriodSec}s` : method === 'continuous' ? 'Liên tục (OS)' : 'N/A'}
            </span>
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2.5 text-xs">
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Vĩ độ (Lat)</div>
            <div className="font-mono font-bold text-slate-900 mt-0.5">
              {latestPoint ? formatCoordinate(latestPoint.latitude) : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Kinh độ (Lon)</div>
            <div className="font-mono font-bold text-slate-900 mt-0.5">
              {latestPoint ? formatCoordinate(latestPoint.longitude) : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Sai số (Accuracy)</div>
            <div className="font-bold text-slate-900 mt-0.5">
              {latestPoint?.accuracy_m != null ? `${latestPoint.accuracy_m.toFixed(1)} m` : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">
              Tốc độ ({latestPoint?.speed_source === 'reported' ? 'thiết bị' : latestPoint?.speed_source === 'derived' ? 'suy ra' : '—'})
            </div>
            <div className="font-bold text-slate-900 mt-0.5">
              {latestPoint
                ? latestPoint.speed_mps !== null
                  ? `${latestPoint.speed_mps.toFixed(2)} m/s`
                  : latestPoint.derived_speed_mps !== null
                  ? `~${latestPoint.derived_speed_mps.toFixed(2)} m/s`
                  : 'N/A'
                : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Hướng (Heading)</div>
            <div className="font-bold text-slate-900 mt-0.5">
              {latestPoint?.heading_deg != null ? `${Math.round(latestPoint.heading_deg)}°` : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Sampling Interval</div>
            <div className="font-bold text-slate-900 mt-0.5">
              {latestPoint?.sampling_interval_sec != null ? `${latestPoint.sampling_interval_sec} s` : 'N/A'}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[10px] text-slate-500">Timestamp (VN)</div>
            <div className="font-bold text-slate-900 mt-0.5 truncate">
              {latestPoint ? formatVietnamTime(latestPoint.recorded_at).slice(0, 8) : 'N/A'}
            </div>
          </div>
        </div>
      </div>

      {/* D. KPI Summary Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        {[
          { label: 'Tổng điểm GPS', val: String(liveSummary.total_samples) },
          { label: 'Điểm / phút', val: liveSummary.samples_per_minute.toFixed(2) },
          { label: 'Interval TB', val: liveSummary.avg_sampling_interval_sec != null ? `${liveSummary.avg_sampling_interval_sec} s` : 'N/A' },
          { label: 'Accuracy Trung vị', val: liveSummary.median_accuracy_m != null ? `${liveSummary.median_accuracy_m} m` : 'N/A' },
          { label: 'Accuracy P95', val: liveSummary.p95_accuracy_m != null ? `${liveSummary.p95_accuracy_m} m` : 'N/A' },
          { label: 'Quãng đường', val: formatDistance(liveSummary.total_distance_m) },
          { label: 'Thời gian thử', val: formatDuration(liveSummary.duration_sec) },
          { label: 'Số lần Timeout', val: String(liveSummary.timeout_count) },
          { label: 'Đổi trạng thái', val: String(liveSummary.state_change_count) },
          { label: 'Đổi chu kỳ', val: String(liveSummary.period_change_count) },
        ].map((k) => (
          <div key={k.label} className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm">
            <div className="text-[11px] text-slate-500">{k.label}</div>
            <div className="text-base font-bold text-slate-900 mt-0.5">{k.val}</div>
          </div>
        ))}
      </div>

      {/* C. Reused GpsMap (2D/3D Vector MapLibre) */}
      <GpsMap
        deviceName={sessionName || 'Adaptive GPS Lab'}
        isSimulated={false}
        connectionStatus={lifecycle === 'running' ? 'ONLINE' : 'UNKNOWN'}
        estimatedDistanceM={liveSummary.total_distance_m}
        latestLocation={mapRecords.length > 0 ? mapRecords[mapRecords.length - 1] : null}
        historyRecords={mapRecords}
        heightClass="h-[460px]"
      />

      {/* F. 6 Recharts Analytics Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">1. Accuracy theo thời gian (m)</h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={timeSeriesData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} unit="m" />
                <Tooltip />
                <Line type="monotone" dataKey="accuracy" name="Accuracy (m)" stroke="#0284c7" strokeWidth={2} dot={{ r: 2 }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">2. Sampling Interval theo thời gian (s)</h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={timeSeriesData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} unit="s" />
                <Tooltip />
                <Line type="stepAfter" dataKey="interval" name="Interval (s)" stroke="#7c3aed" strokeWidth={2} dot={{ r: 2 }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">3. Speed theo thời gian (m/s — thiết bị hoặc suy ra)</h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={timeSeriesData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} unit="m/s" />
                <Tooltip />
                <Line type="monotone" dataKey="speed" name="Tốc độ (m/s)" stroke="#059669" strokeWidth={2} dot={{ r: 2 }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">
            4. Activity State theo thời gian (0=UNKNOWN, 1=STATIONARY, 2=WALKING, 3=MOVING_FAST)
          </h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={timeSeriesData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                <YAxis domain={[0, 3]} ticks={[0, 1, 2, 3]} tick={{ fontSize: 10 }} />
                <Tooltip />
                <Line type="stepAfter" dataKey="activityNum" name="Activity State" stroke="#f59e0b" strokeWidth={2.2} dot={{ r: 2.5 }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">5. So sánh Pin tiêu thụ giữa các phiên (%)</h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={comparisonBarData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="name" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} unit="%" />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="batteryPct" name="Pin giảm (%)" fill="#ef4444" radius={[4, 4, 0, 0]} />
                <Bar dataKey="batteryPerHr" name="Pin/giờ (%/h)" fill="#f59e0b" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <h4 className="text-xs font-bold text-slate-800 mb-2">6. So sánh số lượng GPS Samples giữa các phiên</h4>
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={comparisonBarData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="name" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 10 }} />
                <Tooltip />
                <Bar dataKey="samples" name="Số mẫu GPS" fill="#2563eb" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* State & Period Change Logs */}
      {(transitions.length > 0 || periodChanges.length > 0) && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-2">
          <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
            <Activity className="h-4 w-4 text-blue-600" /> Nhật ký chuyển trạng thái & điều chỉnh chu kỳ ({transitions.length} / {periodChanges.length})
          </h4>
          <div className="max-h-44 overflow-y-auto divide-y divide-slate-100 text-xs">
            {periodChanges.map((ev, i) => (
              <div key={`pc-${i}`} className="py-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-[11px] text-slate-500">{formatVietnamTime(ev.timestamp)}</span>
                <span className="font-semibold text-blue-700">
                  Chu kỳ: {ev.from_period_sec ?? '—'}s → {ev.to_period_sec}s ({ev.activity_state})
                </span>
                <span className="text-slate-600">{ev.reason}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* G. Multi-Session Comparison & Saved Sessions Manager */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
            <CheckSquare className="h-4 w-4 text-blue-600" /> So sánh thực nghiệm giữa các phiên đã lưu ({savedSessions.length})
          </h3>
          <span className="text-[11px] text-slate-500">
            Tích chọn nhiều phiên (Continuous vs Fixed vs Adaptive) để so sánh trực tiếp trên bảng & biểu đồ.
          </span>
        </div>

        {savedSessions.length === 0 ? (
          <div className="text-center py-8 text-xs text-slate-500 bg-slate-50 rounded-xl border border-dashed border-slate-300">
            Chưa có phiên thử nghiệm nào được lưu. Bấm <strong>"Bắt đầu thử nghiệm"</strong> rồi <strong>"Kết thúc & Lưu phiên"</strong> để tạo dữ liệu so sánh.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="bg-slate-50 border-y border-slate-200 text-slate-600">
                  <th className="py-2 px-2">So sánh</th>
                  <th className="py-2 px-2">Phiên / Phương pháp</th>
                  <th className="py-2 px-2">Mẫu GPS</th>
                  <th className="py-2 px-2">Interval TB</th>
                  <th className="py-2 px-2">Acc Median / P95</th>
                  <th className="py-2 px-2">Quãng đường</th>
                  <th className="py-2 px-2">Pin giảm / Giờ</th>
                  <th className="py-2 px-2">Latency TB</th>
                  <th className="py-2 px-2">Timeout / Gap</th>
                  <th className="py-2 px-2 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {savedSessions.map((s) => (
                  <tr key={s.session_id} className="hover:bg-slate-50">
                    <td className="py-2 px-2">
                      <input
                        type="checkbox"
                        checked={compareIds.includes(s.session_id)}
                        onChange={() => toggleCompare(s.session_id)}
                        aria-label={`Chọn so sánh ${s.name}`}
                        className="rounded border-slate-300"
                      />
                    </td>
                    <td className="py-2 px-2">
                      <div className="font-bold text-slate-900">{s.name}</div>
                      <div className="text-[10px] text-slate-500">
                        {METHOD_META[s.method].badge} • {formatDuration(s.summary.duration_sec)} • {s.device_info.iphoneModel}
                      </div>
                    </td>
                    <td className="py-2 px-2 font-semibold">{s.summary.total_samples}</td>
                    <td className="py-2 px-2">
                      {s.summary.avg_sampling_interval_sec != null ? `${s.summary.avg_sampling_interval_sec}s` : 'N/A'}
                    </td>
                    <td className="py-2 px-2">
                      {s.summary.median_accuracy_m != null ? `${s.summary.median_accuracy_m}m` : 'N/A'} /{' '}
                      {s.summary.p95_accuracy_m != null ? `${s.summary.p95_accuracy_m}m` : 'N/A'}
                    </td>
                    <td className="py-2 px-2">{formatDistance(s.summary.total_distance_m)}</td>
                    <td className="py-2 px-2">
                      {s.summary.battery_consumption_pct != null ? `${s.summary.battery_consumption_pct}%` : 'N/A'} /{' '}
                      {s.summary.battery_per_hour_pct != null ? `${s.summary.battery_per_hour_pct}%/h` : 'N/A'}
                    </td>
                    <td className="py-2 px-2">
                      {s.summary.avg_latency_ms != null ? `${s.summary.avg_latency_ms} ms` : 'N/A'}
                    </td>
                    <td className="py-2 px-2">
                      {s.summary.timeout_count} / {s.summary.data_gap_count}
                    </td>
                    <td className="py-2 px-2 text-right whitespace-nowrap space-x-1">
                      <button
                        type="button"
                        onClick={() => handleLoadSession(s)}
                        title="Xem lại phiên"
                        className="p-1.5 rounded-lg text-blue-600 hover:bg-blue-50"
                      >
                        <Eye className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleExport(s, 'csv')}
                        title="Xuất CSV"
                        className="px-1.5 py-1 rounded text-[10px] font-semibold bg-teal-50 text-teal-700 hover:bg-teal-100"
                      >
                        CSV
                      </button>
                      <button
                        type="button"
                        onClick={() => handleExport(s, 'json')}
                        title="Xuất JSON"
                        className="px-1.5 py-1 rounded text-[10px] font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200"
                      >
                        JSON
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(s.session_id)}
                        title="Xóa phiên"
                        className="p-1.5 rounded-lg text-red-600 hover:bg-red-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Delete Confirmation Modal */}
      {confirmDeleteId && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-sm w-full p-5 shadow-2xl space-y-4">
            <h4 className="text-sm font-bold text-slate-900">Xác nhận xóa phiên thử nghiệm?</h4>
            <p className="text-xs text-slate-600">
              Thao tác này chỉ xóa phiên khỏi IndexedDB của Adaptive GPS Lab và không ảnh hưởng dữ liệu GPS production.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmDeleteId(null)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200"
              >
                Hủy
              </button>
              <button
                type="button"
                onClick={() => void handleDeleteSession(confirmDeleteId)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-red-600 text-white hover:bg-red-700"
              >
                Xóa phiên
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
