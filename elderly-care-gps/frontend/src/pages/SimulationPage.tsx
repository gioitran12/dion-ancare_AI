import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  Calendar,
  ChevronDown,
  ChevronUp,
  Clock,
  CopyPlus,
  CornerUpRight,
  Download,
  Edit3,
  ExternalLink,
  Gauge,
  History,
  MapPin,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Wifi,
  WifiOff,
  X,
  Zap,
} from 'lucide-react';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import {
  SIM_ROUTE_PRESETS,
  SimMovementMode,
  SimRoutePreset,
  SimulationLocationProvider,
} from '../providers/SimulationLocationProvider';
import { api, ApiError } from '../services/api';
import { offlineQueue } from '../services/offlineQueue';
import { routineLabApi } from '../services/routineLabApi';
import { Device, GeofenceZone, LocationIngestPayload, LocationRecord } from '../types/gps';
import { RoutineOverviewResponse } from '../types/routine';
import { generateUuid } from '../utils/format';

function haversineMetersLocal(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function minDistToPolylinesM(lat: number, lon: number, polylines: [number, number][][]): number {
  let best = Infinity;
  for (const line of polylines) {
    for (let i = 0; i < line.length; i++) {
      const d = haversineMetersLocal(lat, lon, line[i][0], line[i][1]);
      if (d < best) best = d;
    }
  }
  return Number.isFinite(best) ? Math.round(best) : 0;
}

export const SimulationPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const simProviderRef = useRef<SimulationLocationProvider>(new SimulationLocationProvider(20261208));

  const [simDevices, setSimDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [deviceGeofences, setDeviceGeofences] = useState<GeofenceZone[]>([]);
  const [showDeviceGeofences, setShowDeviceGeofences] = useState(true);
  const [routineOverview, setRoutineOverview] = useState<RoutineOverviewResponse | null>(null);
  const [selectedRouteGeometry, setSelectedRouteGeometry] = useState<[number, number][]>([]);
  const [showFamiliarRoutes, setShowFamiliarRoutes] = useState(true);
  const [cleaningDevices, setCleaningDevices] = useState(false);

  // Live anomaly threshold tracking (alerts ONLY fire after real GPS movement crosses configured thresholds!)
  const detourStreakRef = useRef(0);
  const detourAlertSentRef = useRef(false);
  const detourBranchRef = useRef<[number, number][]>([]);
  const originalRouteRef = useRef<[number, number][]>([]);
  const longStayMinRef = useRef(0);
  const longStayAlertSentRef = useRef(false);
  const lateOverdueMinRef = useRef(0);
  const lateAlertSentRef = useRef(false);
  const [liveEvalStatus, setLiveEvalStatus] = useState<{
    label: string;
    detail: string;
    progressPct: number;
    triggered: boolean;
    blockedReason?: string;
  } | null>(null);
  const [seed, setSeed] = useState(20261208);
  const [mode, setMode] = useState<SimMovementMode>('walking');
  const [speedMultiplier, setSpeedMultiplier] = useState(1);
  const [intervalMs, setIntervalMs] = useState(2000);
  const [noiseMeters, setNoiseMeters] = useState(0); // 0m mặc định = bám khít 100% đường đi trên bản đồ

  // Each simulated device owns AT MOST ONE dedicated route (0 or 1, persisted per device_id — zero multi-route dropdown clutter!)
  const STORAGE_KEY_SINGLE_ROUTE = 'elderly_sim_single_route_per_device_v1';
  const [deviceSingleRoutes, setDeviceSingleRoutes] = useState<Record<string, SimRoutePreset | null>>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY_SINGLE_ROUTE);
      if (raw) return JSON.parse(raw) as Record<string, SimRoutePreset | null>;
    } catch {
      // ignore storage errors
    }
    return {};
  });

  // Always use functional updater so async handlers / effects can NEVER overwrite a saved route with a stale closure
  const updateDeviceSingleRoutes = useCallback(
    (updater: (prev: Record<string, SimRoutePreset | null>) => Record<string, SimRoutePreset | null>) => {
      setDeviceSingleRoutes((prev) => {
        const next = updater(prev);
        if (next === prev) return prev;
        try {
          localStorage.setItem(STORAGE_KEY_SINGLE_ROUTE, JSON.stringify(next));
        } catch {
          // ignore storage quota errors
        }
        return next;
      });
    },
    []
  );

  const setRouteForDevice = useCallback(
    (deviceId: string, route: SimRoutePreset | null) => {
      if (!deviceId) return;
      updateDeviceSingleRoutes((prev) => ({ ...prev, [deviceId]: route }));
    },
    [updateDeviceSingleRoutes]
  );

  // Auto-initialize a single default route ONLY the first time a simulated device has never been registered
  // (checks latest `prev` inside functional updater — never overrides saved custom routes or explicit `null` after delete)
  useEffect(() => {
    if (!selectedDeviceId) return;
    updateDeviceSingleRoutes((prev) => {
      if (Object.prototype.hasOwnProperty.call(prev, selectedDeviceId)) return prev;
      const usedIds = new Set(
        Object.values(prev)
          .filter((r): r is SimRoutePreset => Boolean(r))
          .map((r) => r.id)
      );
      const defaultPreset = SIM_ROUTE_PRESETS.find((p) => !usedIds.has(p.id)) ?? SIM_ROUTE_PRESETS[0];
      return { ...prev, [selectedDeviceId]: { ...defaultPreset } };
    });
  }, [selectedDeviceId, updateDeviceSingleRoutes]);

  const currentPreset: SimRoutePreset | null = selectedDeviceId
    ? Object.prototype.hasOwnProperty.call(deviceSingleRoutes, selectedDeviceId)
      ? deviceSingleRoutes[selectedDeviceId]
      : SIM_ROUTE_PRESETS[0]
    : null;
  const currentStartWp = currentPreset?.waypoints?.[0] ?? null;
  const currentEndWp = currentPreset?.waypoints?.[currentPreset.waypoints.length - 1] ?? null;

  const [routeEditorMode, setRouteEditorMode] = useState<'closed' | 'create' | 'edit'>('closed');
  const [newLocName, setNewLocName] = useState<string>('');
  const [startPointName, setStartPointName] = useState<string>('Nhà riêng');
  const [endPointName, setEndPointName] = useState<string>('Công viên');
  const [customStartLat, setCustomStartLat] = useState<number>(21.0086);
  const [customStartLon, setCustomStartLon] = useState<number>(105.7848);
  const [customEndLat, setCustomEndLat] = useState<number>(21.0135);
  const [customEndLon, setCustomEndLon] = useState<number>(105.7920);
  const [showManualCoords, setShowManualCoords] = useState<boolean>(false);
  const [showAdvancedSim, setShowAdvancedSim] = useState<boolean>(false);
  const [mapPickTarget, setMapPickTarget] = useState<'start' | 'end' | null>(null);
  const [routeStatus, setRouteStatus] = useState<'idle' | 'loading' | 'routed' | 'error'>('idle');
  const [routeStatusMsg, setRouteStatusMsg] = useState<string>('Đang tải tuyến bám đường OSM...');
  const [routedDistanceM, setRoutedDistanceM] = useState<number>(0);
  const [traveledRoadCoords, setTraveledRoadCoords] = useState<[number, number][]>([]);
  const [traveledDistM, setTraveledDistM] = useState<number>(0);
  const [savingGps, setSavingGps] = useState<boolean>(false);
  const [savedSnapshot, setSavedSnapshot] = useState<{
    savedAt: string;
    points: number;
    distanceM: number;
    records: LocationRecord[];
  } | null>(null);

  const [simState, setSimState] = useState<'idle' | 'running' | 'paused'>('idle');
  const [simulatedOffline, setSimulatedOffline] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sentCount, setSentCount] = useState(0);
  const [queuedCount, setQueuedCount] = useState(0);
  const [latestRecord, setLatestRecord] = useState<LocationRecord | null>(null);
  const [trail, setTrail] = useState<LocationRecord[]>([]);
  const [lastPayload, setLastPayload] = useState<LocationIngestPayload | null>(null);
  const [logs, setLogs] = useState<string[]>([]);

  // Unified Routine Learning (7/14/30d) & Live Anomaly Maneuver Controls (for selectedDeviceId)
  const [routineSeedDays, setRoutineSeedDays] = useState<7 | 14 | 30>(30);
  const [seedingRoutine, setSeedingRoutine] = useState(false);
  const [seededSummary, setSeededSummary] = useState<{
    days: number;
    status: string;
    places: number;
    routes: number;
    anomalies: number;
    exitStr: string | null;
    returnStr: string | null;
  } | null>(null);
  const [activeManeuver, setActiveManeuver] = useState<'normal' | 'detour' | 'speed_up' | 'long_stay' | 'late_return'>('normal');
  const [triggeringManeuver, setTriggeringManeuver] = useState(false);

  const timerRef = useRef<number | null>(null);
  const offlineRef = useRef(false);
  offlineRef.current = simulatedOffline;

  const appendLog = useCallback((msg: string) => {
    const time = new Date().toLocaleTimeString('vi-VN');
    setLogs((prev) => [`[${time}] ${msg}`, ...prev.slice(0, 29)]);
  }, []);

  const loadSimDevices = useCallback(async () => {
    if (!user) return;
    const list = await api.listDevices(true);
    setSimDevices(list);
    if (list.length > 0 && !selectedDeviceId) {
      setSelectedDeviceId(list[0].id);
    }
  }, [user, selectedDeviceId]);

  useEffect(() => {
    void loadSimDevices();
  }, [loadSimDevices]);

  const snapRequestIdRef = useRef(0);

  const snapCurrentRoute = useCallback(async () => {
    if (!user) return false;
    const reqId = ++snapRequestIdRef.current;
    if (!currentPreset || currentPreset.waypoints.length < 2) {
      simProviderRef.current.setRoutedGeometry([], 'Chưa có tuyến đường');
      setSelectedRouteGeometry([]);
      originalRouteRef.current = [];
      setRoutedDistanceM(0);
      setRouteStatus('idle');
      setRouteStatusMsg('Thiết bị này chưa có tuyến đường. Nhấn "+ Tạo tuyến mới" để chọn điểm A và B.');
      return false;
    }
    setRouteStatus('loading');
    setRouteStatusMsg('Đang tìm tuyến bám đường giao thông thực tế (OSM)...');
    const wps = currentPreset.waypoints.map((w, idx) => ({
      order: idx,
      latitude: w.lat,
      longitude: w.lon,
      name: w.name,
      stop_duration_sec: 0,
    }));

    const profile = mode === 'vehicle' ? 'car' : mode === 'stationary' ? 'stationary' : 'walking';
    try {
      const res = await api.snapSimulationRoute({
        waypoints: wps,
        movement_profile: profile,
        provider: 'auto',
      });
      if (reqId !== snapRequestIdRef.current) return false;
      if (res.status === 'ROUTED' && res.geometry.length >= 2) {
        simProviderRef.current.setRoutedGeometry(res.geometry, currentPreset.label);
        setSelectedRouteGeometry(res.geometry);
        originalRouteRef.current = res.geometry;
        setRoutedDistanceM(res.total_distance_m);
        setRouteStatus('routed');
        setRouteStatusMsg(`Đã bám đường OSM thực tế (${Math.round(res.total_distance_m)} m · ${res.geometry.length} đỉnh đường).`);
        return true;
      }
      setRouteStatus('error');
      setRouteStatusMsg(res.message || 'Không tìm thấy tuyến đường giao thông hợp lệ (không nối thẳng).');
      return false;
    } catch (err) {
      if (reqId !== snapRequestIdRef.current) return false;
      setRouteStatus('error');
      setRouteStatusMsg(err instanceof ApiError ? err.message : 'Lỗi kết nối Routing Engine.');
      return false;
    }
  }, [user, currentPreset, mode]);

  useEffect(() => {
    if (simState === 'idle') {
      void snapCurrentRoute();
    }
  }, [snapCurrentRoute, simState]);

  const handleCreateDefaultSimDevice = async () => {
    try {
      const nextNum = simDevices.length + 1;
      const created = await api.createDevice({
        device_name: `Thiết bị Mô phỏng #${nextNum}`,
        device_type: 'simulated_tracker',
        source_type: 'simulated',
        is_simulated: true,
      });
      let assignedLabel = SIM_ROUTE_PRESETS[0].label;
      updateDeviceSingleRoutes((prev) => {
        const usedIds = new Set(
          Object.values(prev)
            .filter((r): r is SimRoutePreset => Boolean(r))
            .map((r) => r.id)
        );
        const nextPreset = SIM_ROUTE_PRESETS.find((p) => !usedIds.has(p.id)) ?? SIM_ROUTE_PRESETS[0];
        assignedLabel = nextPreset.label;
        return { ...prev, [created.id]: { ...nextPreset } };
      });
      setSimDevices((prev) => [created, ...prev]);
      setSelectedDeviceId(created.id);
      setRouteEditorMode('closed');
      setMapPickTarget(null);
      setTrail([]);
      setTraveledRoadCoords([]);
      setTraveledDistM(0);
      setLatestRecord(null);
      addToast(
        'success',
        `Đã tạo ${created.device_name} với 1 tuyến đường riêng "${assignedLabel.replace(/^★\s*/, '')}".`
      );
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tạo thiết bị mô phỏng.');
    }
  };

  const handleDeleteSelectedSimDevice = async () => {
    const dev = simDevices.find((d) => d.id === selectedDeviceId);
    if (!dev || !dev.is_simulated) return;
    if (!window.confirm(`Xóa thiết bị mô phỏng "${dev.device_name}" và toàn bộ dữ liệu mô phỏng của nó?`)) return;
    setCleaningDevices(true);
    try {
      await api.deleteDevice(dev.id);
      const remaining = simDevices.filter((d) => d.id !== dev.id);
      setSimDevices(remaining);
      updateDeviceSingleRoutes((prev) => {
        if (!Object.prototype.hasOwnProperty.call(prev, dev.id)) return prev;
        const copy = { ...prev };
        delete copy[dev.id];
        return copy;
      });
      setSelectedDeviceId(remaining[0]?.id || '');
      setRouteEditorMode('closed');
      setMapPickTarget(null);
      setTrail([]);
      setTraveledRoadCoords([]);
      setTraveledDistM(0);
      setLatestRecord(null);
      setSentCount(0);
      addToast('success', `Đã xóa thiết bị mô phỏng "${dev.device_name}".`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể xóa thiết bị mô phỏng.');
    } finally {
      setCleaningDevices(false);
    }
  };

  const handleCleanupExtraSimDevices = async () => {
    const extras = simDevices.filter((d) => d.is_simulated && d.id !== selectedDeviceId);
    if (extras.length === 0) return;
    const keepName = simDevices.find((d) => d.id === selectedDeviceId)?.device_name || 'thiết bị đang chọn';
    if (
      !window.confirm(
        `Xóa ${extras.length} thiết bị mô phỏng thừa và chỉ giữ lại "${keepName}"?\n(Thiết bị thật và dữ liệu GPS thật hoàn toàn không bị ảnh hưởng.)`
      )
    ) {
      return;
    }
    setCleaningDevices(true);
    let deleted = 0;
    try {
      for (const dev of extras) {
        try {
          await api.deleteDevice(dev.id);
          deleted += 1;
        } catch {
          // continue cleaning remaining devices
        }
      }
      const list = await api.listDevices(true);
      setSimDevices(list);
      if (list.length > 0 && !list.some((d) => d.id === selectedDeviceId)) {
        setSelectedDeviceId(list[0].id);
      }
      addToast('success', `Đã dọn sạch ${deleted} thiết bị mô phỏng thừa (0 thiết bị thật bị ảnh hưởng).`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Lỗi khi dọn thiết bị mô phỏng thừa.');
    } finally {
      setCleaningDevices(false);
    }
  };

  const openCreateRouteEditor = () => {
    setRouteEditorMode('create');
    setNewLocName('');
    setStartPointName('Nhà riêng');
    setEndPointName('Công viên');
    setCustomStartLat(currentStartWp?.lat ?? 21.0086);
    setCustomStartLon(currentStartWp?.lon ?? 105.7848);
    setCustomEndLat(currentEndWp?.lat ?? 21.0135);
    setCustomEndLon(currentEndWp?.lon ?? 105.792);
    setShowManualCoords(false);
    setMapPickTarget('start');
  };

  const openEditRouteEditor = () => {
    if (!currentPreset) {
      openCreateRouteEditor();
      return;
    }
    const cleanLabel = currentPreset.label.replace(/^★\s*/, '');
    setRouteEditorMode('edit');
    setNewLocName(cleanLabel);
    setStartPointName(currentStartWp?.name || 'Điểm đầu A');
    setEndPointName(currentEndWp?.name || 'Điểm cuối B');
    setCustomStartLat(currentStartWp?.lat ?? 21.0086);
    setCustomStartLon(currentStartWp?.lon ?? 105.7848);
    setCustomEndLat(currentEndWp?.lat ?? 21.0135);
    setCustomEndLon(currentEndWp?.lon ?? 105.792);
    setShowManualCoords(false);
    setMapPickTarget(null);
  };

  const handleSwapRouteDirection = () => {
    if (simState === 'running' || !currentPreset || !selectedDeviceId) return;
    const revStart = currentEndWp;
    const revEnd = currentStartWp;
    if (!revStart || !revEnd) return;
    const cleanName = `${revStart.name} → ${revEnd.name}`;
    const updated: SimRoutePreset = {
      id: `route_${selectedDeviceId}_${Date.now()}`,
      label: cleanName,
      description: cleanName,
      waypoints: [
        { name: revStart.name, lat: revStart.lat, lon: revStart.lon },
        { name: revEnd.name, lat: revEnd.lat, lon: revEnd.lon },
      ],
    };
    setRouteForDevice(selectedDeviceId, updated);
    setTrail([]);
    setTraveledRoadCoords([]);
    setTraveledDistM(0);
    setLatestRecord(null);
    addToast('info', `Đã đảo chiều tuyến: ${cleanName}`);
  };

  const handleSaveRouteEditor = () => {
    if (!selectedDeviceId) return;
    const startName = startPointName.trim() || 'Điểm đầu A';
    const endName = endPointName.trim() || 'Điểm cuối B';
    const label = newLocName.trim() || `${startName} → ${endName}`;
    const desc = `${startName} → ${endName}`;

    const nextRoute: SimRoutePreset = {
      id: `route_${selectedDeviceId}_${Date.now()}`,
      label,
      description: desc,
      waypoints: [
        { name: startName, lat: customStartLat, lon: customStartLon },
        { name: endName, lat: customEndLat, lon: customEndLon },
      ],
    };
    setRouteForDevice(selectedDeviceId, nextRoute);
    addToast(
      'success',
      routeEditorMode === 'edit'
        ? `Đã cập nhật tuyến "${label}" cho thiết bị này.`
        : `Đã tạo tuyến "${label}" cho thiết bị này.`
    );

    setRouteEditorMode('closed');
    setMapPickTarget(null);
    setTrail([]);
    setTraveledRoadCoords([]);
    setTraveledDistM(0);
    setLatestRecord(null);
  };

  const handleDeleteCurrentRoute = () => {
    if (!selectedDeviceId || !currentPreset) return;
    const cleanName = currentPreset.label.replace(/^★\s*/, '');
    if (!window.confirm(`Xóa tuyến đường "${cleanName}" của thiết bị này?`)) return;
    setRouteForDevice(selectedDeviceId, null);
    setRouteEditorMode('closed');
    setMapPickTarget(null);
    setSelectedRouteGeometry([]);
    originalRouteRef.current = [];
    setRoutedDistanceM(0);
    setTrail([]);
    setTraveledRoadCoords([]);
    setTraveledDistM(0);
    setLatestRecord(null);
    simProviderRef.current.setRoutedGeometry([], 'Chưa có tuyến đường');
    addToast('info', `Đã xóa tuyến đường "${cleanName}". Bạn có thể tạo tuyến mới bất kỳ lúc nào.`);
  };

  const handleUseDefaultRoute = () => {
    if (!selectedDeviceId) return;
    setRouteForDevice(selectedDeviceId, { ...SIM_ROUTE_PRESETS[0] });
    setRouteEditorMode('closed');
    addToast('success', 'Đã khôi phục tuyến mẫu mặc định cho thiết bị này.');
  };

  const handleMapClickPick = useCallback(
    (lat: number, lon: number) => {
      if (mapPickTarget === 'start') {
        setCustomStartLat(lat);
        setCustomStartLon(lon);
        setMapPickTarget('end');
        addToast('info', `Đã chọn Điểm bắt đầu A (${lat.toFixed(5)}, ${lon.toFixed(5)}). Click tiếp để chọn Điểm kết thúc B.`);
      } else if (mapPickTarget === 'end') {
        setCustomEndLat(lat);
        setCustomEndLon(lon);
        setMapPickTarget(null);
        addToast('success', `Đã chọn Điểm kết thúc B (${lat.toFixed(5)}, ${lon.toFixed(5)}). Nhấn "Lưu & chọn địa điểm này".`);
      }
    },
    [mapPickTarget, addToast]
  );

  const sendPointToBackend = useCallback(
    async (payload: LocationIngestPayload, label: string) => {
      setLastPayload(payload);
      if (offlineRef.current) {
        const count = await offlineQueue.enqueue(payload);
        setQueuedCount(count);
        appendLog(`[OFFLINE] Đã lưu đệm IndexedDB (${label}) — chờ đồng bộ: ${count}`);
        return;
      }
      try {
        const res = await api.ingestLocation(payload);
        if (res.record) {
          if (res.is_latest) setLatestRecord(res.record);
          if (!res.duplicate && !res.record.is_outlier) {
            setTrail((prev) => [...prev.slice(-199), res.record!]);
          }
          setSentCount((c) => c + (res.duplicate ? 0 : 1));
          appendLog(
            `${label} -> ${res.duplicate ? 'TRÙNG (idempotent)' : res.record.is_outlier ? 'ĐIỂM NHẢY (outlier)' : `OK (${res.record.quality_status})`}`
          );
        }
      } catch (err) {
        appendLog(`Lỗi gửi (${label}): ${err instanceof Error ? err.message : 'unknown'}`);
      }
    },
    [appendLog]
  );

  const emitTick = useCallback(async () => {
    if (!selectedDeviceId) return;
    const pt = simProviderRef.current.nextPoint({
      mode,
      speedMultiplier,
      noiseMeters,
      intervalMs,
    });
    setTraveledRoadCoords(simProviderRef.current.getTraveledRoadGeometry());
    setTraveledDistM(simProviderRef.current.getDistanceTraveledM());
    const payload: LocationIngestPayload = {
      schema_version: 1,
      event_id: generateUuid(),
      device_id: selectedDeviceId,
      session_id: sessionId,
      source: 'simulated',
      latitude: pt.latitude,
      longitude: pt.longitude,
      accuracy_m: pt.accuracy_m,
      altitude_m: pt.altitude_m,
      speed_mps: pt.speed_mps,
      heading_deg: pt.heading_deg,
      recorded_at: pt.recorded_at,
    };
    await sendPointToBackend(payload, `${pt.landmark} (${mode})`);
    void evaluateLiveAnomalyProgress(pt.latitude, pt.longitude, activeManeuver);
  }, [selectedDeviceId, mode, speedMultiplier, noiseMeters, intervalMs, sessionId, sendPointToBackend, activeManeuver]);

  useEffect(() => {
    if (simState !== 'running') {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }
    timerRef.current = window.setInterval(() => {
      void emitTick();
    }, intervalMs);
    return () => {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [simState, intervalMs, emitTick]);

  const handleStart = async () => {
    if (!selectedDeviceId) {
      addToast('warning', 'Vui lòng chọn hoặc tạo thiết bị mô phỏng trước.');
      return;
    }
    if (!simProviderRef.current.hasRoutedGeometry() || routeStatus !== 'routed') {
      const ok = await snapCurrentRoute();
      if (!ok) {
        addToast('error', 'Chưa tìm được tuyến bám đường OSM hợp lệ. Không tự nối đường thẳng.');
        return;
      }
    }
    try {
      // Đảm bảo mỗi thiết bị mô phỏng chỉ có 1 tuyến đường duy nhất khi bắt đầu phiên mới
      if (simState === 'idle') {
        await api.deleteDeviceLocations(selectedDeviceId);
        setTrail([]);
        setTraveledRoadCoords([]);
        setTraveledDistM(0);
        setSentCount(0);
        setLatestRecord(null);
        setSavedSnapshot(null);
        simProviderRef.current.reset(seed);
      }
      const s = await api.startTracking(selectedDeviceId);
      setSessionId(s.id);
      setSimState('running');
      appendLog(`Bắt đầu mô phỏng 1 tuyến đường đồng bộ (${Math.round(routedDistanceM)}m, seed=${seed}, mode=${mode}, noise=${noiseMeters}m).`);
      void emitTick();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể bắt đầu phiên mô phỏng.');
    }
  };

  const handleClearSimulatedHistory = async () => {
    if (!selectedDeviceId) return;
    setSimState('idle');
    try {
      const res = await api.deleteDeviceLocations(selectedDeviceId);
      setTrail([]);
      setTraveledRoadCoords([]);
      setTraveledDistM(0);
      setSavedSnapshot(null);
      setLatestRecord(null);
      setSentCount(0);
      simProviderRef.current.reset(seed);
      addToast('success', `Đã xóa ${res.deleted_count} bản ghi mô phỏng cũ của thiết bị này.`);
      appendLog(`Đã dọn sạch ${res.deleted_count} bản ghi mô phỏng cũ.`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể xóa lịch sử mô phỏng.');
    }
  };

  const handleStop = async () => {
    setSimState('idle');
    if (selectedDeviceId) {
      try {
        await api.stopTracking(selectedDeviceId, sessionId);
      } catch {
        // ignore
      }
    }
    setSessionId(null);
    appendLog('Đã dừng mô phỏng.');
  };

  const handleReset = () => {
    setSimState('idle');
    setActiveManeuver('normal');
    resetAnomalyTrackers();
    originalRouteRef.current = [];
    simProviderRef.current.reset(seed);
    setSentCount(0);
    setTrail([]);
    setTraveledRoadCoords([]);
    setTraveledDistM(0);
    setLatestRecord(null);
    setSavedSnapshot(null);
    setLogs([]);
    addToast('info', `Đã đặt lại hành trình mô phỏng với seed ${seed}.`);
  };

  useEffect(() => {
    if (!selectedDeviceId) {
      setDeviceGeofences([]);
      setRoutineOverview(null);
      return;
    }
    let active = true;
    setDeviceGeofences([]);
    setRoutineOverview(null);
    Promise.all([
      api.listGeofences(selectedDeviceId).catch(() => [] as GeofenceZone[]),
      api.getRoutineOverview(selectedDeviceId, false).catch(() => null),
    ]).then(([gfList, ov]) => {
      if (!active) return;
      setDeviceGeofences(gfList.filter((g) => g.device_id === selectedDeviceId));
      setRoutineOverview(ov);
    });
    return () => {
      active = false;
    };
  }, [selectedDeviceId, seededSummary]);

  // Since 1 simulated device = 1 dedicated route, ALL active safe zones of this device belong exclusively to it!
  const routeMatchingGeofences = deviceGeofences.filter((g) => g.is_active);

  // The currently selected A -> B OSM route IS the active Familiar Route baseline for this simulation
  // so ANY simulated device & ANY chosen route works consistently and visually!
  const activeFamiliarPolylines: [number, number][][] =
    selectedRouteGeometry.length >= 2 ? [selectedRouteGeometry] : [];
  const activeRouteCleanName = currentPreset ? currentPreset.label.replace(/^★\s*/, '') : 'Chưa có tuyến đường';

  const resetAnomalyTrackers = useCallback(() => {
    detourStreakRef.current = 0;
    detourAlertSentRef.current = false;
    detourBranchRef.current = [];
    longStayMinRef.current = 0;
    longStayAlertSentRef.current = false;
    lateOverdueMinRef.current = 0;
    lateAlertSentRef.current = false;
    setLiveEvalStatus(null);
  }, []);

  // Real threshold evaluation executed on EVERY GPS tick (never fakes an alert immediately on button click!)
  const evaluateLiveAnomalyProgress = async (
    lat: number,
    lon: number,
    maneuver: 'normal' | 'detour' | 'speed_up' | 'long_stay' | 'late_return'
  ) => {
    if (!selectedDeviceId || maneuver === 'normal' || maneuver === 'speed_up') return;

    if (maneuver === 'detour') {
      const refRoutes =
        activeFamiliarPolylines.length > 0
          ? activeFamiliarPolylines
          : originalRouteRef.current.length >= 2
          ? [originalRouteRef.current]
          : [];
      const thrM = routineOverview?.settings.route_deviation_distance_m ?? 180;
      const distM = refRoutes.length > 0 ? minDistToPolylinesM(lat, lon, refRoutes) : 0;
      const refSourceLabel = `tuyến quen "${activeRouteCleanName}"`;

      if (distM >= thrM) {
        detourStreakRef.current += 1;
      } else {
        detourStreakRef.current = 0;
      }

      const streak = detourStreakRef.current;
      const pct = Math.min(100, Math.round((distM / Math.max(1, thrM)) * 75 + (Math.min(streak, 3) / 3) * 25));

      if (streak >= 3 && !detourAlertSentRef.current) {
        detourAlertSentRef.current = true;
        setLiveEvalStatus({
          label: 'Đã xác nhận đi lệch tuyến → Đã phát cảnh báo',
          detail: `Lệch ${distM} m / ngưỡng ${thrM} m khỏi ${refSourceLabel} (đủ 3/3 mẫu liên tiếp).`,
          progressPct: 100,
          triggered: true,
        });
        await routineLabApi.emitDemoAlert({
          device_id: selectedDeviceId,
          alert_type: 'FAMILIAR_ROUTE_DEVIATION',
          severity: 'WARNING',
          title: 'Đi lệch tuyến đường quen thuộc',
          message: `GPS đo được độ lệch ${distM} m vượt ngưỡng ${thrM} m so với ${refSourceLabel} trong 3 mẫu liên tiếp.`,
          latitude: lat,
          longitude: lon,
          deviation_polyline: detourBranchRef.current.length >= 2 ? detourBranchRef.current : undefined,
        });
        addToast('warning', `Phát hiện đi lệch tuyến (${distM} m > ${thrM} m, đủ 3 mẫu liên tiếp) → Đã gửi cảnh báo!`);
        appendLog(`🚨 XÁC NHẬN LỆCH TUYẾN: ${distM}m > ${thrM}m (3/3 mẫu) → Gửi cảnh báo FAMILIAR_ROUTE_DEVIATION.`);
      } else if (!detourAlertSentRef.current) {
        setLiveEvalStatus({
          label: 'Đang theo dõi độ lệch khỏi tuyến quen (chưa cảnh báo)',
          detail: `Độ lệch thực tế: ${distM} m / ${thrM} m · Mẫu vượt ngưỡng liên tiếp: ${streak} / 3 (so với ${refSourceLabel}).`,
          progressPct: pct,
          triggered: false,
        });
      }
      return;
    }

    if (maneuver === 'long_stay') {
      const thrMin = routineOverview?.settings.new_place_long_stay_minutes ?? 60;
      // Check if current position is inside a learned familiar place or HOME geofence
      const insideFamiliar = (routineOverview?.familiar_places || []).find(
        (p) => haversineMetersLocal(lat, lon, p.center_latitude, p.center_longitude) <= Math.max(p.radius_m, 65)
      );
      const insideHome = deviceGeofences.find(
        (g) => g.is_primary_home && haversineMetersLocal(lat, lon, g.center_latitude, g.center_longitude) <= g.radius_m
      );
      if (insideFamiliar || insideHome) {
        const placeName = insideFamiliar?.name || insideHome?.name || 'Địa điểm quen thuộc';
        setLiveEvalStatus({
          label: `Đang dừng tại nơi quen thuộc (${placeName})`,
          detail: 'Theo Phương án B, dừng tại địa điểm đã học KHÔNG phát cảnh báo bất thường.',
          progressPct: 0,
          triggered: false,
          blockedReason: placeName,
        });
        return;
      }

      longStayMinRef.current += 12; // Accelerated dwell: +12 min per 2s tick (~10s to reach 60 min)
      const dwell = longStayMinRef.current;
      const pct = Math.min(100, Math.round((dwell / Math.max(1, thrMin)) * 100));

      if (dwell >= thrMin && !longStayAlertSentRef.current) {
        longStayAlertSentRef.current = true;
        setLiveEvalStatus({
          label: 'Đã xác nhận dừng quá lâu tại nơi lạ → Đã phát cảnh báo',
          detail: `Thời gian dừng quan sát: ${dwell} / ${thrMin} phút tại khu vực chưa từng học.`,
          progressPct: 100,
          triggered: true,
        });
        await routineLabApi.emitDemoAlert({
          device_id: selectedDeviceId,
          alert_type: 'UNUSUAL_LONG_STAY',
          severity: 'WARNING',
          title: 'Dừng quá lâu tại địa điểm lạ',
          message: `Thiết bị dừng liên tục ${dwell} phút (vượt ngưỡng ${thrMin} phút) tại vị trí chưa thuộc danh sách địa điểm quen thuộc.`,
          latitude: lat,
          longitude: lon,
        });
        addToast('warning', `Đã vượt ngưỡng dừng lâu nơi lạ (${dwell}/${thrMin} phút) → Đã gửi cảnh báo!`);
        appendLog(`🚨 XÁC NHẬN DỪNG LÂU NƠI LẠ: ${dwell}/${thrMin} phút → Gửi cảnh báo UNUSUAL_LONG_STAY.`);
      } else if (!longStayAlertSentRef.current) {
        setLiveEvalStatus({
          label: 'Đang theo dõi thời gian dừng tại địa điểm mới (chưa cảnh báo)',
          detail: `Đã dừng ${dwell} / ${thrMin} phút (Phương án B chỉ cảnh báo khi vượt ngưỡng).`,
          progressPct: pct,
          triggered: false,
        });
      }
      return;
    }

    if (maneuver === 'late_return') {
      const graceMin = routineOverview?.settings.late_return_grace_minutes ?? 60;
      const typicalReturnStr = routineOverview?.profile?.typical_home_return_str || '18:00 (mặc định)';
      const homeZone = deviceGeofences.find((g) => g.is_primary_home || g.category === 'HOME');
      if (homeZone && haversineMetersLocal(lat, lon, homeZone.center_latitude, homeZone.center_longitude) <= homeZone.radius_m) {
        setLiveEvalStatus({
          label: `Thiết bị đang ở trong vùng ${homeZone.name}`,
          detail: 'Người cao tuổi đã về nhà — hệ thống KHÔNG phát cảnh báo về nhà muộn.',
          progressPct: 0,
          triggered: false,
          blockedReason: homeZone.name,
        });
        return;
      }

      lateOverdueMinRef.current += 15; // Accelerated virtual clock: +15 min overdue per tick
      const overdue = lateOverdueMinRef.current;
      const pct = Math.min(100, Math.round((overdue / Math.max(1, graceMin)) * 100));

      if (overdue >= graceMin && !lateAlertSentRef.current) {
        lateAlertSentRef.current = true;
        setLiveEvalStatus({
          label: 'Đã xác nhận về nhà muộn bất thường → Đã phát cảnh báo',
          detail: `Đang ở ngoài nhà, quá giờ về thường lệ (${typicalReturnStr}) +${overdue} / +${graceMin} phút.`,
          progressPct: 100,
          triggered: true,
        });
        await routineLabApi.emitDemoAlert({
          device_id: selectedDeviceId,
          alert_type: 'UNUSUAL_RETURN_TIME',
          severity: 'WARNING',
          title: 'Về nhà muộn bất thường',
          message: `Thiết bị vẫn ở ngoài nhà và đã quá giờ trở về thường lệ (${typicalReturnStr}) ${overdue} phút (ngưỡng ${graceMin} phút).`,
          latitude: lat,
          longitude: lon,
        });
        addToast('warning', `Đã vượt ngưỡng về nhà muộn (+${overdue}/${graceMin} phút so với ${typicalReturnStr}) → Đã gửi cảnh báo!`);
        appendLog(`🚨 XÁC NHẬN VỀ NHÀ MUỘN: quá giờ về ${typicalReturnStr} +${overdue} phút → Gửi cảnh báo UNUSUAL_RETURN_TIME.`);
      } else if (!lateAlertSentRef.current) {
        setLiveEvalStatus({
          label: 'Đang theo dõi khung giờ trở về nhà (chưa cảnh báo)',
          detail: `Ngoài nhà quá giờ về thường lệ (${typicalReturnStr}): +${overdue} / +${graceMin} phút.`,
          progressPct: pct,
          triggered: false,
        });
      }
    }
  };

  // --- Unified Routine Seed (7 / 14 / 30 days) for THIS simulated device ---
  const handleQuickSeedRoutine = async () => {
    if (!selectedDeviceId) {
      addToast('warning', 'Vui lòng chọn thiết bị mô phỏng trước.');
      return;
    }
    setSeedingRoutine(true);
    appendLog(`Đang nạp & học thói quen ${routineSeedDays} ngày (OSM + 4 Service Production) cho thiết bị đang chọn...`);
    try {
      const res = await routineLabApi.quickSeedRoutine(selectedDeviceId, {
        total_days: routineSeedDays,
        seed,
      });
      setSeededSummary({
        days: res.total_days,
        status: res.profile_status,
        places: res.places_synced,
        routes: res.routes_synced,
        anomalies: res.anomalies_synced,
        exitStr: res.typical_exit_str,
        returnStr: res.typical_return_str,
      });
      appendLog(
        `Đã học xong ${res.total_days} ngày (${res.profile_status}): ${res.places_synced} địa điểm quen, ${res.routes_synced} tuyến, ${res.anomalies_synced} bất thường.`
      );
      addToast(
        'success',
        `Đã nạp xong dữ liệu ${res.total_days} ngày cho "${res.device_name}". Bạn có thể mở Bản đồ & Hoạt động hoặc Thói quen để xem ngay!`
      );
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể nạp dữ liệu học thói quen.');
    } finally {
      setSeedingRoutine(false);
    }
  };

  // Helper: ensure a tracking session is active before live maneuvers so /map tracks the exact same trip smoothly
  const ensureRunningSession = async (): Promise<string | null> => {
    if (!selectedDeviceId) return null;
    if (!simProviderRef.current.hasRoutedGeometry() || routeStatus !== 'routed') {
      await snapCurrentRoute();
    }
    if (sessionId && simState === 'running') return sessionId;
    const s = await api.startTracking(selectedDeviceId);
    setSessionId(s.id);
    setSimState('running');
    return s.id;
  };

  // Helper: emit 1 smooth road-following step immediately with explicit mode/speed overrides
  const emitSmoothStep = async (
    overrideMode: SimMovementMode,
    overrideSpeedMult: number,
    activeSid: string | null,
    label: string
  ) => {
    if (!selectedDeviceId) return null;
    const pt = simProviderRef.current.nextPoint({
      mode: overrideMode,
      speedMultiplier: overrideSpeedMult,
      noiseMeters,
      intervalMs,
    });
    setTraveledRoadCoords(simProviderRef.current.getTraveledRoadGeometry());
    setTraveledDistM(simProviderRef.current.getDistanceTraveledM());
    const payload: LocationIngestPayload = {
      schema_version: 1,
      event_id: generateUuid(),
      device_id: selectedDeviceId,
      session_id: activeSid,
      source: 'simulated',
      latitude: pt.latitude,
      longitude: pt.longitude,
      accuracy_m: pt.accuracy_m,
      altitude_m: pt.altitude_m,
      speed_mps: pt.speed_mps,
      heading_deg: pt.heading_deg,
      recorded_at: pt.recorded_at,
    };
    await sendPointToBackend(payload, label);
    return pt;
  };

  // --- Live Maneuver & Anomaly Triggers (ONLY changes real GPS behavior; alerts fire ONLY after crossing real thresholds!) ---
  const handleSuddenDetour = async () => {
    if (!selectedDeviceId) return;
    setTriggeringManeuver(true);
    try {
      const activeSid = await ensureRunningSession();
      const curPos = simProviderRef.current.getCurrentPosition();
      const curLat = curPos ? curPos[0] : (latestRecord?.latitude ?? customStartLat);
      const curLon = curPos ? curPos[1] : (latestRecord?.longitude ?? customStartLon);

      // Save original route geometry as fallback reference if no learned familiar route exists yet
      if (originalRouteRef.current.length < 2) {
        originalRouteRef.current = simProviderRef.current.getTraveledRoadGeometry();
      }

      // Compute a perpendicular OSM road branch ~450m away so the device genuinely walks past the 180m deviation threshold
      const dLatRoute = customEndLat - customStartLat;
      const dLonRoute = customEndLon - customStartLon;
      const norm = Math.hypot(dLatRoute, dLonRoute) || 1;
      const perpLat = (-dLonRoute / norm) * 0.0045;
      const perpLon = (dLatRoute / norm) * 0.0045;
      const detourTargetLat = curLat + perpLat;
      const detourTargetLon = curLon + perpLon;

      const snapped = await api.snapSimulationRoute({
        waypoints: [
          { order: 0, latitude: curLat, longitude: curLon, name: 'Vị trí rẽ hiện tại' },
          { order: 1, latitude: detourTargetLat, longitude: detourTargetLon, name: 'Nhánh rẽ lệch tuyến OSM' },
        ],
        movement_profile: 'walking',
        provider: 'auto',
      });
      if (snapped.status !== 'ROUTED' || snapped.geometry.length < 2) {
        addToast('warning', 'Không tìm thấy nhánh đường OSM gần vị trí hiện tại để rẽ.');
        return;
      }

      // Smoothly branch from exact current position — preserves ALL previous traveled yellow road behind!
      resetAnomalyTrackers();
      const branchGeom: [number, number][] = [[curLat, curLon], ...snapped.geometry];
      detourBranchRef.current = branchGeom;
      simProviderRef.current.branchRoute(branchGeom, 'Đoạn rẽ đột ngột (Lệch tuyến OSM)');
      setActiveManeuver('detour');
      setMode('walking');
      const nextMult = Math.max(3, speedMultiplier);
      setSpeedMultiplier(nextMult);

      // Advance 1 smooth step along the new OSM branch (NO instant fake alert — will alert only when distance > threshold for 3 ticks!)
      const stepPt = await emitSmoothStep('walking', nextMult, activeSid, 'Bắt đầu rẽ sang nhánh đường mới');
      if (stepPt) {
        void evaluateLiveAnomalyProgress(stepPt.latitude, stepPt.longitude, 'detour');
      }
      appendLog('↪ Đã bẻ hướng GPS sang nhánh đường OSM mới — đang đo độ lệch thực tế so với tuyến quen...');
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể kích hoạt rẽ đột ngột.');
    } finally {
      setTriggeringManeuver(false);
    }
  };

  const handleSuddenSpeedUp = async () => {
    if (!selectedDeviceId) return;
    setTriggeringManeuver(true);
    try {
      const activeSid = await ensureRunningSession();
      resetAnomalyTrackers();
      setMode('vehicle');
      setSpeedMultiplier(3);
      setActiveManeuver('speed_up');
      await emitSmoothStep('vehicle', 3, activeSid, 'Tăng tốc dọc tuyến OSM (~35 km/h)');
      setLiveEvalStatus({
        label: 'Đang di chuyển nhanh (~35 km/h · Xe máy/Ô tô 3x)',
        detail: 'GPS đang gửi vận tốc thực ~9.8 m/s dọc tuyến OSM để Bản đồ & Thói quen tự phân loại trạng thái Di chuyển nhanh.',
        progressPct: 100,
        triggered: false,
      });
      appendLog('⚡ Đã chuyển sang chế độ Xe máy/Ô tô (~35 km/h, 3x) dọc đúng tuyến OSM.');
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể tăng tốc mô phỏng.');
    } finally {
      setTriggeringManeuver(false);
    }
  };

  const handleTriggerLongStay = async () => {
    if (!selectedDeviceId) return;
    setTriggeringManeuver(true);
    try {
      const activeSid = await ensureRunningSession();
      resetAnomalyTrackers();
      setMode('stationary');
      setActiveManeuver('long_stay');
      // Stay right at the EXACT current position — NO instant alert, dwell timer counts up toward real threshold!
      const stepPt = await emitSmoothStep('stationary', 1, activeSid, 'Dừng tại vị trí hiện tại');
      if (stepPt) {
        void evaluateLiveAnomalyProgress(stepPt.latitude, stepPt.longitude, 'long_stay');
      }
      appendLog('⏸ Thiết bị đã dừng tại chỗ — hệ thống đang đếm thời gian dừng so với ngưỡng Phương án B...');
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể kích hoạt dừng lâu.');
    } finally {
      setTriggeringManeuver(false);
    }
  };

  const handleTriggerLateReturn = async () => {
    if (!selectedDeviceId) return;
    setTriggeringManeuver(true);
    try {
      const activeSid = await ensureRunningSession();
      resetAnomalyTrackers();
      setActiveManeuver('late_return');
      // Keep moving/staying outside HOME — NO instant alert, overdue counter checks HOME geofence + learned return time!
      const stepPt = await emitSmoothStep(mode === 'stationary' ? 'walking' : mode, speedMultiplier, activeSid, 'Theo dõi giờ trở về nhà');
      if (stepPt) {
        void evaluateLiveAnomalyProgress(stepPt.latitude, stepPt.longitude, 'late_return');
      }
      appendLog('🕒 Đang theo dõi trạng thái ngoài nhà so với giờ trở về thường lệ đã học...');
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể kích hoạt về nhà muộn.');
    } finally {
      setTriggeringManeuver(false);
    }
  };

  const handleReturnNormalRoute = async () => {
    if (!selectedDeviceId) return;
    setTriggeringManeuver(true);
    try {
      const wasDetour = activeManeuver === 'detour';
      resetAnomalyTrackers();
      setActiveManeuver('normal');
      setMode('walking');
      setSpeedMultiplier(1);
      if (wasDetour) {
        const curPos = simProviderRef.current.getCurrentPosition();
        const curLat = curPos ? curPos[0] : (latestRecord?.latitude ?? customStartLat);
        const curLon = curPos ? curPos[1] : (latestRecord?.longitude ?? customStartLon);
        const snappedBack = await api.snapSimulationRoute({
          waypoints: [
            { order: 0, latitude: curLat, longitude: curLon, name: 'Vị trí hiện tại' },
            { order: 1, latitude: customEndLat, longitude: customEndLon, name: endPointName || 'Đích ban đầu' },
          ],
          movement_profile: 'walking',
          provider: 'auto',
        });
        if (snappedBack.status === 'ROUTED' && snappedBack.geometry.length >= 2) {
          simProviderRef.current.branchRoute([[curLat, curLon], ...snappedBack.geometry], 'Quay lại tuyến đường bình thường');
        }
      }
      appendLog('✓ Đã quay lại đi bộ bình thường (1x) — dừng theo dõi bất thường.');
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể quay lại tuyến bình thường.');
    } finally {
      setTriggeringManeuver(false);
    }
  };

  const handleSaveSimulatedGps = async () => {
    if (!selectedDeviceId || (trail.length === 0 && queuedCount === 0)) {
      addToast('warning', 'Chưa có dữ liệu GPS mô phỏng nào để lưu.');
      return;
    }
    setSavingGps(true);
    try {
      // 1. Flush any offline-queued points to Backend first so nothing is lost
      const queued = await offlineQueue.listForDevice(selectedDeviceId);
      if (queued.length > 0) {
        const res = await api.ingestLocationBatch(
          selectedDeviceId,
          queued.map((i) => i.payload)
        );
        const doneIds = res.results
          .filter((r) => r.status === 'accepted' || r.status === 'duplicate')
          .map((r) => r.event_id);
        await offlineQueue.removeByEventIds(doneIds);
        setQueuedCount(await offlineQueue.countForDevice(selectedDeviceId));
        setSentCount((c) => c + res.accepted_count);
      }

      const snapshotRecords = [...trail];
      const nowLabel = new Date().toLocaleTimeString('vi-VN');
      setSavedSnapshot({
        savedAt: nowLabel,
        points: Math.max(snapshotRecords.length, sentCount),
        distanceM: traveledDistM,
        records: snapshotRecords,
      });
      appendLog(`[LƯU GPS] Đã lưu ${snapshotRecords.length} điểm GPS mô phỏng (${traveledDistM} m) vào lịch sử thiết bị.`);
      addToast('success', `Đã lưu ${snapshotRecords.length} điểm GPS vừa chạy mô phỏng vào lịch sử thiết bị!`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể lưu dữ liệu GPS mô phỏng.');
    } finally {
      setSavingGps(false);
    }
  };

  const handleDownloadSaved = (fmt: 'csv' | 'json' | 'gpx') => {
    const recs = savedSnapshot?.records?.length ? savedSnapshot.records : trail;
    if (recs.length === 0) return;
    let content = '';
    let mime = 'text/plain;charset=utf-8';
    const slug = `simulated_gps_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}`;
    if (fmt === 'csv') {
      const header = 'is_simulated,source,recorded_at,latitude,longitude,accuracy_m,speed_mps,heading_deg\n';
      const rows = recs
        .map(
          (r) =>
            `true,simulated,${r.recorded_at},${r.latitude},${r.longitude},${r.accuracy_m ?? ''},${r.speed_mps ?? ''},${r.heading_deg ?? ''}`
        )
        .join('\n');
      content = '\uFEFF' + header + rows;
      mime = 'text/csv;charset=utf-8';
    } else if (fmt === 'json') {
      content = JSON.stringify(
        {
          is_simulated: true,
          source: 'simulated',
          device_id: selectedDeviceId,
          saved_at: new Date().toISOString(),
          distance_m: traveledDistM,
          points: recs,
        },
        null,
        2
      );
      mime = 'application/json;charset=utf-8';
    } else {
      const trkpts = recs
        .map(
          (r) =>
            `      <trkpt lat="${r.latitude}" lon="${r.longitude}"><time>${r.recorded_at}</time></trkpt>`
        )
        .join('\n');
      content = `<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="ElderlyCareGPS-Simulation">\n  <trk><name>[SIMULATED] GPS Run</name><trkseg>\n${trkpts}\n  </trkseg></trk>\n</gpx>`;
      mime = 'application/gpx+xml;charset=utf-8';
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${slug}.${fmt}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleInjectOutlier = async () => {
    if (!selectedDeviceId) return;
    const pt = simProviderRef.current.nextPoint({
      mode,
      speedMultiplier,
      noiseMeters,
      injectOutlier: true,
    });
    await sendPointToBackend(
      {
        schema_version: 1,
        event_id: generateUuid(),
        device_id: selectedDeviceId,
        session_id: sessionId,
        source: 'simulated',
        latitude: pt.latitude,
        longitude: pt.longitude,
        accuracy_m: pt.accuracy_m,
        altitude_m: pt.altitude_m,
        speed_mps: pt.speed_mps,
        heading_deg: pt.heading_deg,
        recorded_at: pt.recorded_at,
      },
      'Tiêm điểm GPS nhảy bất thường (+4.5km)'
    );
  };

  const handleInjectDuplicate = async () => {
    if (!lastPayload) {
      addToast('warning', 'Hãy gửi ít nhất 1 tọa độ trước khi mô phỏng gửi trùng.');
      return;
    }
    await sendPointToBackend(lastPayload, `Gửi trùng event_id (${lastPayload.event_id.slice(0, 8)})`);
  };

  const handleInjectOutOfOrder = async () => {
    if (!selectedDeviceId) return;
    const pt = simProviderRef.current.nextPoint({
      mode: 'walking',
      speedMultiplier: 1,
      noiseMeters,
      timestampOffsetSec: -600, // 10 minutes earlier
    });
    await sendPointToBackend(
      {
        schema_version: 1,
        event_id: generateUuid(),
        device_id: selectedDeviceId,
        session_id: sessionId,
        source: 'simulated',
        latitude: pt.latitude,
        longitude: pt.longitude,
        accuracy_m: pt.accuracy_m,
        altitude_m: pt.altitude_m,
        speed_mps: pt.speed_mps,
        heading_deg: pt.heading_deg,
        recorded_at: pt.recorded_at,
      },
      'Tiêm điểm trễ thứ tự thời gian (-10 phút)'
    );
  };

  const handleToggleOffline = async () => {
    if (!selectedDeviceId) return;
    if (!simulatedOffline) {
      setSimulatedOffline(true);
      appendLog('Bật chế độ giả lập MẤT KẾT NỐI — dữ liệu sẽ được lưu vào IndexedDB.');
    } else {
      setSimulatedOffline(false);
      appendLog('Khôi phục kết nối — đang đồng bộ batch từ IndexedDB...');
      const items = await offlineQueue.listForDevice(selectedDeviceId);
      if (items.length > 0) {
        try {
          const res = await api.ingestLocationBatch(
            selectedDeviceId,
            items.map((i) => i.payload)
          );
          const doneIds = res.results
            .filter((r) => r.status === 'accepted' || r.status === 'duplicate')
            .map((r) => r.event_id);
          await offlineQueue.removeByEventIds(doneIds);
          const left = await offlineQueue.countForDevice(selectedDeviceId);
          setQueuedCount(left);
          setSentCount((c) => c + res.accepted_count);
          appendLog(
            `Đồng bộ thành công: ${res.accepted_count} mới, ${res.duplicate_count} trùng, ${res.rejected_count} từ chối.`
          );
          const latest = await api.getLatestLocation(selectedDeviceId);
          if (latest) setLatestRecord(latest);
        } catch (err) {
          appendLog(`Đồng bộ thất bại: ${err instanceof Error ? err.message : 'unknown'}`);
        }
      }
    }
  };

  if (!user) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center max-w-lg mx-auto space-y-3">
        <Activity className="h-10 w-10 text-amber-500 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">Vui lòng đăng nhập để sử dụng Chế độ Mô phỏng</h2>
        <Link to="/" className="inline-block px-5 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-lg">
          Đăng nhập
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* Clear Simulation Mode Banner */}
      <div className="bg-amber-50 border border-amber-300 rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 text-amber-900 text-sm">
          <AlertTriangle className="h-5 w-5 text-amber-600 shrink-0" />
          <div>
            <strong>SIMULATION MODE (Dữ liệu mô phỏng — Hà Nội)</strong>: Dữ liệu đi qua đúng Location Ingestion API
            và được gắn nhãn <code className="bg-amber-100 px-1 rounded">source = simulated</code>, tách biệt hoàn toàn
            với thiết bị thật.
          </div>
        </div>
        <span className="text-xs font-semibold text-amber-800 bg-amber-100 px-2.5 py-1 rounded-full">
          Đã gửi: {sentCount} | Chờ đồng bộ: {queuedCount}
        </span>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        {/* Controls Panel */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-4">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label className="block text-xs font-bold text-slate-800">
                Thiết bị mô phỏng ({simDevices.length})
              </label>
              {simDevices.length > 1 && (
                <button
                  type="button"
                  disabled={simState === 'running' || cleaningDevices}
                  onClick={() => void handleCleanupExtraSimDevices()}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-[11px] font-semibold disabled:opacity-40"
                >
                  <Trash2 className="h-3 w-3" />
                  {cleaningDevices ? 'Đang dọn...' : `Dọn ${simDevices.length - 1} máy thừa`}
                </button>
              )}
            </div>
            <div className="flex gap-1.5">
              <select
                value={selectedDeviceId}
                onChange={(e) => {
                  setSelectedDeviceId(e.target.value);
                  setRouteEditorMode('closed');
                  setMapPickTarget(null);
                  setTrail([]);
                  setTraveledRoadCoords([]);
                  setTraveledDistM(0);
                  setLatestRecord(null);
                  setSavedSnapshot(null);
                  setActiveManeuver('normal');
                  resetAnomalyTrackers();
                }}
                disabled={simState === 'running' || cleaningDevices}
                className="flex-1 min-w-0 px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
              >
                {simDevices.length === 0 && <option value="">Chưa có thiết bị mô phỏng</option>}
                {simDevices.map((d) => {
                  const boundRoute = deviceSingleRoutes[d.id];
                  const shortRoute = boundRoute ? boundRoute.label.replace(/^★\s*/, '') : '';
                  return (
                    <option key={d.id} value={d.id}>
                      {d.device_name}
                      {shortRoute ? ` · ${shortRoute}` : ''}
                    </option>
                  );
                })}
              </select>
              <button
                type="button"
                disabled={simState === 'running' || cleaningDevices}
                onClick={handleCreateDefaultSimDevice}
                className="px-2.5 py-2 bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold rounded-lg shrink-0 disabled:opacity-40"
              >
                + Tạo mới
              </button>
              {selectedDeviceId && (
                <button
                  type="button"
                  title="Xóa thiết bị mô phỏng đang chọn"
                  disabled={simState === 'running' || cleaningDevices}
                  onClick={() => void handleDeleteSelectedSimDevice()}
                  className="px-2.5 py-2 bg-white hover:bg-slate-50 text-slate-600 hover:text-rose-600 border border-slate-200 rounded-lg shrink-0 disabled:opacity-40"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              )}
            </div>
            {selectedDeviceId && (
              <div className="rounded-lg bg-slate-50 border border-slate-200 px-2.5 py-2 text-[11px] flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-slate-700 min-w-0">
                  <ShieldCheck className="h-3.5 w-3.5 text-slate-500 shrink-0" />
                  <span className="truncate">
                    Vùng an toàn thiết bị này ({routeMatchingGeofences.length}):{' '}
                    {routeMatchingGeofences.length > 0 ? (
                      <strong className="text-slate-900">
                        {routeMatchingGeofences.map((g) => `${g.name} (${g.radius_m}m)`).join(', ')}
                      </strong>
                    ) : (
                      <span className="text-slate-500">Chưa thiết lập</span>
                    )}
                  </span>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {routeMatchingGeofences.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setShowDeviceGeofences((v) => !v)}
                      className="text-slate-600 hover:text-slate-900 font-medium underline"
                    >
                      {showDeviceGeofences ? 'Ẩn' : 'Hiện'}
                    </button>
                  )}
                  <Link
                    to={`/geofences?device_id=${selectedDeviceId}&from=simulation${
                      currentStartWp
                        ? `&lat=${currentStartWp.lat.toFixed(6)}&lon=${currentStartWp.lon.toFixed(6)}&name=${encodeURIComponent(
                            currentStartWp.name || 'Nhà riêng'
                          )}`
                        : ''
                    }`}
                    className="text-slate-900 font-semibold hover:underline"
                  >
                    Tự cài đặt →
                  </Link>
                </div>
              </div>
            )}
          </div>

          {/* Single Dedicated Route Card (1 Simulated Device = 1 Simple Route, no multi-route dropdown) */}
          <div className="space-y-2.5 pt-2 border-t border-slate-100">
            <div className="flex items-center justify-between gap-2">
              <label className="block text-xs font-bold text-slate-800">
                Tuyến đường của thiết bị này
              </label>
              <div className="flex items-center gap-1">
                {!currentPreset ? (
                  <button
                    type="button"
                    disabled={simState === 'running' || !selectedDeviceId}
                    onClick={openCreateRouteEditor}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-[11px] font-semibold disabled:opacity-40"
                  >
                    <Plus className="h-3 w-3" />
                    Tạo tuyến mới
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      disabled={simState === 'running'}
                      onClick={openEditRouteEditor}
                      title="Sửa tên tuyến, điểm đầu A, điểm cuối B"
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-[11px] font-semibold disabled:opacity-40"
                    >
                      <Edit3 className="h-3 w-3" />
                      Sửa
                    </button>
                    <button
                      type="button"
                      disabled={simState === 'running'}
                      onClick={handleSwapRouteDirection}
                      title="Đảo chiều đi từ B về A"
                      className="p-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 disabled:opacity-40"
                    >
                      <ArrowLeftRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      title="Xóa tuyến đường của thiết bị này"
                      disabled={simState === 'running'}
                      onClick={handleDeleteCurrentRoute}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white hover:bg-rose-50 text-slate-500 hover:text-rose-600 border border-slate-200 text-[11px] font-semibold disabled:opacity-40 transition"
                    >
                      <Trash2 className="h-3 w-3" />
                      Xóa
                    </button>
                  </>
                )}
              </div>
            </div>

            {/* Visual A -> B summary card (or Empty state when route is deleted) */}
            {routeEditorMode === 'closed' && (
              currentPreset ? (
                <div className="rounded-xl bg-slate-50 border border-slate-200/80 p-2.5 space-y-1.5 text-xs">
                  <div className="font-bold text-slate-900 truncate pb-1 border-b border-slate-200/70">
                    {activeRouteCleanName}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="h-5 w-5 rounded-full bg-emerald-600 text-white text-[10px] font-bold flex items-center justify-center shrink-0">
                      A
                    </span>
                    <span className="font-semibold text-slate-800 truncate">
                      {currentStartWp?.name || 'Điểm bắt đầu'}
                    </span>
                  </div>
                  <div className="ml-2.5 border-l-2 border-dashed border-slate-300 h-2.5" />
                  <div className="flex items-center gap-2">
                    <span className="h-5 w-5 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center shrink-0">
                      B
                    </span>
                    <span className="font-semibold text-slate-800 truncate">
                      {currentEndWp?.name || 'Điểm kết thúc'}
                    </span>
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/70 p-3.5 text-center space-y-2.5">
                  <div className="text-xs text-slate-600">
                    Thiết bị này chưa có tuyến đường nào.
                  </div>
                  <div className="flex flex-wrap justify-center gap-2">
                    <button
                      type="button"
                      disabled={simState === 'running' || !selectedDeviceId}
                      onClick={openCreateRouteEditor}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold disabled:opacity-40"
                    >
                      <Plus className="h-3.5 w-3.5" /> Tạo tuyến mới (chọn A → B)
                    </button>
                    <button
                      type="button"
                      disabled={simState === 'running' || !selectedDeviceId}
                      onClick={handleUseDefaultRoute}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white hover:bg-slate-100 text-slate-700 border border-slate-200 text-xs font-semibold disabled:opacity-40"
                    >
                      Dùng tuyến mẫu
                    </button>
                  </div>
                </div>
              )
            )}

            {/* Create / Edit Route Form */}
            {routeEditorMode !== 'closed' && (
              <div className="space-y-2.5 text-xs bg-blue-50/70 p-3 rounded-xl border border-blue-200">
                <div className="flex items-center justify-between">
                  <div className="font-bold text-blue-900 flex items-center gap-1.5">
                    <MapPin className="h-3.5 w-3.5 text-blue-600" />
                    {routeEditorMode === 'edit' ? 'Chỉnh sửa tuyến đường' : 'Tạo tuyến đường mới'}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setRouteEditorMode('closed');
                      setMapPickTarget(null);
                    }}
                    className="p-1 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-white"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div>
                  <label className="block text-[11px] text-slate-700 font-semibold mb-1">
                    Tên tuyến đường (tùy chọn)
                  </label>
                  <input
                    type="text"
                    placeholder="VD: Đi bộ buổi sáng quanh công viên"
                    value={newLocName}
                    onChange={(e) => setNewLocName(e.target.value)}
                    className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white text-xs"
                  />
                </div>

                {/* Point A */}
                <div className="p-2 rounded-lg bg-white border border-emerald-200 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-800">
                      <span className="h-4 w-4 rounded-full bg-emerald-600 text-white text-[10px] flex items-center justify-center">
                        A
                      </span>
                      Điểm đầu (Bắt đầu)
                    </span>
                    <button
                      type="button"
                      onClick={() => setMapPickTarget((t) => (t === 'start' ? null : 'start'))}
                      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border transition ${
                        mapPickTarget === 'start'
                          ? 'bg-emerald-600 text-white border-emerald-700 animate-pulse'
                          : 'bg-emerald-50 text-emerald-700 border-emerald-200 hover:bg-emerald-100'
                      }`}
                    >
                      {mapPickTarget === 'start' ? 'Đang chọn trên map...' : 'Chọn trên bản đồ'}
                    </button>
                  </div>
                  <input
                    type="text"
                    placeholder="Tên điểm đầu (VD: Nhà riêng)"
                    value={startPointName}
                    onChange={(e) => setStartPointName(e.target.value)}
                    className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg text-xs"
                  />
                </div>

                {/* Point B */}
                <div className="p-2 rounded-lg bg-white border border-rose-200 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-bold text-rose-800">
                      <span className="h-4 w-4 rounded-full bg-rose-600 text-white text-[10px] flex items-center justify-center">
                        B
                      </span>
                      Điểm cuối (Đích đến)
                    </span>
                    <button
                      type="button"
                      onClick={() => setMapPickTarget((t) => (t === 'end' ? null : 'end'))}
                      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border transition ${
                        mapPickTarget === 'end'
                          ? 'bg-rose-600 text-white border-rose-700 animate-pulse'
                          : 'bg-rose-50 text-rose-700 border-rose-200 hover:bg-rose-100'
                      }`}
                    >
                      {mapPickTarget === 'end' ? 'Đang chọn trên map...' : 'Chọn trên bản đồ'}
                    </button>
                  </div>
                  <input
                    type="text"
                    placeholder="Tên điểm cuối (VD: Công viên Cầu Giấy)"
                    value={endPointName}
                    onChange={(e) => setEndPointName(e.target.value)}
                    className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg text-xs"
                  />
                </div>

                {/* Collapsible manual lat/lon inputs */}
                <button
                  type="button"
                  onClick={() => setShowManualCoords((v) => !v)}
                  className="text-[11px] text-blue-700 hover:underline font-medium inline-flex items-center gap-1"
                >
                  {showManualCoords ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                  {showManualCoords ? 'Ẩn tọa độ thủ công' : 'Xem / nhập tọa độ A, B thủ công'}
                </button>

                {showManualCoords && (
                  <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                    <input
                      type="number"
                      step="0.0001"
                      value={customStartLat}
                      onChange={(e) => setCustomStartLat(Number(e.target.value))}
                      aria-label="Vĩ độ điểm A"
                      className="px-2 py-1 border border-slate-300 rounded bg-white"
                      placeholder="Lat A"
                    />
                    <input
                      type="number"
                      step="0.0001"
                      value={customStartLon}
                      onChange={(e) => setCustomStartLon(Number(e.target.value))}
                      aria-label="Kinh độ điểm A"
                      className="px-2 py-1 border border-slate-300 rounded bg-white"
                      placeholder="Lon A"
                    />
                    <input
                      type="number"
                      step="0.0001"
                      value={customEndLat}
                      onChange={(e) => setCustomEndLat(Number(e.target.value))}
                      aria-label="Vĩ độ điểm B"
                      className="px-2 py-1 border border-slate-300 rounded bg-white"
                      placeholder="Lat B"
                    />
                    <input
                      type="number"
                      step="0.0001"
                      value={customEndLon}
                      onChange={(e) => setCustomEndLon(Number(e.target.value))}
                      aria-label="Kinh độ điểm B"
                      className="px-2 py-1 border border-slate-300 rounded bg-white"
                      placeholder="Lon B"
                    />
                  </div>
                )}

                <div className="flex gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setRouteEditorMode('closed');
                      setMapPickTarget(null);
                    }}
                    className="px-3 py-2 rounded-lg bg-white border border-slate-300 text-slate-700 font-semibold text-xs hover:bg-slate-50"
                  >
                    Hủy
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveRouteEditor}
                    className="flex-1 py-2 bg-slate-900 hover:bg-slate-800 text-white font-semibold rounded-lg text-xs"
                  >
                    {routeEditorMode === 'edit' ? 'Lưu thay đổi tuyến' : 'Lưu tuyến đường này'}
                  </button>
                </div>
              </div>
            )}

            <div
              className={`text-[11px] px-2.5 py-1.5 rounded-lg border ${
                routeStatus === 'routed'
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                  : routeStatus === 'error'
                  ? 'bg-rose-50 border-rose-200 text-rose-800'
                  : 'bg-slate-50 border-slate-200 text-slate-600'
              }`}
            >
              {routeStatusMsg}
            </div>
          </div>

          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Chế độ di chuyển</label>
                <select
                  value={mode}
                  onChange={(e) => setMode(e.target.value as SimMovementMode)}
                  className="w-full px-2.5 py-2 bg-slate-50 border border-slate-300 rounded-lg"
                >
                  <option value="stationary">Đứng yên</option>
                  <option value="walking">Đi bộ (~5 km/h)</option>
                  <option value="vehicle">Phương tiện (~40 km/h)</option>
                </select>
              </div>
              <div>
                <label className="block font-semibold text-slate-700 mb-1">
                  Tốc độ chạy ({speedMultiplier}x)
                </label>
                <input
                  type="range"
                  min={0.5}
                  max={4}
                  step={0.5}
                  value={speedMultiplier}
                  onChange={(e) => setSpeedMultiplier(Number(e.target.value))}
                  className="w-full mt-2"
                />
              </div>
            </div>

            <button
              type="button"
              onClick={() => setShowAdvancedSim((v) => !v)}
              className="w-full flex items-center justify-between px-3 py-2 rounded-lg bg-slate-50 hover:bg-slate-100 border border-slate-200 text-slate-600 font-medium"
            >
              <span className="inline-flex items-center gap-1.5">
                <SlidersHorizontal className="h-3.5 w-3.5" />
                Cài đặt nâng cao (Nhiễu ±{noiseMeters}m · {intervalMs / 1000}s)
              </span>
              {showAdvancedSim ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>

            {showAdvancedSim && (
              <div className="grid grid-cols-2 gap-2.5 p-2.5 rounded-xl bg-slate-50 border border-slate-200">
                <div>
                  <label className="block font-medium text-slate-600 mb-1">Chu kỳ gửi ({intervalMs / 1000}s)</label>
                  <input
                    type="range"
                    min={1000}
                    max={10000}
                    step={1000}
                    value={intervalMs}
                    onChange={(e) => setIntervalMs(Number(e.target.value))}
                    className="w-full"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-600 mb-1">Seed tái lập</label>
                  <input
                    type="number"
                    value={seed}
                    onChange={(e) => setSeed(Number(e.target.value) || 1)}
                    className="w-full px-2 py-1 bg-white border border-slate-300 rounded-lg"
                  />
                </div>
                <div className="col-span-2">
                  <label className="block font-medium text-slate-600 mb-1">
                    Độ nhiễu sai số GPS (±{noiseMeters} m {noiseMeters === 0 ? '· Trùng khít đường map' : ''})
                  </label>
                  <input
                    type="range"
                    min={0}
                    max={50}
                    step={1}
                    value={noiseMeters}
                    onChange={(e) => setNoiseMeters(Number(e.target.value))}
                    className="w-full"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Playback Buttons */}
          <div className="flex flex-wrap gap-2 pt-1">
            {simState === 'idle' && (
              <button
                type="button"
                onClick={() => void handleStart()}
                className="flex-1 flex items-center justify-center gap-1.5 py-2.5 px-3 bg-slate-900 hover:bg-slate-800 text-white text-sm font-semibold rounded-lg"
              >
                <Play className="h-4 w-4" /> Bắt đầu
              </button>
            )}
            {simState === 'running' && (
              <button
                type="button"
                onClick={() => setSimState('paused')}
                className="flex-1 flex items-center justify-center gap-1.5 py-2.5 px-3 bg-white hover:bg-slate-50 text-slate-800 border border-slate-300 text-sm font-semibold rounded-lg"
              >
                <Pause className="h-4 w-4" /> Tạm dừng
              </button>
            )}
            {simState === 'paused' && (
              <button
                type="button"
                onClick={() => setSimState('running')}
                className="flex-1 flex items-center justify-center gap-1.5 py-2.5 px-3 bg-slate-900 hover:bg-slate-800 text-white text-sm font-semibold rounded-lg"
              >
                <Play className="h-4 w-4" /> Tiếp tục
              </button>
            )}
            <button
              type="button"
              onClick={() => void handleStop()}
              disabled={simState === 'idle'}
              className="flex items-center justify-center gap-1.5 py-2.5 px-3 bg-white hover:bg-slate-50 text-slate-700 border border-slate-300 text-sm font-semibold rounded-lg disabled:opacity-40"
            >
              <Square className="h-4 w-4" /> Dừng
            </button>
            <button
              type="button"
              onClick={handleReset}
              className="flex items-center justify-center gap-1.5 py-2.5 px-3 bg-slate-100 hover:bg-slate-200 text-slate-700 text-sm font-semibold rounded-lg"
            >
              <RotateCcw className="h-4 w-4" /> Đặt lại
            </button>
            <button
              type="button"
              onClick={() => void handleSaveSimulatedGps()}
              disabled={savingGps || !selectedDeviceId || (trail.length === 0 && queuedCount === 0)}
              className="w-full flex items-center justify-center gap-1.5 py-2 px-3 bg-white hover:bg-slate-50 disabled:opacity-40 text-slate-800 border border-slate-300 text-xs font-semibold rounded-lg"
            >
              <Save className="h-3.5 w-3.5 text-slate-600" />
              {savingGps ? 'Đang lưu GPS mô phỏng...' : `Lưu GPS vừa chạy mô phỏng (${trail.length} điểm)`}
            </button>

            {savedSnapshot && (
              <div className="w-full rounded-xl bg-slate-50 border border-slate-200 p-2.5 text-xs text-slate-800 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    Đã lưu lúc {savedSnapshot.savedAt} ({savedSnapshot.points} điểm · {savedSnapshot.distanceM} m)
                  </span>
                  <Link to="/history" className="text-slate-900 underline font-semibold">
                    Xem Lịch sử →
                  </Link>
                </div>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleDownloadSaved('csv')}
                    className="flex-1 inline-flex items-center justify-center gap-1 py-1.5 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg font-semibold"
                  >
                    <Download className="h-3.5 w-3.5" /> CSV
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDownloadSaved('json')}
                    className="flex-1 inline-flex items-center justify-center gap-1 py-1.5 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg font-semibold"
                  >
                    <Download className="h-3.5 w-3.5" /> JSON
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDownloadSaved('gpx')}
                    className="flex-1 inline-flex items-center justify-center gap-1 py-1.5 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg font-semibold"
                  >
                    <Download className="h-3.5 w-3.5" /> GPX
                  </button>
                </div>
              </div>
            )}

            <button
              type="button"
              onClick={() => void handleClearSimulatedHistory()}
              disabled={!selectedDeviceId}
              className="w-full py-2 px-3 bg-white hover:bg-slate-50 text-slate-500 hover:text-rose-700 border border-slate-200 text-xs font-medium rounded-lg disabled:opacity-40 transition"
            >
              Xóa vệt mô phỏng cũ trên bản đồ (chỉ thiết bị mô phỏng)
            </button>
          </div>

          {/* Unified Routine Learning (7/14/30d) & Live Anomaly Maneuvers on THIS Simulated Device */}
          <div className="pt-3 border-t border-slate-200 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-bold text-slate-800 uppercase flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-slate-600" />
                Thói quen (7–30 ngày) & Thao tác cảnh báo trực tiếp
              </div>
              {activeManeuver !== 'normal' && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-900 text-white">
                  Đang test
                </span>
              )}
            </div>

            {/* 7 / 14 / 30 Day Quick Routine Seed */}
            <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
              <div className="flex items-center justify-between text-[11px] font-semibold text-slate-700">
                <span className="inline-flex items-center gap-1">
                  <Calendar className="h-3.5 w-3.5 text-slate-500" /> Nạp dữ liệu học thói quen cho thiết bị này:
                </span>
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                {([7, 14, 30] as const).map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setRoutineSeedDays(d)}
                    disabled={seedingRoutine}
                    className={`py-1.5 rounded-lg text-xs font-semibold border transition ${
                      routineSeedDays === d
                        ? 'bg-slate-900 text-white border-slate-900'
                        : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {d} ngày
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => void handleQuickSeedRoutine()}
                disabled={!selectedDeviceId || seedingRoutine}
                className="w-full py-2 px-3 rounded-lg bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-semibold inline-flex items-center justify-center gap-1.5"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {seedingRoutine
                  ? `Đang sinh & học ${routineSeedDays} ngày (4 Service Production)...`
                  : `Nạp & Học thói quen ${routineSeedDays} ngày cho thiết bị này`}
              </button>
              {seededSummary && (
                <div className="text-[11px] text-slate-700 bg-white border border-slate-200 rounded-lg p-2 space-y-1">
                  <div className="font-semibold text-slate-900">
                    ✓ Đã học {seededSummary.days} ngày ({seededSummary.status}) · {seededSummary.places} địa điểm · {seededSummary.routes} tuyến
                  </div>
                  <div className="flex flex-wrap gap-3 pt-0.5">
                    <Link
                      to="/map"
                      target="_blank"
                      className="inline-flex items-center gap-1 text-slate-800 font-semibold hover:underline"
                    >
                      Mở Bản đồ & Thói quen <ExternalLink className="h-3 w-3" />
                    </Link>
                    <Link
                      to="/map?tab=routine"
                      target="_blank"
                      className="inline-flex items-center gap-1 text-slate-800 font-semibold hover:underline"
                    >
                      Xem Thói quen đã học <ExternalLink className="h-3 w-3" />
                    </Link>
                  </div>
                </div>
              )}
            </div>

            {/* Direct Live GPS Maneuver & Violation Triggers */}
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => void handleSuddenDetour()}
                disabled={!selectedDeviceId || triggeringManeuver}
                className={`flex items-center gap-1.5 px-2.5 py-2 text-[11px] font-semibold rounded-lg border text-left transition disabled:opacity-40 ${
                  activeManeuver === 'detour'
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
                }`}
              >
                <CornerUpRight className="h-3.5 w-3.5 shrink-0" />
                Rẽ đột ngột (Lệch tuyến)
              </button>
              <button
                type="button"
                onClick={() => void handleSuddenSpeedUp()}
                disabled={!selectedDeviceId || triggeringManeuver}
                className={`flex items-center gap-1.5 px-2.5 py-2 text-[11px] font-semibold rounded-lg border text-left transition disabled:opacity-40 ${
                  activeManeuver === 'speed_up'
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
                }`}
              >
                <Gauge className="h-3.5 w-3.5 shrink-0" />
                Tăng tốc (~35 km/h)
              </button>
              <button
                type="button"
                onClick={() => void handleTriggerLongStay()}
                disabled={!selectedDeviceId || triggeringManeuver}
                className={`flex items-center gap-1.5 px-2.5 py-2 text-[11px] font-semibold rounded-lg border text-left transition disabled:opacity-40 ${
                  activeManeuver === 'long_stay'
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
                }`}
              >
                <Clock className="h-3.5 w-3.5 shrink-0" />
                Dừng lâu nơi lạ (60p+)
              </button>
              <button
                type="button"
                onClick={() => void handleTriggerLateReturn()}
                disabled={!selectedDeviceId || triggeringManeuver}
                className={`flex items-center gap-1.5 px-2.5 py-2 text-[11px] font-semibold rounded-lg border text-left transition disabled:opacity-40 ${
                  activeManeuver === 'late_return'
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
                }`}
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                Về nhà muộn
              </button>
            </div>

            {activeManeuver !== 'normal' && (
              <button
                type="button"
                onClick={() => void handleReturnNormalRoute()}
                className="w-full py-1.5 px-3 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-800 border border-slate-200 text-xs font-semibold inline-flex items-center justify-center gap-1.5"
              >
                <Undo2 className="h-3.5 w-3.5" /> Quay lại lộ trình bình thường (Đi bộ 1x)
              </button>
            )}

            {/* Technical GPS Fault Injection (existing controls preserved) */}
            <div className="pt-2 border-t border-slate-100 space-y-1.5">
              <div className="text-[11px] font-semibold text-slate-500 uppercase">Lỗi tín hiệu GPS cơ bản</div>
              <div className="grid grid-cols-1 gap-1.5">
              <button
                type="button"
                onClick={() => void handleInjectOutlier()}
                disabled={!selectedDeviceId}
                className="flex items-center gap-2 px-3 py-2 text-xs font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-lg disabled:opacity-40"
              >
                <Zap className="h-3.5 w-3.5 text-slate-500" /> Tiêm điểm GPS nhảy bất thường (+4.5km)
              </button>
              <button
                type="button"
                onClick={() => void handleInjectDuplicate()}
                disabled={!lastPayload}
                className="flex items-center gap-2 px-3 py-2 text-xs font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-lg disabled:opacity-40"
              >
                <CopyPlus className="h-3.5 w-3.5 text-slate-500" /> Mô phỏng gửi trùng event_id
              </button>
              <button
                type="button"
                onClick={() => void handleInjectOutOfOrder()}
                disabled={!selectedDeviceId}
                className="flex items-center gap-2 px-3 py-2 text-xs font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-lg disabled:opacity-40"
              >
                <History className="h-3.5 w-3.5 text-slate-500" /> Mô phỏng gửi dữ liệu sai thứ tự thời gian (-10p)
              </button>
              <button
                type="button"
                onClick={() => void handleToggleOffline()}
                disabled={!selectedDeviceId}
                className={`flex items-center gap-2 px-3 py-2 text-xs font-medium rounded-lg border disabled:opacity-40 ${
                  simulatedOffline
                    ? 'bg-slate-900 text-white border-slate-900 hover:bg-slate-800'
                    : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
                }`}
              >
                {simulatedOffline ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5 text-slate-500" />}
                {simulatedOffline ? 'Khôi phục kết nối & Đồng bộ Batch' : 'Giả lập mất kết nối mạng'}
              </button>
              </div>
            </div>
          </div>

          {/* Live Event Log */}
          <div className="pt-2 border-t border-slate-200">
            <div className="text-xs font-semibold text-slate-600 mb-1.5">Nhật ký mô phỏng</div>
            <div className="h-36 overflow-y-auto bg-slate-900 text-slate-100 rounded-lg p-2.5 font-mono text-[11px] space-y-1">
              {logs.length === 0 ? (
                <div className="text-slate-400">Nhấn "Bắt đầu" để phát dữ liệu mô phỏng...</div>
              ) : (
                logs.map((line, i) => <div key={i}>{line}</div>)
              )}
            </div>
          </div>
        </div>

        {/* Live Map Preview (pinned sticky on desktop so scrolling control panel keeps map visible) */}
        <div className="xl:col-span-2 xl:sticky xl:top-4 xl:self-start space-y-2.5">
          {/* Map Legend + Active Familiar Route (synced 1:1 with chosen A -> B route) Toggle */}
          <div className="rounded-xl bg-white border border-slate-200 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 min-w-0">
              <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800 shrink-0">
                <span className="h-2 w-4 rounded-full bg-amber-500" /> Đường đang đi (vệt vàng)
              </span>
              {activeFamiliarPolylines.length > 0 && (
                <span className="inline-flex items-center gap-1.5 font-medium text-slate-700 truncate">
                  <span className="h-2 w-4 rounded-full bg-emerald-500 shrink-0" /> Tuyến quen thuộc ({activeRouteCleanName})
                </span>
              )}
            </div>
            {activeFamiliarPolylines.length > 0 && (
              <button
                type="button"
                onClick={() => setShowFamiliarRoutes((v) => !v)}
                className={`px-2.5 py-1 rounded-lg border text-[11px] font-semibold transition shrink-0 ${
                  showFamiliarRoutes
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                }`}
              >
                {showFamiliarRoutes ? 'Đang hiện tuyến quen' : 'Hiện tuyến quen'}
              </button>
            )}
          </div>

          {liveEvalStatus && (
            <div
              className={`rounded-xl border px-3.5 py-2.5 space-y-1.5 text-xs shadow-xs ${
                liveEvalStatus.triggered
                  ? 'bg-rose-50 border-rose-200 text-rose-950'
                  : 'bg-slate-900 border-slate-800 text-white'
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">{liveEvalStatus.label}</span>
                <button
                  type="button"
                  onClick={() => void handleReturnNormalRoute()}
                  className={`px-2.5 py-1 rounded-lg font-semibold text-[11px] ${
                    liveEvalStatus.triggered
                      ? 'bg-white border border-rose-200 text-rose-800 hover:bg-rose-100'
                      : 'bg-white/15 hover:bg-white/25 text-white'
                  }`}
                >
                  Quay lại bình thường
                </button>
              </div>
              <div className={`text-[11px] ${liveEvalStatus.triggered ? 'text-rose-800' : 'text-slate-300'}`}>
                {liveEvalStatus.detail}
              </div>
              {!liveEvalStatus.blockedReason && (
                <div className={`h-1.5 w-full rounded-full overflow-hidden ${liveEvalStatus.triggered ? 'bg-rose-200' : 'bg-white/20'}`}>
                  <div
                    style={{ width: `${liveEvalStatus.progressPct}%` }}
                    className={`h-full rounded-full transition-all duration-300 ${
                      liveEvalStatus.triggered ? 'bg-rose-600' : 'bg-amber-400'
                    }`}
                  />
                </div>
              )}
            </div>
          )}
          <GpsMap
            deviceName="Thiết bị Mô phỏng (Bám đường OSM)"
            isSimulated
            latestLocation={latestRecord}
            historyRecords={trail}
            estimatedDistanceM={traveledDistM > 0 ? traveledDistM : null}
            filteredPolylines={showFamiliarRoutes ? activeFamiliarPolylines : []}
            matchedPolylines={traveledRoadCoords.length >= 2 ? [traveledRoadCoords] : []}
            showMapMatched={traveledRoadCoords.length >= 2}
            matchedConfidence={traveledRoadCoords.length >= 2 ? 1.0 : null}
            matchedDistanceM={traveledDistM > 0 ? traveledDistM : null}
            geofences={showDeviceGeofences ? routeMatchingGeofences : []}
            onMapClick={mapPickTarget ? handleMapClickPick : undefined}
            heightClass="h-[620px]"
            trailColor="#f59e0b"
          />
        </div>
      </div>
    </div>
  );
};
