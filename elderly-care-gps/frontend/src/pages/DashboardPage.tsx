import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  Bell,
  Check,
  ChevronDown,
  Clock,
  Home,
  MapPin,
  Maximize2,
  RefreshCw,
  Shield,
  UserRound,
  Wifi,
  WifiOff,
} from 'lucide-react';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import { api, ApiError } from '../services/api';
import { GpsWebSocketClient, WsConnectionState } from '../services/wsClient';
import { CurrentActivityResponse, DailyActivitySummaryResponse } from '../types/activity';
import {
  AbsenceStatusInfo,
  AlertItem,
  Device,
  GeofenceEventItem,
  GeofenceSummary,
  HistoryGapItem,
  LocationRecord,
  LocationSummary,
  WsEventEnvelope,
} from '../types/gps';
import {
  formatCoordinate,
  formatDistance,
  formatSpeed,
  formatVietnamTime,
  getQualityLabel,
} from '../utils/format';

function formatMinutesVi(mins: number): string {
  const total = Math.max(0, Math.round(mins));
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (h > 0 && m > 0) return `${h} giờ ${m} phút`;
  if (h > 0) return `${h} giờ`;
  return `${m} phút`;
}

export const DashboardPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [latest, setLatest] = useState<LocationRecord | null>(null);
  const [history, setHistory] = useState<LocationRecord[]>([]);
  const [segments, setSegments] = useState<string[][]>([]);
  const [gaps, setGaps] = useState<HistoryGapItem[]>([]);
  const [summary, setSummary] = useState<LocationSummary | null>(null);
  const [geofenceSummary, setGeofenceSummary] = useState<GeofenceSummary | null>(null);
  const [absenceStatus, setAbsenceStatus] = useState<AbsenceStatusInfo | null>(null);
  const [recentAlerts, setRecentAlerts] = useState<AlertItem[]>([]);
  const [currentActivity, setCurrentActivity] = useState<CurrentActivityResponse | null>(null);
  const [dailyActivity, setDailyActivity] = useState<DailyActivitySummaryResponse | null>(null);
  const [wsState, setWsState] = useState<WsConnectionState>('disconnected');
  const [loading, setLoading] = useState(true);
  const [showZones, setShowZones] = useState(true);
  const [showTechDetails, setShowTechDetails] = useState(false);

  // Best trajectory for end-users (auto-loaded cleanly without clutter)
  const [showMapMatched, setShowMapMatched] = useState(false);
  const [mapMatchingLoading, setMapMatchingLoading] = useState(false);
  const [filteredPolylines, setFilteredPolylines] = useState<[number, number][][]>([]);
  const [matchedPolylines, setMatchedPolylines] = useState<[number, number][][]>([]);
  const [matchedConfidence, setMatchedConfidence] = useState<number | null>(null);
  const [matchedDistanceM, setMatchedDistanceM] = useState<number | null>(null);

  const wsClientRef = useRef<GpsWebSocketClient | null>(null);
  const seenEventIdsRef = useRef<Set<string>>(new Set());

  const loadDevices = useCallback(async () => {
    if (!user) {
      setLoading(false);
      return;
    }
    try {
      const list = await api.listDevices();
      setDevices(list);
      if (list.length > 0 && !selectedDeviceId) {
        const preferred =
          list.find((d) => !d.is_simulated && d.status?.connection_status === 'ONLINE') ||
          list.find((d) => d.status?.connection_status === 'ONLINE') ||
          list.find((d) => !d.is_simulated) ||
          list[0];
        setSelectedDeviceId(preferred.id);
      }
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tải danh sách thiết bị.');
    } finally {
      setLoading(false);
    }
  }, [user, selectedDeviceId, addToast]);

  const loadDeviceData = useCallback(async (devId: string) => {
    if (!devId) return;
    try {
      const [loc, hist, sum, gfSum, absSt, alerts, curAct, dayAct] = await Promise.all([
        api.getLatestLocation(devId),
        api.getHistory(devId, { mode: 'filtered', page: 1, page_size: 200 }),
        api.getSummary(devId),
        api.getGeofenceSummary(devId).catch(() => null),
        api.getAbsenceStatus(devId).catch(() => null),
        api.listAlerts({ device_id: devId, limit: 6 }).catch(() => []),
        api.getCurrentActivity(devId).catch(() => null),
        api.getDailyActivity(devId).catch(() => null),
      ]);
      setLatest(loc);
      setHistory(hist.items);
      setSegments(hist.segments);
      setGaps(hist.gaps || []);
      setSummary(sum);
      setGeofenceSummary(gfSum);
      setAbsenceStatus(absSt);
      setRecentAlerts(alerts);
      setCurrentActivity(curAct);
      setDailyActivity(dayAct);
    } catch {
      // handled gracefully
    }
  }, []);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  useEffect(() => {
    if (user && selectedDeviceId) void loadDeviceData(selectedDeviceId);
  }, [user, selectedDeviceId, loadDeviceData]);

  // Load best smooth/road-matched trajectory quietly for end-users
  useEffect(() => {
    let cancelled = false;
    setShowMapMatched(false);
    setFilteredPolylines([]);
    setMatchedPolylines([]);
    if (!user || !selectedDeviceId || history.length < 2) return;

    setMapMatchingLoading(true);
    api
      .compareAnalysis({
        device_id: selectedDeviceId,
        algorithms: ['kalman_adaptive_drift', 'kalman_adaptive_drift_map_matching'],
      })
      .then((res) => {
        if (cancelled) return;
        const flt = res.results['kalman_adaptive_drift'];
        if (flt && flt.segments.length > 0) {
          const byId = new Map(flt.points.map((p) => [p.event_id, p]));
          setFilteredPolylines(
            flt.segments
              .map((ids) =>
                ids
                  .map((id) => byId.get(id))
                  .filter((p): p is NonNullable<typeof p> => Boolean(p))
                  .map((p) => [p.latitude, p.longitude] as [number, number])
              )
              .filter((pts) => pts.length >= 2)
          );
        }
        const mm = res.results['kalman_adaptive_drift_map_matching'];
        if (mm && mm.matched_route_polylines && mm.matched_route_polylines.length > 0) {
          setMatchedPolylines(mm.matched_route_polylines);
          setMatchedConfidence(mm.metrics.map_match_confidence ?? null);
          setMatchedDistanceM(mm.metrics.matched_route_distance_m ?? null);
          setShowMapMatched(true);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setMapMatchingLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [user, selectedDeviceId, history.length]);

  // Live WebSocket subscription
  useEffect(() => {
    if (!user || !selectedDeviceId) return;
    const client = new GpsWebSocketClient({
      deviceId: selectedDeviceId,
      onStateChange: setWsState,
      onResyncNeeded: () => {
        void loadDeviceData(selectedDeviceId);
      },
      onEvent: (ev: WsEventEnvelope) => {
        if (ev.event_type === 'LOCATION_UPDATED' && ev.payload.location) {
          setLatest(ev.payload.location as unknown as LocationRecord);
          void loadDeviceData(selectedDeviceId);
        } else if (ev.event_type === 'ACTIVITY_UPDATED') {
          void api.getCurrentActivity(selectedDeviceId).then(setCurrentActivity).catch(() => {});
          void api.getDailyActivity(selectedDeviceId).then(setDailyActivity).catch(() => {});
        } else if (ev.event_type === 'ALERT_CREATED') {
          if (!seenEventIdsRef.current.has(ev.event_id)) {
            seenEventIdsRef.current.add(ev.event_id);
            const al = ev.payload.alert as AlertItem | undefined;
            if (al && (al.severity === 'WARNING' || al.severity === 'CRITICAL')) {
              addToast('warning', al.title);
            }
          }
          void loadDeviceData(selectedDeviceId);
        } else if (ev.event_type === 'GEOFENCE_ENTER' || ev.event_type === 'GEOFENCE_EXIT') {
          if (!seenEventIdsRef.current.has(ev.event_id)) {
            seenEventIdsRef.current.add(ev.event_id);
            const gfe = ev.payload.geofence_event as GeofenceEventItem | undefined;
            const zoneName = gfe?.geofence_name || 'vùng an toàn';
            if (ev.event_type === 'GEOFENCE_EXIT') {
              addToast('warning', `Đã rời khỏi ${zoneName}`);
            } else {
              addToast('success', `Đã trở về ${zoneName}`);
            }
          }
          void loadDeviceData(selectedDeviceId);
        }
      },
    });
    wsClientRef.current = client;
    void client.connect();
    return () => {
      client.disconnect();
      wsClientRef.current = null;
    };
  }, [user, selectedDeviceId, loadDeviceData, addToast]);

  const handleQuickAck = async (al: AlertItem) => {
    try {
      await api.acknowledgeAlert(al.id);
      addToast('success', 'Đã tiếp nhận cảnh báo.');
      if (selectedDeviceId) void loadDeviceData(selectedDeviceId);
    } catch {
      addToast('error', 'Không thể tiếp nhận cảnh báo.');
    }
  };

  if (!user) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center space-y-3 max-w-lg mx-auto mt-8 shadow-sm">
        <UserRound className="h-10 w-10 text-blue-600 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">Vui lòng chọn vai trò Người thân</h2>
        <p className="text-sm text-slate-600">
          Chọn vai trò Người thân ở trang chủ để theo dõi vị trí và nhận cảnh báo an toàn.
        </p>
        <Link
          to="/"
          className="inline-block px-5 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-xl hover:bg-blue-700"
        >
          Về trang chọn vai trò
        </Link>
      </div>
    );
  }

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId);
  const unackAlerts = recentAlerts.filter((a) => a.status === 'NEW');

  // Honest presence & GPS status strictly from Backend API
  const gpsStatus = absenceStatus?.gps_signal_status || (latest ? 'UPDATING' : 'NO_DATA');
  const presence = absenceStatus?.presence_status || 'UNKNOWN';
  const hasHomeZone = Boolean(
    absenceStatus?.home_geofence_id ||
      (geofenceSummary?.zones || []).some((z) => z.is_primary_home || z.category === 'HOME')
  );
  const totalZonesCount = (geofenceSummary?.zones || []).length;

  const formatStaleAge = (mins: number | null | undefined) => {
    if (mins == null || !Number.isFinite(mins)) return 'lâu';
    if (mins >= 1440) {
      const days = Math.floor(mins / 1440);
      const hrs = Math.floor((mins % 1440) / 60);
      return hrs > 0 ? `${days} ngày ${hrs} giờ` : `${days} ngày`;
    }
    return formatMinutesVi(mins);
  };

  const safetyHero =
    gpsStatus === 'STALE'
      ? {
          label: 'Chưa xác định vị trí (Mất cập nhật GPS)',
          sub: `Không có tín hiệu GPS mới trong ${formatStaleAge(absenceStatus?.signal_age_minutes)}`,
          badge: 'bg-rose-100 text-rose-800 border-rose-200',
          dot: 'bg-rose-500',
        }
      : gpsStatus === 'NO_DATA'
      ? {
          label: 'Chưa có dữ liệu GPS',
          sub: 'Thiết bị chưa gửi tọa độ nào lên hệ thống',
          badge: 'bg-slate-100 text-slate-700 border-slate-200',
          dot: 'bg-slate-400',
        }
      : presence === 'AT_HOME'
      ? {
          label: 'Đang ở nhà',
          sub: absenceStatus?.home_geofence_name || 'Trong vùng Nhà riêng',
          badge: 'bg-emerald-100 text-emerald-800 border-emerald-200',
          dot: 'bg-emerald-500',
        }
      : presence === 'AWAY_FROM_HOME'
      ? {
          label: 'Đang ở ngoài nhà',
          sub: absenceStatus?.active_session
            ? `Rời nhà lúc ${formatVietnamTime(absenceStatus.active_session.started_at)}`
            : 'Ngoài vùng Nhà riêng',
          badge: 'bg-amber-100 text-amber-900 border-amber-200',
          dot: 'bg-amber-500',
        }
      : {
          label: 'Chưa xác định vị trí',
          sub: hasHomeZone
            ? 'Vị trí đang ở vùng giao sai số hoặc chưa xác nhận'
            : 'Chưa thiết lập vùng Nhà riêng (HOME)',
          badge: 'bg-slate-100 text-slate-700 border-slate-200',
          dot: 'bg-slate-400',
        };

  // Distinct GPS device status vs WebSocket server connection (never claim GPS is online just because WS is connected!)
  const deviceSignalBadge =
    wsState !== 'connected'
      ? { label: 'Mất kết nối máy chủ', cls: 'bg-slate-100 text-slate-600 border-slate-200', live: false }
      : gpsStatus === 'UPDATING'
      ? { label: 'GPS đang cập nhật', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200', live: true }
      : gpsStatus === 'STALE'
      ? { label: 'GPS ngừng cập nhật', cls: 'bg-rose-50 text-rose-700 border-rose-200', live: false }
      : { label: 'Chưa có tín hiệu GPS', cls: 'bg-slate-100 text-slate-600 border-slate-200', live: false };

  return (
    <div className="space-y-5 min-w-0">
      {loading ? (
        <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-sm text-slate-500">
          Đang tải thông tin theo dõi...
        </div>
      ) : devices.length === 0 ? (
        <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center space-y-3 shadow-sm">
          <MapPin className="h-10 w-10 text-slate-400 mx-auto" />
          <h3 className="font-bold text-slate-900">Chưa có thiết bị nào được ghép nối</h3>
          <p className="text-sm text-slate-600">Hãy thêm điện thoại của người cao tuổi để bắt đầu theo dõi.</p>
          <Link
            to="/devices"
            className="inline-block px-4 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-xl hover:bg-blue-700"
          >
            Thêm thiết bị ngay
          </Link>
        </div>
      ) : (
        <>
          {/* 1. Hero Elderly Safety Summary */}
          <section className="bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 shadow-sm">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 min-w-0">
              {/* Elderly & Device Selector (strictly bounded for iPhone 390px) */}
              <div className="flex items-start sm:items-center gap-3 min-w-0 flex-1">
                <div className="h-11 w-11 sm:h-12 sm:w-12 rounded-2xl bg-gradient-to-br from-blue-50 to-teal-50 border border-blue-100 flex items-center justify-center text-blue-700 shrink-0">
                  <UserRound className="h-5 w-5 sm:h-6 sm:w-6" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <select
                      aria-label="Chọn người cao tuổi hoặc thiết bị"
                      value={selectedDeviceId}
                      onChange={(e) => setSelectedDeviceId(e.target.value)}
                      className="w-full sm:w-auto max-w-full min-w-0 truncate text-sm sm:text-base font-bold text-slate-900 bg-transparent border-b border-dashed border-slate-300 focus:outline-none focus:border-blue-500 pr-2 py-0.5"
                    >
                      {devices.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.device_name}
                          {d.external_device_id ? ` (${d.external_device_id})` : ''}
                        </option>
                      ))}
                    </select>
                    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border ${safetyHero.badge}`}>
                      <span className={`h-2 w-2 rounded-full shrink-0 ${safetyHero.dot}`} />
                      {safetyHero.label}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-1 break-words">{safetyHero.sub}</p>
                </div>
              </div>

              {/* Essential Live Signals (Absence Timer + Last Update + Honest GPS Signal Status) */}
              <div className="flex flex-wrap items-center gap-2.5 text-xs shrink-0">
                {absenceStatus?.active_session && gpsStatus !== 'NO_DATA' && (
                  <div className="px-3 py-2 rounded-xl bg-amber-50 border border-amber-200 text-amber-950">
                    <div className="text-[11px] text-amber-700">Đã vắng nhà</div>
                    <div className="font-bold text-sm">
                      {formatMinutesVi(absenceStatus.active_session.elapsed_minutes)}
                      {absenceStatus.active_session.remaining_minutes != null &&
                        absenceStatus.active_session.remaining_minutes > 0 && (
                          <span className="font-normal text-xs text-amber-800">
                            {' '}· Cảnh báo sau {formatMinutesVi(absenceStatus.active_session.remaining_minutes)}
                          </span>
                        )}
                    </div>
                  </div>
                )}

                <div className="px-3 py-2 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-[11px] text-slate-500 flex items-center gap-1">
                    <Clock className="h-3 w-3" /> Tọa độ cuối
                  </div>
                  <div className="font-semibold text-slate-900 mt-0.5">
                    {latest?.recorded_at ? formatVietnamTime(latest.recorded_at) : 'Chưa có'}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  <span
                    title={
                      wsState === 'connected'
                        ? 'Máy chủ WebSocket đã kết nối; trạng thái hiển thị phản ánh tín hiệu GPS thực tế của thiết bị.'
                        : 'Đang kết nối lại máy chủ...'
                    }
                    className={`inline-flex items-center gap-1 px-2.5 py-2 rounded-xl text-xs font-semibold border ${deviceSignalBadge.cls}`}
                  >
                    {deviceSignalBadge.live ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
                    {deviceSignalBadge.label}
                  </span>
                  <button
                    type="button"
                    onClick={() => void loadDeviceData(selectedDeviceId)}
                    className="p-2 rounded-xl border border-slate-200 hover:bg-slate-100 text-slate-600"
                    title="Làm mới dữ liệu"
                  >
                    <RefreshCw className="h-4 w-4" />
                  </button>
                </div>
              </div>
            </div>
          </section>

          {/* 2. Main Split: Map (Primary Visual) + Actionable Alerts Sidebar */}
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 min-w-0">
            {/* Map Column */}
            <div className="xl:col-span-8 space-y-3 min-w-0">
              <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                <div className="flex flex-wrap items-center gap-2 min-w-0">
                  <h2 className="text-sm font-bold text-slate-900">Vị trí gần nhất &amp; Vùng an toàn</h2>
                  {totalZonesCount > 0 ? (
                    <button
                      type="button"
                      onClick={() => setShowZones((v) => !v)}
                      className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                        showZones
                          ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                          : 'bg-white text-slate-500 border-slate-200'
                      }`}
                    >
                      {showZones
                        ? hasHomeZone
                          ? 'Đang hiển thị vùng nhà riêng'
                          : `Đang hiển thị vùng an toàn (${totalZonesCount})`
                        : 'Ẩn lớp vùng an toàn'}
                    </button>
                  ) : (
                    <Link
                      to="/geofences"
                      className="px-2.5 py-1 rounded-lg text-[11px] font-semibold border border-slate-200 bg-slate-50 text-slate-600 hover:text-blue-700"
                    >
                      Chưa thiết lập vùng nhà riêng
                    </Link>
                  )}
                </div>
                <Link
                  to="/map"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 hover:text-blue-800 shrink-0"
                >
                  <Maximize2 className="h-3.5 w-3.5" /> Mở bản đồ lớn
                </Link>
              </div>

              <GpsMap
                deviceName={selectedDevice?.device_name}
                isSimulated={selectedDevice?.is_simulated}
                connectionStatus={selectedDevice?.status?.connection_status || 'UNKNOWN'}
                estimatedDistanceM={summary?.estimated_distance_m ?? null}
                latestLocation={latest}
                historyRecords={history}
                segments={segments}
                gaps={gaps}
                filteredPolylines={filteredPolylines}
                matchedPolylines={matchedPolylines}
                matchedConfidence={matchedConfidence}
                matchedDistanceM={matchedDistanceM}
                showMapMatched={showMapMatched}
                onToggleMapMatched={() => setShowMapMatched((v) => !v)}
                mapMatchingLoading={mapMatchingLoading}
                geofences={showZones ? geofenceSummary?.zones || [] : []}
                heightClass="h-[480px] sm:h-[520px]"
              />
            </div>

            {/* Right Column: Realtime Activity + Actionable Alerts + Home Zone + Collapsible Technical Details */}
            <div className="xl:col-span-4 space-y-4">
              {/* Smart Activity Realtime Card (Phase 6) */}
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Activity className="h-4 w-4 text-blue-600" />
                    <h3 className="font-bold text-sm text-slate-900">Hoạt động hiện tại</h3>
                  </div>
                  <Link to="/activity" className="text-xs font-semibold text-blue-600 hover:underline">
                    Chi tiết ngày
                  </Link>
                </div>

                {currentActivity ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border ${
                          currentActivity.activity_type === 'WALKING'
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : currentActivity.activity_type === 'FAST_MOVING'
                            ? 'bg-blue-50 text-blue-700 border-blue-200'
                            : currentActivity.activity_type === 'SIGNAL_LOST'
                            ? 'bg-rose-50 text-rose-700 border-rose-200'
                            : 'bg-slate-100 text-slate-700 border-slate-200'
                        }`}
                      >
                        {currentActivity.activity_label_vi}
                      </span>
                      <span className="text-xs font-semibold text-slate-700">
                        {currentActivity.speed_kmh != null
                          ? `${currentActivity.speed_kmh.toFixed(1)} km/h`
                          : '—'}
                      </span>
                    </div>
                    <div className="text-xs text-slate-600">
                      Vị trí: <strong className="text-slate-900">{currentActivity.location_label}</strong>
                    </div>
                    {dailyActivity && (
                      <div className="grid grid-cols-3 gap-2 pt-2 border-t border-slate-100 text-[11px]">
                        <div>
                          <div className="text-slate-400">Hôm nay</div>
                          <div className="font-bold text-slate-900">
                            {formatDistance(dailyActivity.total_distance_m)}
                          </div>
                        </div>
                        <div>
                          <div className="text-slate-400">Đi bộ</div>
                          <div className="font-bold text-emerald-700">
                            {Math.round(dailyActivity.motion_distribution.walking_sec / 60)} phút
                          </div>
                        </div>
                        <div>
                          <div className="text-slate-400">Điểm dừng</div>
                          <div className="font-bold text-slate-900">
                            {dailyActivity.stay_points_count} điểm
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="text-xs text-slate-400 py-2">Chưa có dữ liệu hoạt động.</div>
                )}
              </div>

              {/* Alerts Card */}
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Bell className="h-4 w-4 text-rose-600" />
                    <h3 className="font-bold text-sm text-slate-900">Cảnh báo gần đây</h3>
                    {unackAlerts.length > 0 && (
                      <span className="px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 text-[11px] font-bold">
                        {unackAlerts.length} mới
                      </span>
                    )}
                  </div>
                  <Link to="/alerts" className="text-xs font-semibold text-blue-600 hover:underline">
                    Xem tất cả
                  </Link>
                </div>

                {recentAlerts.length === 0 ? (
                  <div className="py-6 text-center text-xs text-slate-500 bg-slate-50 rounded-xl">
                    Hiện chưa có cảnh báo nào cần xử lý.
                  </div>
                ) : (
                  <div className="space-y-2">
                    {recentAlerts.slice(0, 4).map((al) => (
                      <div
                        key={al.id}
                        className={`p-3 rounded-xl border text-xs ${
                          al.status === 'NEW'
                            ? 'bg-rose-50/50 border-rose-200'
                            : 'bg-slate-50 border-slate-200'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <Link to={`/alerts?alert_id=${al.id}`} className="font-semibold text-slate-900 hover:text-blue-700">
                            {al.title}
                          </Link>
                          <span className="text-[10px] text-slate-500 shrink-0">
                            {formatVietnamTime(al.created_at)}
                          </span>
                        </div>
                        <div className="mt-2 flex items-center justify-between">
                          <span className="text-[11px] text-slate-500">
                            {al.status === 'NEW' ? 'Chưa tiếp nhận' : al.status === 'ACKNOWLEDGED' ? 'Đang xử lý' : 'Đã xong'}
                          </span>
                          {al.status === 'NEW' && (
                            <button
                              type="button"
                              onClick={() => void handleQuickAck(al)}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-[11px] font-semibold"
                            >
                              <Check className="h-3 w-3" /> Tiếp nhận
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Safe Zone Quick Card */}
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Home className="h-4 w-4 text-emerald-600" />
                    <h3 className="font-bold text-sm text-slate-900">Vùng Nhà riêng (HOME)</h3>
                  </div>
                  <Link to="/geofences" className="text-xs font-semibold text-blue-600 hover:underline">
                    Thiết lập
                  </Link>
                </div>
                {absenceStatus?.home_geofence_name ? (
                  <div className="text-xs text-slate-600 space-y-1">
                    <div>
                      Địa điểm: <strong className="text-slate-900">{absenceStatus.home_geofence_name}</strong> (bán kính{' '}
                      {absenceStatus.home_radius_m} m)
                    </div>
                    <div>
                      Cảnh báo vắng nhà:{' '}
                      <strong>
                        {absenceStatus.prolonged_absence_enabled
                          ? `Bật (quá ${formatMinutesVi(absenceStatus.max_absence_minutes)})`
                          : 'Đang tắt'}
                      </strong>
                    </div>
                  </div>
                ) : (
                  <div className="text-xs text-slate-500">
                    Chưa có vùng HOME chính.{' '}
                    <Link to="/geofences" className="text-blue-600 font-semibold underline">
                      Tạo ngay
                    </Link>{' '}
                    để nhận cảnh báo khi người cao tuổi rời nhà quá lâu.
                  </div>
                )}
              </div>

              {/* Collapsible Technical Location Details (hidden by default for clean Caregiver UX) */}
              <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
                <button
                  type="button"
                  onClick={() => setShowTechDetails((v) => !v)}
                  className="w-full px-4 py-3 flex items-center justify-between text-xs font-semibold text-slate-600 hover:bg-slate-50"
                >
                  <span className="flex items-center gap-2">
                    <Shield className="h-3.5 w-3.5 text-slate-400" /> Chi tiết kỹ thuật vị trí
                  </span>
                  <ChevronDown className={`h-4 w-4 transition ${showTechDetails ? 'rotate-180' : ''}`} />
                </button>
                {showTechDetails && (
                  <div className="px-4 pb-4 pt-1 border-t border-slate-100 text-xs space-y-1.5 text-slate-600">
                    <div className="flex justify-between">
                      <span>Tọa độ:</span>
                      <span className="font-mono text-slate-800">
                        {latest ? `${formatCoordinate(latest.latitude)}, ${formatCoordinate(latest.longitude)}` : 'N/A'}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span>Sai số thiết bị báo cáo:</span>
                      <span className="font-semibold text-slate-800">
                        {latest?.accuracy_m != null
                          ? `±${latest.accuracy_m.toFixed(1)} m (${getQualityLabel(latest.quality_status).label})`
                          : 'N/A'}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span>Tốc độ báo cáo:</span>
                      <span>{formatSpeed(latest?.speed_mps)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span>Quãng đường ước tính:</span>
                      <span>{formatDistance(summary?.estimated_distance_m)}</span>
                    </div>
                    <p className="text-[11px] text-slate-400 pt-1">
                      Lưu ý: Sai số thiết bị báo cáo là bán kính ước lượng của hệ điều hành, không đảm bảo độ chính xác tuyệt đối.
                    </p>
                  </div>
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
