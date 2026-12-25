import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { GpsMap } from '../components/GpsMap';
import {
  Clock,
  Crosshair,
  Edit3,
  Home,
  Hospital,
  Info,
  MapPin,
  Pause,
  Play,
  Plus,
  Shield,
  Sliders,
  Trash2,
  Trees,
  Users,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { SIM_ROUTE_PRESETS, SimRoutePreset } from '../providers/SimulationLocationProvider';
import { api, ApiError } from '../services/api';
import {
  Device,
  GeofenceCategory,
  GeofenceZone,
  GeofenceZoneState,
  LocationRecord,
} from '../types/gps';
import { formatDistance } from '../utils/format';
import { stripRouteTagFromDescription } from '../utils/routeGeofenceTag';

const RADIUS_PRESETS = [50, 100, 200, 300, 500, 1000];
const ABSENCE_PRESETS = [
  { label: '30 phút', mins: 30 },
  { label: '1 tiếng', mins: 60 },
  { label: '2 tiếng', mins: 120 },
  { label: '3 tiếng', mins: 180 },
  { label: '4 tiếng', mins: 240 },
];

const CATEGORY_META: Record<
  GeofenceCategory,
  { label: string; color: string; icon: React.ComponentType<{ className?: string }> }
> = {
  HOME: { label: 'Nhà riêng', color: '#059669', icon: Home },
  HOSPITAL: { label: 'Bệnh viện', color: '#dc2626', icon: Hospital },
  PARK: { label: 'Công viên', color: '#16a34a', icon: Trees },
  FAMILY: { label: 'Nhà người thân', color: '#2563eb', icon: Users },
  CUSTOM: { label: 'Địa điểm tùy chỉnh', color: '#7c3aed', icon: MapPin },
};

const STATE_BADGE: Record<GeofenceZoneState, { label: string; cls: string }> = {
  INSIDE: { label: 'Trong vùng', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  OUTSIDE: { label: 'Ngoài vùng', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  UNCERTAIN: { label: 'Chưa chắc chắn (giao sai số)', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  UNKNOWN: { label: 'Chưa xác định / Mất cập nhật', cls: 'bg-slate-100 text-slate-700 border-slate-200' },
};

function formatArea(radiusM: number): string {
  const area = Math.PI * radiusM * radiusM;
  if (area >= 10000) return `${(area / 10000).toFixed(2)} ha (${Math.round(area).toLocaleString('vi-VN')} m²)`;
  return `${Math.round(area).toLocaleString('vi-VN')} m²`;
}

export const GeofencesPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlDeviceId = searchParams.get('device_id') || '';
  const urlFromSim = searchParams.get('from') === 'simulation';
  const urlLat = searchParams.get('lat') || '';
  const urlLon = searchParams.get('lon') || '';
  const urlName = searchParams.get('name') || '';

  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>(urlDeviceId);
  const [latestLoc, setLatestLoc] = useState<LocationRecord | null>(null);
  const [zones, setZones] = useState<GeofenceZone[]>([]);
  const [loading, setLoading] = useState(false);

  // Create/Edit form state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState<GeofenceCategory>('HOME');
  const [centerLat, setCenterLat] = useState<string>('');
  const [centerLon, setCenterLon] = useState<string>('');
  const [radiusM, setRadiusM] = useState<number>(100);
  const [alertOnEnter, setAlertOnEnter] = useState(true);
  const [alertOnExit, setAlertOnExit] = useState(true);
  const [isActive, setIsActive] = useState(true);
  const [isPrimaryHome, setIsPrimaryHome] = useState(true);
  const [prolongedAbsenceEnabled, setProlongedAbsenceEnabled] = useState(false);
  const [maxAbsenceMinutes, setMaxAbsenceMinutes] = useState(180);
  const [signalLostAlertEnabled, setSignalLostAlertEnabled] = useState(true);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showWebLimitInfo, setShowWebLimitInfo] = useState(false);
  const [enterSamples, setEnterSamples] = useState(2);
  const [exitSamples, setExitSamples] = useState(2);
  const [confirmDurationSec, setConfirmDurationSec] = useState(10);
  const [maxAccuracyM, setMaxAccuracyM] = useState(50);
  const [entryBufferM, setEntryBufferM] = useState<string>('');
  const [exitBufferM, setExitBufferM] = useState<string>('');
  const [staleTimeoutSec, setStaleTimeoutSec] = useState(300);
  const [saving, setSaving] = useState(false);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  const [flyTarget, setFlyTarget] = useState<[number, number] | null>(null);

  // Simulation starting points (built-in presets + user-created custom locations from /simulation)
  const simStartPresets = useMemo<SimRoutePreset[]>(() => {
    try {
      const raw = localStorage.getItem('elderly_sim_custom_routes_v1');
      const custom = raw ? (JSON.parse(raw) as SimRoutePreset[]) : [];
      return [...SIM_ROUTE_PRESETS, ...custom];
    } catch {
      return SIM_ROUTE_PRESETS;
    }
  }, []);
  const [selectedSimStartId, setSelectedSimStartId] = useState<string>(SIM_ROUTE_PRESETS[0].id);

  const handleUseSimStartLocation = (presetId = selectedSimStartId) => {
    const preset = simStartPresets.find((p) => p.id === presetId) ?? simStartPresets[0];
    if (!preset || preset.waypoints.length === 0) return;
    const wp = preset.waypoints[0];
    setCenterLat(wp.lat.toFixed(6));
    setCenterLon(wp.lon.toFixed(6));
    setFlyTarget([wp.lat, wp.lon]);
    if (!name.trim()) {
      setName(`Nhà riêng (${wp.name})`);
    }
    addToast('success', `Đã đặt tâm vùng an toàn tại điểm bắt đầu dữ liệu thử: ${wp.name}.`);
  };

  const canManage = user && (user.role === 'caregiver' || user.role === 'admin');

  const loadDevices = useCallback(async () => {
    if (!user) return;
    try {
      const list = await api.listDevices();
      setDevices(list);
      if (list.length > 0) {
        if (urlDeviceId && list.some((d) => d.id === urlDeviceId)) {
          setSelectedDeviceId(urlDeviceId);
        } else if (!selectedDeviceId || !list.some((d) => d.id === selectedDeviceId)) {
          const preferred =
            list.find((d) => !d.is_simulated && d.status?.connection_status === 'ONLINE') ||
            list.find((d) => d.status?.connection_status === 'ONLINE') ||
            list.find((d) => !d.is_simulated) ||
            list[0];
          setSelectedDeviceId(preferred.id);
        }
      }
    } catch {
      addToast('error', 'Không thể tải danh sách thiết bị.');
    }
  }, [user, selectedDeviceId, urlDeviceId, addToast]);

  const loadZonesAndDeviceLoc = useCallback(async (targetDeviceId = selectedDeviceId, resetPreview = false) => {
    if (!user || !targetDeviceId) return;
    setLoading(true);
    try {
      const [zList, loc] = await Promise.all([
        api.listGeofences(targetDeviceId),
        api.getLatestLocation(targetDeviceId).catch(() => null),
      ]);
      // Strictly keep only geofences owned by targetDeviceId
      const ownedZones = zList.filter((z) => z.device_id === targetDeviceId);
      setZones(ownedZones);
      setLatestLoc(loc);
      const hasUrlPreset = Boolean(urlLat && urlLon && Number.isFinite(Number(urlLat)) && Number.isFinite(Number(urlLon)));
      if (hasUrlPreset && resetPreview && targetDeviceId === urlDeviceId) {
        setCenterLat(Number(urlLat).toFixed(6));
        setCenterLon(Number(urlLon).toFixed(6));
        setFlyTarget([Number(urlLat), Number(urlLon)]);
        if (urlName && !name.trim()) {
          setName(`Nhà riêng (${urlName})`);
        }
      } else if (loc && (resetPreview || (!centerLat && !centerLon && !editingId))) {
        setCenterLat(loc.latitude.toFixed(6));
        setCenterLon(loc.longitude.toFixed(6));
        setFlyTarget([loc.latitude, loc.longitude]);
      } else if (resetPreview && ownedZones.length > 0) {
        setFlyTarget([ownedZones[0].center_latitude, ownedZones[0].center_longitude]);
      }
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tải danh sách vùng an toàn.');
    } finally {
      setLoading(false);
    }
  }, [user, selectedDeviceId, addToast, centerLat, centerLon, editingId]);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  useEffect(() => {
    if (!selectedDeviceId) return;
    setZones([]);
    setEditingId(null);
    setCenterLat('');
    setCenterLon('');
    void loadZonesAndDeviceLoc(selectedDeviceId, true);
  }, [selectedDeviceId, user]); // eslint-disable-line react-hooks/exhaustive-deps

  const resetForm = () => {
    setEditingId(null);
    setName('');
    setDescription('');
    setCategory('HOME');
    setRadiusM(100);
    setAlertOnEnter(true);
    setAlertOnExit(true);
    setIsActive(true);
    setIsPrimaryHome(false);
    setProlongedAbsenceEnabled(false);
    setMaxAbsenceMinutes(180);
    setSignalLostAlertEnabled(true);
    setEnterSamples(2);
    setExitSamples(2);
    setConfirmDurationSec(10);
    setMaxAccuracyM(50);
    setEntryBufferM('');
    setExitBufferM('');
    setStaleTimeoutSec(300);
    if (latestLoc) {
      setCenterLat(latestLoc.latitude.toFixed(6));
      setCenterLon(latestLoc.longitude.toFixed(6));
    }
  };

  const handleEditZone = (z: GeofenceZone) => {
    setEditingId(z.id);
    setName(z.name);
    setDescription(stripRouteTagFromDescription(z.description));
    setCategory(z.category);
    setCenterLat(z.center_latitude.toFixed(6));
    setCenterLon(z.center_longitude.toFixed(6));
    setRadiusM(z.radius_m);
    setAlertOnEnter(z.alert_on_enter);
    setAlertOnExit(z.alert_on_exit);
    setIsActive(z.is_active);
    setIsPrimaryHome(Boolean(z.is_primary_home));
    setProlongedAbsenceEnabled(Boolean(z.prolonged_absence_enabled));
    setMaxAbsenceMinutes(z.max_absence_minutes || 180);
    setSignalLostAlertEnabled(z.signal_lost_alert_enabled !== false);
    setEnterSamples(z.enter_confirm_samples);
    setExitSamples(z.exit_confirm_samples);
    setConfirmDurationSec(z.confirm_duration_sec);
    setMaxAccuracyM(z.max_accuracy_m);
    setEntryBufferM(z.entry_buffer_m !== null ? String(z.entry_buffer_m) : '');
    setExitBufferM(z.exit_buffer_m !== null ? String(z.exit_buffer_m) : '');
    setStaleTimeoutSec(z.stale_timeout_sec);
    setFlyTarget([z.center_latitude, z.center_longitude]);
  };

  const handleUseDeviceLocation = () => {
    if (!latestLoc) {
      addToast('warning', 'Thiết bị này chưa có tọa độ GPS nào.');
      return;
    }
    setCenterLat(latestLoc.latitude.toFixed(6));
    setCenterLon(latestLoc.longitude.toFixed(6));
    setFlyTarget([latestLoc.latitude, latestLoc.longitude]);
    addToast('info', 'Đã lấy vị trí GPS mới nhất của thiết bị làm tâm vùng.');
  };

  const handleUseBrowserLocation = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      addToast('error', 'Trình duyệt không hỗ trợ định vị Geolocation.');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(6));
        const lon = Number(pos.coords.longitude.toFixed(6));
        setCenterLat(String(lat));
        setCenterLon(String(lon));
        setFlyTarget([lat, lon]);
        addToast('success', 'Đã lấy vị trí hiện tại của trình duyệt.');
      },
      () => addToast('error', 'Không thể lấy vị trí trình duyệt (vui lòng kiểm tra quyền định vị).'),
      { enableHighAccuracy: true, timeout: 10000 }
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedDeviceId) {
      addToast('warning', 'Vui lòng chọn thiết bị trước.');
      return;
    }
    const lat = Number(centerLat);
    const lon = Number(centerLon);
    if (!name.trim() || !Number.isFinite(lat) || !Number.isFinite(lon)) {
      addToast('warning', 'Vui lòng nhập tên vùng và chọn tọa độ tâm hợp lệ trên bản đồ.');
      return;
    }
    setSaving(true);
    try {
      const common = {
        name: name.trim(),
        description: stripRouteTagFromDescription(description.trim()) || null,
        category,
        center_latitude: lat,
        center_longitude: lon,
        radius_m: radiusM,
        alert_on_enter: alertOnEnter,
        alert_on_exit: alertOnExit,
        is_active: isActive,
        is_primary_home: isPrimaryHome,
        prolonged_absence_enabled: isPrimaryHome ? prolongedAbsenceEnabled : false,
        max_absence_minutes: maxAbsenceMinutes,
        signal_lost_alert_enabled: signalLostAlertEnabled,
        entry_buffer_m: entryBufferM.trim() ? Number(entryBufferM) : null,
        exit_buffer_m: exitBufferM.trim() ? Number(exitBufferM) : null,
        enter_confirm_samples: enterSamples,
        exit_confirm_samples: exitSamples,
        confirm_duration_sec: confirmDurationSec,
        max_accuracy_m: maxAccuracyM,
        stale_timeout_sec: staleTimeoutSec,
      };
      if (editingId) {
        await api.updateGeofence(editingId, common);
        addToast('success', 'Đã cập nhật vùng an toàn.');
      } else {
        await api.createGeofence({ device_id: selectedDeviceId, ...common });
        addToast('success', 'Đã tạo vùng an toàn mới cho thiết bị đang chọn.');
      }
      resetForm();
      await loadZonesAndDeviceLoc();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể lưu vùng an toàn.');
    } finally {
      setSaving(false);
    }
  };

  const handleToggleZone = async (z: GeofenceZone) => {
    try {
      await api.toggleGeofence(z.id, !z.is_active);
      addToast('info', z.is_active ? `Đã tạm dừng giám sát "${z.name}".` : `Đã bật lại giám sát "${z.name}".`);
      await loadZonesAndDeviceLoc();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể thay đổi trạng thái vùng.');
    }
  };

  const handleDeleteZone = async (id: string) => {
    try {
      await api.deleteGeofence(id);
      setDeleteConfirmId(null);
      if (editingId === id) resetForm();
      addToast('success', 'Đã xóa vùng an toàn.');
      await loadZonesAndDeviceLoc();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể xóa vùng an toàn.');
    }
  };

  const previewCenter = useMemo<[number, number] | null>(() => {
    const lat = Number(centerLat);
    const lon = Number(centerLon);
    if (centerLat.trim() && centerLon.trim() && Number.isFinite(lat) && Number.isFinite(lon)) {
      return [lat, lon];
    }
    return null;
  }, [centerLat, centerLon]);

  // Combine saved safe zones + live draft preview zone for unified MapLibre 2D/3D GpsMap
  const mapZonesWithPreview = useMemo<GeofenceZone[]>(() => {
    const base = editingId ? zones.filter((z) => z.id !== editingId) : zones;
    if (!previewCenter) return base;
    const previewZone: GeofenceZone = {
      id: '__preview_zone__',
      device_id: selectedDeviceId || 'preview',
      elderly_id: null,
      device_name: null,
      name: name.trim() ? `${name.trim()} (Xem trước)` : `Vùng đang chọn (${radiusM}m)`,
      description: null,
      category,
      center_latitude: previewCenter[0],
      center_longitude: previewCenter[1],
      radius_m: radiusM,
      area_m2: Math.PI * radiusM * radiusM,
      is_active: true,
      alert_on_enter: alertOnEnter,
      alert_on_exit: alertOnExit,
      enter_confirm_samples: enterSamples,
      exit_confirm_samples: exitSamples,
      confirm_duration_sec: confirmDurationSec,
      max_accuracy_m: maxAccuracyM,
      entry_buffer_m: null,
      exit_buffer_m: null,
      effective_entry_buffer_m: 10,
      effective_exit_buffer_m: 15,
      stale_timeout_sec: staleTimeoutSec,
      is_primary_home: isPrimaryHome,
      prolonged_absence_enabled: prolongedAbsenceEnabled,
      max_absence_minutes: maxAbsenceMinutes,
      signal_lost_alert_enabled: signalLostAlertEnabled,
      created_by_user_id: null,
      updated_by_user_id: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      state: {
        geofence_id: '__preview_zone__',
        device_id: selectedDeviceId || 'preview',
        current_state: 'UNKNOWN',
        effective_state: 'UNKNOWN',
        is_stale: false,
        stale_reason: null,
        candidate_state: null,
        confirmation_count: 0,
        last_distance_m: null,
        last_accuracy_m: null,
        last_location_at: null,
        last_transition_at: null,
        last_evaluated_at: null,
      },
    };
    return [...base, previewZone];
  }, [
    zones,
    editingId,
    previewCenter,
    selectedDeviceId,
    name,
    radiusM,
    category,
    alertOnEnter,
    alertOnExit,
    enterSamples,
    exitSamples,
    confirmDurationSec,
    maxAccuracyM,
    staleTimeoutSec,
    isPrimaryHome,
    prolongedAbsenceEnabled,
    maxAbsenceMinutes,
    signalLostAlertEnabled,
  ]);

  const handleMapClickCenter = useCallback((lat: number, lon: number) => {
    setCenterLat(String(lat));
    setCenterLon(String(lon));
  }, []);

  const selectedDevice = useMemo(
    () => devices.find((d) => d.id === selectedDeviceId) ?? null,
    [devices, selectedDeviceId]
  );

  return (
    <div className="space-y-5">
      {/* Quick Return Banner when opened from Simulation */}
      {urlFromSim && selectedDeviceId === urlDeviceId && (
        <div className="rounded-xl bg-slate-900 text-white px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs shadow-xs">
          <span>
            Đang thiết lập <strong>Vùng an toàn riêng</strong> cho thiết bị mô phỏng:{' '}
            <strong>{selectedDevice?.device_name || 'Đang chọn'}</strong> (1 thiết bị = 1 tuyến đường độc lập).
          </span>
          <Link
            to="/simulation"
            className="px-2.5 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-white font-semibold text-[11px]"
          >
            ← Quay lại Mô phỏng GPS
          </Link>
        </div>
      )}

      {/* Clean Header & Device Selector */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 shadow-sm flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Shield className="h-5 w-5 text-blue-600" />
            <h2 className="text-lg font-bold text-slate-900">Vùng an toàn & Nhà riêng</h2>
            <button
              type="button"
              onClick={() => setShowWebLimitInfo((v) => !v)}
              title="Xem lưu ý kỹ thuật về giới hạn GPS Web"
              className="p-1 rounded-full text-slate-400 hover:text-blue-600 hover:bg-blue-50"
            >
              <Info className="h-4 w-4" />
            </button>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Mỗi vùng an toàn chỉ áp dụng riêng cho thiết bị đang chọn ({selectedDevice ? `${selectedDevice.device_name}${selectedDevice.is_simulated ? ' [Mô phỏng]' : ' [Thật]'}` : 'chưa chọn thiết bị'}).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <select
            aria-label="Chọn thiết bị"
            value={selectedDeviceId}
            onChange={(e) => {
              const nextId = e.target.value;
              setSelectedDeviceId(nextId);
              setSearchParams(nextId ? { device_id: nextId } : {}, { replace: true });
            }}
            className="px-3 py-2 bg-slate-50 border border-slate-300 rounded-xl text-sm font-medium text-slate-800"
          >
            {devices.length === 0 && <option value="">Chưa có thiết bị</option>}
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Collapsible Technical Note (tucked away cleanly) */}
      {showWebLimitInfo && (
        <div className="bg-sky-50 border border-sky-200 rounded-xl p-3.5 text-xs text-sky-900 flex items-start gap-2.5">
          <Info className="h-4 w-4 text-sky-600 shrink-0 mt-0.5" />
          <div>
            <strong>Lưu ý về tín hiệu GPS:</strong> Khi thiết bị mất mạng hoặc khóa màn hình tạm dừng GPS, hệ thống sẽ báo trạng thái{' '}
            <strong>Mất cập nhật</strong> và không tự tạo cảnh báo rời vùng giả.
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
          {/* Left: Interactive Map + Zone List */}
          <div className="xl:col-span-7 space-y-5">
            <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-sm">
              <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between text-xs text-slate-600">
                <span className="font-semibold text-slate-800">
                  Nhấn trực tiếp lên bản đồ để chọn tâm vùng an toàn
                </span>
                {previewCenter && (
                  <span className="font-mono text-[11px] bg-blue-50 text-blue-800 px-2 py-0.5 rounded">
                    Tâm: {previewCenter[0].toFixed(5)}, {previewCenter[1].toFixed(5)} · R = {radiusM} m ({formatArea(radiusM)})
                  </span>
                )}
              </div>
              <div className="w-full">
                <GpsMap
                  deviceName={selectedDevice?.device_name || 'Thiết bị'}
                  isSimulated={Boolean(selectedDevice?.is_simulated)}
                  latestLocation={latestLoc}
                  geofences={mapZonesWithPreview}
                  onMapClick={handleMapClickCenter}
                  focusCenter={flyTarget ?? previewCenter}
                  heightClass="h-[460px]"
                />
              </div>
            </div>

            {/* Existing Zones Cards */}
            <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-slate-900 text-sm">Danh sách vùng an toàn ({zones.length})</h3>
                {loading && <span className="text-xs text-slate-500">Đang tải...</span>}
              </div>

              {zones.length === 0 ? (
                <div className="text-center py-8 text-sm text-slate-500">
                  Chưa có vùng an toàn nào cho thiết bị này. Hãy nhấn lên bản đồ và tạo vùng đầu tiên.
                </div>
              ) : (
                <div className="space-y-2.5">
                  {zones.map((z) => {
                    const meta = CATEGORY_META[z.category] || CATEGORY_META.CUSTOM;
                    const Icon = meta.icon;
                    const effState = z.state?.effective_state || 'UNKNOWN';
                    const badge = STATE_BADGE[effState];
                    return (
                      <div
                        key={z.id}
                        className={`p-3.5 rounded-xl border transition ${
                          z.is_active ? 'border-slate-200 bg-white' : 'border-slate-200 bg-slate-50 opacity-80'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex items-start gap-2.5">
                            <div
                              className="h-9 w-9 rounded-lg flex items-center justify-center text-white shrink-0"
                              style={{ backgroundColor: z.is_active ? meta.color : '#94a3b8' }}
                            >
                              <Icon className="h-4 w-4" />
                            </div>
                            <div>
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-bold text-slate-900 text-sm">{z.name}</span>
                                {z.is_primary_home && (
                                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-indigo-100 text-indigo-800 border border-indigo-200">
                                    HOME chính{z.prolonged_absence_enabled ? ` · Vắng > ${z.max_absence_minutes}p` : ''}
                                  </span>
                                )}
                                <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${badge.cls}`}>
                                  {badge.label}
                                </span>
                                {!z.is_active && (
                                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-200 text-slate-700">
                                    Đang tạm dừng
                                  </span>
                                )}
                              </div>
                              <div className="text-xs text-slate-600 mt-1 flex flex-wrap gap-x-3 gap-y-0.5">
                                <span>{meta.label}</span>
                                <span>Bán kính: <strong>{z.radius_m} m</strong> ({formatArea(z.radius_m)})</span>
                                <span>Đệm vào/ra: {z.effective_entry_buffer_m}m / {z.effective_exit_buffer_m}m</span>
                                {z.state?.last_distance_m !== null && z.state?.last_distance_m !== undefined && (
                                  <span>Cách tâm: <strong>{formatDistance(z.state.last_distance_m)}</strong></span>
                                )}
                              </div>
                              {z.state?.is_stale && z.state.stale_reason && (
                                <div className="text-[11px] text-amber-700 mt-1 flex items-center gap-1">
                                  <Clock className="h-3 w-3" /> {z.state.stale_reason}
                                </div>
                              )}
                            </div>
                          </div>

                          {canManage && (
                            <div className="flex items-center gap-1 shrink-0">
                              <button
                                type="button"
                                title="Xem trên bản đồ"
                                onClick={() => setFlyTarget([z.center_latitude, z.center_longitude])}
                                className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600"
                              >
                                <Crosshair className="h-4 w-4" />
                              </button>
                              <button
                                type="button"
                                title="Sửa vùng"
                                onClick={() => handleEditZone(z)}
                                className="p-1.5 rounded-lg hover:bg-blue-50 text-blue-600"
                              >
                                <Edit3 className="h-4 w-4" />
                              </button>
                              <button
                                type="button"
                                title={z.is_active ? 'Tạm dừng giám sát' : 'Bật lại giám sát'}
                                onClick={() => void handleToggleZone(z)}
                                className="p-1.5 rounded-lg hover:bg-amber-50 text-amber-600"
                              >
                                {z.is_active ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                              </button>
                              <button
                                type="button"
                                title="Xóa vùng"
                                onClick={() => setDeleteConfirmId(z.id)}
                                className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600"
                              >
                                <Trash2 className="h-4 w-4" />
                              </button>
                            </div>
                          )}
                        </div>

                        {deleteConfirmId === z.id && (
                          <div className="mt-3 p-2.5 rounded-lg bg-rose-50 border border-rose-200 flex items-center justify-between gap-2 text-xs">
                            <span className="text-rose-900 font-medium">
                              Xác nhận xóa vùng "{z.name}" cùng lịch sử sự kiện của vùng này?
                            </span>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => setDeleteConfirmId(null)}
                                className="px-2.5 py-1 rounded bg-white border border-slate-300 text-slate-700"
                              >
                                Hủy
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleDeleteZone(z.id)}
                                className="px-2.5 py-1 rounded bg-rose-600 text-white font-semibold"
                              >
                                Xóa vĩnh viễn
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>

          {/* Right: Create / Edit Safe Zone Form */}
          <div className="xl:col-span-5">
            <form
              onSubmit={handleSubmit}
              className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4"
            >
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-slate-900 text-base flex items-center gap-2">
                  <Plus className="h-4 w-4 text-blue-600" />
                  {editingId ? 'Chỉnh sửa vùng an toàn' : 'Tạo vùng an toàn mới'}
                </h3>
                {editingId && (
                  <button
                    type="button"
                    onClick={resetForm}
                    className="text-xs text-slate-500 hover:text-slate-800 underline"
                  >
                    Hủy sửa
                  </button>
                )}
              </div>

              {!canManage && (
                <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-800">
                  Vai trò hiện tại chỉ có quyền xem. Hãy chuyển sang vai trò <strong>Người thân (Caregiver)</strong> hoặc <strong>Quản trị (Admin)</strong> để tạo/sửa vùng.
                </div>
              )}

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Tên vùng an toàn *</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Ví dụ: Nhà riêng, Bệnh viện Bạch Mai, Công viên..."
                  required
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl text-sm"
                />
              </div>

              {/* Quick Visual Category Picker */}
              <div className="space-y-1.5">
                <label className="block text-xs font-semibold text-slate-700">Loại địa điểm</label>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
                  {(Object.keys(CATEGORY_META) as GeofenceCategory[]).map((k) => {
                    const meta = CATEGORY_META[k];
                    const CatIcon = meta.icon;
                    const active = category === k;
                    return (
                      <button
                        key={k}
                        type="button"
                        onClick={() => {
                          setCategory(k);
                          if (k === 'HOME') {
                            setIsPrimaryHome(true);
                          }
                        }}
                        className={`flex items-center gap-1.5 px-2.5 py-2 rounded-xl border text-xs font-semibold transition ${
                          active
                            ? 'bg-blue-50 border-blue-500 text-blue-800 shadow-xs'
                            : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                        }`}
                      >
                        <CatIcon className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{meta.label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Ghi chú (tùy chọn)</label>
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="VD: Cổng chính chung cư, khu đi bộ..."
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl text-sm"
                />
              </div>

              {/* Center Coordinates */}
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="text-xs font-semibold text-slate-700">Tọa độ tâm (WGS84) *</label>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={handleUseBrowserLocation}
                      className="px-2.5 py-1 rounded-lg bg-teal-50 hover:bg-teal-100 text-teal-700 border border-teal-200 text-[11px] font-semibold"
                    >
                      1. GPS hiện tại
                    </button>
                    <button
                      type="button"
                      onClick={handleUseDeviceLocation}
                      className="px-2.5 py-1 rounded-lg bg-blue-50 hover:bg-blue-100 text-blue-700 border border-blue-200 text-[11px] font-semibold"
                    >
                      GPS mới nhất thiết bị
                    </button>
                  </div>
                </div>

                {/* Option 2: Pick Start Point of Simulated GPS Route */}
                <div className="p-2.5 rounded-xl bg-amber-50/70 border border-amber-200 space-y-1.5">
                  <div className="text-[11px] font-semibold text-amber-900">
                    2. Điểm bắt đầu dữ liệu thử (GPS mô phỏng)
                  </div>
                  <div className="flex gap-1.5">
                    <select
                      value={selectedSimStartId}
                      onChange={(e) => {
                        setSelectedSimStartId(e.target.value);
                        handleUseSimStartLocation(e.target.value);
                      }}
                      className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border border-amber-300 bg-white text-xs text-slate-800"
                    >
                      {simStartPresets.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => handleUseSimStartLocation(selectedSimStartId)}
                      className="px-2.5 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-600 text-white text-[11px] font-semibold shrink-0"
                    >
                      Đặt làm tâm
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <input
                    type="number"
                    step="0.000001"
                    value={centerLat}
                    onChange={(e) => setCenterLat(e.target.value)}
                    placeholder="Vĩ độ (Latitude)"
                    required
                    className="px-3 py-2 border border-slate-300 rounded-xl text-sm font-mono"
                  />
                  <input
                    type="number"
                    step="0.000001"
                    value={centerLon}
                    onChange={(e) => setCenterLon(e.target.value)}
                    placeholder="Kinh độ (Longitude)"
                    required
                    className="px-3 py-2 border border-slate-300 rounded-xl text-sm font-mono"
                  />
                </div>
              </div>

              {/* Radius Presets & Custom */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-semibold text-slate-700">Bán kính vùng an toàn</label>
                  <span className="text-xs font-semibold text-blue-700">
                    {radiusM} m · Diện tích: {formatArea(radiusM)}
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {RADIUS_PRESETS.map((r) => (
                    <button
                      key={r}
                      type="button"
                      onClick={() => setRadiusM(r)}
                      className={`px-2.5 py-1 rounded-lg text-xs font-semibold border transition ${
                        radiusM === r
                          ? 'bg-blue-600 text-white border-blue-700'
                          : 'bg-slate-50 text-slate-700 border-slate-300 hover:bg-slate-100'
                      }`}
                    >
                      {r >= 1000 ? `${r / 1000} km` : `${r} m`}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min={20}
                    max={2000}
                    step={10}
                    value={Math.min(2000, radiusM)}
                    onChange={(e) => setRadiusM(Number(e.target.value))}
                    className="flex-1"
                  />
                  <input
                    type="number"
                    min={20}
                    max={50000}
                    value={radiusM}
                    onChange={(e) => setRadiusM(Math.max(20, Number(e.target.value) || 20))}
                    className="w-24 px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs font-mono"
                  />
                </div>
              </div>

              {/* Alert & Active switches */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1 text-xs">
                <label className="flex items-center gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={alertOnExit}
                    onChange={(e) => setAlertOnExit(e.target.checked)}
                  />
                  <span>Cảnh báo ra vùng</span>
                </label>
                <label className="flex items-center gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={alertOnEnter}
                    onChange={(e) => setAlertOnEnter(e.target.checked)}
                  />
                  <span>Cảnh báo vào vùng</span>
                </label>
                <label className="flex items-center gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={isActive}
                    onChange={(e) => setIsActive(e.target.checked)}
                  />
                  <span>Kích hoạt ngay</span>
                </label>
              </div>

              {/* Phase 4.2A: Primary HOME & Prolonged Absence Settings */}
              <div className="p-3 rounded-xl bg-indigo-50/70 border border-indigo-200 space-y-2.5 text-xs">
                <label className="flex items-center gap-2 font-semibold text-indigo-950 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={isPrimaryHome}
                    onChange={(e) => {
                      setIsPrimaryHome(e.target.checked);
                      if (e.target.checked) {
                        setCategory('HOME');
                        setProlongedAbsenceEnabled(true);
                      }
                    }}
                  />
                  <span>Đặt làm NHÀ RIÊNG chính (Primary HOME) để theo dõi vắng nhà</span>
                </label>

                {isPrimaryHome && (
                  <div className="space-y-2.5 pl-1 pt-1 border-t border-indigo-200/80">
                    <div className="flex flex-wrap gap-3">
                      <label className="flex items-center gap-1.5 cursor-pointer text-slate-800">
                        <input
                          type="checkbox"
                          checked={prolongedAbsenceEnabled}
                          onChange={(e) => setProlongedAbsenceEnabled(e.target.checked)}
                        />
                        <span>Bật cảnh báo vắng nhà quá lâu</span>
                      </label>
                      <label className="flex items-center gap-1.5 cursor-pointer text-slate-800">
                        <input
                          type="checkbox"
                          checked={signalLostAlertEnabled}
                          onChange={(e) => setSignalLostAlertEnabled(e.target.checked)}
                        />
                        <span>Cảnh báo mất tín hiệu GPS</span>
                      </label>
                    </div>

                    {prolongedAbsenceEnabled && (
                      <div className="space-y-1.5">
                        <div className="text-[11px] font-semibold text-indigo-900">
                          Thời gian vắng nhà tối đa (mặc định 3 tiếng = 180 phút):
                        </div>
                        <div className="flex flex-wrap gap-1.5 items-center">
                          {ABSENCE_PRESETS.map((p) => (
                            <button
                              key={p.mins}
                              type="button"
                              onClick={() => setMaxAbsenceMinutes(p.mins)}
                              className={`px-2 py-1 rounded-lg text-[11px] font-semibold border ${
                                maxAbsenceMinutes === p.mins
                                  ? 'bg-indigo-600 text-white border-indigo-700'
                                  : 'bg-white text-slate-700 border-slate-300'
                              }`}
                            >
                              {p.label}
                            </button>
                          ))}
                          <input
                            type="number"
                            min={5}
                            max={1440}
                            value={maxAbsenceMinutes}
                            onChange={(e) => setMaxAbsenceMinutes(Math.max(5, Number(e.target.value) || 30))}
                            className="w-20 px-2 py-1 border border-slate-300 rounded-lg bg-white font-mono text-[11px]"
                            title="Số phút tùy chỉnh"
                          />
                          <span className="text-[11px] text-slate-500">phút</span>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Advanced Hysteresis & Accuracy Settings */}
              <div className="border-t border-slate-200 pt-3">
                <button
                  type="button"
                  onClick={() => setShowAdvanced((v) => !v)}
                  className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 hover:text-blue-700"
                >
                  <Sliders className="h-3.5 w-3.5" />
                  {showAdvanced ? 'Ẩn cấu hình chống cảnh báo giả (Hysteresis)' : 'Cấu hình nâng cao (Accuracy & Hysteresis)'}
                </button>
                {showAdvanced && (
                  <div className="mt-3 grid grid-cols-2 gap-3 text-xs bg-slate-50 p-3 rounded-xl border border-slate-200">
                    <div>
                      <label className="block text-slate-600 mb-1">Số mẫu xác nhận VÀO</label>
                      <input
                        type="number"
                        min={1}
                        max={10}
                        value={enterSamples}
                        onChange={(e) => setEnterSamples(Number(e.target.value) || 2)}
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div>
                      <label className="block text-slate-600 mb-1">Số mẫu xác nhận RA</label>
                      <input
                        type="number"
                        min={1}
                        max={10}
                        value={exitSamples}
                        onChange={(e) => setExitSamples(Number(e.target.value) || 2)}
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div>
                      <label className="block text-slate-600 mb-1">Thời gian xác nhận (giây)</label>
                      <input
                        type="number"
                        min={0}
                        max={600}
                        value={confirmDurationSec}
                        onChange={(e) => setConfirmDurationSec(Number(e.target.value) || 0)}
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div>
                      <label className="block text-slate-600 mb-1">Sai số GPS tối đa (m)</label>
                      <input
                        type="number"
                        min={5}
                        max={500}
                        value={maxAccuracyM}
                        onChange={(e) => setMaxAccuracyM(Number(e.target.value) || 50)}
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div>
                      <label className="block text-slate-600 mb-1">Entry Buffer (m, trống = tự động)</label>
                      <input
                        type="number"
                        min={0}
                        max={500}
                        value={entryBufferM}
                        onChange={(e) => setEntryBufferM(e.target.value)}
                        placeholder="Tự tính theo R"
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div>
                      <label className="block text-slate-600 mb-1">Exit Buffer (m, trống = tự động)</label>
                      <input
                        type="number"
                        min={0}
                        max={500}
                        value={exitBufferM}
                        onChange={(e) => setExitBufferM(e.target.value)}
                        placeholder="Tự tính theo R"
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                    <div className="col-span-2">
                      <label className="block text-slate-600 mb-1">Ngưỡng mất tín hiệu STALE (giây)</label>
                      <input
                        type="number"
                        min={30}
                        max={86400}
                        value={staleTimeoutSec}
                        onChange={(e) => setStaleTimeoutSec(Number(e.target.value) || 300)}
                        className="w-full px-2 py-1.5 border border-slate-300 rounded-lg bg-white"
                      />
                    </div>
                  </div>
                )}
              </div>

              <button
                type="submit"
                disabled={saving || !canManage}
                className="w-full py-2.5 bg-blue-600 hover:bg-blue-700 disabled:bg-slate-300 text-white font-bold text-sm rounded-xl shadow-sm transition"
              >
                {saving ? 'Đang lưu...' : editingId ? 'Lưu thay đổi vùng an toàn' : 'Tạo vùng an toàn'}
              </button>
            </form>
          </div>
        </div>
    </div>
  );
};
