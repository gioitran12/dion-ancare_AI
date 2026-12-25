import React, { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import 'leaflet/dist/leaflet.css';
import { CircleMarker, MapContainer, Popup, TileLayer } from 'react-leaflet';
import {
  Bell,
  BellOff,
  BellRing,
  Download,
  MapPin,
  RefreshCw,
  Search,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { api, ApiError } from '../services/api';
import {
  AlertItem,
  AlertStats,
  AlertStatus,
  AlertType,
  Device,
  PushConfigInfo,
} from '../types/gps';
import { formatCoordinate, formatVietnamTime } from '../utils/format';
import {
  isBrowserPushSupported,
  subscribeBrowserWebPush,
  unsubscribeBrowserWebPush,
} from '../utils/webPush';

const ALERT_TYPE_LABELS: Record<AlertType, string> = {
  GEOFENCE_EXIT: 'Rời vùng an toàn',
  GEOFENCE_ENTER: 'Đã trở về',
  PROLONGED_ABSENCE: 'Vắng nhà quá lâu',
  GPS_SIGNAL_LOST: 'Mất tín hiệu GPS',
  GPS_SIGNAL_RECOVERED: 'GPS hoạt động lại',
  EMERGENCY_SOS: 'Khẩn cấp SOS',
  UNUSUAL_ACTIVITY: 'Hoạt động bất thường',
  ROUTE_DEVIATION: 'Lệch lộ trình',
};

export const AlertsPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [searchParams] = useSearchParams();
  const [devices, setDevices] = useState<Device[]>([]);
  const [stats, setStats] = useState<AlertStats | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [selectedAlert, setSelectedAlert] = useState<AlertItem | null>(null);
  const [resolutionNote, setResolutionNote] = useState('');
  const [loading, setLoading] = useState(false);

  // Filters
  const [filterDeviceId, setFilterDeviceId] = useState('');
  const [filterType, setFilterType] = useState<'' | AlertType>('');
  const [filterStatus, setFilterStatus] = useState<'' | AlertStatus>('');
  const [searchText, setSearchText] = useState('');
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');

  // Web Push state
  const [pushConfig, setPushConfig] = useState<PushConfigInfo | null>(null);
  const [pushBusy, setPushBusy] = useState(false);
  const browserPushOk = isBrowserPushSupported();

  const canResolve = user && (user.role === 'caregiver' || user.role === 'admin');

  const loadAll = useCallback(async () => {
    if (!user) return;
    setLoading(true);
    try {
      const fromIso = fromDate ? new Date(`${fromDate}T00:00:00+07:00`).toISOString() : undefined;
      const toIso = toDate ? new Date(`${toDate}T23:59:59+07:00`).toISOString() : undefined;
      const [devs, st, list, pcfg] = await Promise.all([
        api.listDevices().catch(() => []),
        api.getAlertStats(),
        api.listAlerts({
          device_id: filterDeviceId || undefined,
          alert_type: filterType || undefined,
          status: filterStatus || undefined,
          q: searchText.trim() || undefined,
          from: fromIso,
          to: toIso,
        }),
        api.getPushConfig().catch(() => null),
      ]);
      setDevices(devs);
      setStats(st);
      setAlerts(list);
      setPushConfig(pcfg);

      const urlAlertId = searchParams.get('alert_id');
      if (urlAlertId) {
        const found = list.find((a) => a.id === urlAlertId);
        if (found) setSelectedAlert(found);
      } else if (selectedAlert) {
        const refreshed = list.find((a) => a.id === selectedAlert.id);
        if (refreshed) setSelectedAlert(refreshed);
      }
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tải Trung tâm Cảnh báo.');
    } finally {
      setLoading(false);
    }
  }, [user, filterDeviceId, filterType, filterStatus, searchText, fromDate, toDate, addToast, searchParams]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSelectAlert = async (al: AlertItem) => {
    setSelectedAlert(al);
    setResolutionNote(al.resolution_note || '');
    if (!al.is_read_by_me) {
      try {
        const updated = await api.markAlertRead(al.id);
        setSelectedAlert(updated);
        setAlerts((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
        const st = await api.getAlertStats();
        setStats(st);
      } catch {
        // ignore
      }
    }
  };

  const handleAcknowledge = async (al: AlertItem) => {
    try {
      const updated = await api.acknowledgeAlert(al.id);
      setSelectedAlert(updated);
      addToast('success', 'Đã tiếp nhận cảnh báo.');
      await loadAll();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tiếp nhận cảnh báo.');
    }
  };

  const handleResolve = async (al: AlertItem) => {
    try {
      const updated = await api.resolveAlert(al.id, resolutionNote);
      setSelectedAlert(updated);
      addToast('success', 'Đã đánh dấu cảnh báo là Đã giải quyết.');
      await loadAll();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể cập nhật trạng thái xử lý.');
    }
  };

  const handleEnablePush = async () => {
    if (!pushConfig?.vapid_public_key) {
      addToast('warning', 'Máy chủ chưa sẵn sàng khóa VAPID Web Push.');
      return;
    }
    setPushBusy(true);
    try {
      await subscribeBrowserWebPush(pushConfig.vapid_public_key);
      addToast('success', 'Đã đăng ký nhận thông báo Web Push trên thiết bị này.');
      await loadAll();
    } catch (err) {
      addToast('error', err instanceof Error ? err.message : 'Không thể bật Web Push.');
    } finally {
      setPushBusy(false);
    }
  };

  const handleDisablePush = async () => {
    setPushBusy(true);
    try {
      await unsubscribeBrowserWebPush();
      await api.togglePush(false);
      addToast('info', 'Đã tạm tắt thông báo Web Push.');
      await loadAll();
    } catch {
      addToast('error', 'Không thể tắt Web Push.');
    } finally {
      setPushBusy(false);
    }
  };

  const handleExportCsv = async () => {
    try {
      const blob = await api.exportAlertsCsvBlob({
        device_id: filterDeviceId || undefined,
        alert_type: filterType || undefined,
        status: filterStatus || undefined,
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'safety_alerts.csv';
      a.click();
      URL.revokeObjectURL(url);
      addToast('success', 'Đã xuất danh sách cảnh báo (CSV).');
    } catch {
      addToast('error', 'Không thể xuất file CSV.');
    }
  };

  // Clean technical jargon from legacy alert messages for readability
  const formatReadableMessage = (msg: string) => {
    const cleaned = msg
      .replace(/\.?\s*Khoảng cách tâm:.*$/i, '.')
      .replace(/\.?\s*Sai số GPS mới nhất:.*$/i, '.')
      .replace(/\.?\s*\(vượt ngưỡng [^)]+\)/i, '')
      .replace(/\.\./g, '.')
      .trim();
    return cleaned || msg;
  };

  const [showFilters, setShowFilters] = useState(false);
  const [showTechDetail, setShowTechDetail] = useState(false);

  const alertVisual = (type: AlertType) => {
    switch (type) {
      case 'PROLONGED_ABSENCE':
        return { dot: 'bg-rose-500', softBg: 'bg-rose-50', text: 'text-rose-700', label: 'Vắng nhà quá lâu' };
      case 'GEOFENCE_EXIT':
        return { dot: 'bg-amber-500', softBg: 'bg-amber-50', text: 'text-amber-700', label: 'Rời vùng an toàn' };
      case 'GEOFENCE_ENTER':
        return { dot: 'bg-emerald-500', softBg: 'bg-emerald-50', text: 'text-emerald-700', label: 'Đã trở về' };
      case 'GPS_SIGNAL_LOST':
        return { dot: 'bg-orange-500', softBg: 'bg-orange-50', text: 'text-orange-700', label: 'Mất tín hiệu GPS' };
      case 'GPS_SIGNAL_RECOVERED':
        return { dot: 'bg-teal-500', softBg: 'bg-teal-50', text: 'text-teal-700', label: 'GPS hoạt động lại' };
      default:
        return { dot: 'bg-slate-400', softBg: 'bg-slate-100', text: 'text-slate-700', label: 'Thông báo' };
    }
  };

  return (
    <div className="space-y-4">
      {/* Clean, Minimal Header */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-rose-50 flex items-center justify-center">
              <BellRing className="h-5 w-5 text-rose-600" />
            </div>
            <div>
              <h2 className="text-base sm:text-lg font-bold text-slate-900">Thông báo & Cảnh báo</h2>
              <p className="text-xs text-slate-500">
                Theo dõi rời/về nhà, vắng nhà quá lâu và trạng thái tín hiệu GPS
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {browserPushOk && pushConfig?.web_push_supported_by_server && (
              <button
                type="button"
                disabled={pushBusy}
                onClick={() =>
                  void ((pushConfig.active_subscriptions_count ?? 0) > 0 ? handleDisablePush() : handleEnablePush())
                }
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                  (pushConfig.active_subscriptions_count ?? 0) > 0
                    ? 'bg-blue-50 border-blue-200 text-blue-700 hover:bg-blue-100'
                    : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
                }`}
              >
                {(pushConfig.active_subscriptions_count ?? 0) > 0 ? (
                  <>
                    <Bell className="h-3.5 w-3.5" /> Thông báo đẩy: Đang bật
                  </>
                ) : (
                  <>
                    <BellOff className="h-3.5 w-3.5" /> Bật thông báo đẩy
                  </>
                )}
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowFilters((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold ${
                showFilters ? 'bg-slate-900 text-white border-slate-900' : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
              }`}
            >
              <Search className="h-3.5 w-3.5" /> Lọc
            </button>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Làm mới
            </button>
            <button
              type="button"
              onClick={() => void handleExportCsv()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold"
            >
              <Download className="h-3.5 w-3.5" /> CSV
            </button>
          </div>
        </div>

        {/* Simple Quick Status Tabs instead of 5 heavy KPI boxes */}
        <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-100">
          <button
            type="button"
            onClick={() => setFilterStatus('')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
              filterStatus === '' ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
            }`}
          >
            Tất cả ({stats?.total ?? alerts.length})
          </button>
          <button
            type="button"
            onClick={() => setFilterStatus('NEW')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
              filterStatus === 'NEW' ? 'bg-rose-600 text-white' : 'bg-rose-50 text-rose-700 hover:bg-rose-100'
            }`}
          >
            Chưa xử lý ({stats?.new_count ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setFilterStatus('ACKNOWLEDGED')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
              filterStatus === 'ACKNOWLEDGED' ? 'bg-blue-600 text-white' : 'bg-blue-50 text-blue-700 hover:bg-blue-100'
            }`}
          >
            Đang theo dõi ({stats?.acknowledged_count ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setFilterStatus('RESOLVED')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
              filterStatus === 'RESOLVED' ? 'bg-emerald-600 text-white' : 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
            }`}
          >
            Đã xong ({stats?.resolved_count ?? 0})
          </button>
        </div>

        {/* Collapsible Filters */}
        {showFilters && (
          <div className="pt-2 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Tìm nội dung thông báo..."
              className="px-3 py-1.5 border border-slate-300 rounded-xl text-xs"
            />
            <select
              value={filterDeviceId}
              onChange={(e) => setFilterDeviceId(e.target.value)}
              className="px-2.5 py-1.5 border border-slate-300 rounded-xl text-xs bg-white"
            >
              <option value="">Tất cả thiết bị</option>
              {devices.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.device_name}
                </option>
              ))}
            </select>
            <select
              value={filterType}
              onChange={(e) => setFilterType(e.target.value as '' | AlertType)}
              className="px-2.5 py-1.5 border border-slate-300 rounded-xl text-xs bg-white"
            >
              <option value="">Tất cả loại</option>
              {(Object.keys(ALERT_TYPE_LABELS) as AlertType[]).map((k) => (
                <option key={k} value={k}>
                  {ALERT_TYPE_LABELS[k]}
                </option>
              ))}
            </select>
            <input
              type="date"
              value={fromDate}
              onChange={(e) => setFromDate(e.target.value)}
              className="px-2.5 py-1.5 border border-slate-300 rounded-xl text-xs"
            />
            <input
              type="date"
              value={toDate}
              onChange={(e) => setToDate(e.target.value)}
              className="px-2.5 py-1.5 border border-slate-300 rounded-xl text-xs"
            />
          </div>
        )}
      </div>

      {/* Main Split: Clean Notification List + Simple Detail View */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <div className="xl:col-span-7 bg-white rounded-2xl border border-slate-200 p-3 sm:p-4 shadow-sm">
          {alerts.length === 0 ? (
            <div className="text-center py-14 text-sm text-slate-500">
              Hiện chưa có thông báo nào.
            </div>
          ) : (
            <div className="divide-y divide-slate-100 max-h-[640px] overflow-y-auto">
              {alerts.map((al) => {
                const vis = alertVisual(al.alert_type);
                const isSelected = selectedAlert?.id === al.id;
                const statusText =
                  al.status === 'RESOLVED' ? 'Đã xong' : al.status === 'ACKNOWLEDGED' ? 'Đang theo dõi' : 'Mới';
                const statusCls =
                  al.status === 'RESOLVED'
                    ? 'text-emerald-700 bg-emerald-50'
                    : al.status === 'ACKNOWLEDGED'
                    ? 'text-blue-700 bg-blue-50'
                    : 'text-rose-700 bg-rose-50';
                return (
                  <button
                    key={al.id}
                    type="button"
                    onClick={() => {
                      setShowTechDetail(false);
                      void handleSelectAlert(al);
                    }}
                    className={`w-full text-left p-3.5 transition rounded-xl my-1 flex items-start gap-3 ${
                      isSelected
                        ? 'bg-blue-50/70 ring-1 ring-blue-300'
                        : !al.is_read_by_me
                        ? 'bg-slate-50/80 hover:bg-slate-100/70'
                        : 'hover:bg-slate-50'
                    }`}
                  >
                    <span className={`w-2.5 h-2.5 rounded-full mt-1.5 shrink-0 ${vis.dot}`} />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-sm text-slate-900 truncate">{al.title}</span>
                        <span className="text-[11px] text-slate-400 shrink-0">
                          {formatVietnamTime(al.created_at)}
                        </span>
                      </div>
                      <p className="text-xs text-slate-600 mt-1 leading-relaxed line-clamp-2">
                        {formatReadableMessage(al.message)}
                      </p>
                      <div className="flex items-center justify-between gap-2 mt-2">
                        <span className="text-[11px] text-slate-500">
                          {al.device_name || 'Thiết bị'}
                        </span>
                        <span className={`px-2 py-0.5 rounded-md text-[11px] font-medium ${statusCls}`}>
                          {statusText}
                        </span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Clean Detail Panel */}
        <div className="xl:col-span-5 bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-4">
          {!selectedAlert ? (
            <div className="text-center py-20 text-sm text-slate-400">
              Chọn một thông báo bên trái để xem vị trí và xác nhận.
            </div>
          ) : (
            <>
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`px-2.5 py-0.5 rounded-lg text-xs font-semibold ${
                      alertVisual(selectedAlert.alert_type).softBg
                    } ${alertVisual(selectedAlert.alert_type).text}`}
                  >
                    {alertVisual(selectedAlert.alert_type).label}
                  </span>
                  <span className="text-xs text-slate-500">
                    {formatVietnamTime(selectedAlert.created_at)}
                  </span>
                </div>
                <h3 className="font-bold text-base text-slate-900">{selectedAlert.title}</h3>
                <p className="text-sm text-slate-700 leading-relaxed">
                  {formatReadableMessage(selectedAlert.message)}
                </p>
              </div>

              {/* Mini Map */}
              {selectedAlert.latitude != null && selectedAlert.longitude != null && (
                <div className="h-[220px] rounded-xl overflow-hidden border border-slate-200">
                  <MapContainer
                    key={selectedAlert.id}
                    center={[selectedAlert.latitude, selectedAlert.longitude]}
                    zoom={16}
                    className="h-full w-full"
                  >
                    <TileLayer
                      attribution="&copy; OpenStreetMap contributors"
                      url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                    />
                    <CircleMarker
                      center={[selectedAlert.latitude, selectedAlert.longitude]}
                      radius={7}
                      pathOptions={{ color: '#ffffff', weight: 2, fillColor: '#dc2626', fillOpacity: 1 }}
                    >
                      <Popup>{selectedAlert.title}</Popup>
                    </CircleMarker>
                  </MapContainer>
                </div>
              )}

              {/* Simple Actions */}
              <div className="space-y-2.5">
                {selectedAlert.status !== 'RESOLVED' && (
                  <input
                    type="text"
                    value={resolutionNote}
                    onChange={(e) => setResolutionNote(e.target.value)}
                    placeholder="Ghi chú ngắn (tùy chọn, VD: Đã gọi hỏi thăm)..."
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl text-xs"
                  />
                )}
                <div className="flex flex-wrap items-center gap-2">
                  {selectedAlert.status === 'NEW' && (
                    <button
                      type="button"
                      onClick={() => void handleAcknowledge(selectedAlert)}
                      className="flex-1 py-2.5 px-3 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
                    >
                      Tiếp nhận
                    </button>
                  )}
                  {canResolve && selectedAlert.status !== 'RESOLVED' && (
                    <button
                      type="button"
                      onClick={() => void handleResolve(selectedAlert)}
                      className="flex-1 py-2.5 px-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                    >
                      Đánh dấu đã xong
                    </button>
                  )}
                  <Link
                    to="/map"
                    className="inline-flex items-center gap-1 py-2.5 px-3 rounded-xl border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <MapPin className="h-3.5 w-3.5" /> Xem bản đồ
                  </Link>
                </div>
              </div>

              {/* Optional Collapsible Technical Info */}
              <div className="border-t border-slate-100 pt-2.5">
                <button
                  type="button"
                  onClick={() => setShowTechDetail((v) => !v)}
                  className="text-xs text-slate-400 hover:text-slate-600 font-medium"
                >
                  {showTechDetail ? 'Ẩn chi tiết kỹ thuật' : 'Xem chi tiết kỹ thuật'}
                </button>
                {showTechDetail && (
                  <div className="mt-2 p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-600 space-y-1">
                    <div>Thiết bị: <strong>{selectedAlert.device_name || selectedAlert.device_id}</strong></div>
                    <div>
                      Tọa độ:{' '}
                      <span className="font-mono">
                        {selectedAlert.latitude != null && selectedAlert.longitude != null
                          ? `${formatCoordinate(selectedAlert.latitude)}, ${formatCoordinate(selectedAlert.longitude)}`
                          : 'N/A'}
                      </span>
                    </div>
                    <div>
                      Sai số GPS:{' '}
                      {selectedAlert.accuracy_m != null ? `±${selectedAlert.accuracy_m.toFixed(1)} m` : 'N/A'}
                    </div>
                    {selectedAlert.acknowledged_at && (
                      <div>
                        Đã tiếp nhận lúc {formatVietnamTime(selectedAlert.acknowledged_at)} (
                        {selectedAlert.acknowledged_by_username || 'Người thân'})
                      </div>
                    )}
                    {selectedAlert.resolved_at && (
                      <div>
                        Đã xong lúc {formatVietnamTime(selectedAlert.resolved_at)} (
                        {selectedAlert.resolved_by_username || 'Người thân'})
                      </div>
                    )}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
