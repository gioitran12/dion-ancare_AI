import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Calendar,
  CalendarClock,
  Car,
  Clock,
  Edit3,
  Footprints,
  HelpCircle,
  Home,
  MapPin,
  Maximize2,
  Minimize2,
  Navigation,
  RefreshCw,
  Save,
  ShieldCheck,
  Trash2,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { GpsMap } from '../components/GpsMap';
import { RoutineUnifiedPanel } from '../components/RoutineUnifiedPanel';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { GpsWebSocketClient, WsConnectionState } from '../services/wsClient';
import {
  ActivityType,
  CurrentActivityResponse,
  DailyActivitySummaryResponse,
  PlaceType,
  SavedPlaceItem,
  StayPointItem,
  WeeklyActivitySummaryResponse,
} from '../types/activity';
import { Device, GeofenceZone, HistoryGapItem, LocationRecord, WsEventEnvelope } from '../types/gps';
import { RoutineOverviewResponse } from '../types/routine';
import { formatDistance } from '../utils/format';

function getVietnamDateString(offsetDays = 0): string {
  const now = new Date();
  const vnMs = now.getTime() + 7 * 3600 * 1000 + offsetDays * 86400 * 1000;
  const d = new Date(vnMs);
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(d.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function formatDurationVi(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} giây`;
  const mins = Math.floor(s / 60);
  if (mins < 60) return `${mins} phút`;
  const hours = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hours} giờ ${rem} phút` : `${hours} giờ`;
}

function formatClockVn(iso: string | null | undefined): string {
  if (!iso) return '—';
  const normalized = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('vi-VN', {
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Asia/Ho_Chi_Minh',
  });
}

const PLACE_TYPE_OPTIONS: Array<{ value: PlaceType; label: string }> = [
  { value: 'HOME', label: 'Nhà riêng' },
  { value: 'PARK', label: 'Công viên' },
  { value: 'MARKET', label: 'Chợ / Siêu thị' },
  { value: 'HOSPITAL', label: 'Bệnh viện' },
  { value: 'PHARMACY', label: 'Hiệu thuốc' },
  { value: 'RELATIVE_HOME', label: 'Nhà người thân' },
  { value: 'CUSTOM', label: 'Địa điểm khác' },
];

const PLACE_TYPE_LABEL: Record<PlaceType, string> = {
  HOME: 'Nhà riêng',
  PARK: 'Công viên',
  MARKET: 'Chợ / Siêu thị',
  HOSPITAL: 'Bệnh viện',
  PHARMACY: 'Hiệu thuốc',
  RELATIVE_HOME: 'Nhà người thân',
  CUSTOM: 'Địa điểm quen thuộc',
  UNKNOWN: 'Địa điểm chưa đặt tên',
};

function getActivityVisual(type: ActivityType): {
  label: string;
  badgeClass: string;
  dotClass: string;
  Icon: React.FC<{ className?: string }>;
} {
  switch (type) {
    case 'WALKING':
      return {
        label: 'Đang đi bộ',
        badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
        dotClass: 'bg-emerald-500',
        Icon: Footprints,
      };
    case 'FAST_MOVING':
      return {
        label: 'Đang di chuyển nhanh',
        badgeClass: 'bg-blue-50 text-blue-700 border-blue-200',
        dotClass: 'bg-blue-500',
        Icon: Car,
      };
    case 'STATIONARY':
      return {
        label: 'Đang dừng nghỉ',
        badgeClass: 'bg-slate-100 text-slate-700 border-slate-200',
        dotClass: 'bg-slate-500',
        Icon: Home,
      };
    case 'SIGNAL_LOST':
      return {
        label: 'Mất tín hiệu GPS',
        badgeClass: 'bg-rose-50 text-rose-700 border-rose-200',
        dotClass: 'bg-rose-500',
        Icon: WifiOff,
      };
    default:
      return {
        label: 'Chưa đủ dữ liệu',
        badgeClass: 'bg-amber-50 text-amber-700 border-amber-200',
        dotClass: 'bg-amber-500',
        Icon: HelpCircle,
      };
  }
}

export const ActivityPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab: 'today' | 'routine' = searchParams.get('tab') === 'routine' ? 'routine' : 'today';
  const [activeTab, setActiveTabState] = useState<'today' | 'routine'>(initialTab);

  useEffect(() => {
    const t = searchParams.get('tab');
    if (t === 'routine' || t === 'today') {
      setActiveTabState(t);
    }
  }, [searchParams]);

  const setActiveTab = (tab: 'today' | 'routine') => {
    setActiveTabState(tab);
    const next = new URLSearchParams(searchParams);
    if (tab === 'today') next.delete('tab');
    else next.set('tab', tab);
    setSearchParams(next, { replace: true });
  };

  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [selectedDate, setSelectedDate] = useState<string>(getVietnamDateString(0));
  const [dedupElderly, setDedupElderly] = useState<boolean>(false);

  const [currentActivity, setCurrentActivity] = useState<CurrentActivityResponse | null>(null);
  const [daily, setDaily] = useState<DailyActivitySummaryResponse | null>(null);
  const [weekly, setWeekly] = useState<WeeklyActivitySummaryResponse | null>(null);
  const [savedPlaces, setSavedPlaces] = useState<SavedPlaceItem[]>([]);
  const [deviceGeofences, setDeviceGeofences] = useState<GeofenceZone[]>([]);
  const [showGeofences, setShowGeofences] = useState<boolean>(true);
  const [routineOverview, setRoutineOverview] = useState<RoutineOverviewResponse | null>(null);
  const [recomputingRoutine, setRecomputingRoutine] = useState<boolean>(false);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [selectedAnomalyId, setSelectedAnomalyId] = useState<string | null>(null);
  const mapSectionRef = useRef<HTMLElement | null>(null);
  const canManage = Boolean(user && (user.role === 'caregiver' || user.role === 'admin'));
  const [dayLocations, setDayLocations] = useState<LocationRecord[]>([]);
  const [liveLocation, setLiveLocation] = useState<LocationRecord | null>(null);
  const [liveAlertBanner, setLiveAlertBanner] = useState<{
    title: string;
    message: string;
    latitude?: number | null;
    longitude?: number | null;
  } | null>(null);
  const [wsState, setWsState] = useState<WsConnectionState>('disconnected');
  const [daySegments, setDaySegments] = useState<string[][]>([]);
  const [dayGaps, setDayGaps] = useState<HistoryGapItem[]>([]);
  const [matchedPolylines, setMatchedPolylines] = useState<[number, number][][]>([]);
  const [matchedConfidence, setMatchedConfidence] = useState<number | null>(null);
  const [matchedDistanceM, setMatchedDistanceM] = useState<number | null>(null);
  const [matchedStatus, setMatchedStatus] = useState<string | null>(null);
  const [showMapMatched, setShowMapMatched] = useState<boolean>(true);
  const [mapMatchingLoading, setMapMatchingLoading] = useState<boolean>(false);
  const [routeMode, setRouteMode] = useState<'current_trip' | 'full_day' | 'hidden'>('current_trip');
  const [mapExpanded, setMapExpanded] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(false);
  const [focusCenter, setFocusCenter] = useState<[number, number] | null>(null);
  const lastDailyRefreshRef = useRef<number>(0);

  // Stay point inline rename state
  const [editingStayId, setEditingStayId] = useState<string | null>(null);
  const [editName, setEditName] = useState<string>('');
  const [editType, setEditType] = useState<PlaceType>('CUSTOM');
  const [editSaveFamiliar, setEditSaveFamiliar] = useState<boolean>(true);
  const [savingStay, setSavingStay] = useState<boolean>(false);

  const selectedDevice = useMemo(
    () => devices.find((d) => d.id === selectedDeviceId) || null,
    [devices, selectedDeviceId]
  );

  // Load devices on mount
  useEffect(() => {
    let active = true;
    api
      .listDevices()
      .then((list) => {
        if (!active) return;
        setDevices(list);
        if (list.length > 0) {
          // Prefer currently ONLINE device (real ONLINE first, then simulated ONLINE, then real, then first)
          const preferred =
            list.find((d) => !d.is_simulated && d.status?.connection_status === 'ONLINE') ||
            list.find((d) => d.status?.connection_status === 'ONLINE') ||
            list.find((d) => !d.is_simulated) ||
            list[0];
          setSelectedDeviceId(preferred.id);
        }
      })
      .catch((err) => addToast('error', err?.message || 'Không thể tải danh sách thiết bị.'));
    return () => {
      active = false;
    };
  }, [addToast]);

  const loadAll = useCallback(async () => {
    if (!selectedDeviceId) return;
    setLoading(true);
    try {
      const fromIso = `${selectedDate}T00:00:00+07:00`;
      const toIso = `${selectedDate}T23:59:59+07:00`;
      const [curRes, dailyRes, weeklyRes, placesRes, geofencesRes, histRes, routineRes] = await Promise.all([
        api.getCurrentActivity(selectedDeviceId),
        api.getDailyActivity(selectedDeviceId, {
          date: selectedDate,
          deduplicate_elderly: dedupElderly,
        }),
        api.getWeeklyActivity(selectedDeviceId, { end_date: selectedDate }),
        api.listSavedPlaces(selectedDeviceId),
        api.listGeofences(selectedDeviceId).catch(() => [] as GeofenceZone[]),
        api
          .getHistory(selectedDeviceId, { from: fromIso, to: toIso, mode: 'filtered', page_size: 500 })
          .catch(() => ({
            items: [] as LocationRecord[],
            segments: [] as string[][],
            gaps: [] as HistoryGapItem[],
            total: 0,
          })),
        api.getRoutineOverview(selectedDeviceId, false).catch(() => null),
      ]);
      let finalHist = histRes;
      if (histRes && typeof (histRes as any).total === 'number' && (histRes as any).total > (histRes.items?.length || 0)) {
        const lastPage = Math.max(1, Math.ceil((histRes as any).total / 500));
        const latestPageRes = await api
          .getHistory(selectedDeviceId, { from: fromIso, to: toIso, mode: 'filtered', page: lastPage, page_size: 500 })
          .catch(() => null);
        if (latestPageRes && latestPageRes.items?.length) {
          finalHist = latestPageRes;
        }
      }
      setCurrentActivity(curRes);
      setDaily(dailyRes);
      setWeekly(weeklyRes);
      setSavedPlaces(placesRes);
      setDeviceGeofences(geofencesRes.filter((g) => g.device_id === selectedDeviceId));
      setRoutineOverview(routineRes);
      setDayLocations(finalHist.items || []);
      setDaySegments(finalHist.segments || []);
      setDayGaps(finalHist.gaps || []);

      // Automatically compute OSM road-snapped route (HMM Map Matching) so the trajectory aligns cleanly with roads
      if ((histRes.items || []).length >= 2) {
        setMapMatchingLoading(true);
        api
          .compareAnalysis({
            device_id: selectedDeviceId,
            from: fromIso,
            to: toIso,
            algorithms: ['kalman_adaptive_drift_map_matching'],
          })
          .then((mmRes) => {
            const mm = mmRes.results['kalman_adaptive_drift_map_matching'];
            if (mm && mm.matched_route_polylines && mm.matched_route_polylines.length > 0) {
              setMatchedPolylines(mm.matched_route_polylines);
              setMatchedConfidence(mm.metrics.map_match_confidence ?? null);
              setMatchedDistanceM(mm.metrics.matched_route_distance_m ?? null);
              setMatchedStatus(mm.metrics.map_match_status ?? null);
              setShowMapMatched(true);
            } else {
              setMatchedPolylines([]);
              setMatchedStatus(mm?.metrics.map_match_status ?? null);
            }
          })
          .catch(() => {
            setMatchedPolylines([]);
          })
          .finally(() => setMapMatchingLoading(false));
      } else {
        setMatchedPolylines([]);
        setMatchedConfidence(null);
        setMatchedDistanceM(null);
        setMatchedStatus(null);
      }
      setLiveLocation(null);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể tải dữ liệu hoạt động.');
    } finally {
      setLoading(false);
    }
  }, [selectedDeviceId, selectedDate, dedupElderly, addToast]);

  useEffect(() => {
    setDeviceGeofences([]);
    loadAll();
  }, [loadAll]);

  // Live WebSocket subscription so map marker & activity status follow real/simulated GPS in real time
  useEffect(() => {
    if (!user || !selectedDeviceId) return;
    const isViewingToday = selectedDate === getVietnamDateString(0);
    const client = new GpsWebSocketClient({
      deviceId: selectedDeviceId,
      onStateChange: setWsState,
      onResyncNeeded: () => {
        void loadAll();
      },
      onEvent: (ev: WsEventEnvelope) => {
        if (ev.event_type === 'LOCATION_UPDATED' && ev.payload.location) {
          const loc = ev.payload.location as unknown as LocationRecord;
          setLiveLocation(loc);
          if (isViewingToday) {
            setDayLocations((prev) => {
              if (prev.length > 0 && prev[prev.length - 1].event_id === loc.event_id) return prev;
              return [...prev.slice(-499), loc];
            });
            // Throttle daily & current activity refresh to at most once every 3 seconds
            const now = Date.now();
            if (now - lastDailyRefreshRef.current >= 3000) {
              lastDailyRefreshRef.current = now;
              void api.getCurrentActivity(selectedDeviceId).then(setCurrentActivity).catch(() => {});
              void api
                .getDailyActivity(selectedDeviceId, {
                  date: selectedDate,
                  deduplicate_elderly: dedupElderly,
                })
                .then(setDaily)
                .catch(() => {});
            }
          }
        } else if (ev.event_type === 'ACTIVITY_UPDATED' && ev.payload.activity) {
          setCurrentActivity(ev.payload.activity as unknown as CurrentActivityResponse);
        } else if (ev.event_type === 'ALERT_CREATED' && ev.payload.alert) {
          const al = ev.payload.alert as Record<string, any>;
          setLiveAlertBanner({
            title: String(al.title || 'Cảnh báo bất thường mới'),
            message: String(al.message || ''),
            latitude: typeof al.latitude === 'number' ? al.latitude : null,
            longitude: typeof al.longitude === 'number' ? al.longitude : null,
          });
          void api.getRoutineOverview(selectedDeviceId, false).then(setRoutineOverview).catch(() => {});
        }
      },
    });
    void client.connect();
    return () => {
      client.disconnect();
    };
  }, [user, selectedDeviceId, selectedDate, dedupElderly, loadAll]);

  // Convert Stay Points to unified map overlays so they render cleanly on MapLibre 2D/3D
  const stayPointMapZones: GeofenceZone[] = useMemo(() => {
    if (!daily?.stay_points?.length) return [];
    return daily.stay_points.map((sp) => ({
      id: `stay-${sp.id}`,
      device_id: sp.device_id,
      device_name: selectedDevice?.device_name || null,
      elderly_id: sp.elderly_id,
      name: `${sp.location_name} (${formatDurationVi(sp.observed_duration_sec)})`,
      description: null,
      category:
        sp.location_type === 'HOME'
          ? 'HOME'
          : sp.location_type === 'HOSPITAL' || sp.location_type === 'PHARMACY'
          ? 'HOSPITAL'
          : sp.location_type === 'PARK'
          ? 'PARK'
          : sp.location_type === 'RELATIVE_HOME'
          ? 'FAMILY'
          : 'CUSTOM',
      center_latitude: sp.latitude,
      center_longitude: sp.longitude,
      radius_m: sp.radius_m,
      area_m2: Math.PI * sp.radius_m * sp.radius_m,
      alert_on_enter: false,
      alert_on_exit: false,
      is_active: true,
      is_primary_home: sp.location_type === 'HOME',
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
      created_at: sp.arrival_time,
      updated_at: sp.departure_time || sp.arrival_time,
      state: null,
    }));
  }, [daily, selectedDevice]);

  const activeGeofences = useMemo(
    () => deviceGeofences.filter((g) => g.is_active),
    [deviceGeofences]
  );

  const primaryHomeZone = useMemo(
    () => activeGeofences.find((g) => g.is_primary_home) || activeGeofences.find((g) => g.category === 'HOME') || null,
    [activeGeofences]
  );

  const combinedMapZones = useMemo<GeofenceZone[]>(
    () => (showGeofences ? activeGeofences : []),
    [showGeofences, activeGeofences]
  );

  // Extract ONLY the current/latest continuous trip trail (never mixes old test runs, never breaks inside the same session_id)
  const currentTripTrail = useMemo(() => {
    const combined = [...dayLocations];
    if (
      liveLocation &&
      selectedDate === getVietnamDateString(0) &&
      !combined.some((p) => p.event_id === liveLocation.event_id)
    ) {
      combined.push(liveLocation);
    }
    if (combined.length === 0) {
      return {
        items: [] as LocationRecord[],
        segments: [] as string[][],
        distanceM: 0,
        straightLineM: 0,
        durationSec: 0,
        avgSpeedKmh: 0,
      };
    }
    const sorted = combined.sort(
      (a, b) => new Date(a.recorded_at).getTime() - new Date(b.recorded_at).getTime()
    );
    const last = sorted[sorted.length - 1];
    let trip: LocationRecord[];

    if (last.session_id) {
      // Keep ALL points belonging to the active session_id (never broken by tab-throttling or stationary pauses)
      trip = sorted.filter((p) => p.session_id === last.session_id && !p.is_outlier);
      if (trip.length === 0) trip = [last];
    } else {
      trip = [last];
      for (let i = sorted.length - 2; i >= 0; i--) {
        const prev = sorted[i];
        const next = trip[trip.length - 1];
        if (prev.session_id) break;
        const dtSec = (new Date(next.recorded_at).getTime() - new Date(prev.recorded_at).getTime()) / 1000;
        if (dtSec > 300 || dtSec < 0) break;
        const dLat = (next.latitude - prev.latitude) * 111320;
        const dLon = (next.longitude - prev.longitude) * 111320 * Math.cos((next.latitude * Math.PI) / 180);
        const jumpM = Math.hypot(dLat, dLon);
        if (jumpM > 500) break;
        trip.push(prev);
      }
      trip.reverse();
    }

    const haversineM = (lat1: number, lon1: number, lat2: number, lon2: number) => {
      const R = 6371000;
      const toRad = (d: number) => (d * Math.PI) / 180;
      const dLat = toRad(lat2 - lat1);
      const dLon = toRad(lon2 - lon1);
      const a =
        Math.sin(dLat / 2) * Math.sin(dLat / 2) +
        Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
      return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    };

    let distanceM = 0;
    for (let i = 1; i < trip.length; i++) {
      const seg = haversineM(trip[i - 1].latitude, trip[i - 1].longitude, trip[i].latitude, trip[i].longitude);
      if (seg <= 500) distanceM += seg;
    }
    const first = trip[0];
    const end = trip[trip.length - 1];
    const straightLineM =
      trip.length >= 2 ? haversineM(first.latitude, first.longitude, end.latitude, end.longitude) : 0;
    const durationSec = Math.max(
      0,
      (new Date(end.recorded_at).getTime() - new Date(first.recorded_at).getTime()) / 1000
    );
    const avgSpeedKmh = durationSec > 0 ? (distanceM / durationSec) * 3.6 : 0;

    return {
      items: trip,
      segments: trip.length >= 2 ? [trip.map((p) => p.event_id)] : [],
      distanceM,
      straightLineM,
      durationSec,
      avgSpeedKmh,
    };
  }, [dayLocations, liveLocation, selectedDate]);

  const mapHistoryRecords =
    routeMode === 'current_trip'
      ? currentTripTrail.items
      : routeMode === 'full_day'
      ? dayLocations
      : [];

  const mapSegments =
    routeMode === 'current_trip'
      ? currentTripTrail.segments
      : routeMode === 'full_day'
      ? daySegments
      : [];

  const mapGaps = routeMode === 'full_day' ? dayGaps : [];

  const latestMapLocation: LocationRecord | null = useMemo(() => {
    if (liveLocation && selectedDate === getVietnamDateString(0)) return liveLocation;
    if (dayLocations.length > 0) return dayLocations[dayLocations.length - 1];
    if (currentActivity?.latitude != null && currentActivity?.longitude != null) {
      return {
        id: 'current-activity-loc',
        schema_version: 1,
        event_id: 'current-activity-loc',
        device_id: currentActivity.device_id,
        session_id: null,
        source: selectedDevice?.is_simulated ? 'simulated' : 'browser_real',
        is_simulated: selectedDevice?.is_simulated || false,
        latitude: currentActivity.latitude,
        longitude: currentActivity.longitude,
        accuracy_m: 15,
        altitude_m: null,
        speed_mps: currentActivity.speed_kmh != null ? currentActivity.speed_kmh / 3.6 : null,
        heading_deg: null,
        recorded_at: currentActivity.last_recorded_at || new Date().toISOString(),
        received_at: currentActivity.last_recorded_at || new Date().toISOString(),
        quality_status: 'GOOD',
        is_outlier: false,
        rejection_reason: null,
      };
    }
    return null;
  }, [dayLocations, currentActivity, selectedDevice]);

  const startEditStay = (sp: StayPointItem) => {
    setEditingStayId(sp.id);
    setEditName(sp.location_name === 'Địa điểm chưa đặt tên' ? '' : sp.location_name);
    setEditType(sp.location_type === 'UNKNOWN' ? 'CUSTOM' : sp.location_type);
    setEditSaveFamiliar(true);
  };

  const handleSaveStay = async (stayId: string) => {
    const trimmed = editName.trim();
    if (!trimmed) {
      addToast('error', 'Vui lòng nhập tên địa điểm.');
      return;
    }
    setSavingStay(true);
    try {
      await api.updateStayPoint(stayId, {
        location_name: trimmed,
        location_type: editType,
        save_as_familiar_place: editSaveFamiliar,
        place_radius_m: 50,
      });
      addToast(
        'success',
        editSaveFamiliar
          ? 'Đã đặt tên điểm dừng và lưu làm địa điểm quen thuộc.'
          : 'Đã cập nhật tên điểm dừng.'
      );
      setEditingStayId(null);
      await loadAll();
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể lưu tên địa điểm.');
    } finally {
      setSavingStay(false);
    }
  };

  const handleDeleteSavedPlace = async (place: SavedPlaceItem) => {
    if (!window.confirm(`Xóa địa điểm quen thuộc "${place.name}"?`)) return;
    try {
      await api.deleteSavedPlace(place.id);
      addToast('success', `Đã xóa địa điểm "${place.name}".`);
      await loadAll();
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể xóa địa điểm.');
    }
  };

  // Distribution totals
  const motionTotalSec = useMemo(() => {
    if (!daily) return 0;
    const m = daily.motion_distribution;
    return m.walking_sec + m.fast_moving_sec + m.stationary_sec + m.unknown_sec + m.signal_lost_sec;
  }, [daily]);

  const locationTotalSec = useMemo(() => {
    if (!daily) return 0;
    const l = daily.location_distribution;
    return l.at_home_sec + l.outside_home_sec + l.unknown_sec;
  }, [daily]);

  const pct = (part: number, total: number) =>
    total > 0 ? Math.max(0, Math.min(100, Math.round((part / total) * 100))) : 0;

  const reloadRoutineOverview = useCallback(async () => {
    if (!selectedDeviceId) return;
    const ov = await api.getRoutineOverview(selectedDeviceId, false).catch(() => null);
    if (ov) setRoutineOverview(ov);
  }, [selectedDeviceId]);

  const handleRecomputeRoutine = async () => {
    if (!selectedDeviceId) return;
    setRecomputingRoutine(true);
    try {
      await api.recomputeRoutine(selectedDeviceId, 30);
      await reloadRoutineOverview();
      addToast('success', 'Đã cập nhật lại hồ sơ thói quen, địa điểm và tuyến đường.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể học lại hồ sơ thói quen.');
    } finally {
      setRecomputingRoutine(false);
    }
  };

  // Overlay ONLY a specifically clicked familiar route from Tab 2 (keeps map clean by default)
  const sharedOverlayPolylines = useMemo<[number, number][][]>(() => {
    const out: [number, number][][] = [];
    if (routineOverview && selectedRouteId) {
      const sel = routineOverview.familiar_routes.find(
        (r) => r.id === selectedRouteId && r.polyline.length >= 2
      );
      if (sel) out.push(sel.polyline);
    }
    if (routineOverview && selectedAnomalyId) {
      const anom = routineOverview.recent_anomalies.find((a) => a.id === selectedAnomalyId);
      const dp = (anom?.signals as Record<string, unknown> | undefined)?.deviation_polyline;
      if (Array.isArray(dp) && dp.length >= 2) {
        out.push(dp as [number, number][]);
      }
    }
    return out;
  }, [routineOverview, selectedRouteId, selectedAnomalyId]);

  const curVis = getActivityVisual(currentActivity?.activity_type || 'UNKNOWN');
  const CurIcon = curVis.Icon;

  const maxWeeklyWalking = useMemo(() => {
    if (!weekly?.days?.length) return 30;
    return Math.max(15, ...weekly.days.map((d) => d.walking_min));
  }, [weekly]);

  return (
    <div className="max-w-7xl mx-auto space-y-6 pb-20 lg:pb-8">
      {/* Header & Filters */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2.5">
            <Activity className="h-6 w-6 text-blue-600" />
            Bản đồ & Thói quen
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Theo dõi vị trí trực tiếp, lộ trình đã đi, hoạt động hằng ngày, địa điểm quen thuộc và phát hiện bất thường.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            aria-label="Chọn thiết bị"
            className="h-10 rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-800 shadow-sm focus:border-blue-500 focus:outline-none"
          >
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-sm">
            <button
              type="button"
              onClick={() => setSelectedDate(getVietnamDateString(0))}
              className={`px-2.5 py-1 rounded-lg text-xs font-medium transition ${
                selectedDate === getVietnamDateString(0)
                  ? 'bg-blue-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              Hôm nay
            </button>
            <button
              type="button"
              onClick={() => setSelectedDate(getVietnamDateString(-1))}
              className={`px-2.5 py-1 rounded-lg text-xs font-medium transition ${
                selectedDate === getVietnamDateString(-1)
                  ? 'bg-blue-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              Hôm qua
            </button>
          </div>

          <div className="relative">
            <Calendar className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value)}
              aria-label="Chọn ngày xem hoạt động"
              className="h-10 rounded-xl border border-slate-200 bg-white pl-9 pr-3 text-sm text-slate-800 shadow-sm focus:border-blue-500 focus:outline-none"
            />
          </div>

          <button
            type="button"
            onClick={loadAll}
            disabled={loading}
            className="h-10 px-3.5 rounded-xl bg-white border border-slate-200 text-sm font-medium text-slate-700 hover:bg-slate-50 shadow-sm inline-flex items-center gap-1.5"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin text-blue-600' : ''}`} />
            Làm mới
          </button>

          {(() => {
            const isGpsLive =
              wsState === 'connected' &&
              Boolean(currentActivity?.last_recorded_at) &&
              !currentActivity?.is_signal_lost &&
              currentActivity?.activity_type !== 'SIGNAL_LOST';
            const isGpsLost =
              wsState === 'connected' &&
              (Boolean(currentActivity?.is_signal_lost) || currentActivity?.activity_type === 'SIGNAL_LOST');
            const badgeCls =
              wsState !== 'connected'
                ? 'bg-slate-100 text-slate-500 border-slate-200'
                : isGpsLive
                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                : isGpsLost
                ? 'bg-rose-50 text-rose-700 border-rose-200'
                : 'bg-slate-100 text-slate-600 border-slate-200';
            const badgeText =
              wsState !== 'connected'
                ? 'Mất kết nối máy chủ'
                : isGpsLive
                ? 'GPS đang cập nhật'
                : isGpsLost
                ? 'GPS ngừng cập nhật'
                : 'Chưa có dữ liệu GPS';
            return (
              <span className={`h-10 px-3 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 ${badgeCls}`}>
                {isGpsLive ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
                {badgeText}
              </span>
            );
          })()}
        </div>
      </div>

      {/* Multi-device dedup notice if elderly_id exists */}
      {selectedDevice?.external_device_id && (
        <div className="flex items-center justify-between gap-3 rounded-xl bg-blue-50/70 border border-blue-100 px-4 py-2.5 text-xs text-blue-800">
          <span>
            Thiết bị thuộc hồ sơ <strong>{selectedDevice.external_device_id}</strong>. Bật gộp nhiều thiết bị để
            tránh cộng trùng thời gian và quãng đường nếu người thân mang nhiều máy cùng lúc.
          </span>
          <label className="inline-flex items-center gap-2 font-medium cursor-pointer shrink-0">
            <input
              type="checkbox"
              checked={dedupElderly}
              onChange={(e) => setDedupElderly(e.target.checked)}
              className="rounded border-blue-300 text-blue-600 focus:ring-blue-500"
            />
            Gộp theo người cao tuổi
          </label>
        </div>
      )}

      {/* Realtime Alert Banner from WebSocket (e.g., sudden detour / long stay / late return) */}
      {liveAlertBanner && (
        <div className="rounded-2xl bg-rose-50 border border-rose-200 px-4 py-3 flex flex-wrap items-center justify-between gap-3 shadow-sm">
          <div className="flex items-start gap-2.5 min-w-0">
            <AlertTriangle className="h-5 w-5 text-rose-600 shrink-0 mt-0.5" />
            <div className="min-w-0">
              <div className="text-sm font-bold text-rose-900">{liveAlertBanner.title}</div>
              {liveAlertBanner.message && (
                <div className="text-xs text-rose-700 mt-0.5">{liveAlertBanner.message}</div>
              )}
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {liveAlertBanner.latitude != null && liveAlertBanner.longitude != null && (
              <button
                type="button"
                onClick={() => setFocusCenter([liveAlertBanner.latitude!, liveAlertBanner.longitude!])}
                className="px-2.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold"
              >
                Xem vị trí
              </button>
            )}
            <Link
              to="/alerts"
              className="px-2.5 py-1.5 rounded-lg bg-white border border-rose-200 text-rose-700 hover:bg-rose-100 text-xs font-semibold"
            >
              Mở Cảnh báo
            </Link>
            <button
              type="button"
              onClick={() => setLiveAlertBanner(null)}
              className="p-1 rounded-lg text-rose-500 hover:bg-rose-100"
              aria-label="Đóng cảnh báo"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Unified 2-Tab Switcher (1 Shared Map + Today / Routine Views) */}
      <div
        role="tablist"
        aria-label="Chuyển đổi mục Bản đồ và Thói quen"
        className="inline-flex flex-wrap items-center gap-1 rounded-2xl bg-white border border-slate-200/90 p-1.5 shadow-sm"
      >
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'today'}
          onClick={() => setActiveTab('today')}
          className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold transition ${
            activeTab === 'today'
              ? 'bg-slate-900 text-white shadow-xs'
              : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
          }`}
        >
          <Activity className="h-3.5 w-3.5" />
          Hoạt động hôm nay
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'routine'}
          onClick={() => setActiveTab('routine')}
          className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold transition ${
            activeTab === 'routine'
              ? 'bg-slate-900 text-white shadow-xs'
              : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
          }`}
        >
          <CalendarClock className="h-3.5 w-3.5" />
          Thói quen & Địa điểm
          {(routineOverview?.familiar_places.length || 0) > 0 && (
            <span
              className={`px-1.5 py-0.5 rounded-full text-[10px] font-semibold ${
                activeTab === 'routine' ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-700'
              }`}
            >
              {routineOverview?.familiar_places.length}
            </span>
          )}
        </button>
      </div>

      {/* 1. Current Activity Overview Card (Today Tab) */}
      {activeTab === 'today' && (
        <>
      <section className="rounded-2xl bg-white border border-slate-200/80 shadow-sm p-5">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div className="flex items-start gap-4">
            <div
              className={`h-12 w-12 rounded-2xl border flex items-center justify-center shrink-0 ${curVis.badgeClass}`}
            >
              <CurIcon className="h-6 w-6" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold uppercase tracking-wide text-slate-400">
                  Trạng thái hiện tại
                </span>
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${curVis.badgeClass}`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${curVis.dotClass}`} />
                  {currentActivity?.activity_label_vi || curVis.label}
                </span>
                {selectedDevice?.is_simulated && (
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-50 text-amber-700 border border-amber-200">
                    Dữ liệu mô phỏng
                  </span>
                )}
              </div>

              <div className="mt-1.5 text-base font-semibold text-slate-900">
                {currentActivity?.location_label || 'Chưa xác định vị trí'}
                {currentActivity?.geofence_status_label && (
                  <span className="ml-2 text-xs font-normal text-slate-500">
                    · {currentActivity.geofence_status_label}
                  </span>
                )}
              </div>

              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                {primaryHomeZone ? (
                  <button
                    type="button"
                    onClick={() => setFocusCenter([primaryHomeZone.center_latitude, primaryHomeZone.center_longitude])}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-50 text-slate-700 border border-slate-200 font-medium hover:bg-slate-100 transition"
                  >
                    <Home className="h-3.5 w-3.5 text-slate-500" />
                    Nhà riêng: <strong>{primaryHomeZone.name}</strong> ({primaryHomeZone.radius_m} m)
                  </button>
                ) : (
                  <Link
                    to={selectedDeviceId ? `/geofences?device_id=${selectedDeviceId}` : '/geofences'}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 text-slate-600 hover:bg-slate-200 font-medium transition"
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Chưa có vùng Nhà riêng · Thiết lập ngay
                  </Link>
                )}
                {activeGeofences.length > 0 && (
                  <Link
                    to={selectedDeviceId ? `/geofences?device_id=${selectedDeviceId}` : '/geofences'}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-50 text-slate-700 border border-slate-200 font-medium hover:bg-slate-100 transition"
                  >
                    <ShieldCheck className="h-3.5 w-3.5 text-slate-500" />
                    {activeGeofences.length} vùng an toàn đang bật
                  </Link>
                )}
              </div>

              {currentActivity?.is_signal_lost && (
                <p className="mt-1.5 text-xs text-rose-700 bg-rose-50 border border-rose-100 rounded-lg px-2.5 py-1.5">
                  Thiết bị tạm mất tín hiệu GPS. Trạng thái ghi nhận gần nhất:{' '}
                  <strong>
                    {getActivityVisual(currentActivity.last_known_activity || 'UNKNOWN').label}
                  </strong>{' '}
                  lúc <strong>{formatClockVn(currentActivity.last_recorded_at)}</strong>. Hệ thống không tự
                  suy đoán người thân đang ở nhà hay đứng yên khi mất tín hiệu.
                </p>
              )}
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3 sm:gap-5 border-t md:border-t-0 pt-3 md:pt-0 border-slate-100">
            <div>
              <div className="text-[11px] text-slate-400">Tốc độ</div>
              <div className="text-sm font-bold text-slate-900 mt-0.5">
                {currentActivity?.speed_kmh != null ? `${currentActivity.speed_kmh.toFixed(1)} km/h` : '—'}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-400">Thời lượng phiên</div>
              <div className="text-sm font-bold text-slate-900 mt-0.5">
                {currentActivity ? formatDurationVi(currentActivity.duration_sec) : '—'}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-400">Cập nhật lúc</div>
              <div className="text-sm font-bold text-slate-900 mt-0.5">
                {formatClockVn(currentActivity?.last_recorded_at)}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 2. Daily 6-KPI Executive Summary (never shows 0 for unknown/no-data) */}
      <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Trạng thái gần nhất</div>
          <div className="text-base font-bold text-slate-900 mt-1 truncate">
            {currentActivity?.activity_label_vi || 'Chưa xác định'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5 truncate">
            {daily?.has_data ? `Rời nhà ${daily.home_exits_count} lần` : 'Chưa có dữ liệu'}
          </div>
        </div>

        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Tổng quãng đường</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {daily?.has_data ? formatDistance(daily.total_distance_m) : '—'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">Ngày {selectedDate}</div>
        </div>

        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Thời gian di chuyển</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {daily?.has_data
              ? formatDurationVi(
                  daily.motion_distribution.walking_sec + daily.motion_distribution.fast_moving_sec
                )
              : '—'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            {daily?.has_data
              ? `Đi bộ ${formatDurationVi(daily.motion_distribution.walking_sec)}`
              : 'Chưa có dữ liệu'}
          </div>
        </div>

        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Thời gian đứng yên</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {daily?.has_data ? formatDurationVi(daily.motion_distribution.stationary_sec) : '—'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">Không tính lúc mất GPS</div>
        </div>

        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Điểm dừng chân</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {daily?.has_data ? `${daily.stay_points_count} điểm` : '—'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5 truncate">
            {daily?.longest_stay
              ? `${daily.longest_stay.location_name} (${formatDurationVi(
                  daily.longest_stay.observed_duration_sec
                )})`
              : 'Dừng >= 3 phút'}
          </div>
        </div>

        <div className="rounded-2xl bg-white border border-slate-200/80 p-3.5 shadow-sm">
          <div className="text-[11px] font-medium text-slate-500">Cập nhật GPS cuối</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {currentActivity?.last_recorded_at ? formatClockVn(currentActivity.last_recorded_at) : '—'}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            {daily?.has_data ? `Độ tin cậy ${Math.round(daily.reliable_tracking_ratio * 100)}%` : 'Chưa có tín hiệu'}
          </div>
        </div>
      </section>

      {/* Motion Distribution vs Location Distribution */}
      {daily && (
        <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Motion Distribution */}
          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">Phân bố chuyển động trong ngày</h2>
              <span className="text-xs text-slate-400">
                Tổng quan sát: {formatDurationVi(motionTotalSec)}
              </span>
            </div>
            <div className="h-3.5 w-full rounded-full bg-slate-100 overflow-hidden flex">
              <div
                style={{ width: `${pct(daily.motion_distribution.walking_sec, motionTotalSec)}%` }}
                className="bg-emerald-500"
                title="Đi bộ"
              />
              <div
                style={{ width: `${pct(daily.motion_distribution.fast_moving_sec, motionTotalSec)}%` }}
                className="bg-blue-500"
                title="Di chuyển nhanh"
              />
              <div
                style={{ width: `${pct(daily.motion_distribution.stationary_sec, motionTotalSec)}%` }}
                className="bg-slate-400"
                title="Dừng nghỉ"
              />
              <div
                style={{ width: `${pct(daily.motion_distribution.unknown_sec, motionTotalSec)}%` }}
                className="bg-amber-400"
                title="Chưa đủ dữ liệu"
              />
              <div
                style={{ width: `${pct(daily.motion_distribution.signal_lost_sec, motionTotalSec)}%` }}
                className="bg-rose-400"
                title="Mất tín hiệu"
              />
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-emerald-500 shrink-0" />
                <span className="text-slate-600">Đi bộ:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.motion_distribution.walking_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-blue-500 shrink-0" />
                <span className="text-slate-600">Di chuyển nhanh:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.motion_distribution.fast_moving_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-slate-400 shrink-0" />
                <span className="text-slate-600">Dừng nghỉ:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.motion_distribution.stationary_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-amber-400 shrink-0" />
                <span className="text-slate-600">Chưa rõ:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.motion_distribution.unknown_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-rose-400 shrink-0" />
                <span className="text-slate-600">Mất tín hiệu:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.motion_distribution.signal_lost_sec)}
                </strong>
              </div>
            </div>
          </div>

          {/* Location Distribution */}
          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">Phân bố vị trí (Ở nhà / Ngoài nhà)</h2>
              <span className="text-xs text-slate-400">Độc lập với trạng thái di chuyển</span>
            </div>
            <div className="h-3.5 w-full rounded-full bg-slate-100 overflow-hidden flex">
              <div
                style={{ width: `${pct(daily.location_distribution.at_home_sec, locationTotalSec)}%` }}
                className="bg-teal-500"
                title="Ở nhà"
              />
              <div
                style={{ width: `${pct(daily.location_distribution.outside_home_sec, locationTotalSec)}%` }}
                className="bg-indigo-500"
                title="Ngoài nhà"
              />
              <div
                style={{ width: `${pct(daily.location_distribution.unknown_sec, locationTotalSec)}%` }}
                className="bg-slate-300"
                title="Chưa xác định"
              />
            </div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-teal-500 shrink-0" />
                <span className="text-slate-600">Ở nhà:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.location_distribution.at_home_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-indigo-500 shrink-0" />
                <span className="text-slate-600">Ngoài nhà:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.location_distribution.outside_home_sec)}
                </strong>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-slate-300 shrink-0" />
                <span className="text-slate-600">Chưa rõ:</span>
                <strong className="text-slate-900">
                  {formatDurationVi(daily.location_distribution.unknown_sec)}
                </strong>
              </div>
            </div>
          </div>
        </section>
      )}
        </>
      )}

      {/* 3. Main Workspace: Shared Unified 2D/3D Map (+ Activity Timeline on Today tab) */}
      <section ref={mapSectionRef} className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div
          className={`${
            activeTab !== 'today' || mapExpanded ? 'lg:col-span-12' : 'lg:col-span-7'
          } rounded-2xl bg-white border border-slate-200/80 shadow-sm overflow-hidden flex flex-col`}
        >
          <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Navigation className="h-4 w-4 text-blue-600" />
              <span className="text-sm font-bold text-slate-900">
                Bản đồ trực tiếp, Vùng an toàn & Lộ trình ({selectedDate})
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setShowGeofences((v) => !v)}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                  showGeofences
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                Vùng an toàn ({activeGeofences.length})
              </button>
              <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px] font-medium">
                <button
                  type="button"
                  onClick={() => setRouteMode('current_trip')}
                  className={`px-2 py-1 rounded-md transition ${
                    routeMode === 'current_trip'
                      ? 'bg-slate-900 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Đường đã đi
                </button>
                <button
                  type="button"
                  onClick={() => setRouteMode('full_day')}
                  className={`px-2 py-1 rounded-md transition ${
                    routeMode === 'full_day'
                      ? 'bg-slate-900 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Cả ngày
                </button>
                <button
                  type="button"
                  onClick={() => setRouteMode('hidden')}
                  className={`px-2 py-1 rounded-md transition ${
                    routeMode === 'hidden'
                      ? 'bg-slate-900 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Ẩn
                </button>
              </div>
              <button
                type="button"
                onClick={() => setMapExpanded((v) => !v)}
                title={mapExpanded ? 'Thu gọn bản đồ' : 'Mở rộng bản đồ toàn chiều ngang'}
                className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-600"
              >
                {mapExpanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
              </button>
            </div>
          </div>
          <div className="px-4 py-2 bg-slate-50/80 border-b border-slate-100 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600">
            <span className="inline-flex items-center gap-1.5 font-semibold text-amber-800">
              <span className="h-2 w-4 rounded-full bg-amber-500" /> Đường đã đi (hiện tại)
            </span>
            {(selectedRouteId || selectedAnomalyId) && (
              <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-700">
                <span className="h-2 w-4 rounded-full bg-emerald-500" /> Tuyến quen đang chọn
              </span>
            )}
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" /> Điểm bắt đầu (A)
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-blue-600" /> Vị trí hiện tại
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-4 border-t-2 border-dashed border-rose-500" /> Mất tín hiệu GPS
            </span>
          </div>
          {routeMode === 'current_trip' && currentTripTrail.items.length >= 2 && (
            <div className="px-4 py-2 bg-slate-50 border-b border-slate-200/80 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-slate-700">
                <span>
                  Lộ trình đã đi: <strong className="text-slate-900">{formatDistance(currentTripTrail.distanceM)}</strong>
                </span>
                <span>
                  Đường thẳng A→hiện tại: <strong className="text-slate-900">{formatDistance(currentTripTrail.straightLineM)}</strong>
                </span>
                <span>
                  Thời gian:{' '}
                  <strong className="text-slate-900">
                    {formatClockVn(currentTripTrail.items[0].recorded_at)} →{' '}
                    {formatClockVn(currentTripTrail.items[currentTripTrail.items.length - 1].recorded_at)}
                  </strong>{' '}
                  ({formatDurationVi(currentTripTrail.durationSec)})
                </span>
                <span>
                  TB: <strong className="text-slate-900">{currentTripTrail.avgSpeedKmh.toFixed(1)} km/h</strong> ·{' '}
                  <strong className="text-slate-900">{currentTripTrail.items.length} điểm</strong>
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() =>
                    setFocusCenter([currentTripTrail.items[0].latitude, currentTripTrail.items[0].longitude])
                  }
                  className="px-2 py-0.5 rounded-md bg-white border border-slate-200 text-slate-700 font-semibold hover:bg-slate-100 transition text-[11px]"
                >
                  Về điểm A
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const lastPt = currentTripTrail.items[currentTripTrail.items.length - 1];
                    setFocusCenter([lastPt.latitude, lastPt.longitude]);
                  }}
                  className="px-2 py-0.5 rounded-md bg-slate-900 text-white font-semibold hover:bg-slate-800 transition text-[11px]"
                >
                  Vị trí hiện tại
                </button>
              </div>
            </div>
          )}
          <div className="flex-1 min-h-[420px]">
            <GpsMap
              deviceName={selectedDevice?.device_name || 'Thiết bị'}
              isSimulated={selectedDevice?.is_simulated || false}
              connectionStatus={selectedDevice?.status?.connection_status || 'UNKNOWN'}
              estimatedDistanceM={daily?.total_distance_m ?? null}
              latestLocation={latestMapLocation}
              historyRecords={mapHistoryRecords}
              segments={mapSegments}
              gaps={mapGaps}
              filteredPolylines={sharedOverlayPolylines}
              matchedPolylines={routeMode === 'full_day' ? matchedPolylines : []}
              matchedConfidence={routeMode === 'full_day' ? matchedConfidence : null}
              matchedDistanceM={routeMode === 'full_day' ? matchedDistanceM : null}
              matchedStatus={routeMode === 'full_day' ? matchedStatus : null}
              showMapMatched={routeMode === 'full_day' && showMapMatched && matchedPolylines.length > 0}
              onToggleMapMatched={() => setShowMapMatched((v) => !v)}
              mapMatchingLoading={routeMode === 'full_day' ? mapMatchingLoading : false}
              geofences={combinedMapZones}
              heightClass={activeTab !== 'today' ? 'h-[430px]' : mapExpanded ? 'h-[620px]' : 'h-[480px]'}
              focusCenter={focusCenter}
              trailColor="#f59e0b"
            />
          </div>
        </div>

        {/* 4. Chronological Activity Timeline (Today Tab) */}
        {activeTab === 'today' && (
        <div
          className={`${
            mapExpanded ? 'lg:col-span-12 max-h-[360px]' : 'lg:col-span-5 max-h-[536px]'
          } rounded-2xl bg-white border border-slate-200/80 shadow-sm flex flex-col`}
        >
          <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 text-blue-600" />
              <h2 className="text-sm font-bold text-slate-900">Dòng thời gian hoạt động</h2>
            </div>
            <span className="text-xs text-slate-400">{daily?.timeline.length || 0} mục</span>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-3">
            {!daily || daily.timeline.length === 0 ? (
              <div className="text-center py-12 text-sm text-slate-400">
                Chưa có hoạt động nào được ghi nhận trong ngày {selectedDate}.
              </div>
            ) : (
              [...daily.timeline]
                .sort((a, b) => {
                  const tA = new Date(a.started_at).getTime();
                  const tB = new Date(b.started_at).getTime();
                  if (tB !== tA) return tB - tA;
                  if (a.is_ongoing !== b.is_ongoing) return a.is_ongoing ? -1 : 1;
                  const endA = a.ended_at ? new Date(a.ended_at).getTime() : tA;
                  const endB = b.ended_at ? new Date(b.ended_at).getTime() : tB;
                  return endB - endA;
                })
                .map((item) => {
                  const vis = getActivityVisual(item.activity_type);
                  const ItemIcon = item.entry_type === 'STAY_POINT' ? MapPin : vis.Icon;
                  const clickable = item.latitude != null && item.longitude != null;
                  const effectiveDurationSec =
                    item.entry_type === 'SIGNAL_LOST'
                      ? item.duration_sec
                      : item.observed_duration_sec > 0
                      ? item.observed_duration_sec
                      : item.duration_sec;
                  const durationLabel = formatDurationVi(effectiveDurationSec);
                  let cleanSubtitle = item.subtitle_vi;
                  if (item.entry_type === 'SIGNAL_LOST') {
                    cleanSubtitle = `Mất cập nhật trong ${durationLabel}`;
                  } else if (item.entry_type === 'STAY_POINT') {
                    const gapNoteMatch = item.subtitle_vi.match(/\(không tính [^)]+\)/);
                    cleanSubtitle = gapNoteMatch
                      ? `Lưu lại ${durationLabel} ${gapNoteMatch[0]}`
                      : `Lưu lại ${durationLabel}`;
                  } else if (item.distance_m > 0) {
                    cleanSubtitle = `${durationLabel} · ~${Math.round(item.distance_m)} m`;
                  } else {
                    cleanSubtitle = durationLabel;
                  }
                  return (
                    <button
                      key={item.id}
                      type="button"
                      disabled={!clickable}
                      onClick={() => {
                        if (item.latitude != null && item.longitude != null) {
                          setFocusCenter([item.latitude, item.longitude]);
                        }
                      }}
                      className={`w-full text-left flex items-start gap-3 p-3 rounded-xl border transition ${
                        clickable
                          ? 'border-slate-100 hover:border-blue-200 hover:bg-blue-50/30 cursor-pointer'
                          : 'border-slate-100 bg-slate-50/40 cursor-default'
                      }`}
                    >
                      <div
                        className={`h-9 w-9 rounded-xl border flex items-center justify-center shrink-0 mt-0.5 ${
                          item.entry_type === 'STAY_POINT'
                            ? 'bg-teal-50 text-teal-700 border-teal-200'
                            : vis.badgeClass
                        }`}
                      >
                        <ItemIcon className="h-4 w-4" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-500">
                            {formatClockVn(item.started_at)} –{' '}
                            {item.is_ongoing ? 'Hiện tại' : formatClockVn(item.ended_at)}
                          </span>
                          <span className="text-[11px] font-medium text-slate-500 tabular-nums">
                            {durationLabel}
                          </span>
                        </div>
                        <div className="text-sm font-semibold text-slate-900 truncate mt-0.5">
                          {item.title_vi}
                        </div>
                        <div className="text-xs text-slate-500 mt-0.5">{cleanSubtitle}</div>
                      </div>
                    </button>
                  );
                })
            )}
          </div>
        </div>
        )}
      </section>

      {/* Tab 2: Routine, Familiar Places & Routes */}
      {activeTab === 'routine' && selectedDeviceId && (
        <RoutineUnifiedPanel
          deviceId={selectedDeviceId}
          isSimulated={Boolean(selectedDevice?.is_simulated)}
          overview={routineOverview}
          loading={loading}
          recomputing={recomputingRoutine}
          canManage={canManage}
          activeSection="routine"
          selectedRouteId={selectedRouteId}
          selectedAnomalyId={selectedAnomalyId}
          onRecompute={handleRecomputeRoutine}
          onReloadOverview={reloadRoutineOverview}
          onSelectRoute={(routeId, focusCoord) => {
            setSelectedRouteId(routeId);
            if (routeId) {
              if (focusCoord) setFocusCenter(focusCoord);
              mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
          }}
          onSelectAnomaly={(anomalyId, focusCoord) => {
            setSelectedAnomalyId(anomalyId);
            if (anomalyId) {
              if (focusCoord) setFocusCenter(focusCoord);
              mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
          }}
          onFocusPoint={(lat, lon) => {
            setFocusCenter([lat, lon]);
            mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }}
        />
      )}

      {/* 5. Stay Points & Saved Familiar Places (Today Tab) */}
      {activeTab === 'today' && (
        <>
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-7 rounded-2xl bg-white border border-slate-200/80 shadow-sm p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-slate-900">Điểm dừng chân trong ngày</h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Các khu vực người thân dừng từ 3 phút trở lên (tự động loại trừ đoạn mất tín hiệu GPS).
              </p>
            </div>
          </div>

          {!daily || daily.stay_points.length === 0 ? (
            <div className="text-sm text-slate-400 py-6 text-center border border-dashed border-slate-200 rounded-xl">
              Chưa phát hiện điểm dừng chân nào trong ngày {selectedDate}.
            </div>
          ) : (
            <div className="space-y-3">
              {daily.stay_points.map((sp) => {
                const isEditing = editingStayId === sp.id;
                return (
                  <div
                    key={sp.id}
                    className="rounded-xl border border-slate-200/80 p-3.5 hover:border-blue-200 transition"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <button
                        type="button"
                        onClick={() => setFocusCenter([sp.latitude, sp.longitude])}
                        className="text-left flex-1 min-w-0"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <MapPin className="h-4 w-4 text-teal-600 shrink-0" />
                          <span className="text-sm font-bold text-slate-900">{sp.location_name}</span>
                          <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600">
                            {PLACE_TYPE_LABEL[sp.location_type] || sp.location_type}
                          </span>
                        </div>
                        <div className="text-xs text-slate-500 mt-1">
                          {formatClockVn(sp.arrival_time)} –{' '}
                          {sp.is_ongoing ? 'Hiện tại' : formatClockVn(sp.departure_time)} · Thời gian dừng:{' '}
                          <strong>{formatDurationVi(sp.observed_duration_sec)}</strong>
                          {sp.signal_gap_sec > 0 && (
                            <span className="text-amber-600 ml-1">
                              (đã trừ {formatDurationVi(sp.signal_gap_sec)} mất tín hiệu)
                            </span>
                          )}
                        </div>
                      </button>

                      {!isEditing && (
                        <button
                          type="button"
                          onClick={() => startEditStay(sp)}
                          className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50 inline-flex items-center gap-1 shrink-0"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                          Đặt tên
                        </button>
                      )}
                    </div>

                    {isEditing && (
                      <div className="mt-3 pt-3 border-t border-slate-100 space-y-2.5">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                          <input
                            type="text"
                            value={editName}
                            onChange={(e) => setEditName(e.target.value)}
                            placeholder="VD: Công viên Thống Nhất, Chợ Hôm..."
                            className="h-9 rounded-lg border border-slate-200 px-3 text-sm focus:border-blue-500 focus:outline-none"
                          />
                          <select
                            value={editType}
                            onChange={(e) => setEditType(e.target.value as PlaceType)}
                            className="h-9 rounded-lg border border-slate-200 px-3 text-sm focus:border-blue-500 focus:outline-none"
                          >
                            {PLACE_TYPE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <label className="inline-flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={editSaveFamiliar}
                              onChange={(e) => setEditSaveFamiliar(e.target.checked)}
                              className="rounded border-slate-300 text-blue-600"
                            />
                            Lưu làm địa điểm quen thuộc cho các lần ghé sau
                          </label>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => setEditingStayId(null)}
                              className="px-3 py-1.5 rounded-lg text-xs font-medium text-slate-600 hover:bg-slate-100 inline-flex items-center gap-1"
                            >
                              <X className="h-3.5 w-3.5" />
                              Hủy
                            </button>
                            <button
                              type="button"
                              disabled={savingStay}
                              onClick={() => handleSaveStay(sp.id)}
                              className="px-3 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 inline-flex items-center gap-1 disabled:opacity-60"
                            >
                              <Save className="h-3.5 w-3.5" />
                              {savingStay ? 'Đang lưu...' : 'Lưu tên'}
                            </button>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Saved Familiar Places */}
        <div className="lg:col-span-5 rounded-2xl bg-white border border-slate-200/80 shadow-sm p-5 space-y-4">
          <div>
            <h2 className="text-sm font-bold text-slate-900">Địa điểm quen thuộc đã lưu</h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Hệ thống tự động nhận diện tên địa điểm khi người thân ghé lại những nơi này.
            </p>
          </div>

          {savedPlaces.length === 0 ? (
            <div className="text-sm text-slate-400 py-6 text-center border border-dashed border-slate-200 rounded-xl">
              Chưa có địa điểm quen thuộc nào. Hãy nhấn &ldquo;Đặt tên&rdquo; ở một điểm dừng chân để lưu.
            </div>
          ) : (
            <div className="space-y-2.5">
              {savedPlaces.map((pl) => (
                <div
                  key={pl.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/60 px-3 py-2.5"
                >
                  <button
                    type="button"
                    onClick={() => setFocusCenter([pl.latitude, pl.longitude])}
                    className="text-left min-w-0 flex-1"
                  >
                    <div className="text-sm font-semibold text-slate-900 truncate">{pl.name}</div>
                    <div className="text-xs text-slate-500">
                      {PLACE_TYPE_LABEL[pl.location_type]} · Bán kính {Math.round(pl.radius_m)} m
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteSavedPlace(pl)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                    title="Xóa địa điểm"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* 6. Weekly Activity Summary */}
      {weekly && (
        <section className="rounded-2xl bg-white border border-slate-200/80 shadow-sm p-5 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                Tóm tắt hoạt động 7 ngày gần nhất ({weekly.active_days_count ?? weekly.days.filter((x) => x.has_data).length}/7 ngày có dữ liệu)
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Tổng quãng đường tuần: <strong>{formatDistance(weekly.total_distance_m)}</strong> · Hoạt động:{' '}
                <strong>{Math.round(weekly.total_active_min ?? weekly.total_walking_min)} phút</strong> (đi bộ{' '}
                {Math.round(weekly.total_walking_min)} phút) · Trung bình/ngày có dữ liệu:{' '}
                <strong>
                  {(weekly.active_days_count ?? 0) > 0 ? formatDistance(weekly.avg_daily_distance_m) : 'Chưa có dữ liệu'}
                </strong>
                {' · '}Điểm dừng: <strong>{weekly.total_stay_points ?? 0}</strong> · Rời nhà:{' '}
                <strong>{weekly.total_home_exits ?? 0} lần</strong>
              </p>
            </div>
          </div>

          <div className="grid grid-cols-7 gap-2 items-end h-36 pt-4">
            {weekly.days.map((d) => {
              const hasData = d.has_data ?? (d.total_distance_m > 0 || d.walking_min > 0 || d.stationary_min > 0 || d.stay_points_count > 0);
              const barPct = hasData ? Math.max(12, Math.round((d.walking_min / maxWeeklyWalking) * 100)) : 6;
              const isSelected = d.date_vn === selectedDate;
              return (
                <button
                  key={d.date_vn}
                  type="button"
                  onClick={() => setSelectedDate(d.date_vn)}
                  className={`flex flex-col items-center justify-end h-full rounded-xl p-1.5 transition ${
                    isSelected ? 'bg-blue-50 ring-1 ring-blue-300' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="text-[10px] font-semibold text-slate-500 mb-1 truncate max-w-full">
                    {!hasData ? '—' : d.total_distance_m > 0 ? formatDistance(d.total_distance_m) : '0 m'}
                  </div>
                  <div className="w-full max-w-[36px] flex-1 flex items-end justify-center">
                    <div
                      style={{ height: `${barPct}%` }}
                      title={
                        hasData
                          ? `${d.date_vn}: ${formatDistance(d.total_distance_m)} · Đi bộ ${Math.round(d.walking_min)} phút`
                          : `${d.date_vn}: Không có dữ liệu GPS`
                      }
                      className={`w-full rounded-t-lg transition-all ${
                        !hasData
                          ? 'bg-slate-200/80 border border-dashed border-slate-300'
                          : isSelected
                          ? 'bg-blue-600'
                          : 'bg-emerald-500/80'
                      }`}
                    />
                  </div>
                  <div className="text-[11px] font-semibold text-slate-700 mt-1.5">{d.weekday_vi}</div>
                  <div className="text-[10px] text-slate-400">{d.date_vn.slice(5)}</div>
                </button>
              );
            })}
          </div>
        </section>
      )}
        </>
      )}
    </div>
  );
};
