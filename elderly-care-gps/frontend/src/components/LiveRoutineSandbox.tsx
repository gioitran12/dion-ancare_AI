import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CornerUpRight,
  ExternalLink,
  Loader2,
  MapPin,
  Pause,
  Pencil,
  Play,
  Plus,
  Radio,
  RotateCcw,
  Route,
  Trash2,
  Undo2,
  WifiOff,
  Zap,
} from 'lucide-react';
import { GpsMap } from './GpsMap';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { routineLabApi } from '../services/routineLabApi';
import { Device, GeofenceZone, LocationRecord } from '../types/gps';

interface Waypoint {
  lat: number;
  lon: number;
  name: string;
  isHome?: boolean;
}

type ViolationMode =
  | 'normal'
  | 'new_place_short'
  | 'route_deviation'
  | 'new_place_long'
  | 'late_return'
  | 'signal_loss'
  | 'returning';

interface LiveLogItem {
  id: string;
  timeStr: string;
  level: 'NORMAL' | 'MONITORING' | 'ALERT' | 'UNKNOWN';
  text: string;
}

const PRESET_ROUTES: { id: string; label: string; returnMin: number; waypoints: Waypoint[] }[] = [
  {
    id: 'metri_morning',
    label: 'Tuyến mẫu 1: Phố Đỗ Đức Dục → Phố Mễ Trì Hạ → Đường Miếu Đầm → Về nhà',
    returnMin: 8 * 60 + 30, // 08:30
    waypoints: [
      { lat: 21.00865, lon: 105.78478, name: 'Nhà riêng', isHome: true },
      { lat: 21.01095, lon: 105.78675, name: 'Phố Đỗ Đức Dục' },
      { lat: 21.01245, lon: 105.78415, name: 'Phố Mễ Trì Hạ' },
      { lat: 21.00995, lon: 105.78245, name: 'Chợ Mễ Trì Hạ' },
      { lat: 21.00865, lon: 105.78478, name: 'Nhà riêng', isHome: true },
    ],
  },
  {
    id: 'trunghoa_walk',
    label: 'Tuyến mẫu 2: Hoàng Minh Giám → Nguyễn Thị Thập → Hoàng Đạo Thúy → Về nhà',
    returnMin: 9 * 60, // 09:00
    waypoints: [
      { lat: 21.00495, lon: 105.79635, name: 'Nhà riêng', isHome: true },
      { lat: 21.00335, lon: 105.79885, name: 'Công viên Thanh Xuân' },
      { lat: 21.00615, lon: 105.80125, name: 'Nhà người thân' },
      { lat: 21.00745, lon: 105.79855, name: 'Phố Hoàng Đạo Thúy' },
      { lat: 21.00495, lon: 105.79635, name: 'Nhà riêng', isHome: true },
    ],
  },
];

