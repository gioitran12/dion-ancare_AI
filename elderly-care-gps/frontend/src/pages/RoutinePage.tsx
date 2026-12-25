import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  Check,
  Clock,
  Edit3,
  EyeOff,
  MapPin,
  RefreshCw,
  Route,
  Save,
  Settings,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { Device, GeofenceZone, LocationRecord } from '../types/gps';
import {
  FamiliarPlaceItem,
  FeedbackAction,
  RoutineAlertSettingItem,
  RoutineOverviewResponse,
} from '../types/routine';
import { formatDistance, formatVietnamTime } from '../utils/format';

const STAY_PRESETS = [30, 60, 90, 120];
const PLACE_CATEGORIES = [
  { value: 'HOME', label: 'Nhà riêng' },
  { value: 'PARK', label: 'Công viên' },
  { value: 'MARKET', label: 'Chợ / Siêu thị' },
  { value: 'HOSPITAL', label: 'Bệnh viện' },
  { value: 'PHARMACY', label: 'Hiệu thuốc' },
  { value: 'RELATIVE_HOME', label: 'Nhà người thân' },
  { value: 'CUSTOM', label: 'Địa điểm quen thuộc' },
];

function formatDurationMin(sec: number): string {
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} phút`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `${h}g ${rem}p` : `${h} giờ`;
}

export const RoutinePage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [overview, setOverview] = useState<RoutineOverviewResponse | null>(null);
  const [deviceGeofences, setDeviceGeofences] = useState<GeofenceZone[]>([]);
  const [latestLoc, setLatestLoc] = useState<LocationRecord | null>(null);
  const [loading, setLoading] = useState(false);
  const [recomputing, setRecomputing] = useState(false);

  const [activeTab, setActiveTab] = useState<'places' | 'schedule' | 'anomalies' | 'settings'>('places');
  const [focusCenter, setFocusCenter] = useState<[number, number] | null>(null);

  // Selective map layers (NEVER turn all layers on at once!)
  const [layerFamiliar, setLayerFamiliar] = useState(true);
  const [layerNew, setLayerNew] = useState(false);
  const [layerRoutes, setLayerRoutes] = useState(true);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [selectedAnomalyId, setSelectedAnomalyId] = useState<string | null>(null);
  const mapSectionRef = React.useRef<HTMLElement | null>(null);
  const [layerAnomalies, setLayerAnomalies] = useState(false);
  const [layerGeofences, setLayerGeofences] = useState(false);

  // Inline place editing
  const [editingPlaceId, setEditingPlaceId] = useState<string | null>(null);
  const [editPlaceName, setEditPlaceName] = useState('');
  const [editPlaceCategory, setEditPlaceCategory] = useState('CUSTOM');

  // Settings form state
  const [draftSettings, setDraftSettings] = useState<RoutineAlertSettingItem | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);

  const canManage = user && (user.role === 'caregiver' || user.role === 'admin');
  const selectedDevice = useMemo(
    () => devices.find((d) => d.id === selectedDeviceId) || null,
    [devices, selectedDeviceId]
  );

  useEffect(() => {
    let active = true;
    api
      .listDevices()
      .then((list) => {
        if (!active) return;
        setDevices(list);
        if (list.length > 0) {
          const preferred =
            list.find((d) => !d.is_simulated && d.status?.connection_status === 'ONLINE') ||
            list.find((d) => d.status?.connection_status === 'ONLINE') ||
            list.find((d) => !d.is_simulated) ||
            list[0];
          setSelectedDeviceId(preferred.id);
        }
      })
      .catch(() => addToast('error', 'Không thể tải danh sách thiết bị.'));
    return () => {
      active = false;
    };
  }, [addToast]);

  const loadOverview = useCallback(
    async (refresh = false) => {
      if (!selectedDeviceId) return;
      setLoading(true);
      try {
        const [ov, gfs, loc] = await Promise.all([
          api.getRoutineOverview(selectedDeviceId, refresh),
          api.listGeofences(selectedDeviceId).catch(() => [] as GeofenceZone[]),
          api.getLatestLocation(selectedDeviceId).catch(() => null),
        ]);
        setOverview(ov);
        setDraftSettings(ov.settings);
        setDeviceGeofences(gfs.filter((g) => g.is_active));
        setLatestLoc(loc);
      } catch (err: any) {
        addToast('error', err?.message || 'Không thể tải hồ sơ thói quen.');
      } finally {
        setLoading(false);
      }
    },
    [selectedDeviceId, addToast]
  );

  useEffect(() => {
    void loadOverview(false);
  }, [loadOverview]);

  const handleRecompute = async () => {
    if (!selectedDeviceId) return;
    setRecomputing(true);
    try {
      await api.recomputeRoutine(selectedDeviceId, 30);
      await loadOverview(false);
      addToast('success', 'Đã cập nhật lại hồ sơ thói quen, địa điểm và tuyến đường.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể học lại hồ sơ thói quen.');
    } finally {
      setRecomputing(false);
    }
  };

  const toMapZone = useCallback(
    (p: FamiliarPlaceItem, prefix: string): GeofenceZone => ({
      id: `${prefix}-${p.id}`,
      device_id: p.device_id,
      device_name: selectedDevice?.device_name || null,
      elderly_id: p.elderly_id,
      name: `${p.name} (${p.visit_count} lần)`,
      description: null,
      category:
        p.category === 'HOME'
          ? 'HOME'
          : p.category === 'HOSPITAL' || p.category === 'PHARMACY'
          ? 'HOSPITAL'
          : p.category === 'PARK'
          ? 'PARK'
          : p.category === 'RELATIVE_HOME'
          ? 'FAMILY'
          : 'CUSTOM',
      center_latitude: p.center_latitude,
      center_longitude: p.center_longitude,
      radius_m: p.radius_m,
      area_m2: Math.PI * p.radius_m * p.radius_m,
      alert_on_enter: false,
      alert_on_exit: false,
      is_active: true,
      is_primary_home: p.category === 'HOME',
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
      created_at: p.first_seen_at,
      updated_at: p.last_seen_at,
      state: null,
    }),
    [selectedDevice]
  );

  // Keep map crisp: only draw real Geofence circles when user explicitly enables Vùng an toàn.
  // Familiar places, new places & anomalies are inspected cleanly in the cards below without cluttering circles.
  const mapZones = useMemo<GeofenceZone[]>(() => {
    if (!layerGeofences) return [];
    return deviceGeofences;
  }, [layerGeofences, deviceGeofences]);

  const familiarRoutePolylines = useMemo<[number, number][][]>(() => {
    if (!overview || !layerRoutes) return [];
    const routes = overview.familiar_routes.filter((r) => r.polyline.length >= 2);
    if (selectedRouteId) {
      const sel = routes.find((r) => r.id === selectedRouteId);
      if (sel) return [sel.polyline];
    }
    return routes.map((r) => r.polyline);
  }, [overview, layerRoutes, selectedRouteId]);

  const anomalyDeviationPolylines = useMemo<[number, number][][]>(() => {
    if (!overview || !layerAnomalies) return [];
    const out: [number, number][][] = [];
    for (const a of overview.recent_anomalies) {
      if (selectedAnomalyId && a.id !== selectedAnomalyId) continue;
      const dp = (a.signals as Record<string, unknown> | undefined)?.deviation_polyline;
      if (Array.isArray(dp) && dp.length >= 2) {
        out.push(dp as [number, number][]);
      }
    }
    return out;
  }, [overview, layerAnomalies, selectedAnomalyId]);

  const anomalyStats = useMemo(() => {
    const list = overview?.recent_anomalies || [];
    return {
      total: list.length,
      routeDev: list.filter((a) => a.anomaly_type === 'FAMILIAR_ROUTE_DEVIATION').length,
      longStay: list.filter((a) => a.anomaly_type === 'UNUSUAL_LONG_STAY').length,
      lateReturn: list.filter((a) => a.anomaly_type === 'UNUSUAL_RETURN_TIME').length,
      needsReview: list.filter((a) => a.status === 'OPEN' && a.alert_triggered).length,
    };
  }, [overview]);

  const handlePlaceAction = async (
    place: FamiliarPlaceItem,
    status: 'CONFIRMED_PLACE' | 'IGNORED_PLACE',
    customName?: string,
    customCat?: string
  ) => {
    try {
      await api.updateFamiliarPlace(place.id, {
        name: customName || place.name,
        category: customCat || place.category,
        status,
      });
      setEditingPlaceId(null);
      await loadOverview(false);
      addToast(
        'success',
        status === 'CONFIRMED_PLACE'
          ? `Đã xác nhận "${customName || place.name}" là địa điểm quen thuộc.`
          : `Đã loại trừ địa điểm "${place.name}".`
      );
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể cập nhật địa điểm.');
    }
  };

  const handleAnomalyFeedback = async (anomalyId: string, action: FeedbackAction) => {
    try {
      await api.submitAnomalyFeedback(anomalyId, { action });
      await loadOverview(false);
      addToast('success', 'Đã ghi nhận phản hồi của bạn.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể gửi phản hồi.');
    }
  };

  const handleSaveSettings = async () => {
    if (!selectedDeviceId || !draftSettings) return;
    setSavingSettings(true);
    try {
      await api.updateRoutineSettings(selectedDeviceId, draftSettings);
      await loadOverview(false);
      addToast('success', 'Đã lưu cài đặt cảnh báo thói quen (Phương án B).');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể lưu cài đặt.');
    } finally {
      setSavingSettings(false);
    }
  };

  const profile = overview?.profile;
  const statusBadgeCls =
    profile?.status === 'ACTIVE'
      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
      : profile?.status === 'LEARNING'
      ? 'bg-blue-50 text-blue-700 border-blue-200'
      : 'bg-amber-50 text-amber-800 border-amber-200';

  const notableAnomalies = useMemo(
    () => (overview?.recent_anomalies || []).filter((a) => a.anomaly_type !== 'NEW_LOCATION_RECORDED'),
    [overview]
  );

  return (
    <div className="max-w-7xl mx-auto space-y-5 pb-20 lg:pb-8">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2.5">
            <CalendarClock className="h-6 w-6 text-blue-600" />
            Thói quen & Lịch trình
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Tự động ghi nhớ địa điểm quen thuộc, tuyến đường hay đi và chỉ cảnh báo khi có dấu hiệu bất thường rõ ràng (Phương án B).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            aria-label="Chọn thiết bị"
            className="h-10 rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-800 shadow-sm"
          >
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={recomputing || loading}
            onClick={() => void handleRecompute()}
            className="h-10 px-3.5 rounded-xl bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-semibold shadow-sm inline-flex items-center gap-1.5"
          >
            <RefreshCw className={`h-4 w-4 ${recomputing ? 'animate-spin' : ''}`} />
            {recomputing ? 'Đang học lại...' : 'Cập nhật hồ sơ'}
          </button>
        </div>
      </div>

      {/* 1. Routine Overview & Cold Start Status */}
      {profile && (
        <section className="space-y-4">
          <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold border ${statusBadgeCls}`}>
                <Sparkles className="h-3.5 w-3.5" />
                {profile.status_label_vi}
              </span>
              <span className="text-xs text-slate-600">
                Đã tích lũy <strong>{profile.days_with_data}</strong> ngày dữ liệu
                {profile.status !== 'ACTIVE' && ` (cần tối thiểu ${profile.min_days_active} ngày ổn định trước khi bật cảnh báo thói quen)`}
              </span>
            </div>
            {profile.is_simulated && (
              <span className="px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-800 border border-amber-200">
                Hồ sơ mô phỏng (tách biệt hoàn toàn dữ liệu thật)
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm">
              <div className="text-xs text-slate-500">Giờ thường rời nhà</div>
              <div className="text-2xl font-bold text-slate-900 mt-1">
                {profile.typical_home_exit_str || 'Chưa đủ dữ liệu'}
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                {profile.typical_home_return_str
                  ? `Thường về nhà lúc ${profile.typical_home_return_str}`
                  : 'Tự học từ lịch sử vùng Nhà riêng'}
              </div>
            </div>

            <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm">
              <div className="text-xs text-slate-500">Địa điểm quen thuộc</div>
              <div className="text-2xl font-bold text-slate-900 mt-1">
                {overview?.familiar_places.length || 0} nơi
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                {overview?.new_places.length || 0} địa điểm mới đang ghi nhận
              </div>
            </div>

            <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm">
              <div className="text-xs text-slate-500">Quãng đường TB / ngày</div>
              <div className="text-2xl font-bold text-slate-900 mt-1">
                {formatDistance(profile.avg_daily_distance_m)}
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                {overview?.familiar_routes.filter((r) => r.is_familiar).length || 0} tuyến đường quen thuộc
              </div>
            </div>

            <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm">
              <div className="text-xs text-slate-500">Thay đổi đáng chú ý</div>
              <div className="text-2xl font-bold text-slate-900 mt-1">
                {notableAnomalies.length} sự kiện
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                Độ đầy đủ GPS: {Math.round(profile.gps_completeness_ratio * 100)}%
              </div>
            </div>
          </div>
        </section>
      )}

      {/* 2. Map with Selective Layer Toggles (NOT all layers on at once) */}
      <section ref={mapSectionRef} className="rounded-2xl bg-white border border-slate-200/80 shadow-sm overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm font-bold text-slate-900">Bản đồ Địa điểm & Tuyến đường quen thuộc</span>
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => setLayerFamiliar((v) => !v)}
              className={`px-2.5 py-1 rounded-lg border transition ${
                layerFamiliar ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              Địa điểm quen ({overview?.familiar_places.length || 0})
            </button>
            <button
              type="button"
              onClick={() => setLayerNew((v) => !v)}
              className={`px-2.5 py-1 rounded-lg border transition ${
                layerNew ? 'bg-amber-50 text-amber-800 border-amber-200' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              Địa điểm mới ({overview?.new_places.length || 0})
            </button>
            <button
              type="button"
              onClick={() => setLayerRoutes((v) => !v)}
              className={`px-2.5 py-1 rounded-lg border transition ${
                layerRoutes ? 'bg-blue-50 text-blue-700 border-blue-200' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              Tuyến quen ({overview?.familiar_routes.length || 0})
            </button>
            <button
              type="button"
              onClick={() => setLayerAnomalies((v) => !v)}
              className={`px-2.5 py-1 rounded-lg border transition ${
                layerAnomalies ? 'bg-rose-50 text-rose-700 border-rose-200' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              Điểm bất thường ({notableAnomalies.length})
            </button>
            <button
              type="button"
              onClick={() => setLayerGeofences((v) => !v)}
              className={`px-2.5 py-1 rounded-lg border transition ${
                layerGeofences ? 'bg-teal-50 text-teal-700 border-teal-200' : 'bg-white text-slate-500 border-slate-200'
              }`}
            >
              Vùng an toàn ({deviceGeofences.length})
            </button>
          </div>
        </div>
        <div className="px-4 py-2 bg-slate-50/80 border-b border-slate-100 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-4 rounded-full bg-blue-600" /> Tuyến đường quen thuộc
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" /> Địa điểm quen thuộc
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-4 rounded-full bg-rose-500" /> Đoạn đi lệch tuyến / Bất thường
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-500" /> Địa điểm mới (Chỉ ghi nhận)
          </span>
        </div>
        <GpsMap
          deviceName={selectedDevice?.device_name || 'Thiết bị'}
          isSimulated={selectedDevice?.is_simulated || false}
          latestLocation={latestLoc}
          geofences={mapZones}
          matchedPolylines={familiarRoutePolylines}
          filteredPolylines={anomalyDeviationPolylines}
          showMapMatched={layerRoutes && familiarRoutePolylines.length > 0}
          heightClass="h-[380px]"
          focusCenter={focusCenter}
        />
      </section>

      {/* 3. Clean 4-Tab Management Area */}
      <section className="rounded-2xl bg-white border border-slate-200/80 shadow-sm overflow-hidden">
        <div className="border-b border-slate-100 px-4 pt-3 flex flex-wrap gap-2">
          {[
            { id: 'places', label: 'Địa điểm quen & mới', icon: MapPin },
            { id: 'schedule', label: 'Tuyến đường & Lịch trình', icon: Route },
            { id: 'anomalies', label: `Thay đổi đáng chú ý (${notableAnomalies.length})`, icon: AlertTriangle },
            { id: 'settings', label: 'Cài đặt cảnh báo', icon: Settings },
          ].map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id as typeof activeTab)}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2.5 text-xs font-bold border-b-2 transition ${
                  active
                    ? 'border-blue-600 text-blue-700'
                    : 'border-transparent text-slate-500 hover:text-slate-800'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>

        <div className="p-5">
          {/* TAB 1: PLACES */}
          {activeTab === 'places' && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              {/* Familiar Places */}
              <div className="space-y-3">
                <h2 className="text-sm font-bold text-slate-900">
                  Địa điểm thường xuyên ghé thăm ({overview?.familiar_places.length || 0})
                </h2>
                {!overview || overview.familiar_places.length === 0 ? (
                  <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                    Chưa có địa điểm quen thuộc nào. Địa điểm sẽ tự động thành quen thuộc khi ghé từ {overview?.settings.familiar_min_visits || 3} lần trên {overview?.settings.familiar_min_days || 2} ngày khác nhau hoặc khi bạn xác nhận.
                  </div>
                ) : (
                  overview.familiar_places.map((p) => (
                    <div key={p.id} className="p-3.5 rounded-xl border border-slate-200/80 space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setFocusCenter([p.center_latitude, p.center_longitude])}
                          className="text-left"
                        >
                          <div className="text-sm font-bold text-slate-900">{p.name}</div>
                          <div className="text-xs text-slate-500 mt-0.5">
                            {p.status_label_vi} · Ghé {p.visit_count} lần ({p.distinct_days_count} ngày) · TB {formatDurationMin(p.avg_duration_sec)}
                            {p.typical_arrival_str ? ` · Thường đến lúc ${p.typical_arrival_str}` : ''}
                          </div>
                        </button>
                        {canManage && (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingPlaceId(p.id);
                              setEditPlaceName(p.name);
                              setEditPlaceCategory(p.category || 'CUSTOM');
                            }}
                            className="p-1.5 rounded-lg border border-slate-200 text-slate-500 hover:text-blue-600"
                            title="Đổi tên địa điểm"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                      {editingPlaceId === p.id && (
                        <div className="pt-2 border-t border-slate-100 flex flex-wrap gap-2">
                          <input
                            type="text"
                            value={editPlaceName}
                            onChange={(e) => setEditPlaceName(e.target.value)}
                            className="flex-1 min-w-[140px] px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
                          />
                          <select
                            value={editPlaceCategory}
                            onChange={(e) => setEditPlaceCategory(e.target.value)}
                            className="px-2 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                          >
                            {PLACE_CATEGORIES.map((c) => (
                              <option key={c.value} value={c.value}>
                                {c.label}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            onClick={() => void handlePlaceAction(p, 'CONFIRMED_PLACE', editPlaceName, editPlaceCategory)}
                            className="px-2.5 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold"
                          >
                            Lưu
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingPlaceId(null)}
                            className="p-1.5 rounded-lg text-slate-400 hover:bg-slate-100"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>

              {/* Newly Discovered Places */}
              <div className="space-y-3">
                <h2 className="text-sm font-bold text-slate-900">
                  Địa điểm mới phát hiện ({overview?.new_places.length || 0})
                </h2>
                <p className="text-xs text-slate-500">
                  Theo Phương án B, địa điểm mới chỉ được ghi nhận để theo dõi, không gây cảnh báo ngay.
                </p>
                {!overview || overview.new_places.length === 0 ? (
                  <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                    Chưa có địa điểm mới nào cần xem xét.
                  </div>
                ) : (
                  overview.new_places.map((p) => (
                    <div key={p.id} className="p-3.5 rounded-xl border border-amber-200/80 bg-amber-50/30 space-y-2">
                      <button
                        type="button"
                        onClick={() => {
                          setLayerNew(true);
                          setFocusCenter([p.center_latitude, p.center_longitude]);
                        }}
                        className="text-left w-full"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-bold text-slate-900">{p.name}</span>
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-100 text-amber-800">
                            {p.status_label_vi}
                          </span>
                        </div>
                        <div className="text-xs text-slate-500 mt-0.5">
                          Ghé {p.visit_count} lần · Thời gian dừng TB {formatDurationMin(p.avg_duration_sec)} · Lần cuối {formatVietnamTime(p.last_seen_at)}
                        </div>
                      </button>
                      {canManage && p.status !== 'IGNORED_PLACE' && (
                        <div className="flex flex-wrap gap-2 pt-1">
                          <button
                            type="button"
                            onClick={() => void handlePlaceAction(p, 'CONFIRMED_PLACE')}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-semibold"
                          >
                            <Check className="h-3 w-3" /> Xác nhận quen thuộc
                          </button>
                          <button
                            type="button"
                            onClick={() => void handlePlaceAction(p, 'IGNORED_PLACE')}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white border border-slate-200 text-slate-600 hover:bg-slate-50 text-[11px] font-semibold"
                          >
                            <EyeOff className="h-3 w-3" /> Bỏ qua
                          </button>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {/* TAB 2: ROUTES & SCHEDULE */}
          {activeTab === 'schedule' && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <div className="space-y-3">
                <h2 className="text-sm font-bold text-slate-900">
                  Tuyến đường quen thuộc ({overview?.familiar_routes.length || 0})
                </h2>
                {!overview || overview.familiar_routes.length === 0 ? (
                  <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                    Chưa đủ hành trình lặp lại để hình thành tuyến đường quen thuộc.
                  </div>
                ) : (
                  overview.familiar_routes.map((r) => {
                    const isSelected = selectedRouteId === r.id;
                    return (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => {
                          setLayerRoutes(true);
                          if (isSelected) {
                            setSelectedRouteId(null);
                          } else {
                            setSelectedRouteId(r.id);
                            if (r.polyline.length > 0) {
                              const mid = r.polyline[Math.floor(r.polyline.length / 2)];
                              setFocusCenter([mid[0], mid[1]]);
                            }
                            mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                          }
                        }}
                        className={`w-full text-left p-3.5 rounded-xl border transition space-y-1 ${
                          isSelected
                            ? 'bg-blue-50/70 border-blue-500 ring-1 ring-blue-400 shadow-xs'
                            : 'bg-white border-slate-200 hover:border-blue-300'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-bold text-slate-900">{r.name}</span>
                          <span
                            className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                              isSelected ? 'bg-blue-600 text-white' : 'bg-blue-50 text-blue-700'
                            }`}
                          >
                            {isSelected ? 'Đang xem trên bản đồ' : `${r.usage_count} lần`}
                          </span>
                        </div>
                        <div className="text-xs text-slate-500">
                          Quãng đường TB {formatDistance(r.avg_distance_m)} · Thời gian TB {formatDurationMin(r.avg_duration_sec)}
                          {r.typical_start_str ? ` · Thường đi lúc ${r.typical_start_str}` : ''}
                        </div>
                      </button>
                    );
                  })
                )}
              </div>

              <div className="space-y-3">
                <h2 className="text-sm font-bold text-slate-900">Lịch trình sinh hoạt đã học</h2>
                {!profile || profile.patterns.length === 0 ? (
                  <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                    Hệ thống đang tiếp tục ghi nhận các khung giờ sinh hoạt lặp lại theo ngày trong tuần.
                  </div>
                ) : (
                  <div className="space-y-2">
                    {profile.patterns.slice(0, 12).map((pt) => (
                      <div
                        key={pt.id}
                        className="flex items-center justify-between gap-3 p-3 rounded-xl border border-slate-100 bg-slate-50/70 text-xs"
                      >
                        <div className="flex items-center gap-2.5">
                          <Clock className="h-4 w-4 text-blue-600 shrink-0" />
                          <div>
                            <div className="font-bold text-slate-900">
                              {pt.weekday_vi} · {pt.time_range_vi}
                            </div>
                            <div className="text-slate-600">{pt.label_vi}</div>
                          </div>
                        </div>
                        <span className="text-[11px] font-semibold text-slate-500 shrink-0">
                          {pt.occurrence_count} lần
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* TAB 3: ANOMALIES & FEEDBACK */}
          {activeTab === 'anomalies' && (
            <div className="space-y-4">
              {/* 5-KPI Anomaly Summary Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Tổng sự kiện</div>
                  <div className="text-lg font-bold text-slate-900">{anomalyStats.total}</div>
                </div>
                <div className="p-3 rounded-xl bg-rose-50/70 border border-rose-200">
                  <div className="text-[11px] text-rose-700">Đi lệch tuyến</div>
                  <div className="text-lg font-bold text-rose-800">{anomalyStats.routeDev}</div>
                </div>
                <div className="p-3 rounded-xl bg-amber-50/70 border border-amber-200">
                  <div className="text-[11px] text-amber-800">Dừng lâu nơi lạ</div>
                  <div className="text-lg font-bold text-amber-900">{anomalyStats.longStay}</div>
                </div>
                <div className="p-3 rounded-xl bg-indigo-50/70 border border-indigo-200">
                  <div className="text-[11px] text-indigo-700">Về nhà muộn</div>
                  <div className="text-lg font-bold text-indigo-900">{anomalyStats.lateReturn}</div>
                </div>
                <div className="p-3 rounded-xl bg-blue-50/70 border border-blue-200">
                  <div className="text-[11px] text-blue-700">Cần xem xét</div>
                  <div className="text-lg font-bold text-blue-900">{anomalyStats.needsReview}</div>
                </div>
              </div>

              {!overview || overview.recent_anomalies.length === 0 ? (
                <div className="p-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                  Chưa ghi nhận thay đổi bất thường nào so với thói quen sinh hoạt.
                </div>
              ) : (
                overview.recent_anomalies.map((a) => {
                  const sigs = (a.signals || {}) as Record<string, any>;
                  const hasDevLine = Array.isArray(sigs.deviation_polyline) && sigs.deviation_polyline.length >= 2;
                  const statusViMap: Record<string, string> = {
                    OPEN: 'Cần xem xét',
                    NORMAL_CONFIRMED: 'Đã xác nhận bình thường',
                    FALSE_ALARM: 'Cảnh báo không phù hợp',
                    MONITORING: 'Đang tiếp tục theo dõi',
                    RESOLVED: 'Đã xử lý',
                  };
                  const isLongStay = a.anomaly_type === 'UNUSUAL_LONG_STAY';
                  const obsMin = Number(sigs.observed_stay_min ?? 60);
                  const thrMin = Number(sigs.threshold_min ?? 60);
                  const pctStay = Math.min(100, Math.round((obsMin / Math.max(1, thrMin)) * 100));
                  const isSelected = selectedAnomalyId === a.id;

                  return (
                    <div
                      key={a.id}
                      className={`p-4 rounded-xl border space-y-2.5 transition ${
                        isSelected
                          ? 'border-rose-400 bg-rose-50/70 ring-1 ring-rose-300'
                          : a.alert_triggered
                          ? 'border-rose-200 bg-rose-50/30'
                          : 'border-slate-200 bg-slate-50/50'
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-bold text-slate-900">{a.title_vi}</span>
                            <span
                              className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                                a.alert_triggered
                                  ? 'bg-rose-100 text-rose-800'
                                  : 'bg-slate-200 text-slate-700'
                              }`}
                            >
                              {a.alert_triggered ? 'Cảnh báo bất thường' : 'Chỉ ghi nhận (không cảnh báo)'}
                            </span>
                            {hasDevLine && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">
                                Có đoạn lệch tuyến trên bản đồ
                              </span>
                            )}
                          </div>
                          <p className="text-xs text-slate-700 mt-1">{a.explanation_vi}</p>

                          {isLongStay && (
                            <div className="mt-2 max-w-md space-y-1">
                              <div className="flex justify-between text-[11px] text-slate-600">
                                <span>Thời gian dừng quan sát (loại trừ mất GPS)</span>
                                <strong className="text-rose-700">{obsMin} / {thrMin} phút (ngưỡng cảnh báo)</strong>
                              </div>
                              <div className="h-2 rounded-full bg-slate-200 overflow-hidden">
                                <div className="h-full bg-rose-500 rounded-full" style={{ width: `${pctStay}%` }} />
                              </div>
                            </div>
                          )}

                          {a.anomaly_type === 'UNUSUAL_RETURN_TIME' && (
                            <div className="mt-1.5 text-[11px] text-indigo-800 bg-indigo-50/70 border border-indigo-100 rounded-lg px-2.5 py-1 inline-block">
                              Đối chiếu giờ về thường lệ theo thói quen ({sigs.typical_return_str || profile?.typical_home_return_str || 'đã học'}) — không phải dự đoán ETA thời gian thực.
                            </div>
                          )}

                          <div className="text-[11px] text-slate-500 mt-1.5">
                            Thời điểm: <strong>{formatVietnamTime(a.detected_at)}</strong>
                            {a.accuracy_m != null ? ` · Sai số GPS ±${Math.round(a.accuracy_m)} m` : ''}
                            {' · Trạng thái: '}
                            <strong>{statusViMap[a.status] || a.status}</strong>
                          </div>
                        </div>

                        {(a.latitude != null && a.longitude != null) && (
                          <button
                            type="button"
                            onClick={() => {
                              setLayerAnomalies(true);
                              setLayerRoutes(true);
                              setSelectedAnomalyId(isSelected ? null : a.id);
                              setFocusCenter([a.latitude!, a.longitude!]);
                              mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            }}
                            className={`px-3 py-1.5 rounded-lg border text-xs font-semibold shrink-0 transition ${
                              isSelected
                                ? 'bg-rose-600 text-white border-rose-600'
                                : 'bg-white border-slate-200 text-blue-700 hover:bg-blue-50'
                            }`}
                          >
                            {isSelected ? 'Đang xem trên bản đồ' : 'Xem trên bản đồ'}
                          </button>
                        )}
                      </div>

                      {canManage && a.status === 'OPEN' && (
                        <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-200/70">
                          <button
                            type="button"
                            onClick={() => void handleAnomalyFeedback(a.id, 'CONFIRM_NORMAL')}
                            className="px-2.5 py-1 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-[11px] font-semibold text-slate-700"
                          >
                            Xác nhận bình thường
                          </button>
                          {a.familiar_place_id && (
                            <button
                              type="button"
                              onClick={() => void handleAnomalyFeedback(a.id, 'MARK_FAMILIAR')}
                              className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-semibold"
                            >
                              Đánh dấu địa điểm quen thuộc
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => void handleAnomalyFeedback(a.id, 'FALSE_ALARM')}
                            className="px-2.5 py-1 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-[11px] font-semibold text-slate-600"
                          >
                            Cảnh báo không phù hợp
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleAnomalyFeedback(a.id, 'KEEP_MONITORING')}
                            className="px-2.5 py-1 rounded-lg bg-blue-50 border border-blue-200 text-blue-700 text-[11px] font-semibold"
                          >
                            Tiếp tục theo dõi
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {/* TAB 4: SETTINGS (OPTION B) */}
          {activeTab === 'settings' && draftSettings && (
            <div className="max-w-2xl space-y-5">
              <div className="p-3.5 rounded-xl bg-blue-50/70 border border-blue-100 text-xs text-blue-900">
                <strong>Nguyên tắc Phương án B:</strong> Hệ thống không gửi cảnh báo ngay khi người cao tuổi vừa ghé một địa điểm mới. Cảnh báo chỉ được phát khi có nhiều tín hiệu tin cậy kết hợp (như dừng lâu vượt ngưỡng, lệch tuyến kéo dài hoặc về nhà muộn bất thường).
              </div>

              <div className="space-y-2">
                <label className="block text-xs font-bold text-slate-800">
                  Ngưỡng dừng lâu tại địa điểm mới: {draftSettings.new_place_long_stay_minutes} phút
                </label>
                <div className="flex flex-wrap gap-2">
                  {STAY_PRESETS.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() =>
                        setDraftSettings({ ...draftSettings, new_place_long_stay_minutes: m })
                      }
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
                        draftSettings.new_place_long_stay_minutes === m
                          ? 'bg-blue-600 text-white border-blue-700'
                          : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
                      }`}
                    >
                      {m} phút
                    </button>
                  ))}
                  <input
                    type="number"
                    min={15}
                    max={480}
                    value={draftSettings.new_place_long_stay_minutes}
                    onChange={(e) =>
                      setDraftSettings({
                        ...draftSettings,
                        new_place_long_stay_minutes: Math.max(15, Number(e.target.value) || 60),
                      })
                    }
                    className="w-24 px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Khoảng cách lệch tuyến (m)
                  </label>
                  <input
                    type="number"
                    min={50}
                    max={2000}
                    value={draftSettings.route_deviation_distance_m}
                    onChange={(e) =>
                      setDraftSettings({
                        ...draftSettings,
                        route_deviation_distance_m: Number(e.target.value) || 180,
                      })
                    }
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Ngưỡng về nhà muộn hơn thường lệ (phút)
                  </label>
                  <input
                    type="number"
                    min={15}
                    max={360}
                    value={draftSettings.late_return_grace_minutes}
                    onChange={(e) =>
                      setDraftSettings({
                        ...draftSettings,
                        late_return_grace_minutes: Number(e.target.value) || 60,
                      })
                    }
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl"
                  />
                </div>
              </div>

              <div className="space-y-2.5 pt-2 border-t border-slate-100 text-xs">
                <div className="font-bold text-slate-800">Bật / tắt từng loại cảnh báo thói quen</div>
                {[
                  { key: 'alert_unusual_long_stay', label: 'Cảnh báo dừng quá lâu tại địa điểm mới' },
                  { key: 'alert_route_deviation', label: 'Cảnh báo di chuyển lệch tuyến đường quen thuộc kéo dài' },
                  { key: 'alert_unusual_return', label: 'Cảnh báo chưa trở về nhà theo khung giờ thường ngày' },
                  { key: 'alert_routine_deviation', label: 'Cảnh báo thay đổi thói quen tổng hợp' },
                ].map((item) => (
                  <label key={item.key} className="flex items-center gap-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean((draftSettings as any)[item.key])}
                      onChange={(e) =>
                        setDraftSettings({ ...draftSettings, [item.key]: e.target.checked })
                      }
                      className="rounded border-slate-300 text-blue-600"
                    />
                    <span className="text-slate-700">{item.label}</span>
                  </label>
                ))}
              </div>

              {canManage && (
                <button
                  type="button"
                  disabled={savingSettings}
                  onClick={() => void handleSaveSettings()}
                  className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-xs font-bold shadow-sm"
                >
                  <Save className="h-4 w-4" />
                  {savingSettings ? 'Đang lưu...' : 'Lưu cài đặt cảnh báo'}
                </button>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
};
