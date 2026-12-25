import React, { useEffect, useMemo, useState } from 'react';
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
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../services/api';
import { useAuth } from '../providers/AuthContext';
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

export interface RoutineUnifiedPanelProps {
  deviceId: string;
  isSimulated: boolean;
  overview: RoutineOverviewResponse | null;
  loading: boolean;
  recomputing: boolean;
  canManage: boolean;
  activeSection: 'routine' | 'anomalies';
  selectedRouteId: string | null;
  selectedAnomalyId: string | null;
  onRecompute: () => void;
  onReloadOverview: () => Promise<void>;
  onSelectRoute: (routeId: string | null, focusCoord?: [number, number]) => void;
  onSelectAnomaly: (anomalyId: string | null, focusCoord?: [number, number]) => void;
  onFocusPoint: (lat: number, lon: number) => void;
}

export const RoutineUnifiedPanel: React.FC<RoutineUnifiedPanelProps> = ({
  deviceId,
  isSimulated,
  overview,
  loading,
  recomputing,
  canManage,
  activeSection,
  selectedRouteId,
  selectedAnomalyId,
  onRecompute,
  onReloadOverview,
  onSelectRoute,
  onSelectAnomaly,
  onFocusPoint,
}) => {
  const { addToast } = useAuth();

  // Inline place editing
  const [editingPlaceId, setEditingPlaceId] = useState<string | null>(null);
  const [editPlaceName, setEditPlaceName] = useState('');
  const [editPlaceCategory, setEditPlaceCategory] = useState('CUSTOM');

  // Settings draft
  const [draftSettings, setDraftSettings] = useState<RoutineAlertSettingItem | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);

  useEffect(() => {
    if (overview?.settings) {
      setDraftSettings(overview.settings);
    }
  }, [overview?.settings]);

  const profile = overview?.profile || null;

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
      await onReloadOverview();
      addToast('success', 'Đã cập nhật địa điểm.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể cập nhật địa điểm.');
    }
  };

  const handleAnomalyFeedback = async (anomalyId: string, action: FeedbackAction) => {
    try {
      await api.submitAnomalyFeedback(anomalyId, { action });
      await onReloadOverview();
      addToast('success', 'Đã ghi nhận phản hồi để hệ thống điều chỉnh chính xác hơn.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể gửi phản hồi.');
    }
  };

  const handleSaveSettings = async () => {
    if (!deviceId || !draftSettings) return;
    setSavingSettings(true);
    try {
      await api.updateRoutineSettings(deviceId, {
        new_place_long_stay_minutes: draftSettings.new_place_long_stay_minutes,
        route_deviation_distance_m: draftSettings.route_deviation_distance_m,
        late_return_grace_minutes: draftSettings.late_return_grace_minutes,
        alert_unusual_long_stay: draftSettings.alert_unusual_long_stay,
        alert_route_deviation: draftSettings.alert_route_deviation,
        alert_unusual_return: draftSettings.alert_unusual_return,
        alert_routine_deviation: draftSettings.alert_routine_deviation,
      });
      await onReloadOverview();
      addToast('success', 'Đã lưu cài đặt cảnh báo thói quen (Phương án B).');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể lưu cài đặt.');
    } finally {
      setSavingSettings(false);
    }
  };

  if (loading && !overview) {
    return (
      <div className="rounded-2xl bg-white border border-slate-200/80 p-8 text-center text-sm text-slate-400">
        Đang tải dữ liệu thói quen và lịch trình...
      </div>
    );
  }

  if (activeSection === 'routine') {
    return (
      <div className="space-y-5">
        {/* Profile Learning Summary Bar */}
        <div className="rounded-2xl bg-white border border-slate-200/80 p-4 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-slate-100 text-slate-800 border border-slate-200">
                <Sparkles className="h-3.5 w-3.5 text-slate-600" />
                {profile?.status_label_vi || 'Đang thu thập dữ liệu ban đầu'}
              </span>
              <span className="text-xs text-slate-600">
                Đã tích lũy <strong>{profile?.days_with_data || 0} ngày</strong> dữ liệu
                {profile && profile.status !== 'ACTIVE'
                  ? ` (cần tối thiểu ${profile.min_days_active || 14} ngày ổn định trước khi bật cảnh báo thói quen)`
                  : ''}
              </span>
              {isSimulated && (
                <span className="px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600 border border-slate-200">
                  Hồ sơ mô phỏng
                </span>
              )}
            </div>

            {canManage && (
              <button
                type="button"
                disabled={recomputing}
                onClick={onRecompute}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-semibold shadow-xs transition"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${recomputing ? 'animate-spin' : ''}`} />
                {recomputing ? 'Đang phân tích...' : 'Cập nhật hồ sơ'}
              </button>
            )}
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="rounded-xl bg-slate-50/80 border border-slate-200/70 p-3">
              <div className="text-[11px] font-medium text-slate-500">Giờ thường rời nhà</div>
              <div className="text-lg font-bold text-slate-900 mt-0.5">
                {profile?.typical_home_exit_str || 'Chưa đủ dữ liệu'}
              </div>
              <div className="text-[11px] text-slate-400">
                {profile?.typical_home_return_str
                  ? `Thường về lúc ${profile.typical_home_return_str}`
                  : 'Tự học từ lịch sử vùng Nhà riêng'}
              </div>
            </div>
            <div className="rounded-xl bg-slate-50/80 border border-slate-200/70 p-3">
              <div className="text-[11px] font-medium text-slate-500">Địa điểm quen thuộc</div>
              <div className="text-lg font-bold text-slate-900 mt-0.5">
                {overview?.familiar_places.length || 0} nơi
              </div>
              <div className="text-[11px] text-slate-400">
                {overview?.new_places.length || 0} địa điểm mới đang ghi nhận
              </div>
            </div>
            <div className="rounded-xl bg-slate-50/80 border border-slate-200/70 p-3">
              <div className="text-[11px] font-medium text-slate-500">Quãng đường TB / ngày</div>
              <div className="text-lg font-bold text-slate-900 mt-0.5">
                {profile?.avg_daily_distance_m != null
                  ? formatDistance(profile.avg_daily_distance_m)
                  : 'Chưa đủ dữ liệu'}
              </div>
              <div className="text-[11px] text-slate-400">
                {overview?.familiar_routes.length || 0} tuyến đường quen thuộc
              </div>
            </div>
            <div className="rounded-xl bg-slate-50/80 border border-slate-200/70 p-3">
              <div className="text-[11px] font-medium text-slate-500">Thay đổi đáng chú ý</div>
              <div className="text-lg font-bold text-slate-900 mt-0.5">
                {overview?.recent_anomalies.length || 0} sự kiện
              </div>
              <div className="text-[11px] text-slate-400">
                Độ đầy đủ GPS: {Math.round((profile?.gps_completeness_ratio || 0) * 100)}%
              </div>
            </div>
          </div>
        </div>

        {/* Familiar Places & New Places */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
              <MapPin className="h-4 w-4 text-emerald-600" />
              Địa điểm thường xuyên ghé thăm ({overview?.familiar_places.length || 0})
            </h2>
            {!overview || overview.familiar_places.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                Chưa có địa điểm quen thuộc nào. Địa điểm sẽ tự động thành quen thuộc khi ghé từ{' '}
                {overview?.settings.familiar_min_visits || 3} lần trên{' '}
                {overview?.settings.familiar_min_days || 2} ngày khác nhau hoặc khi bạn xác nhận.
              </div>
            ) : (
              overview.familiar_places.map((p) => (
                <div key={p.id} className="p-3.5 rounded-xl border border-slate-200/80 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => onFocusPoint(p.center_latitude, p.center_longitude)}
                      className="text-left hover:text-blue-700 transition"
                    >
                      <div className="text-sm font-bold text-slate-900">{p.name}</div>
                      <div className="text-xs text-slate-500 mt-0.5">
                        {p.status_label_vi} · Ghé {p.visit_count} lần ({p.distinct_days_count} ngày) · TB{' '}
                        {formatDurationMin(p.avg_duration_sec)}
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
                        onClick={() =>
                          void handlePlaceAction(p, 'CONFIRMED_PLACE', editPlaceName, editPlaceCategory)
                        }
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

          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
              <MapPin className="h-4 w-4 text-amber-500" />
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
                    onClick={() => onFocusPoint(p.center_latitude, p.center_longitude)}
                    className="text-left w-full"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-bold text-slate-900">{p.name}</span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-100 text-amber-800">
                        {p.status_label_vi}
                      </span>
                    </div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      Ghé {p.visit_count} lần · Thời gian dừng TB {formatDurationMin(p.avg_duration_sec)} · Lần cuối{' '}
                      {formatVietnamTime(p.last_seen_at)}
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

        {/* Familiar Routes & Learned Daily Schedule */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                <Route className="h-4 w-4 text-emerald-600" />
                Tuyến đường quen thuộc ({overview?.familiar_routes.length || 0})
              </h2>
              <span className="text-[11px] text-slate-400">Bấm tuyến để xem trên bản đồ</span>
            </div>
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
                      if (isSelected) {
                        onSelectRoute(null);
                      } else {
                        const mid =
                          r.polyline.length > 0
                            ? ([
                                r.polyline[Math.floor(r.polyline.length / 2)][0],
                                r.polyline[Math.floor(r.polyline.length / 2)][1],
                              ] as [number, number])
                            : undefined;
                        onSelectRoute(r.id, mid);
                      }
                    }}
                    className={`w-full text-left p-3.5 rounded-xl border transition space-y-1 ${
                      isSelected
                        ? 'bg-emerald-50/70 border-emerald-500 ring-1 ring-emerald-400 shadow-xs'
                        : 'bg-white border-slate-200 hover:border-emerald-300'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-bold text-slate-900">{r.name}</span>
                      <span
                        className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                          isSelected ? 'bg-emerald-600 text-white' : 'bg-emerald-50 text-emerald-700'
                        }`}
                      >
                        {isSelected ? 'Đang xem trên bản đồ' : `${r.usage_count} lần`}
                      </span>
                    </div>
                    <div className="text-xs text-slate-500">
                      Quãng đường TB {formatDistance(r.avg_distance_m)} · Thời gian TB{' '}
                      {formatDurationMin(r.avg_duration_sec)}
                      {r.typical_start_str ? ` · Thường đi lúc ${r.typical_start_str}` : ''}
                    </div>
                  </button>
                );
              })
            )}
          </div>

          <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-3">
            <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
              <CalendarClock className="h-4 w-4 text-blue-600" />
              Lịch trình sinh hoạt đã học
            </h2>
            {!profile || profile.patterns.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
                Hệ thống đang tiếp tục ghi nhận các khung giờ sinh hoạt lặp lại theo ngày trong tuần.
              </div>
            ) : (
              <div className="space-y-2 max-h-[360px] overflow-y-auto pr-1">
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
      </div>
    );
  }

  // activeSection === 'anomalies'
  return (
    <div className="space-y-5">
      {/* Anomalies & Feedback */}
      <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-rose-600" />
            Thay đổi đáng chú ý & Hành trình bất thường
          </h2>
          <span className="text-xs text-slate-400">{anomalyStats.total} sự kiện</span>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[11px] text-slate-500">Tổng sự kiện</div>
            <div className="text-lg font-bold text-slate-900">{anomalyStats.total}</div>
          </div>
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[11px] text-slate-500">Đi lệch tuyến</div>
            <div className="text-lg font-bold text-slate-900">{anomalyStats.routeDev}</div>
          </div>
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[11px] text-slate-500">Dừng lâu nơi lạ</div>
            <div className="text-lg font-bold text-slate-900">{anomalyStats.longStay}</div>
          </div>
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[11px] text-slate-500">Về nhà muộn</div>
            <div className="text-lg font-bold text-slate-900">{anomalyStats.lateReturn}</div>
          </div>
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
            <div className="text-[11px] text-slate-500">Cần xem xét</div>
            <div className="text-lg font-bold text-rose-700">{anomalyStats.needsReview}</div>
          </div>
        </div>

        {!overview || overview.recent_anomalies.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
            Chưa ghi nhận thay đổi bất thường nào so với thói quen sinh hoạt.
          </div>
        ) : (
          <div className="space-y-3">
            {overview.recent_anomalies.map((a) => {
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
                            a.alert_triggered ? 'bg-rose-100 text-rose-800' : 'bg-slate-200 text-slate-700'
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
                            <strong className="text-rose-700">
                              {obsMin} / {thrMin} phút (ngưỡng cảnh báo)
                            </strong>
                          </div>
                          <div className="h-2 rounded-full bg-slate-200 overflow-hidden">
                            <div className="h-full bg-rose-500 rounded-full" style={{ width: `${pctStay}%` }} />
                          </div>
                        </div>
                      )}

                      {a.anomaly_type === 'UNUSUAL_RETURN_TIME' && (
                        <div className="mt-1.5 text-[11px] text-indigo-800 bg-indigo-50/70 border border-indigo-100 rounded-lg px-2.5 py-1 inline-block">
                          Đối chiếu giờ về thường lệ theo thói quen (
                          {sigs.typical_return_str || profile?.typical_home_return_str || 'đã học'}) — không phải dự
                          đoán ETA thời gian thực.
                        </div>
                      )}

                      <div className="text-[11px] text-slate-500 mt-1.5">
                        Thời điểm: <strong>{formatVietnamTime(a.detected_at)}</strong>
                        {a.accuracy_m != null ? ` · Sai số GPS ±${Math.round(a.accuracy_m)} m` : ''}
                        {' · Trạng thái: '}
                        <strong>{statusViMap[a.status] || a.status}</strong>
                      </div>
                    </div>

                    {a.latitude != null && a.longitude != null && (
                      <button
                        type="button"
                        onClick={() =>
                          onSelectAnomaly(isSelected ? null : a.id, [a.latitude!, a.longitude!])
                        }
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
            })}
          </div>
        )}
      </div>

      {/* Option B Alert Settings */}
      {draftSettings && (
        <div className="rounded-2xl bg-white border border-slate-200/80 p-5 shadow-sm space-y-5">
          <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
            <Settings className="h-4 w-4 text-blue-600" />
            Cài đặt cảnh báo thói quen (Phương án B)
          </h2>

          <div className="max-w-2xl space-y-5">
            <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700">
              <strong className="text-slate-900">Nguyên tắc Phương án B:</strong> Hệ thống không gửi cảnh báo ngay khi người cao tuổi vừa ghé một
              địa điểm mới. Cảnh báo chỉ được phát khi có nhiều tín hiệu tin cậy kết hợp (như dừng lâu vượt ngưỡng,
              lệch tuyến kéo dài hoặc về nhà muộn bất thường).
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
                        ? 'bg-slate-900 text-white border-slate-900'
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
                <label className="block font-semibold text-slate-700 mb-1">Khoảng cách lệch tuyến (m)</label>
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
                {
                  key: 'alert_route_deviation',
                  label: 'Cảnh báo di chuyển lệch tuyến đường quen thuộc kéo dài',
                },
                {
                  key: 'alert_unusual_return',
                  label: 'Cảnh báo chưa trở về nhà theo khung giờ thường ngày',
                },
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
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-semibold shadow-xs"
              >
                <Save className="h-4 w-4" />
                {savingSettings ? 'Đang lưu...' : 'Lưu cài đặt cảnh báo'}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