function haversineM(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function bearingDeg(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLon = toRad(lon2 - lon1);
  const y = Math.sin(dLon) * Math.cos(toRad(lat2));
  const x =
    Math.cos(toRad(lat1)) * Math.sin(toRad(lat2)) -
    Math.sin(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.cos(dLon);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

/** Densify an ALREADY road-routed OSM polyline into smooth ~12m steps along the exact road geometry */
function densifyRoadGeometry(coords: [number, number][], stepM = 12): [number, number][] {
  if (coords.length < 2) return coords;
  const pts: [number, number][] = [coords[0]];
  for (let i = 1; i < coords.length; i++) {
    const a = coords[i - 1];
    const b = coords[i];
    const dist = haversineM(a[0], a[1], b[0], b[1]);
    const steps = Math.max(1, Math.round(dist / stepM));
    for (let s = 1; s <= steps; s++) {
      const t = s / steps;
      pts.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
    }
  }
  return pts;
}

/** Point-to-polyline minimum distance in meters */
function pointToPolylineDistM(lat: number, lon: number, poly: [number, number][]): number {
  if (poly.length === 0) return 0;
  if (poly.length === 1) return haversineM(lat, lon, poly[0][0], poly[0][1]);
  const cosLat = Math.cos((lat * Math.PI) / 180);
  const mPerDegLat = 111320;
  const mPerDegLon = 111320 * cosLat;
  const px = lon * mPerDegLon;
  const py = lat * mPerDegLat;
  let best = Infinity;
  for (let i = 1; i < poly.length; i++) {
    const ax = poly[i - 1][1] * mPerDegLon;
    const ay = poly[i - 1][0] * mPerDegLat;
    const bx = poly[i][1] * mPerDegLon;
    const by = poly[i][0] * mPerDegLat;
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    const t = len2 > 0 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
    const cx = ax + t * dx;
    const cy = ay + t * dy;
    const d = Math.hypot(px - cx, py - cy);
    if (d < best) best = d;
  }
  return best;
}

function formatMinClock(totalMin: number): string {
  const m = ((Math.floor(totalMin) % 1440) + 1440) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

export const LiveRoutineSandbox: React.FC = () => {
  const { addToast } = useAuth();

  // Simulated device management (unified from old Tab 1 + Lab Demo Device)
  const [simDevices, setSimDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [movementMode, setMovementMode] = useState<'walking' | 'cycling' | 'vehicle'>('walking');
  const [noiseMeters, setNoiseMeters] = useState<number>(0);
  const [sentCount, setSentCount] = useState<number>(0);

  // Route definition (Preset or Custom drawn) — ALWAYS routed along real OSM roads!
  const [presetId, setPresetId] = useState<string>(PRESET_ROUTES[0].id);
  const [waypoints, setWaypoints] = useState<Waypoint[]>(PRESET_ROUTES[0].waypoints);
  const [routedBaseline, setRoutedBaseline] = useState<[number, number][]>([]);
  const [routeMeta, setRouteMeta] = useState<{ provider: string; distanceM: number; error?: string } | null>(null);
  const [routingBusy, setRoutingBusy] = useState(false);
  const [isDrawingMode, setIsDrawingMode] = useState(false);
  const [typicalReturnMin, setTypicalReturnMin] = useState<number>(PRESET_ROUTES[0].returnMin);

  // Live dual-tab broadcast to /map & /alerts (strictly onto selected SIMULATED device)
  const [broadcastLive, setBroadcastLive] = useState(true);
  const lastBroadcastMsRef = useRef<number>(0);

  // Configurable Option B thresholds
  const [longStayThresholdMin, setLongStayThresholdMin] = useState<number>(60);
  const [deviationThresholdM, setDeviationThresholdM] = useState<number>(180);

  // Live Walker state
  const [isRunning, setIsRunning] = useState(false);
  const [speedMult, setSpeedMult] = useState<number>(2);
  const [mode, setMode] = useState<ViolationMode>('normal');
  const [currentPos, setCurrentPos] = useState<[number, number]>([
    PRESET_ROUTES[0].waypoints[0].lat,
    PRESET_ROUTES[0].waypoints[0].lon,
  ]);
  const [heading, setHeading] = useState<number>(45);
  const [trail, setTrail] = useState<[number, number][]>([]);
  const [virtualMin, setVirtualMin] = useState<number>(6 * 60 + 30); // 06:30
  const [dwellAtNewMin, setDwellAtNewMin] = useState<number>(0);
  const [deviationStreak, setDeviationStreak] = useState<number>(0);
  const [logs, setLogs] = useState<LiveLogItem[]>([
    {
      id: 'init',
      timeStr: '06:30',
      level: 'NORMAL',
      text: 'Đang định tuyến lộ trình hàng ngày bám sát đường giao thông OSM thực tế...',
    },
  ]);

  const routeIdxRef = useRef<number>(0);
  const detourPathRef = useRef<[number, number][]>([]);
  const detourIdxRef = useRef<number>(0);
  const returnTargetIdxRef = useRef<number>(0);
  const shortStayDoneRef = useRef<boolean>(false);
  const lastLoggedAlertRef = useRef<string>('');

  const pushLog = useCallback((level: LiveLogItem['level'], text: string, timeMin?: number) => {
    setLogs((prev) => [
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        timeStr: formatMinClock(timeMin ?? 6 * 60 + 30),
        level,
        text,
      },
      ...prev.slice(0, 14),
    ]);
  }, []);

  /** Snap & route a list of waypoints strictly along real OSM roads via Backend Routing Engine */
  const routeWaypointsOnOSM = useCallback(
    async (wps: Waypoint[], nextReturnMin?: number) => {
      if (wps.length < 2) {
        setRoutedBaseline([]);
        setRouteMeta({ provider: '', distanceM: 0, error: 'Cần ít nhất 2 điểm để tìm đường giao thông thực tế.' });
        return;
      }
      setRoutingBusy(true);
      setIsRunning(false);
      setMode('normal');
      routeIdxRef.current = 0;
      detourPathRef.current = [];
      detourIdxRef.current = 0;
      shortStayDoneRef.current = false;
      lastLoggedAlertRef.current = '';
      setDwellAtNewMin(0);
      setDeviationStreak(0);
      setVirtualMin(6 * 60 + 30);
      if (nextReturnMin !== undefined) setTypicalReturnMin(nextReturnMin);

      try {
        const res = await api.snapSimulationRoute({
          waypoints: wps.map((w, idx) => ({
            order: idx,
            latitude: w.lat,
            longitude: w.lon,
            name: w.name,
            stop_duration_sec: 0,
          })),
          movement_profile: 'walking',
          provider: 'auto',
        });

        if (res.status === 'ROUTED' && res.geometry.length >= 2) {
          const dense = densifyRoadGeometry(res.geometry, 12);
          setRoutedBaseline(dense);
          setRouteMeta({
            provider: res.provider_used || 'OSM',
            distanceM: Math.round(res.total_distance_m),
          });
          setCurrentPos(dense[0]);
          setTrail([dense[0]]);
          setLogs([
            {
              id: `routed-${Date.now()}`,
              timeStr: '06:30',
              level: 'NORMAL',
              text: `Đã bám sát đường giao thông OSM thực tế (${Math.round(res.total_distance_m)} m · ${res.provider_used}). Nhấn "Bắt đầu đi" để chạy mô phỏng.`,
            },
          ]);
        } else {
          setRoutedBaseline([]);
          setRouteMeta({
            provider: res.provider_used || 'NONE',
            distanceM: 0,
            error: res.message || 'Không tìm được đường đi bộ nối các điểm đã chọn. Hãy chọn điểm gần đường giao thông.',
          });
        }
      } catch (err: any) {
        setRoutedBaseline([]);
        setRouteMeta({
          provider: 'ERROR',
          distanceM: 0,
          error: err?.message || 'Không thể kết nối bộ định tuyến đường OSM.',
        });
      } finally {
        setRoutingBusy(false);
      }
    },
    []
  );

  // Load simulated devices (ensuring LAB_ROUTINE_DEMO exists) & route initial preset on mount
  const loadSimDevices = useCallback(async () => {
    try {
      const demo = await routineLabApi.getDemoDevice().catch(() => null);
      const list = await api.listDevices(true);
      setSimDevices(list);
      setSelectedDeviceId((prev) => {
        if (prev && list.some((d) => d.id === prev)) return prev;
        if (demo && list.some((d) => d.id === demo.device_id)) return demo.device_id;
        return list[0]?.id || '';
      });
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void loadSimDevices();
    void routeWaypointsOnOSM(PRESET_ROUTES[0].waypoints, PRESET_ROUTES[0].returnMin);
  }, [loadSimDevices, routeWaypointsOnOSM]);

  const handleCreateSimDevice = async () => {
    try {
      const created = await api.createDevice({
        device_name: `Thiết bị Mô phỏng #${simDevices.length + 1}`,
        device_type: 'simulator',
        source_type: 'simulated',
        is_simulated: true,
      });
      setSimDevices((prev) => [created, ...prev]);
      setSelectedDeviceId(created.id);
      addToast('success', `Đã tạo "${created.device_name}".`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể tạo thiết bị mô phỏng.');
    }
  };

  const handleInjectOutlierJump = async () => {
    if (!selectedDeviceId) {
      addToast('warning', 'Hãy chọn thiết bị mô phỏng trước.');
      return;
    }
    const jumpLat = currentPos[0] + 0.032; // ~4.5 km abnormal GPS jump
    const jumpLon = currentPos[1] + 0.028;
    try {
      await api.ingestLocation({
        schema_version: 1,
        event_id: `sandbox-outlier-${Date.now()}`,
        device_id: selectedDeviceId,
        session_id: null,
        source: 'simulated',
        latitude: jumpLat,
        longitude: jumpLon,
        accuracy_m: 120.0,
        altitude_m: null,
        speed_mps: 95.0,
        heading_deg: heading,
        recorded_at: new Date().toISOString(),
      });
      setSentCount((c) => c + 1);
      pushLog(
        'MONITORING',
        'Đã tiêm điểm GPS nhảy bất thường (+4.5 km, sai số 120m) — Bộ lọc Outlier Backend sẽ tự phát hiện & loại bỏ.',
        virtualMin
      );
      addToast('info', 'Đã tiêm điểm GPS nhảy +4.5 km để kiểm tra bộ lọc Outlier.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể tiêm điểm nhảy GPS.');
    }
  };

  const broadcastLiveRef = useRef(broadcastLive);
  broadcastLiveRef.current = broadcastLive;
  const selectedDeviceIdRef = useRef(selectedDeviceId);
  selectedDeviceIdRef.current = selectedDeviceId;
  const movementModeRef = useRef(movementMode);
  movementModeRef.current = movementMode;
  const noiseMetersRef = useRef(noiseMeters);
  noiseMetersRef.current = noiseMeters;

  const streamPointToMonitor = useCallback((lat: number, lon: number, isStopped: boolean, headingDegVal: number) => {
    if (!broadcastLiveRef.current || !selectedDeviceIdRef.current) return;
    const now = Date.now();
    if (now - lastBroadcastMsRef.current < 1100) return;
    lastBroadcastMsRef.current = now;

    const nm = noiseMetersRef.current;
    const dLat = nm > 0 ? ((Math.random() - 0.5) * 2 * nm) / 111320 : 0;
    const dLon = nm > 0 ? ((Math.random() - 0.5) * 2 * nm) / (111320 * Math.cos((lat * Math.PI) / 180)) : 0;
    const modeSpeed =
      isStopped
        ? 0
        : movementModeRef.current === 'vehicle'
        ? 9.5
        : movementModeRef.current === 'cycling'
        ? 4.2
        : 1.35;

    void api
      .ingestLocation({
        schema_version: 1,
        event_id: `sandbox-live-${now}-${Math.random().toString(36).slice(2, 6)}`,
        device_id: selectedDeviceIdRef.current,
        session_id: null,
        source: 'simulated',
        latitude: lat + dLat,
        longitude: lon + dLon,
        accuracy_m: Math.max(4.0, nm || 5.0),
        altitude_m: null,
        speed_mps: modeSpeed,
        heading_deg: headingDegVal,
        recorded_at: new Date().toISOString(),
      })
      .then(() => setSentCount((c) => c + 1))
      .catch(() => {});
  }, []);

  const streamAlertToMonitor = useCallback(
    (alertType: string, title: string, message: string, lat: number, lon: number) => {
      if (!broadcastLiveRef.current) return;
      void routineLabApi
        .emitDemoAlert({
          alert_type: alertType,
          severity: 'HIGH',
          title,
          message,
          latitude: lat,
          longitude: lon,
        })
        .catch(() => {});
    },
    []
  );

  const resetPositionToStart = () => {
    if (routedBaseline.length === 0) return;
    setIsRunning(false);
    setMode('normal');
    routeIdxRef.current = 0;
    detourPathRef.current = [];
    detourIdxRef.current = 0;
    shortStayDoneRef.current = false;
    lastLoggedAlertRef.current = '';
    setCurrentPos(routedBaseline[0]);
    setTrail([routedBaseline[0]]);
    setVirtualMin(6 * 60 + 30);
    setDwellAtNewMin(0);
    setDeviationStreak(0);
    pushLog('NORMAL', 'Đã đặt lại vị trí về đầu lộ trình (Nhà riêng).', 6 * 60 + 30);
  };

  const handleSelectPreset = (id: string) => {
    const found = PRESET_ROUTES.find((r) => r.id === id);
    if (!found) return;
    setPresetId(id);
    setIsDrawingMode(false);
    setWaypoints(found.waypoints);
    void routeWaypointsOnOSM(found.waypoints, found.returnMin);
  };

  const handleMapClick = (lat: number, lon: number) => {
    if (!isDrawingMode) return;
    setWaypoints((prev) => {
      const idx = prev.length;
      const next: Waypoint = {
        lat,
        lon,
        name: idx === 0 ? 'Nhà riêng' : `Điểm quen #${idx}`,
        isHome: idx === 0,
      };
      if (idx === 0) {
        setCurrentPos([lat, lon]);
        setTrail([[lat, lon]]);
      }
      return [...prev, next];
    });
  };

  /** Compute a real OSM road-routed detour from currentPos outward to a real street! */
  const routeOffRoadDetour = async (
    fromPos: [number, number],
    offsetDeg: number
  ): Promise<[number, number][] | null> => {
    if (routedBaseline.length < 2) return null;
    const centLat = routedBaseline.reduce((acc, p) => acc + p[0], 0) / routedBaseline.length;
    const centLon = routedBaseline.reduce((acc, p) => acc + p[1], 0) / routedBaseline.length;
    let outLat = fromPos[0] - centLat;
    let outLon = fromPos[1] - centLon;
    const outNorm = Math.hypot(outLat, outLon);
    if (outNorm < 0.0002) {
      outLat = 0.7;
      outLon = 0.7;
    } else {
      outLat /= outNorm;
      outLon /= outNorm;
    }

    // Try primary outward angle, then +45° / -45° if no street exists right at the first angle
    const angles = [0, 0.75, -0.75, 1.5, -1.5];
    for (const ang of angles) {
      const cosA = Math.cos(ang);
      const sinA = Math.sin(ang);
      const dLat = (outLat * cosA - outLon * sinA) * offsetDeg;
      const dLon = (outLat * sinA + outLon * cosA) * offsetDeg;
      const targetLat = fromPos[0] + dLat;
      const targetLon = fromPos[1] + dLon;
      try {
        const res = await api.snapSimulationRoute({
          waypoints: [
            { order: 0, latitude: fromPos[0], longitude: fromPos[1], name: 'Hiện tại' },
            { order: 1, latitude: targetLat, longitude: targetLon, name: 'Đường rẽ lệch tuyến' },
          ],
          movement_profile: 'walking',
          provider: 'auto',
        });
        if (res.status === 'ROUTED' && res.geometry.length >= 2) {
          const dense = densifyRoadGeometry(res.geometry, 12);
          const endPt = dense[dense.length - 1];
          const maxDev = pointToPolylineDistM(endPt[0], endPt[1], routedBaseline);
          if (maxDev >= 75) {
            return dense;
          }
        }
      } catch {
        // try next angle
      }
    }
    return null;
  };

  /** Route smoothly back onto the nearest point on the baseline route along real OSM streets! */
  const routeBackToBaseline = async (fromPos: [number, number]) => {
    if (routedBaseline.length < 2) return;
    let bestIdx = 0;
    let bestD = Infinity;
    routedBaseline.forEach((p, idx) => {
      const d = haversineM(fromPos[0], fromPos[1], p[0], p[1]);
      if (d < bestD) {
        bestD = d;
        bestIdx = idx;
      }
    });
    returnTargetIdxRef.current = bestIdx;
    const target = routedBaseline[bestIdx];
    try {
      const res = await api.snapSimulationRoute({
        waypoints: [
          { order: 0, latitude: fromPos[0], longitude: fromPos[1], name: 'Vị trí lệch' },
          { order: 1, latitude: target[0], longitude: target[1], name: 'Lộ trình hàng ngày' },
        ],
        movement_profile: 'walking',
        provider: 'auto',
      });
      if (res.status === 'ROUTED' && res.geometry.length >= 2) {
        detourPathRef.current = densifyRoadGeometry(res.geometry, 12);
        detourIdxRef.current = 0;
        return;
      }
    } catch {
      // ignore
    }
    // If already very close to baseline, snap cleanly onto route point
    detourPathRef.current = [target];
    detourIdxRef.current = 0;
  };

  // Trigger a live violation right while walking — routed strictly on real OSM roads!
  const triggerScenario = async (nextMode: ViolationMode) => {
    if (routedBaseline.length < 2 || routingBusy) return;
    setIsDrawingMode(false);
    lastLoggedAlertRef.current = '';

    if (nextMode === 'normal' || nextMode === 'returning') {
      setRoutingBusy(true);
      await routeBackToBaseline(currentPos);
      setRoutingBusy(false);
      setMode('returning');
      setIsRunning(true);
      setDwellAtNewMin(0);
      setDeviationStreak(0);
      pushLog('NORMAL', 'Đang tìm đường giao thông quay lại lộ trình hàng ngày chuẩn.', virtualMin);
      return;
    }

    if (nextMode === 'signal_loss') {
      setMode('signal_loss');
      setIsRunning(true);
      pushLog(
        'UNKNOWN',
        'Giả lập mất tín hiệu GPS — Hệ thống giữ trạng thái KHÔNG RÕ, không báo lệch tuyến giả.',
        virtualMin
      );
      return;
    }

    if (nextMode === 'late_return') {
      const lateTime = typicalReturnMin + 75;
      setVirtualMin(lateTime);
      setMode('late_return');
      setIsRunning(true);
      if (
        waypoints[0] &&
        haversineM(currentPos[0], currentPos[1], waypoints[0].lat, waypoints[0].lon) < 90 &&
        routedBaseline.length > 10
      ) {
        const midPt = routedBaseline[Math.floor(routedBaseline.length / 2)];
        setCurrentPos(midPt);
        setTrail((prev) => [...prev, midPt]);
      }
      pushLog(
        'ALERT',
        `CẢNH BÁO VỀ NHÀ MUỘN: Đã ${formatMinClock(lateTime)} (muộn hơn giờ về quen ${formatMinClock(typicalReturnMin)}) nhưng vẫn chưa về Nhà riêng!`,
        lateTime
      );
      streamAlertToMonitor(
        'UNUSUAL_RETURN_TIME',
        'Về nhà muộn bất thường so với thói quen',
        `Đã ${formatMinClock(lateTime)} (muộn hơn khung giờ về nhà quen thuộc ${formatMinClock(typicalReturnMin)}) nhưng người cao tuổi vẫn đang ở ngoài.`,
        currentPos[0],
        currentPos[1]
      );
      return;
    }

    // Off-route scenarios: route along REAL OSM side streets!
    setRoutingBusy(true);
    const offsetDeg =
      nextMode === 'new_place_short'
        ? 0.0018
        : nextMode === 'new_place_long'
        ? 0.0022
        : 0.0036; // ~380m along real streets
    const detour = await routeOffRoadDetour(currentPos, offsetDeg);
    setRoutingBusy(false);

    if (!detour || detour.length < 2) {
      pushLog(
        'UNKNOWN',
        'Không tìm thấy ngã rẽ đường đi bộ phù hợp quanh vị trí hiện tại. Hãy cho nhân vật đi thêm một đoạn rồi thử lại.',
        virtualMin
      );
      return;
    }

    detourPathRef.current = detour;
    detourIdxRef.current = 0;
    setDwellAtNewMin(0);
    setDeviationStreak(0);
    shortStayDoneRef.current = false;
    setMode(nextMode);
    setIsRunning(true);

    if (nextMode === 'new_place_short') {
      pushLog(
        'MONITORING',
        'Đã rẽ sang tuyến đường phụ tới địa điểm mới (dừng ngắn 15 phút) — Phương án B chỉ theo dõi.',
        virtualMin
      );
    } else if (nextMode === 'new_place_long') {
      pushLog(
        'MONITORING',
        `Đã rẽ theo đường phụ vào địa điểm lạ & dừng lâu (ngưỡng cảnh báo ${longStayThresholdMin} phút)...`,
        virtualMin
      );
    } else if (nextMode === 'route_deviation') {
      pushLog(
        'MONITORING',
        `Đã bẻ hướng rẽ sang tuyến đường khác rời lộ trình hàng ngày (ngưỡng cảnh báo lệch > ${deviationThresholdM} m)...`,
        virtualMin
      );
    }
  };

  // Main Live Simulation Loop — walks strictly along OSM-routed polylines!
  useEffect(() => {
    if (!isRunning || isDrawingMode || routedBaseline.length < 2) return;
    if (mode === 'signal_loss') return;

    const intervalMs = Math.max(130, Math.round(480 / speedMult));
    const timer = window.setInterval(() => {
      setCurrentPos((prevPos) => {
        let nextPos: [number, number] = prevPos;

        if (mode === 'normal') {
          routeIdxRef.current = (routeIdxRef.current + 1) % routedBaseline.length;
          nextPos = routedBaseline[routeIdxRef.current];
          setVirtualMin((m) => m + 0.5);
          setDwellAtNewMin(0);
          setDeviationStreak(0);
        } else if (mode === 'returning') {
          const path = detourPathRef.current;
          if (detourIdxRef.current < path.length - 1) {
            detourIdxRef.current += 1;
            nextPos = path[detourIdxRef.current];
          } else {
            routeIdxRef.current = returnTargetIdxRef.current;
            nextPos = routedBaseline[routeIdxRef.current];
            detourPathRef.current = [];
            setMode('normal');
            setDwellAtNewMin(0);
            setDeviationStreak(0);
            pushLog('NORMAL', 'Đã quay về lộ trình hàng ngày trên đường giao thông — Trạng thái Bình thường.');
          }
          setVirtualMin((m) => m + 0.5);
        } else if (mode === 'route_deviation') {
          const path = detourPathRef.current;
          if (detourIdxRef.current < path.length - 1) {
            detourIdxRef.current += 1;
            nextPos = path[detourIdxRef.current];
          } else if (path.length > 0) {
            nextPos = path[path.length - 1];
          }
          setVirtualMin((m) => m + 1);
          const devDist = pointToPolylineDistM(nextPos[0], nextPos[1], routedBaseline);
          if (devDist >= deviationThresholdM) {
            setDeviationStreak((s) => {
              const nextS = s + 1;
              if (nextS === 3 && lastLoggedAlertRef.current !== 'route_deviation') {
                lastLoggedAlertRef.current = 'route_deviation';
                const alertMsg = `Đã đi lệch ${Math.round(devDist)} m khỏi lộ trình hàng ngày (vượt ngưỡng ${deviationThresholdM} m)!`;
                pushLog('ALERT', `CẢNH BÁO LỆCH TUYẾN: ${alertMsg}`);
                streamAlertToMonitor(
                  'SUSTAINED_ROUTE_DEVIATION',
                  'Đi lệch khỏi lộ trình hàng ngày kéo dài',
                  alertMsg,
                  nextPos[0],
                  nextPos[1]
                );
              }
              return nextS;
            });
          }
        } else if (mode === 'new_place_short' || mode === 'new_place_long') {
          const path = detourPathRef.current;
          if (detourIdxRef.current < path.length - 1) {
            detourIdxRef.current += 1;
            nextPos = path[detourIdxRef.current];
            setVirtualMin((m) => m + 0.5);
          } else if (path.length > 0) {
            // Arrived at the new place along the real street: stay stationary
            const anchor = path[path.length - 1];
            nextPos = [
              anchor[0] + (Math.random() - 0.5) * 0.00002,
              anchor[1] + (Math.random() - 0.5) * 0.00002,
            ];
            const stepMin = mode === 'new_place_long' ? 5 : 2.5;
            setVirtualMin((m) => m + stepMin);
            setDwellAtNewMin((prevDwell) => {
              const nextDwell = prevDwell + stepMin;
              if (mode === 'new_place_short' && nextDwell >= 15 && !shortStayDoneRef.current) {
                shortStayDoneRef.current = true;
                pushLog(
                  'NORMAL',
                  'Đã dừng 15 phút tại địa điểm mới rồi rời đi (dưới ngưỡng 60 phút) → Không báo động giả. Đang quay lại đường quen.'
                );
                // Reverse the OSM detour path cleanly back to the main route!
                detourPathRef.current = [...path].reverse();
                detourIdxRef.current = 0;
                setMode('returning');
              }
              if (
                mode === 'new_place_long' &&
                nextDwell >= longStayThresholdMin &&
                lastLoggedAlertRef.current !== 'new_place_long'
              ) {
                lastLoggedAlertRef.current = 'new_place_long';
                const alertMsg = `Đã dừng ${Math.round(nextDwell)} phút tại địa điểm chưa từng ghé (vượt ngưỡng ${longStayThresholdMin} phút)!`;
                pushLog('ALERT', `CẢNH BÁO DỪNG LÂU TẠI NƠI LẠ: ${alertMsg}`);
                streamAlertToMonitor(
                  'UNUSUAL_LONG_STAY_AT_NEW_PLACE',
                  'Dừng quá lâu tại địa điểm mới chưa quen thuộc',
                  alertMsg,
                  nextPos[0],
                  nextPos[1]
                );
              }
              return nextDwell;
            });
          }
        } else if (mode === 'late_return') {
          setVirtualMin((m) => m + 2);
          nextPos = prevPos;
        }

        let nextHeading = heading;
        if (haversineM(prevPos[0], prevPos[1], nextPos[0], nextPos[1]) > 1.5) {
          nextHeading = bearingDeg(prevPos[0], prevPos[1], nextPos[0], nextPos[1]);
          setHeading(nextHeading);
        }
        const isStopped = mode === 'new_place_short' || mode === 'new_place_long' || mode === 'late_return';
        streamPointToMonitor(nextPos[0], nextPos[1], isStopped, nextHeading);
        setTrail((prevTrail) => [...prevTrail.slice(-260), nextPos]);
        return nextPos;
      });
    }, intervalMs);

    return () => window.clearInterval(timer);
  }, [isRunning, isDrawingMode, routedBaseline, mode, speedMult, deviationThresholdM, longStayThresholdMin, pushLog]);

  // Live computed metrics
  const liveDistToRouteM = useMemo(
    () => (routedBaseline.length > 0 ? Math.round(pointToPolylineDistM(currentPos[0], currentPos[1], routedBaseline)) : 0),
    [currentPos, routedBaseline]
  );

  const isDeviationAlert = mode === 'route_deviation' && liveDistToRouteM >= deviationThresholdM && deviationStreak >= 3;
  const isLongStayAlert = mode === 'new_place_long' && dwellAtNewMin >= longStayThresholdMin;
  const isLateReturnAlert = mode === 'late_return' && virtualMin > typicalReturnMin + 30;
  const isAnyAlert = isDeviationAlert || isLongStayAlert || isLateReturnAlert;
  const isMonitoring =
    !isAnyAlert &&
    mode !== 'signal_loss' &&
    (mode === 'new_place_short' ||
      mode === 'new_place_long' ||
      mode === 'route_deviation' ||
      liveDistToRouteM > 70);

  const statusBanner = useMemo(() => {
    if (mode === 'signal_loss') {
      return {
        cls: 'bg-slate-100 border-slate-300 text-slate-800',
        title: '⚪ MẤT TÍN HIỆU GPS (UNKNOWN) — Không báo cảnh báo lệch tuyến giả',
        detail: 'Tín hiệu đang đóng băng. Hệ thống giữ trạng thái Mất tín hiệu thay vì kết luận sai là người cao tuổi đi lạc.',
      };
    }
    if (isDeviationAlert) {
      return {
        cls: 'bg-rose-50 border-rose-400 text-rose-950',
        title: '🚨 CẢNH BÁO: ĐI LỆCH KHỎI LỘ TRÌNH HÀNG NGÀY KÉO DÀI',
        detail: `Đang lệch ${liveDistToRouteM} m so với tuyến quen thuộc (vượt ngưỡng ${deviationThresholdM} m liên tục). Đã gửi cảnh báo cho người thân!`,
      };
    }
    if (isLongStayAlert) {
      return {
        cls: 'bg-rose-50 border-rose-400 text-rose-950',
        title: '🚨 CẢNH BÁO: DỪNG QUÁ LÂU TẠI ĐỊA ĐIỂM MỚI CHƯA QUEN THUỘC',
        detail: `Đã dừng ${Math.round(dwellAtNewMin)} phút tại địa điểm ngoài thói quen (vượt ngưỡng ${longStayThresholdMin} phút của Phương án B).`,
      };
    }
    if (isLateReturnAlert) {
      return {
        cls: 'bg-rose-50 border-rose-400 text-rose-950',
        title: '🚨 CẢNH BÁO: VỀ NHÀ MUỘN BẤT THƯỜNG SO VỚI THÓI QUEN',
        detail: `Hiện đã ${formatMinClock(virtualMin)} (muộn hơn khung giờ về nhà quen thuộc ${formatMinClock(typicalReturnMin)}) nhưng vẫn đang ở ngoài.`,
      };
    }
    if (isMonitoring) {
      return {
        cls: 'bg-amber-50 border-amber-300 text-amber-950',
        title: '🟡 ĐANG THEO DÕI (Phương án B — Chưa gửi cảnh báo)',
        detail:
          mode === 'new_place_short'
            ? `Đang ở địa điểm mới (${Math.round(dwellAtNewMin)}/15 phút). Theo Phương án B, dừng ngắn chỉ ghi nhận, KHÔNG báo động nhầm.`
            : `Đang rẽ sang đường khác ngoài lộ trình (lệch ${liveDistToRouteM} m · dừng ${Math.round(dwellAtNewMin)} phút). Đang xác nhận...`,
      };
    }
    return {
      cls: 'bg-emerald-50 border-emerald-200 text-emerald-950',
      title: '🟢 BÌNH THƯỜNG — ĐANG ĐI ĐÚNG LỘ TRÌNH HÀNG NGÀY (BÁM ĐƯỜNG OSM)',
      detail: `Bám sát tuyến đường giao thông quen thuộc (độ lệch chỉ ${liveDistToRouteM} m). Bấm các nút bên phải để bẻ hướng vi phạm theo đường phố thật.`,
    };
  }, [
    mode,
    isDeviationAlert,
    isLongStayAlert,
    isLateReturnAlert,
    isMonitoring,
    liveDistToRouteM,
    deviationThresholdM,
    dwellAtNewMin,
    longStayThresholdMin,
    virtualMin,
    typicalReturnMin,
  ]);

  const familiarZones = useMemo<GeofenceZone[]>(() => {
    const seen = new Set<string>();
    const list: GeofenceZone[] = [];
    waypoints.forEach((wp, idx) => {
      const key = `${wp.lat.toFixed(4)},${wp.lon.toFixed(4)}`;
      if (seen.has(key)) return;
      seen.add(key);
      list.push({
        id: `sandbox-zone-${idx}`,
        device_id: 'live-sandbox',
        device_name: 'Live Sandbox',
        elderly_id: null,
        name: wp.name,
        description: null,
        category: wp.isHome ? 'HOME' : 'PARK',
        center_latitude: wp.lat,
        center_longitude: wp.lon,
        radius_m: wp.isHome ? 70 : 50,
        area_m2: Math.PI * (wp.isHome ? 70 : 50) ** 2,
        alert_on_enter: false,
        alert_on_exit: false,
        is_active: true,
        is_primary_home: Boolean(wp.isHome),
        prolonged_absence_enabled: false,
        max_absence_minutes: 180,
        entry_buffer_m: null,
        exit_buffer_m: null,
        effective_entry_buffer_m: 10,
        effective_exit_buffer_m: 15,
        enter_confirm_samples: 2,
        exit_confirm_samples: 2,
        confirm_duration_sec: 15,
        max_accuracy_m: 50,
        stale_timeout_sec: 300,
        created_by_user_id: null,
        updated_by_user_id: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: null,
      });
    });
    return list;
  }, [waypoints]);

  const latestLocation: LocationRecord = useMemo(
    () => ({
      id: 'sandbox-live-pt',
      schema_version: 1,
      event_id: 'sandbox-live-pt',
      device_id: 'live-sandbox',
      session_id: null,
      source: 'simulated',
      is_simulated: true,
      latitude: currentPos[0],
      longitude: currentPos[1],
      accuracy_m: mode === 'signal_loss' ? 95 : 5,
      altitude_m: null,
      speed_mps: mode === 'new_place_short' || mode === 'new_place_long' || mode === 'signal_loss' ? 0 : 1.2,
      heading_deg: heading,
      recorded_at: new Date().toISOString(),
      received_at: new Date().toISOString(),
      quality_status: mode === 'signal_loss' ? 'LOW_ACCURACY' : 'GOOD',
      is_outlier: false,
      rejection_reason: null,
    }),
    [currentPos, heading, mode]
  );

  const deviationPct = Math.min(100, Math.round((liveDistToRouteM / Math.max(1, deviationThresholdM)) * 100));
  const dwellPct = Math.min(100, Math.round((dwellAtNewMin / Math.max(1, longStayThresholdMin)) * 100));

  return (
    <div className="space-y-4">
      {/* Top Route Setup & Playback Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={presetId}
              onChange={(e) => handleSelectPreset(e.target.value)}
              aria-label="Chọn lộ trình hàng ngày mẫu"
              className="px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-bold text-slate-800 max-w-md"
            >
              {PRESET_ROUTES.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => {
                if (!isDrawingMode) {
                  setIsRunning(false);
                  setIsDrawingMode(true);
                  setWaypoints([]);
                  setRoutedBaseline([]);
                  setTrail([]);
                  pushLog(
                    'NORMAL',
                    'Chế độ tự vẽ bật: Click từng điểm trên đường phố để tạo lộ trình hàng ngày. Hệ thống sẽ tự động bám sát đường đi bộ OSM.'
                  );
                } else {
                  setIsDrawingMode(false);
                  if (waypoints.length >= 2) {
                    void routeWaypointsOnOSM(waypoints);
                  } else {
                    handleSelectPreset(presetId);
                  }
                }
              }}
              className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold border transition ${
                isDrawingMode
                  ? 'bg-indigo-600 text-white border-indigo-700'
                  : 'bg-slate-50 hover:bg-slate-100 text-slate-800 border-slate-300'
              }`}
            >
              <Pencil className="h-3.5 w-3.5" />
              {isDrawingMode ? `Xong (${waypoints.length} điểm) – Bám đường OSM` : 'Tự vẽ lộ trình hàng ngày'}
            </button>

            {isDrawingMode && (
              <>
                <button
                  type="button"
                  disabled={waypoints.length === 0}
                  onClick={() => setWaypoints((prev) => prev.slice(0, -1))}
                  className="inline-flex items-center gap-1 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-700 disabled:opacity-40"
                >
                  <Undo2 className="h-3.5 w-3.5" /> Lùi 1 điểm
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setWaypoints([]);
                    setRoutedBaseline([]);
                    setTrail([]);
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-2 rounded-xl border border-rose-200 bg-rose-50 text-xs font-semibold text-rose-700"
                >
                  <Trash2 className="h-3.5 w-3.5" /> Xóa vẽ lại
                </button>
              </>
            )}

            {routingBusy ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-50 text-indigo-700 text-[11px] font-semibold">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Đang tính đường OSM...
              </span>
            ) : routeMeta && !routeMeta.error && routedBaseline.length >= 2 ? (
              <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-[11px] font-semibold">
                <Route className="h-3.5 w-3.5 text-emerald-600" />
                Khớp đường OSM ({routeMeta.distanceM.toLocaleString()} m)
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
              onClick={() => setIsRunning((r) => !r)}
              className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-bold text-white shadow-xs transition disabled:opacity-40 ${
                isRunning ? 'bg-amber-600 hover:bg-amber-700' : 'bg-emerald-600 hover:bg-emerald-700'
              }`}
            >
              {isRunning ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {isRunning ? 'Tạm dừng' : 'Bắt đầu đi'}
            </button>
            <button
              type="button"
              disabled={routingBusy || routedBaseline.length < 2}
              onClick={() => resetPositionToStart()}
              className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-700 disabled:opacity-40"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Đi lại từ đầu
            </button>
            <select
              value={speedMult}
              onChange={(e) => setSpeedMult(Number(e.target.value))}
              aria-label="Tốc độ di chuyển"
              className="px-2.5 py-2 rounded-xl border border-slate-300 bg-white text-xs font-semibold text-slate-700"
            >
              <option value={1}>Tốc độ 1x</option>
              <option value={2}>Tốc độ 2x</option>
              <option value={4}>Tốc độ 4x</option>
            </select>
          </div>
        </div>

        {routeMeta?.error && (
          <div className="px-3.5 py-2 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">
            ⚠ {routeMeta.error}
          </div>
        )}

        {isDrawingMode && (
          <div className="px-3.5 py-2 rounded-xl bg-indigo-50 border border-indigo-200 text-xs text-indigo-900 flex items-center gap-2">
            <MapPin className="h-4 w-4 text-indigo-600 shrink-0" />
            <span>
              <strong>Chế độ tự vẽ:</strong> Click các điểm trên đường phố (Điểm #1 là <strong>Nhà riêng</strong>). Khi bấm{' '}
              <strong>Xong – Bám đường OSM</strong>, hệ thống sẽ tự tính đường đi bộ thực tế trên bản đồ, không nối thẳng xuyên nhà.
            </span>
          </div>
        )}

        {/* Unified Device + Movement + Noise + Dual-Tab Live Broadcast Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl bg-slate-50 border border-slate-200 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedDeviceId}
              onChange={(e) => setSelectedDeviceId(e.target.value)}
              aria-label="Chọn thiết bị mô phỏng"
              className="px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-bold text-slate-800 max-w-[230px]"
            >
              {simDevices.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.device_name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => void handleCreateSimDevice()}
              className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-600 text-white text-[11px] font-bold"
              title="Tạo thiết bị mô phỏng mới"
            >
              <Plus className="h-3 w-3" /> Tạo máy
            </button>

            <select
              value={movementMode}
              onChange={(e) => setMovementMode(e.target.value as 'walking' | 'cycling' | 'vehicle')}
              aria-label="Chế độ di chuyển"
              className="px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
            >
              <option value="walking">🚶 Đi bộ (~5 km/h)</option>
              <option value="cycling">🚲 Xe đạp (~15 km/h)</option>
              <option value="vehicle">🛵 Phương tiện (~35 km/h)</option>
            </select>

            <select
              value={noiseMeters}
              onChange={(e) => setNoiseMeters(Number(e.target.value))}
              aria-label="Độ nhiễu GPS"
              className="px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700"
            >
              <option value={0}>Nhiễu ±0m (Khớp đường)</option>
              <option value={5}>Nhiễu ±5m (Nhẹ)</option>
              <option value={15}>Nhiễu ±15m (Cao)</option>
            </select>

            <label className="inline-flex items-center gap-1.5 font-semibold text-slate-800 cursor-pointer ml-1">
              <input
                type="checkbox"
                checked={broadcastLive}
                onChange={(e) => setBroadcastLive(e.target.checked)}
                className="accent-indigo-600 h-4 w-4"
              />
              <span>📡 Phát trực tiếp sang /map &amp; /alerts</span>
            </label>
          </div>

          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 rounded-full bg-indigo-50 border border-indigo-200 text-indigo-700 text-[11px] font-bold">
              Đã gửi: {sentCount} điểm
            </span>
            <a
              href="/map"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white hover:bg-indigo-50 border border-slate-300 text-indigo-700 text-[11px] font-bold transition"
            >
              Mở /map tab mới <ExternalLink className="h-3 w-3" />
            </a>
          </div>
        </div>

        {/* Live Status Banner */}
        <div
          className={`p-3.5 rounded-xl border flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 transition ${statusBanner.cls}`}
        >
          <div>
            <div className="text-xs font-bold">{statusBanner.title}</div>
            <div className="text-xs opacity-90 mt-0.5">{statusBanner.detail}</div>
          </div>
          <div className="flex items-center gap-3 shrink-0 text-xs">
            <div className="text-right">
              <div className="text-[10px] opacity-75">Giờ giả lập</div>
              <div className="font-mono font-bold">{formatMinClock(virtualMin)}</div>
            </div>
            <div className="text-right border-l border-current/20 pl-3">
              <div className="text-[10px] opacity-75">Giờ về nhà quen</div>
              <div className="font-mono font-bold">{formatMinClock(typicalReturnMin)}</div>
            </div>
          </div>
        </div>
      </div>

      {/* Main 2-Column Interactive Workspace */}
      <div className="flex flex-col lg:flex-row gap-4 items-start">
        {/* Left: Interactive Map */}
        <div className="flex-1 min-w-0 w-full space-y-2.5">
          <div className="rounded-2xl overflow-hidden border border-slate-200 shadow-sm bg-white">
            <GpsMap
              deviceName="Người cao tuổi (Bám đường OSM)"
              isSimulated
              latestLocation={latestLocation}
              filteredPolylines={routedBaseline.length >= 2 ? [routedBaseline] : []}
              matchedPolylines={trail.length >= 2 ? [trail] : []}
              showMapMatched={trail.length >= 2}
              geofences={[]}
              onMapClick={isDrawingMode ? handleMapClick : undefined}
              heightClass="h-[540px]"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-white border border-slate-200 text-[11px] text-slate-600">
            <div className="flex flex-wrap items-center gap-4">
              <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-700">
                <span className="w-3.5 h-1 rounded-full bg-emerald-500 inline-block" />
                Lộ trình hàng ngày (Bám đường OSM)
              </span>
              <span className="inline-flex items-center gap-1.5 font-semibold text-amber-700">
                <span className="w-3.5 h-1 rounded-full bg-amber-500 inline-block" />
                Đường đang đi thực tế
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span>Ngưỡng dừng lâu:</span>
              {[30, 60, 90].map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setLongStayThresholdMin(m)}
                  className={`px-2 py-0.5 rounded font-bold ${
                    longStayThresholdMin === m ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {m}p
                </button>
              ))}
              <span className="ml-1">Lệch tuyến:</span>
              {[120, 180, 250].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDeviationThresholdM(d)}
                  className={`px-2 py-0.5 rounded font-bold ${
                    deviationThresholdM === d ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {d}m
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Right: Violation Trigger Panel + Live Gauges + Live Event Log */}
        <div className="w-full lg:w-96 lg:shrink-0 space-y-3">
          <div className="p-4 rounded-2xl bg-white border border-slate-200 shadow-sm space-y-2.5">
            <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
              <AlertTriangle className="h-4 w-4 text-rose-600" />
              Bấm để đổi hướng theo đường thật & kích hoạt vi phạm
            </div>

            <div className="space-y-2">
              <button
                type="button"
                disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
                onClick={() => void triggerScenario('new_place_short')}
                className={`w-full text-left p-2.5 rounded-xl border text-xs transition flex items-start gap-2.5 disabled:opacity-40 ${
                  mode === 'new_place_short'
                    ? 'bg-amber-50 border-amber-500 ring-1 ring-amber-400'
                    : 'bg-white hover:bg-amber-50/60 border-amber-200'
                }`}
              >
                <CornerUpRight className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                <div>
                  <div className="font-bold text-amber-950">🟡 Rẽ nơi mới dừng ngắn (15 phút)</div>
                  <div className="text-[11px] text-slate-600">Rẽ sang đường phụ, dừng 15p (không báo nhầm) rồi quay lại</div>
                </div>
              </button>

              <button
                type="button"
                disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
                onClick={() => void triggerScenario('route_deviation')}
                className={`w-full text-left p-2.5 rounded-xl border text-xs transition flex items-start gap-2.5 disabled:opacity-40 ${
                  mode === 'route_deviation'
                    ? 'bg-rose-50 border-rose-500 ring-1 ring-rose-400'
                    : 'bg-white hover:bg-rose-50/60 border-rose-200'
                }`}
              >
                <CornerUpRight className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                <div>
                  <div className="font-bold text-rose-950">🔴 Bẻ hướng đi lệch tuyến (&gt; {deviationThresholdM}m)</div>
                  <div className="text-[11px] text-slate-600">Rẽ sang đường phố khác rời tuyến chuẩn → Bật Cảnh báo lệch tuyến</div>
                </div>
              </button>

              <button
                type="button"
                disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
                onClick={() => void triggerScenario('new_place_long')}
                className={`w-full text-left p-2.5 rounded-xl border text-xs transition flex items-start gap-2.5 disabled:opacity-40 ${
                  mode === 'new_place_long'
                    ? 'bg-rose-50 border-rose-500 ring-1 ring-rose-400'
                    : 'bg-white hover:bg-rose-50/60 border-rose-200'
                }`}
              >
                <Clock className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                <div>
                  <div className="font-bold text-rose-950">🔴 Rẽ nơi lạ & dừng quá lâu (&gt; {longStayThresholdMin}p)</div>
                  <div className="text-[11px] text-slate-600">Rẽ theo đường thật tới nơi lạ & dừng quá {longStayThresholdMin} phút</div>
                </div>
              </button>

              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
                  onClick={() => void triggerScenario('late_return')}
                  className={`text-left p-2.5 rounded-xl border text-xs transition disabled:opacity-40 ${
                    mode === 'late_return'
                      ? 'bg-rose-50 border-rose-500'
                      : 'bg-white hover:bg-rose-50/60 border-rose-200'
                  }`}
                >
                  <div className="font-bold text-rose-900">🔴 Về nhà muộn</div>
                  <div className="text-[10px] text-slate-500 mt-0.5">Quá giờ về quen</div>
                </button>

                <button
                  type="button"
                  disabled={isDrawingMode || routingBusy || routedBaseline.length < 2}
                  onClick={() => void triggerScenario('signal_loss')}
                  className={`text-left p-2.5 rounded-xl border text-xs transition disabled:opacity-40 ${
                    mode === 'signal_loss'
                      ? 'bg-slate-200 border-slate-500'
                      : 'bg-white hover:bg-slate-100 border-slate-200'
                  }`}
                >
                  <div className="font-bold text-slate-800 flex items-center gap-1">
                    <WifiOff className="h-3.5 w-3.5" /> Mất GPS
                  </div>
                  <div className="text-[10px] text-slate-500 mt-0.5">Không báo giả</div>
                </button>
              </div>

              <button
                type="button"
                disabled={isDrawingMode || !selectedDeviceId}
                onClick={() => void handleInjectOutlierJump()}
                className="w-full py-2 px-3 rounded-xl bg-rose-50 hover:bg-rose-100 border border-rose-200 disabled:opacity-40 text-rose-800 text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <Zap className="h-3.5 w-3.5" />
                Tiêm điểm GPS nhảy bất thường (+4.5 km)
              </button>

              <button
                type="button"
                disabled={isDrawingMode || routingBusy || mode === 'normal'}
                onClick={() => void triggerScenario('returning')}
                className="w-full py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-40 text-white text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <CheckCircle2 className="h-4 w-4" />
                Quay lại lộ trình hàng ngày (Hết vi phạm)
              </button>
            </div>
          </div>

          {/* Real-time Telemetry Gauges */}
          <div className="p-3.5 rounded-2xl bg-white border border-slate-200 space-y-3 text-xs">
            <div className="font-bold text-slate-900">Đồng hồ đo thuật toán trực tiếp</div>

            <div className="space-y-1">
              <div className="flex justify-between text-[11px]">
                <span className="text-slate-600">Độ lệch khỏi lộ trình hàng ngày</span>
                <span
                  className={`font-mono font-bold ${
                    liveDistToRouteM >= deviationThresholdM ? 'text-rose-600' : 'text-slate-900'
                  }`}
                >
                  {liveDistToRouteM} m / {deviationThresholdM} m
                </span>
              </div>
              <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                <div
                  style={{ width: `${deviationPct}%` }}
                  className={`h-full rounded-full transition-all ${
                    liveDistToRouteM >= deviationThresholdM
                      ? 'bg-rose-600'
                      : liveDistToRouteM >= deviationThresholdM * 0.5
                      ? 'bg-amber-500'
                      : 'bg-emerald-500'
                  }`}
                />
              </div>
            </div>

            <div className="space-y-1">
              <div className="flex justify-between text-[11px]">
                <span className="text-slate-600">Thời gian dừng tại địa điểm mới</span>
                <span
                  className={`font-mono font-bold ${
                    dwellAtNewMin >= longStayThresholdMin ? 'text-rose-600' : 'text-slate-900'
                  }`}
                >
                  {Math.round(dwellAtNewMin)} phút / {longStayThresholdMin} phút
                </span>
              </div>
              <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                <div
                  style={{ width: `${dwellPct}%` }}
                  className={`h-full rounded-full transition-all ${
                    dwellAtNewMin >= longStayThresholdMin
                      ? 'bg-rose-600'
                      : dwellAtNewMin > 0
                      ? 'bg-amber-500'
                      : 'bg-emerald-500'
                  }`}
                />
              </div>
            </div>
          </div>

          {/* Live Event Log */}
          <div className="p-3.5 rounded-2xl bg-white border border-slate-200 space-y-2">
            <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
              <Radio className="h-3.5 w-3.5 text-indigo-600" />
              Nhật ký phản ứng của hệ thống
            </div>
            <div className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
              {logs.map((item) => (
                <div
                  key={item.id}
                  className={`p-2 rounded-xl border text-[11px] leading-snug ${
                    item.level === 'ALERT'
                      ? 'bg-rose-50 border-rose-300 text-rose-900 font-semibold'
                      : item.level === 'MONITORING'
                      ? 'bg-amber-50 border-amber-200 text-amber-900'
                      : item.level === 'UNKNOWN'
                      ? 'bg-slate-100 border-slate-300 text-slate-700'
                      : 'bg-slate-50 border-slate-200/80 text-slate-700'
                  }`}
                >
                  <span className="font-mono font-bold mr-1.5">{item.timeStr}</span>
                  {item.text}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
