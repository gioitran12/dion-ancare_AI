import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import {
  Circle,
  CircleMarker,
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
  useMap,
  useMapEvents,
} from 'react-leaflet';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Copy,
  Download,
  FlaskConical,
  MousePointerClick,
  Pause,
  Pencil,
  Play,
  Redo2,
  RefreshCw,
  RotateCcw,
  Route,
  Save,
  Shield,
  Square,
  Trash2,
  Undo2,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { ApiError } from '../services/api';
import { scenarioApi } from '../services/scenarioApi';
import { ActivityGroundTruthEvalResponse } from '../types/activity';
import {
  DurationMode,
  MovementProfile,
  NoiseConfig,
  NoiseLevel,
  RouteAlternative,
  RoutingProviderPreference,
  SandboxSafetyResponse,
  ScenarioCompareResponse,
  ScenarioItem,
  ScenarioRunDetail,
  WaypointItem,
} from '../types/scenario';
import { formatDistance, formatSpeed, formatVietnamTime } from '../utils/format';

const DEFAULT_CENTER: [number, number] = [21.0288, 105.8525]; // Trung tâm Hà Nội (có thể kéo tới bất kỳ khu vực nào)
const SAMPLING_PRESETS = [1, 3, 5, 10, 15, 30];
const PLAYBACK_SPEEDS = [0.5, 1, 2, 5, 10];

const DEFAULT_NOISE: NoiseConfig = {
  noise_level: 'medium',
  custom_sigma_m: 8.0,
  custom_accuracy_m: null,
  signal_loss_enabled: false,
  signal_loss_start_pct: 0.4,
  signal_loss_duration_sec: 60,
  enable_drift: true,
  enable_jump_outlier: false,
  outlier_count: 2,
  outlier_magnitude_m: 120,
  inject_duplicate_event: false,
  inject_out_of_order: false,
  altitude_base_m: 12,
};

function haversineMeters(a: [number, number], b: [number, number]): number {
  const R = 6371000;
  const dLat = ((b[0] - a[0]) * Math.PI) / 180;
  const dLon = ((b[1] - a[1]) * Math.PI) / 180;
  const lat1 = (a[0] * Math.PI) / 180;
  const lat2 = (b[0] * Math.PI) / 180;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

function makeWaypointIcon(idx: number, total: number) {
  const isStart = idx === 0;
  const isEnd = total >= 2 && idx === total - 1;
  const label = isStart ? 'A' : isEnd ? 'B' : String(idx + 1);
  const bg = isStart ? '#16a34a' : isEnd ? '#dc2626' : '#1d4ed8';
  return L.divIcon({
    className: 'scenario-wp-icon',
    html: `<div style="width:26px;height:26px;border-radius:9999px;background:${bg};color:#fff;border:2.5px solid #fff;font-size:12px;font-weight:800;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(0,0,0,0.35);">${label}</div>`,
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  });
}

function simplifyByMeters(pts: [number, number][], minDistM = 18): [number, number][] {
  if (pts.length <= 2) return pts;
  const out: [number, number][] = [pts[0]];
  for (let i = 1; i < pts.length - 1; i++) {
    const prev = out[out.length - 1];
    if (haversineMeters(prev, pts[i]) >= minDistM) out.push(pts[i]);
  }
  out.push(pts[pts.length - 1]);
  return out;
}

const DrawInteractionLayer: React.FC<{
  drawMode: 'click' | 'freehand';
  onAddPoint: (lat: number, lon: number) => void;
  onFreehandFinish: (pts: [number, number][]) => void;
  onFreehandStrokeChange: (pts: [number, number][]) => void;
}> = ({ drawMode, onAddPoint, onFreehandFinish, onFreehandStrokeChange }) => {
  const map = useMap();
  const drawingRef = useRef(false);
  const strokeRef = useRef<[number, number][]>([]);

  useEffect(() => {
    if (drawMode === 'freehand') {
      map.dragging.disable();
      map.getContainer().style.cursor = 'crosshair';
    } else {
      map.dragging.enable();
      map.getContainer().style.cursor = '';
    }
    return () => {
      map.dragging.enable();
      map.getContainer().style.cursor = '';
    };
  }, [drawMode, map]);

  // Touch support for Freehand Drawing
  useEffect(() => {
    if (drawMode !== 'freehand') return;
    const el = map.getContainer();
    const getLatLng = (touch: Touch): [number, number] => {
      const rect = el.getBoundingClientRect();
      const ll = map.containerPointToLatLng(L.point(touch.clientX - rect.left, touch.clientY - rect.top));
      return [Number(ll.lat.toFixed(6)), Number(ll.lng.toFixed(6))];
    };
    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length !== 1) return;
      drawingRef.current = true;
      strokeRef.current = [getLatLng(e.touches[0])];
      onFreehandStrokeChange([...strokeRef.current]);
    };
    const onTouchMove = (e: TouchEvent) => {
      if (!drawingRef.current || e.touches.length !== 1) return;
      e.preventDefault();
      strokeRef.current.push(getLatLng(e.touches[0]));
      onFreehandStrokeChange([...strokeRef.current]);
    };
    const onTouchEnd = () => {
      if (!drawingRef.current) return;
      drawingRef.current = false;
      const pts = simplifyByMeters(strokeRef.current, 18);
      strokeRef.current = [];
      onFreehandStrokeChange([]);
      if (pts.length >= 2) onFreehandFinish(pts);
    };
    el.addEventListener('touchstart', onTouchStart, { passive: true });
    el.addEventListener('touchmove', onTouchMove, { passive: false });
    el.addEventListener('touchend', onTouchEnd);
    return () => {
      el.removeEventListener('touchstart', onTouchStart);
      el.removeEventListener('touchmove', onTouchMove);
      el.removeEventListener('touchend', onTouchEnd);
    };
  }, [drawMode, map, onFreehandFinish, onFreehandStrokeChange]);

  useMapEvents({
    click(e) {
      if (drawMode === 'click') {
        onAddPoint(Number(e.latlng.lat.toFixed(6)), Number(e.latlng.lng.toFixed(6)));
      }
    },
    mousedown(e) {
      if (drawMode !== 'freehand') return;
      drawingRef.current = true;
      strokeRef.current = [[Number(e.latlng.lat.toFixed(6)), Number(e.latlng.lng.toFixed(6))]];
      onFreehandStrokeChange([...strokeRef.current]);
    },
    mousemove(e) {
      if (drawMode !== 'freehand' || !drawingRef.current) return;
      strokeRef.current.push([Number(e.latlng.lat.toFixed(6)), Number(e.latlng.lng.toFixed(6))]);
      onFreehandStrokeChange([...strokeRef.current]);
    },
    mouseup() {
      if (drawMode !== 'freehand' || !drawingRef.current) return;
      drawingRef.current = false;
      const pts = simplifyByMeters(strokeRef.current, 18);
      strokeRef.current = [];
      onFreehandStrokeChange([]);
      if (pts.length >= 2) onFreehandFinish(pts);
    },
  });

  return null;
};

export const ScenarioBuilderPage: React.FC = () => {
  const { user, selectRole, addToast } = useAuth();
  const isAdmin = user?.role === 'admin';

  // Editor state + Undo/Redo history
  const [drawMode, setDrawMode] = useState<'click' | 'freehand'>('click');
  const [waypoints, setWaypoints] = useState<WaypointItem[]>([]);
  const [undoStack, setUndoStack] = useState<WaypointItem[][]>([]);
  const [redoStack, setRedoStack] = useState<WaypointItem[][]>([]);
  const [freehandStroke, setFreehandStroke] = useState<[number, number][]>([]);

  // Routing state
  const [providerPref, setProviderPref] = useState<RoutingProviderPreference>('auto');
  const [routingStatus, setRoutingStatus] = useState<'IDLE' | 'LOADING' | 'ROUTED' | 'NO_ROUTE' | 'PROVIDER_UNAVAILABLE'>('IDLE');
  const [routingMessage, setRoutingMessage] = useState<string>('Nhấn lên bản đồ hoặc bật Vẽ tự do để tạo hành trình.');
  const [routeGeometry, setRouteGeometry] = useState<[number, number][]>([]);
  const [routeDistanceM, setRouteDistanceM] = useState<number>(0);
  const [segmentDistancesM, setSegmentDistancesM] = useState<number[]>([]);
  const [alternatives, setAlternatives] = useState<RouteAlternative[]>([]);
  const [selectedAltIdx, setSelectedAltIdx] = useState<number>(0);

  // Scenario metadata & timing
  const [activeScenarioId, setActiveScenarioId] = useState<string | null>(null);
  const [savedScenarios, setSavedScenarios] = useState<ScenarioItem[]>([]);
  const [name, setName] = useState('Kịch bản đi bộ Hà Nội');
  const [description, setDescription] = useState('');
  const [movementProfile, setMovementProfile] = useState<MovementProfile>('walking');
  const [durationMode, setDurationMode] = useState<DurationMode>('total');
  const [totalDurationSec, setTotalDurationSec] = useState<number>(600);
  const [segmentDurationsSec, setSegmentDurationsSec] = useState<number[]>([]);
  const [samplingIntervalSec, setSamplingIntervalSec] = useState<number>(5);
  const [seed, setSeed] = useState<number>(42);
  const [noiseConfig, setNoiseConfig] = useState<NoiseConfig>(DEFAULT_NOISE);
  const [speedWarnings, setSpeedWarnings] = useState<string[]>([]);

  // Right panel tabs
  const [panelTab, setPanelTab] = useState<'route' | 'generate' | 'evaluate'>('route');

  // Generated Run + Playback + Benchmark + Sandbox
  const [activeRun, setActiveRun] = useState<ScenarioRunDetail | null>(null);
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [compareResult, setCompareResult] = useState<ScenarioCompareResponse | null>(null);
  const [comparing, setComparing] = useState(false);
  const [overlayAlgo, setOverlayAlgo] = useState<string>('kalman_rts_smoother');
  const [sandboxRadiusM, setSandboxRadiusM] = useState<number>(100);
  const [sandboxMaxAbsMin, setSandboxMaxAbsMin] = useState<number>(5);
  const [sandboxResult, setSandboxResult] = useState<SandboxSafetyResponse | null>(null);
  const [sandboxBusy, setSandboxBusy] = useState(false);
  const [activityEvalResult, setActivityEvalResult] = useState<ActivityGroundTruthEvalResponse | null>(null);
  const [activityEvalBusy, setActivityEvalBusy] = useState(false);

  // 4-Layer Map Visibility Controls (Ground Truth, Simulated Raw, Filtered Kalman, Map Matching)
  const [showGroundTruth, setShowGroundTruth] = useState<boolean>(true);
  const [showSimulatedRaw, setShowSimulatedRaw] = useState<boolean>(true);
  const [showFilteredGps, setShowFilteredGps] = useState<boolean>(true);
  const [showMapMatched, setShowMapMatched] = useState<boolean>(false);

  // Playback state
  const [playIndex, setPlayIndex] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [playSpeed, setPlaySpeed] = useState<number>(2);

  const commitWaypoints = useCallback((next: WaypointItem[]) => {
    setWaypoints((prev) => {
      setUndoStack((u) => [...u.slice(-29), prev]);
      setRedoStack([]);
      return next.map((w, i) => ({ ...w, order: i }));
    });
  }, []);

  const handleUndo = () => {
    if (undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((u) => u.slice(0, -1));
    setRedoStack((r) => [...r, waypoints]);
    setWaypoints(prev);
  };

  const handleRedo = () => {
    if (redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((r) => r.slice(0, -1));
    setUndoStack((u) => [...u, waypoints]);
    setWaypoints(next);
  };

  const handleClearRoute = () => {
    commitWaypoints([]);
    setRouteGeometry([]);
    setRouteDistanceM(0);
    setSegmentDistancesM([]);
    setAlternatives([]);
    setActiveRun(null);
    setCompareResult(null);
    setSandboxResult(null);
    setActivityEvalResult(null);
    setRoutingStatus('IDLE');
    setRoutingMessage('Đã xóa hành trình. Nhấn lên bản đồ để vẽ mới.');
  };

  const loadSavedScenarios = useCallback(async () => {
    if (!isAdmin) return;
    try {
      const list = await scenarioApi.listScenarios();
      setSavedScenarios(list);
    } catch {
      // ignore
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadSavedScenarios();
  }, [loadSavedScenarios]);

  // Snap route whenever waypoints change (>= 2)
  const triggerSnapRoute = useCallback(
    async (wps: WaypointItem[], isFreehand = false) => {
      if (!isAdmin || wps.length < 2) {
        setRouteGeometry([]);
        setRouteDistanceM(0);
        setSegmentDistancesM([]);
        setAlternatives([]);
        setRoutingStatus('IDLE');
        return;
      }
      setRoutingStatus('LOADING');
      setRoutingMessage('Đang tìm tuyến đường giao thông thực tế...');
      try {
        const res = await scenarioApi.snapRoute({
          waypoints: wps,
          movement_profile: movementProfile,
          provider: providerPref,
          freehand: isFreehand,
          request_alternatives: true,
        });
        setRoutingStatus(res.status);
        setRoutingMessage(res.message);
        if (res.status === 'ROUTED') {
          setRouteGeometry(res.geometry);
          setRouteDistanceM(res.total_distance_m);
          setSegmentDistancesM(res.segment_distances_m);
          setAlternatives(res.alternatives);
          setSelectedAltIdx(0);
          // Initialize per-segment durations proportionally if mismatched
          if (res.segment_distances_m.length > 0) {
            const totD = res.segment_distances_m.reduce((a, b) => a + b, 0) || 1;
            setSegmentDurationsSec(
              res.segment_distances_m.map((d) => Math.max(10, Math.round((totalDurationSec * d) / totD)))
            );
          }
        } else {
          setRouteGeometry([]);
          setRouteDistanceM(0);
          setAlternatives([]);
        }
      } catch (err) {
        setRoutingStatus('PROVIDER_UNAVAILABLE');
        setRoutingMessage(err instanceof ApiError ? err.message : 'Lỗi kết nối Routing Provider.');
        setRouteGeometry([]);
      }
    },
    [isAdmin, movementProfile, providerPref, totalDurationSec]
  );

  const handleAddPoint = useCallback(
    (lat: number, lon: number) => {
      const next = [
        ...waypoints,
        { order: waypoints.length, latitude: lat, longitude: lon, name: `Điểm ${waypoints.length + 1}`, stop_duration_sec: 0 },
      ];
      commitWaypoints(next);
      void triggerSnapRoute(next, false);
    },
    [waypoints, commitWaypoints, triggerSnapRoute]
  );

  const handleFreehandFinish = useCallback(
    (pts: [number, number][]) => {
      const next: WaypointItem[] = pts.map((p, idx) => ({
        order: idx,
        latitude: p[0],
        longitude: p[1],
        name: idx === 0 ? 'Bắt đầu' : idx === pts.length - 1 ? 'Kết thúc' : `Điểm ${idx + 1}`,
        stop_duration_sec: 0,
      }));
      commitWaypoints(next);
      void triggerSnapRoute(next, true);
    },
    [commitWaypoints, triggerSnapRoute]
  );

  const handleDragWaypoint = (idx: number, lat: number, lon: number) => {
    const next = waypoints.map((w, i) =>
      i === idx ? { ...w, latitude: Number(lat.toFixed(6)), longitude: Number(lon.toFixed(6)) } : w
    );
    commitWaypoints(next);
    void triggerSnapRoute(next, false);
  };

  const handleSelectAlternative = (idx: number) => {
    const alt = alternatives[idx];
    if (!alt) return;
    setSelectedAltIdx(idx);
    setRouteGeometry(alt.geometry);
    setRouteDistanceM(alt.total_distance_m);
    setSegmentDistancesM(alt.segment_distances_m);
  };

  const handleSaveScenario = async (): Promise<ScenarioItem | null> => {
    if (waypoints.length === 0) {
      addToast('warning', 'Vui lòng vẽ ít nhất 1 điểm trên bản đồ trước.');
      return null;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim() || 'Kịch bản không tên',
        description: description.trim() || null,
        movement_profile: movementProfile,
        duration_mode: durationMode,
        total_duration_sec: totalDurationSec,
        sampling_interval_sec: samplingIntervalSec,
        seed,
        waypoints,
        route_geometry: routeGeometry,
        segment_durations_sec: segmentDurationsSec,
        noise_config: noiseConfig,
      };
      const saved = activeScenarioId
        ? await scenarioApi.updateScenario(activeScenarioId, payload)
        : await scenarioApi.createScenario(payload);
      setActiveScenarioId(saved.id);
      setSpeedWarnings(saved.speed_warnings);
      setTotalDurationSec(saved.total_duration_sec);
      setSegmentDurationsSec(saved.segment_durations_sec);
      addToast('success', 'Đã lưu kịch bản mô phỏng.');
      await loadSavedScenarios();
      return saved;
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể lưu kịch bản.');
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleGenerateGps = async () => {
    setGenerating(true);
    try {
      const sc = await handleSaveScenario();
      if (!sc) return;
      const run = await scenarioApi.generateRun(sc.id, {
        seed,
        sampling_interval_sec: samplingIntervalSec,
        noise_config: noiseConfig,
      });
      setActiveRun(run);
      setSpeedWarnings(run.speed_warnings);
      setCompareResult(null);
      setSandboxResult(null);
      setPlayIndex(0);
      setIsPlaying(false);
      addToast('success', `Đã sinh ${run.point_count} điểm GPS mô phỏng (seed=${run.seed}).`);
      // Auto-compute Filtered (Kalman) & Map Matching overlays so all 4 map layers are immediately toggleable
      try {
        const cmp = await scenarioApi.compareRun(run.id);
        setCompareResult(cmp);
      } catch {
        // user can still run manually in tab 3
      }
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể sinh dữ liệu GPS.');
    } finally {
      setGenerating(false);
    }
  };

  const handleRunCompare = async () => {
    if (!activeRun) return;
    setComparing(true);
    try {
      const res = await scenarioApi.compareRun(activeRun.id);
      setCompareResult(res);
      addToast('success', 'Đã tính RMSE / MAE / P95 so với Ground Truth.');
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể so sánh thuật toán.');
    } finally {
      setComparing(false);
    }
  };

  const handleRunSandbox = async () => {
    if (!activeRun || waypoints.length === 0) return;
    setSandboxBusy(true);
    try {
      const homeWp = waypoints[0];
      const res = await scenarioApi.runSandboxSafety(activeRun.id, {
        zones: [
          {
            name: homeWp.name || 'Nhà riêng (Sandbox)',
            category: 'HOME',
            center_latitude: homeWp.latitude,
            center_longitude: homeWp.longitude,
            radius_m: sandboxRadiusM,
            is_primary_home: true,
            prolonged_absence_enabled: true,
            max_absence_minutes: sandboxMaxAbsMin,
          },
        ],
      });
      setSandboxResult(res);
      addToast('info', `Sandbox hoàn tất: ${res.events.length} sự kiện (0 thông báo thật được gửi).`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Lỗi chạy kiểm thử Sandbox.');
    } finally {
      setSandboxBusy(false);
    }
  };

  const handleExport = async (fmt: 'csv' | 'json' | 'gpx') => {
    if (!activeRun) return;
    try {
      const blob = await scenarioApi.exportRunBlob(activeRun.id, fmt);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `scenario_${activeRun.id.slice(0, 8)}_simulated.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
      addToast('success', `Đã xuất file ${fmt.toUpperCase()} mô phỏng.`);
    } catch {
      addToast('error', 'Không thể xuất file.');
    }
  };

  const handleLoadScenario = (sc: ScenarioItem) => {
    setActiveScenarioId(sc.id);
    setName(sc.name);
    setDescription(sc.description || '');
    setMovementProfile(sc.movement_profile);
    setDurationMode(sc.duration_mode);
    setTotalDurationSec(sc.total_duration_sec);
    setSegmentDurationsSec(sc.segment_durations_sec);
    setSamplingIntervalSec(sc.sampling_interval_sec);
    setSeed(sc.seed);
    setNoiseConfig(sc.noise_config);
    setWaypoints(sc.waypoints);
    setRouteGeometry(sc.route_geometry);
    setSpeedWarnings(sc.speed_warnings);
    setRoutingStatus(sc.route_geometry.length >= 2 ? 'ROUTED' : 'IDLE');
    setRoutingMessage(sc.route_geometry.length >= 2 ? 'Đã tải tuyến đường từ kịch bản đã lưu.' : 'Kịch bản chưa có tuyến bám đường.');
    setActiveRun(null);
    setCompareResult(null);
    setSandboxResult(null);
  };

  // Playback timer (cleans up automatically when leaving page!)
  useEffect(() => {
    if (!isPlaying || !activeRun || activeRun.simulated_raw.length === 0) return;
    const intervalMs = Math.max(60, Math.round(500 / playSpeed));
    const timer = window.setInterval(() => {
      setPlayIndex((prev) => {
        if (prev >= activeRun.simulated_raw.length - 1) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [isPlaying, playSpeed, activeRun]);

  const activePlayPoint = useMemo(() => {
    if (!activeRun || activeRun.simulated_raw.length === 0) return null;
    return activeRun.simulated_raw[Math.min(playIndex, activeRun.simulated_raw.length - 1)];
  }, [activeRun, playIndex]);

  const playedTrail = useMemo<[number, number][]>(() => {
    if (!activeRun) return [];
    return activeRun.simulated_raw.slice(0, playIndex + 1).map((p) => [p.latitude, p.longitude]);
  }, [activeRun, playIndex]);

  // Split Simulated Raw GPS polyline at signal-loss gaps (never draw straight line across signal loss!)
  const simulatedRawSegments = useMemo<[number, number][][]>(() => {
    if (!activeRun || activeRun.simulated_raw.length < 2) return [];
    const sorted = [...activeRun.simulated_raw].sort(
      (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
    );
    const maxGapMs = Math.max(15000, samplingIntervalSec * 2500);
    const segs: [number, number][][] = [];
    let cur: [number, number][] = [[sorted[0].latitude, sorted[0].longitude]];
    for (let i = 1; i < sorted.length; i++) {
      const dtMs = new Date(sorted[i].timestamp).getTime() - new Date(sorted[i - 1].timestamp).getTime();
      if (dtMs > maxGapMs) {
        if (cur.length >= 2) segs.push(cur);
        cur = [[sorted[i].latitude, sorted[i].longitude]];
      } else {
        cur.push([sorted[i].latitude, sorted[i].longitude]);
      }
    }
    if (cur.length >= 2) segs.push(cur);
    return segs;
  }, [activeRun, samplingIntervalSec]);

  // Admin gate
  if (!isAdmin) {
    return (
      <div className="max-w-lg mx-auto mt-10 bg-white rounded-2xl border border-slate-200 p-8 text-center space-y-4 shadow-sm">
        <Shield className="h-10 w-10 text-indigo-600 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">GPS Scenario Builder (Chỉ dành cho Admin / Developer)</h2>
        <p className="text-sm text-slate-600">
          Công cụ thiết kế hành trình và sinh dữ liệu GPS mô phỏng này bị giới hạn quyền Admin để đảm bảo an toàn và cách ly tuyệt đối với dữ liệu GPS thật.
        </p>
        <button
          type="button"
          onClick={() => void selectRole('admin')}
          className="px-5 py-2.5 bg-slate-900 hover:bg-slate-800 text-white text-sm font-semibold rounded-xl"
        >
          Chuyển sang vai trò Admin / Developer
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Header Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Route className="h-5 w-5 text-indigo-600" />
            <h2 className="text-base font-bold text-slate-900">GPS Scenario Builder</h2>
            <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[11px] font-bold">
              SANDBOX · CÁCH LY GPS THẬT
            </span>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Vẽ hành trình, bám đường OSM thực tế, sinh GPS có nhiễu tái lập (Seed), phát lại Timeline & đánh giá RMSE với Ground Truth.
          </p>
        </div>

        {/* Drawing Toolbar */}
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setDrawMode('click')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border ${
              drawMode === 'click' ? 'bg-blue-600 text-white border-blue-700' : 'bg-white text-slate-700 border-slate-200'
            }`}
          >
            <MousePointerClick className="h-3.5 w-3.5" /> Click vẽ điểm
          </button>
          <button
            type="button"
            onClick={() => setDrawMode('freehand')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border ${
              drawMode === 'freehand' ? 'bg-indigo-600 text-white border-indigo-700' : 'bg-white text-slate-700 border-slate-200'
            }`}
          >
            <Pencil className="h-3.5 w-3.5" /> Vẽ tự do
          </button>
          <button
            type="button"
            onClick={handleUndo}
            disabled={undoStack.length === 0}
            title="Hoàn tác"
            className="p-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40"
          >
            <Undo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={handleRedo}
            disabled={redoStack.length === 0}
            title="Làm lại"
            className="p-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40"
          >
            <Redo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={handleClearRoute}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-rose-200 bg-rose-50 text-rose-700 text-xs font-semibold"
          >
            <Trash2 className="h-3.5 w-3.5" /> Xóa đường
          </button>
        </div>
      </div>

      {/* Main Workspace: 70% Map + 30% Controls */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        {/* Left: Map + Routing Status + Playback Timeline (8 cols ≈ 67-70%) */}
        <div className="xl:col-span-8 space-y-3">
          {/* Routing Status Banner */}
          <div
            className={`rounded-xl px-3.5 py-2.5 text-xs border flex flex-wrap items-center justify-between gap-2 ${
              routingStatus === 'ROUTED'
                ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                : routingStatus === 'NO_ROUTE' || routingStatus === 'PROVIDER_UNAVAILABLE'
                ? 'bg-rose-50 border-rose-200 text-rose-900'
                : 'bg-slate-50 border-slate-200 text-slate-700'
            }`}
          >
            <div className="flex items-center gap-2">
              {routingStatus === 'ROUTED' ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
              ) : routingStatus === 'NO_ROUTE' || routingStatus === 'PROVIDER_UNAVAILABLE' ? (
                <AlertTriangle className="h-4 w-4 text-rose-600 shrink-0" />
              ) : (
                <RefreshCw className={`h-4 w-4 shrink-0 ${routingStatus === 'LOADING' ? 'animate-spin text-blue-600' : 'text-slate-400'}`} />
              )}
              <span className="font-medium">{routingMessage}</span>
            </div>

            <div className="flex items-center gap-2">
              <select
                value={providerPref}
                onChange={(e) => setProviderPref(e.target.value as RoutingProviderPreference)}
                className="px-2 py-1 rounded-lg border border-slate-300 bg-white text-[11px]"
              >
                <option value="auto">Auto (OSM cục bộ → OSRM)</option>
                <option value="local_osm">OSM cục bộ (Hà Nội)</option>
                <option value="osrm">OSRM Public</option>
              </select>
              {waypoints.length >= 2 && (
                <button
                  type="button"
                  onClick={() => void triggerSnapRoute(waypoints, drawMode === 'freehand')}
                  className="px-2.5 py-1 rounded-lg bg-white border border-slate-300 hover:bg-slate-100 font-semibold text-[11px]"
                >
                  Thử lại bám đường
                </button>
              )}
            </div>
          </div>

          {alternatives.length > 1 && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-500 font-semibold">Phương án tuyến:</span>
              {alternatives.map((alt, idx) => (
                <button
                  key={alt.route_index}
                  type="button"
                  onClick={() => handleSelectAlternative(idx)}
                  className={`px-2.5 py-1 rounded-lg border text-xs font-semibold ${
                    selectedAltIdx === idx
                      ? 'bg-emerald-600 text-white border-emerald-700'
                      : 'bg-white text-slate-700 border-slate-300'
                  }`}
                >
                  {alt.label} ({formatDistance(alt.total_distance_m)})
                </button>
              ))}
            </div>
          )}

          {/* 4-Layer Independent Toggle & Legend Bar */}
          <div className="bg-white rounded-xl border border-slate-200 px-3 py-2 flex flex-wrap items-center gap-2 text-xs shadow-sm">
            <span className="font-semibold text-slate-600 mr-1">Lớp bản đồ:</span>
            <button
              type="button"
              onClick={() => setShowGroundTruth((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border font-semibold transition ${
                showGroundTruth
                  ? 'bg-emerald-50 border-emerald-400 text-emerald-800'
                  : 'bg-slate-50 border-slate-200 text-slate-400 line-through'
              }`}
            >
              <span className="w-3.5 h-1 rounded-full bg-emerald-600 inline-block" />
              Ground Truth (OSM)
            </button>
            <button
              type="button"
              onClick={() => setShowSimulatedRaw((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border font-semibold transition ${
                showSimulatedRaw
                  ? 'bg-orange-50 border-orange-400 text-orange-800'
                  : 'bg-slate-50 border-slate-200 text-slate-400 line-through'
              }`}
            >
              <span className="w-2.5 h-2.5 rounded-full bg-orange-500 inline-block" />
              Simulated Raw GPS
            </button>
            <button
              type="button"
              onClick={() => setShowFilteredGps((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border font-semibold transition ${
                showFilteredGps
                  ? 'bg-teal-50 border-teal-400 text-teal-800'
                  : 'bg-slate-50 border-slate-200 text-slate-400 line-through'
              }`}
            >
              <span className="w-3.5 h-1 rounded-full bg-teal-600 inline-block" />
              Filtered GPS (Kalman)
            </button>
            <button
              type="button"
              onClick={() => setShowMapMatched((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border font-semibold transition ${
                showMapMatched
                  ? 'bg-blue-50 border-blue-400 text-blue-800'
                  : 'bg-slate-50 border-slate-200 text-slate-400 line-through'
              }`}
            >
              <span className="w-3.5 h-1 rounded-full bg-blue-600 inline-block" />
              Map Matching (OSM)
            </button>
          </div>

          {/* Map Canvas */}
          <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-sm h-[520px] relative">
            <MapContainer center={DEFAULT_CENTER} zoom={16} className="h-full w-full">
              <TileLayer
                attribution="&copy; OpenStreetMap contributors"
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
              />
              <DrawInteractionLayer
                drawMode={drawMode}
                onAddPoint={handleAddPoint}
                onFreehandFinish={handleFreehandFinish}
                onFreehandStrokeChange={setFreehandStroke}
              />

              {/* Live Freehand Sketch */}
              {freehandStroke.length >= 2 && (
                <Polyline positions={freehandStroke} pathOptions={{ color: '#6366f1', weight: 3, dashArray: '6 4' }} />
              )}

              {/* Layer 1: Ground Truth (OSM Road-Snapped Solid Green) */}
              {showGroundTruth && routeGeometry.length >= 2 && (
                <Polyline positions={routeGeometry} pathOptions={{ color: '#16a34a', weight: 5, opacity: 0.92 }} />
              )}

              {/* Layer 2: Simulated Raw GPS (Orange/Red points + gap-broken dashed line) */}
              {showSimulatedRaw &&
                simulatedRawSegments.map((seg, sIdx) => (
                  <Polyline
                    key={`raw-seg-${sIdx}`}
                    positions={seg}
                    pathOptions={{ color: '#ea580c', weight: 2, opacity: 0.55, dashArray: '4 4' }}
                  />
                ))}
              {showSimulatedRaw &&
                activeRun &&
                activeRun.simulated_raw.map((p, idx) => (
                  <CircleMarker
                    key={`${p.event_id}-${idx}`}
                    center={[p.latitude, p.longitude]}
                    radius={p.anomaly_tag === 'OUTLIER_JUMP' ? 5.5 : 3.2}
                    pathOptions={{
                      color: p.anomaly_tag === 'OUTLIER_JUMP' ? '#dc2626' : '#ea580c',
                      fillColor: p.anomaly_tag === 'OUTLIER_JUMP' ? '#ef4444' : '#f97316',
                      fillOpacity: 0.8,
                      weight: 1,
                    }}
                  >
                    <Tooltip direction="top" offset={[0, -4]}>
                      <div className="text-[11px] leading-tight">
                        <div className="font-bold text-orange-700">
                          Simulated Raw #{idx + 1} {p.anomaly_tag ? `(${p.anomaly_tag})` : ''}
                        </div>
                        <div>{p.latitude.toFixed(6)}, {p.longitude.toFixed(6)}</div>
                        <div>Sai số: ±{p.accuracy_m.toFixed(1)}m · Tốc độ: {formatSpeed(p.speed_mps)}</div>
                        <div>Lúc: {formatVietnamTime(p.timestamp)}</div>
                      </div>
                    </Tooltip>
                  </CircleMarker>
                ))}

              {/* Layer 3: Filtered GPS (Kalman — Teal) */}
              {showFilteredGps &&
                compareResult &&
                (compareResult.trajectories[overlayAlgo]?.length >= 2 ||
                  compareResult.trajectories['kalman_adaptive']?.length >= 2) && (
                  <Polyline
                    positions={
                      overlayAlgo !== 'map_matching' && compareResult.trajectories[overlayAlgo]?.length >= 2
                        ? compareResult.trajectories[overlayAlgo]
                        : compareResult.trajectories['kalman_adaptive']
                    }
                    pathOptions={{ color: '#0d9488', weight: 3.5, opacity: 0.95 }}
                  />
                )}

              {/* Layer 4: Map Matching (OSM — Blue) */}
              {showMapMatched && compareResult && compareResult.trajectories['map_matching']?.length >= 2 && (
                <Polyline
                  positions={compareResult.trajectories['map_matching']}
                  pathOptions={{ color: '#2563eb', weight: 3.5, opacity: 0.95 }}
                />
              )}

              {/* Sandbox HOME Safe Zone Preview */}
              {waypoints.length > 0 && panelTab === 'evaluate' && (
                <Circle
                  center={[waypoints[0].latitude, waypoints[0].longitude]}
                  radius={sandboxRadiusM}
                  pathOptions={{ color: '#7c3aed', fillColor: '#8b5cf6', fillOpacity: 0.12, dashArray: '5 5' }}
                />
              )}

              {/* Draggable Waypoint Markers (A = Start, B = End, 2..N-1 = Intermediate) */}
              {waypoints.map((w, idx) => (
                <Marker
                  key={`wp-${idx}`}
                  position={[w.latitude, w.longitude]}
                  icon={makeWaypointIcon(idx, waypoints.length)}
                  draggable
                  eventHandlers={{
                    dragend: (e) => {
                      const ll = (e.target as L.Marker).getLatLng();
                      handleDragWaypoint(idx, ll.lat, ll.lng);
                    },
                  }}
                >
                  <Tooltip direction="top" offset={[0, -10]}>
                    <span className="text-[11px] font-semibold">
                      {idx === 0 ? 'A (Bắt đầu)' : idx === waypoints.length - 1 ? 'B (Kết thúc)' : `Điểm ${idx + 1}`}
                      {` · ${w.latitude.toFixed(5)}, ${w.longitude.toFixed(5)}`}
                    </span>
                  </Tooltip>
                  <Popup>
                    <div className="text-xs">
                      <div className="font-bold">
                        {idx === 0 ? 'Điểm đầu A' : idx === waypoints.length - 1 ? 'Điểm cuối B' : `Điểm #${idx + 1}`}{' '}
                        {w.name || ''}
                      </div>
                      <div>{w.latitude.toFixed(6)}, {w.longitude.toFixed(6)}</div>
                      <div>Dừng nghỉ: {w.stop_duration_sec}s</div>
                    </div>
                  </Popup>
                </Marker>
              ))}

              {/* Playback Trail & Animated Marker */}
              {playedTrail.length >= 2 && (
                <Polyline positions={playedTrail} pathOptions={{ color: '#0284c7', weight: 3 }} />
              )}
              {activePlayPoint && (
                <>
                  <Circle
                    center={[activePlayPoint.latitude, activePlayPoint.longitude]}
                    radius={activePlayPoint.accuracy_m}
                    pathOptions={{ color: '#0284c7', fillOpacity: 0.15, weight: 1 }}
                  />
                  <CircleMarker
                    center={[activePlayPoint.latitude, activePlayPoint.longitude]}
                    radius={8}
                    pathOptions={{ color: '#ffffff', weight: 3, fillColor: '#2563eb', fillOpacity: 1 }}
                  />
                </>
              )}
            </MapContainer>
          </div>

          {/* Playback Timeline Bar */}
          <div className="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-sm space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                {!isPlaying ? (
                  <button
                    type="button"
                    disabled={!activeRun}
                    onClick={() => setIsPlaying(true)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 disabled:bg-slate-300 text-white text-xs font-bold"
                  >
                    <Play className="h-3.5 w-3.5 fill-current" /> Play
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => setIsPlaying(false)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-amber-500 text-white text-xs font-bold"
                  >
                    <Pause className="h-3.5 w-3.5 fill-current" /> Pause
                  </button>
                )}
                <button
                  type="button"
                  disabled={!activeRun}
                  onClick={() => {
                    setIsPlaying(false);
                    setPlayIndex(0);
                  }}
                  className="p-1.5 rounded-xl border border-slate-200 hover:bg-slate-100 disabled:opacity-40"
                  title="Stop"
                >
                  <Square className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  disabled={!activeRun}
                  onClick={() => {
                    setPlayIndex(0);
                    setIsPlaying(true);
                  }}
                  className="p-1.5 rounded-xl border border-slate-200 hover:bg-slate-100 disabled:opacity-40"
                  title="Replay"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                </button>

                <div className="inline-flex rounded-lg border border-slate-200 overflow-hidden ml-2">
                  {PLAYBACK_SPEEDS.map((spd) => (
                    <button
                      key={spd}
                      type="button"
                      onClick={() => setPlaySpeed(spd)}
                      className={`px-2 py-1 text-[11px] font-semibold ${
                        playSpeed === spd ? 'bg-slate-900 text-white' : 'bg-white text-slate-600'
                      }`}
                    >
                      {spd}x
                    </button>
                  ))}
                </div>
              </div>

              {activePlayPoint ? (
                <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
                  <span>Điểm: <strong>{playIndex + 1}/{activeRun?.simulated_raw.length}</strong></span>
                  <span>Lúc: <strong>{formatVietnamTime(activePlayPoint.timestamp)}</strong></span>
                  <span>Tốc độ: <strong>{formatSpeed(activePlayPoint.speed_mps)}</strong></span>
                  <span>Sai số: <strong>±{activePlayPoint.accuracy_m.toFixed(1)}m</strong></span>
                  {activePlayPoint.anomaly_tag && (
                    <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-800 font-bold">
                      {activePlayPoint.anomaly_tag}
                    </span>
                  )}
                </div>
              ) : (
                <span className="text-xs text-slate-400">Sinh dữ liệu GPS để phát lại trên Timeline</span>
              )}
            </div>

            <input
              type="range"
              min={0}
              max={Math.max(0, (activeRun?.simulated_raw.length || 1) - 1)}
              value={playIndex}
              disabled={!activeRun}
              onChange={(e) => setPlayIndex(Number(e.target.value))}
              className="w-full"
            />
          </div>
        </div>

        {/* Right: Clean Tabbed Control Panel (4 cols ≈ 30%) */}
        <div className="xl:col-span-4 bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-col space-y-4">
          <div className="grid grid-cols-3 gap-1 bg-slate-100 p-1 rounded-xl text-xs font-semibold">
            <button
              type="button"
              onClick={() => setPanelTab('route')}
              className={`py-1.5 rounded-lg ${panelTab === 'route' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600'}`}
            >
              1. Hành trình
            </button>
            <button
              type="button"
              onClick={() => setPanelTab('generate')}
              className={`py-1.5 rounded-lg ${panelTab === 'generate' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600'}`}
            >
              2. Sinh GPS
            </button>
            <button
              type="button"
              onClick={() => setPanelTab('evaluate')}
              className={`py-1.5 rounded-lg ${panelTab === 'evaluate' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600'}`}
            >
              3. Đánh giá
            </button>
          </div>

          {speedWarnings.length > 0 && (
            <div className="p-2.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs space-y-1">
              {speedWarnings.map((w, i) => (
                <div key={i} className="flex items-start gap-1.5">
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-600 shrink-0 mt-0.5" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {panelTab === 'route' && (
            <div className="space-y-3 text-xs overflow-y-auto max-h-[560px] pr-1">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Tên kịch bản</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl text-sm"
                />
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Di chuyển</label>
                  <select
                    value={movementProfile}
                    onChange={(e) => setMovementProfile(e.target.value as MovementProfile)}
                    className="w-full px-2.5 py-2 border border-slate-300 rounded-xl bg-white"
                  >
                    <option value="walking">Đi bộ</option>
                    <option value="cycling">Xe đạp</option>
                    <option value="motorbike">Xe máy</option>
                    <option value="car">Ô tô</option>
                    <option value="stationary">Đứng yên</option>
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Chế độ thời gian</label>
                  <select
                    value={durationMode}
                    onChange={(e) => setDurationMode(e.target.value as DurationMode)}
                    className="w-full px-2.5 py-2 border border-slate-300 rounded-xl bg-white"
                  >
                    <option value="total">Tổng thời gian</option>
                    <option value="per_segment">Từng đoạn</option>
                  </select>
                </div>
              </div>

              {durationMode === 'total' ? (
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Tổng thời gian hành trình (phút) · Chiều dài: {formatDistance(routeDistanceM)}
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={1440}
                    value={Math.round(totalDurationSec / 60)}
                    onChange={(e) => setTotalDurationSec(Math.max(60, (Number(e.target.value) || 1) * 60))}
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl"
                  />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <div className="font-semibold text-slate-700">Thời gian từng đoạn (giây):</div>
                  {waypoints.slice(0, -1).map((_, idx) => (
                    <div key={idx} className="flex items-center justify-between gap-2 bg-slate-50 p-2 rounded-lg">
                      <span>Đoạn {idx + 1}→{idx + 2} ({formatDistance(segmentDistancesM[idx] || 0)})</span>
                      <input
                        type="number"
                        min={5}
                        value={segmentDurationsSec[idx] || 120}
                        onChange={(e) => {
                          const next = [...segmentDurationsSec];
                          next[idx] = Math.max(5, Number(e.target.value) || 5);
                          setSegmentDurationsSec(next);
                        }}
                        className="w-20 px-2 py-1 border border-slate-300 rounded bg-white font-mono"
                      />
                    </div>
                  ))}
                </div>
              )}

              {/* Waypoint List */}
              <div className="space-y-1.5">
                <div className="font-semibold text-slate-700">Danh sách Waypoints ({waypoints.length})</div>
                {waypoints.length === 0 ? (
                  <div className="p-4 text-center text-slate-400 bg-slate-50 rounded-xl">
                    Nhấn lên bản đồ Hà Nội để thêm điểm.
                  </div>
                ) : (
                  waypoints.map((w, idx) => (
                    <div key={idx} className="p-2 rounded-xl border border-slate-200 bg-slate-50 space-y-1.5">
                      <div className="flex items-center justify-between gap-1">
                        <input
                          type="text"
                          value={w.name || ''}
                          onChange={(e) => {
                            const next = waypoints.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x));
                            setWaypoints(next);
                          }}
                          className="flex-1 px-2 py-1 rounded bg-white border border-slate-200 text-xs font-semibold"
                        />
                        <button
                          type="button"
                          disabled={idx === 0}
                          onClick={() => {
                            const next = [...waypoints];
                            [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
                            commitWaypoints(next);
                            void triggerSnapRoute(next, false);
                          }}
                          className="p-1 rounded hover:bg-slate-200 disabled:opacity-30"
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={idx === waypoints.length - 1}
                          onClick={() => {
                            const next = [...waypoints];
                            [next[idx + 1], next[idx]] = [next[idx], next[idx + 1]];
                            commitWaypoints(next);
                            void triggerSnapRoute(next, false);
                          }}
                          className="p-1 rounded hover:bg-slate-200 disabled:opacity-30"
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const next = waypoints.filter((_, i) => i !== idx);
                            commitWaypoints(next);
                            void triggerSnapRoute(next, false);
                          }}
                          className="p-1 rounded text-rose-600 hover:bg-rose-100"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-slate-500">
                        <span className="font-mono">{w.latitude.toFixed(5)}, {w.longitude.toFixed(5)}</span>
                        <label className="flex items-center gap-1">
                          Dừng (s):
                          <input
                            type="number"
                            min={0}
                            value={w.stop_duration_sec}
                            onChange={(e) => {
                              const next = waypoints.map((x, i) =>
                                i === idx ? { ...x, stop_duration_sec: Math.max(0, Number(e.target.value) || 0) } : x
                              );
                              setWaypoints(next);
                            }}
                            className="w-16 px-1.5 py-0.5 border border-slate-300 rounded bg-white"
                          />
                        </label>
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="flex gap-2 pt-1">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handleSaveScenario()}
                  className="flex-1 inline-flex items-center justify-center gap-1.5 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold"
                >
                  <Save className="h-3.5 w-3.5" /> {saving ? 'Đang lưu...' : 'Lưu kịch bản'}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setActiveScenarioId(null);
                    setName('Kịch bản mới');
                  }}
                  className="px-3 py-2 rounded-xl border border-slate-300 text-slate-700 font-semibold"
                >
                  Tạo mới
                </button>
              </div>

              {/* Saved Scenarios */}
              {savedScenarios.length > 0 && (
                <div className="border-t border-slate-200 pt-3 space-y-1.5">
                  <div className="font-semibold text-slate-700">Kịch bản đã lưu ({savedScenarios.length})</div>
                  {savedScenarios.map((sc) => (
                    <div key={sc.id} className="flex items-center justify-between gap-2 p-2 rounded-lg bg-slate-50 border border-slate-200">
                      <button
                        type="button"
                        onClick={() => handleLoadScenario(sc)}
                        className="text-left flex-1 truncate font-semibold text-slate-800 hover:text-blue-700"
                      >
                        {sc.name}
                      </button>
                      <button
                        type="button"
                        title="Nhân bản"
                        onClick={async () => {
                          await scenarioApi.duplicateScenario(sc.id);
                          await loadSavedScenarios();
                          addToast('success', 'Đã nhân bản kịch bản.');
                        }}
                        className="p-1 text-slate-500 hover:text-blue-600"
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title="Xóa"
                        onClick={async () => {
                          await scenarioApi.deleteScenario(sc.id);
                          if (activeScenarioId === sc.id) setActiveScenarioId(null);
                          await loadSavedScenarios();
                          addToast('info', 'Đã xóa kịch bản.');
                        }}
                        className="p-1 text-rose-500 hover:text-rose-700"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {panelTab === 'generate' && (
            <div className="space-y-3 text-xs overflow-y-auto max-h-[560px] pr-1">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Sampling Interval (giây)</label>
                <div className="flex flex-wrap gap-1.5">
                  {SAMPLING_PRESETS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setSamplingIntervalSec(s)}
                      className={`px-2.5 py-1 rounded-lg border font-semibold ${
                        samplingIntervalSec === s ? 'bg-blue-600 text-white border-blue-700' : 'bg-white text-slate-700 border-slate-300'
                      }`}
                    >
                      {s}s
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Random Seed (tái lập)</label>
                  <input
                    type="number"
                    value={seed}
                    onChange={(e) => setSeed(Number(e.target.value) || 0)}
                    className="w-full px-2.5 py-1.5 border border-slate-300 rounded-xl font-mono"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Mức nhiễu GPS</label>
                  <select
                    value={noiseConfig.noise_level}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, noise_level: e.target.value as NoiseLevel }))}
                    className="w-full px-2.5 py-1.5 border border-slate-300 rounded-xl bg-white"
                  >
                    <option value="low">Low (~3.5m)</option>
                    <option value="medium">Medium (~8m)</option>
                    <option value="high">High (~18m)</option>
                    <option value="custom">Custom</option>
                  </select>
                </div>
              </div>

              {noiseConfig.noise_level === 'custom' && (
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-slate-600 mb-1">Sigma vị trí (m)</label>
                    <input
                      type="number"
                      min={0}
                      max={100}
                      value={noiseConfig.custom_sigma_m ?? 8}
                      onChange={(e) => setNoiseConfig((c) => ({ ...c, custom_sigma_m: Number(e.target.value) }))}
                      className="w-full px-2 py-1 border border-slate-300 rounded-lg"
                    />
                  </div>
                  <div>
                    <label className="block text-slate-600 mb-1">Accuracy báo cáo (m)</label>
                    <input
                      type="number"
                      min={1}
                      max={200}
                      value={noiseConfig.custom_accuracy_m ?? 15}
                      onChange={(e) => setNoiseConfig((c) => ({ ...c, custom_accuracy_m: Number(e.target.value) }))}
                      className="w-full px-2 py-1 border border-slate-300 rounded-lg"
                    />
                  </div>
                </div>
              )}

              <div className="space-y-1.5 bg-slate-50 p-3 rounded-xl border border-slate-200">
                <div className="font-semibold text-slate-700">Sự cố GPS mô phỏng</div>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseConfig.enable_drift}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, enable_drift: e.target.checked }))}
                  />
                  <span>GPS Drift khi đứng yên / dừng</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseConfig.signal_loss_enabled}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, signal_loss_enabled: e.target.checked }))}
                  />
                  <span>Mất tín hiệu GPS ({noiseConfig.signal_loss_duration_sec}s giữa hành trình)</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseConfig.enable_jump_outlier}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, enable_jump_outlier: e.target.checked }))}
                  />
                  <span>Tiêm điểm nhảy Outlier ({noiseConfig.outlier_count} điểm, ±{noiseConfig.outlier_magnitude_m}m)</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseConfig.inject_duplicate_event}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, inject_duplicate_event: e.target.checked }))}
                  />
                  <span>Tiêm bản ghi trùng `event_id` (Duplicate)</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseConfig.inject_out_of_order}
                    onChange={(e) => setNoiseConfig((c) => ({ ...c, inject_out_of_order: e.target.checked }))}
                  />
                  <span>Tiêm bản ghi sai thứ tự thời gian (Out-of-order)</span>
                </label>
              </div>

              <button
                type="button"
                disabled={
                  generating ||
                  waypoints.length === 0 ||
                  (movementProfile !== 'stationary' && routingStatus !== 'ROUTED')
                }
                onClick={() => void handleGenerateGps()}
                className="w-full py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 text-white font-bold text-sm"
              >
                {routingStatus === 'LOADING'
                  ? 'Đang bám đường OSM...'
                  : generating
                  ? 'Đang sinh dữ liệu GPS...'
                  : 'Sinh dữ liệu GPS mô phỏng'}
              </button>

              {activeRun && (
                <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 space-y-2">
                  <div className="font-bold text-emerald-900">
                    Đã sinh: {activeRun.point_count} điểm · {formatDistance(activeRun.total_distance_m)}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => void handleExport('csv')}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-800 font-semibold"
                    >
                      <Download className="h-3.5 w-3.5" /> CSV
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExport('json')}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-800 font-semibold"
                    >
                      <Download className="h-3.5 w-3.5" /> JSON
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExport('gpx')}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-800 font-semibold"
                    >
                      <Download className="h-3.5 w-3.5" /> GPX
                    </button>
                  </div>
                </div>
              )}

              <button
                type="button"
                onClick={async () => {
                  const r = await scenarioApi.purgeAllScenarios();
                  setSavedScenarios([]);
                  setActiveScenarioId(null);
                  setActiveRun(null);
                  addToast('info', `Đã xóa ${r.deleted_scenarios} kịch bản mô phỏng (0 bản ghi GPS thật bị ảnh hưởng).`);
                }}
                className="w-full py-2 rounded-xl border border-rose-200 text-rose-700 hover:bg-rose-50 font-semibold"
              >
                Xóa toàn bộ dữ liệu Simulation
              </button>
            </div>
          )}

          {panelTab === 'evaluate' && (
            <div className="space-y-3 text-xs overflow-y-auto max-h-[560px] pr-1">
              {!activeRun ? (
                <div className="p-6 text-center text-slate-500 bg-slate-50 rounded-xl">
                  Hãy chuyển sang tab <strong>2. Sinh GPS</strong> để tạo dữ liệu mô phỏng trước.
                </div>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={comparing}
                    onClick={() => void handleRunCompare()}
                    className="w-full inline-flex items-center justify-center gap-1.5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold"
                  >
                    <FlaskConical className="h-4 w-4" />
                    {comparing ? 'Đang chạy 9 thuật toán...' : 'So sánh 9 thuật toán vs Ground Truth'}
                  </button>

                  {compareResult && (
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-slate-800">Kết quả RMSE / MAE / P95 (m)</span>
                        <select
                          value={overlayAlgo}
                          onChange={(e) => setOverlayAlgo(e.target.value)}
                          className="px-2 py-1 border border-slate-300 rounded-lg text-[11px]"
                        >
                          {compareResult.metrics.map((m) => (
                            <option key={m.algorithm} value={m.algorithm}>
                              Hiện: {m.algorithm}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="overflow-x-auto border border-slate-200 rounded-xl">
                        <table className="w-full text-[11px] text-left">
                          <thead className="bg-slate-50 text-slate-600">
                            <tr>
                              <th className="p-1.5">Thuật toán</th>
                              <th className="p-1.5 text-right">RMSE</th>
                              <th className="p-1.5 text-right">MAE</th>
                              <th className="p-1.5 text-right">P95</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {compareResult.metrics.map((m) => (
                              <tr key={m.algorithm}>
                                <td className="p-1.5 font-medium text-slate-800">{m.algorithm}</td>
                                <td className="p-1.5 text-right font-bold text-blue-700">{m.rmse_m.toFixed(2)}m</td>
                                <td className="p-1.5 text-right">{m.mae_m.toFixed(2)}m</td>
                                <td className="p-1.5 text-right">{m.p95_error_m.toFixed(2)}m</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {/* Sandbox Safety Evaluator */}
                  <div className="border-t border-slate-200 pt-3 space-y-2">
                    <div className="font-bold text-purple-900">Kiểm thử SANDBOX Geofence & Vắng nhà</div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-slate-600 mb-1">Bán kính HOME (m)</label>
                        <input
                          type="number"
                          min={20}
                          max={2000}
                          value={sandboxRadiusM}
                          onChange={(e) => setSandboxRadiusM(Number(e.target.value) || 100)}
                          className="w-full px-2 py-1 border border-slate-300 rounded-lg"
                        />
                      </div>
                      <div>
                        <label className="block text-slate-600 mb-1">Vắng tối đa (phút)</label>
                        <input
                          type="number"
                          min={1}
                          max={300}
                          value={sandboxMaxAbsMin}
                          onChange={(e) => setSandboxMaxAbsMin(Number(e.target.value) || 5)}
                          className="w-full px-2 py-1 border border-slate-300 rounded-lg"
                        />
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={sandboxBusy}
                      onClick={() => void handleRunSandbox()}
                      className="w-full py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white font-bold"
                    >
                      {sandboxBusy ? 'Đang chạy Sandbox...' : 'Chạy kiểm thử SANDBOX (0 thông báo thật)'}
                    </button>

                    {sandboxResult && (
                      <div className="space-y-1.5">
                        <div className="p-2 rounded-lg bg-purple-50 border border-purple-200 text-purple-900 font-semibold">
                          Sự kiện Sandbox: {sandboxResult.events.length} · Thông báo thật đã gửi: 0
                        </div>
                        {sandboxResult.events.map((ev, i) => (
                          <div key={i} className="p-2 rounded-lg bg-slate-50 border border-slate-200">
                            <div className="flex justify-between font-bold text-slate-800">
                              <span>{ev.event_type}</span>
                              <span className="font-mono text-[10px] text-slate-500">{formatVietnamTime(ev.timestamp)}</span>
                            </div>
                            <div className="text-[11px] text-slate-600 mt-0.5">{ev.reason}</div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Phase 6: Activity Recognition & Stay Point Ground-Truth Evaluator */}
                  <div className="border-t border-slate-200 pt-3 space-y-2">
                    <div className="font-bold text-teal-900">Đánh giá Nhận diện Hoạt động & Điểm dừng (Phase 6)</div>
                    <button
                      type="button"
                      disabled={activityEvalBusy}
                      onClick={async () => {
                        if (!activeRun) return;
                        setActivityEvalBusy(true);
                        try {
                          const res = await scenarioApi.evaluateRunActivity(activeRun.id);
                          setActivityEvalResult(res);
                          addToast('success', `Đánh giá xong: Accuracy ${(res.point_accuracy * 100).toFixed(1)}%, Macro F1 ${(res.macro_f1 * 100).toFixed(1)}%`);
                        } catch (err: any) {
                          addToast('error', err?.message || 'Không thể đánh giá nhận diện hoạt động.');
                        } finally {
                          setActivityEvalBusy(false);
                        }
                      }}
                      className="w-full py-2 rounded-xl bg-teal-600 hover:bg-teal-700 text-white font-bold"
                    >
                      {activityEvalBusy ? 'Đang chấm điểm Ground Truth...' : 'Chạy đánh giá Activity Recognition (GT)'}
                    </button>

                    {activityEvalResult && (
                      <div className="space-y-2 p-2.5 rounded-xl bg-teal-50/70 border border-teal-200">
                        <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                          <div className="p-1.5 rounded-lg bg-white border border-teal-100">
                            <div className="text-slate-500">Point Accuracy</div>
                            <div className="font-bold text-teal-800">
                              {(activityEvalResult.point_accuracy * 100).toFixed(1)}%
                            </div>
                          </div>
                          <div className="p-1.5 rounded-lg bg-white border border-teal-100">
                            <div className="text-slate-500">Macro F1</div>
                            <div className="font-bold text-teal-800">
                              {(activityEvalResult.macro_f1 * 100).toFixed(1)}%
                            </div>
                          </div>
                          <div className="p-1.5 rounded-lg bg-white border border-teal-100">
                            <div className="text-slate-500">Drift giả (Stationary)</div>
                            <div className="font-bold text-slate-900">
                              {(activityEvalResult.stationary_false_movement_rate * 100).toFixed(1)}%
                            </div>
                          </div>
                          <div className="p-1.5 rounded-lg bg-white border border-teal-100">
                            <div className="text-slate-500">Stay Points</div>
                            <div className="font-bold text-slate-900">
                              {activityEvalResult.detected_stay_points_count} / {activityEvalResult.gt_stay_points_count}
                            </div>
                          </div>
                        </div>
                        <div className="text-[10px] text-slate-500 italic">{activityEvalResult.disclaimer}</div>
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
