import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  Filter,
  History as HistoryIcon,
  Info,
} from 'lucide-react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import { api, ApiError } from '../services/api';
import { Device, LocationHistoryResponse, LocationRecord, LocationSummary } from '../types/gps';
import {
  formatCoordinate,
  formatDistance,
  formatSpeed,
  formatVietnamTime,
  getQualityLabel,
} from '../utils/format';

export const HistoryPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [mode, setMode] = useState<'filtered' | 'raw'>('filtered');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [dateFilter, setDateFilter] = useState('');
  const [fromTime, setFromTime] = useState('00:00');
  const [toTime, setToTime] = useState('23:59');
  const [page, setPage] = useState(1);
  const [historyData, setHistoryData] = useState<LocationHistoryResponse | null>(null);
  const [summary, setSummary] = useState<LocationSummary | null>(null);
  const [selectedPoint, setSelectedPoint] = useState<LocationRecord | null>(null);
  const [loading, setLoading] = useState(false);
  const [showMapMatched, setShowMapMatched] = useState(false);
  const [mapMatchingLoading, setMapMatchingLoading] = useState(false);
  const [filteredPolylines, setFilteredPolylines] = useState<[number, number][][]>([]);
  const [matchedPolylines, setMatchedPolylines] = useState<[number, number][][]>([]);
  const [matchedConfidence, setMatchedConfidence] = useState<number | null>(null);
  const [matchedDistanceM, setMatchedDistanceM] = useState<number | null>(null);
  const [matchedStatus, setMatchedStatus] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    api
      .listDevices()
      .then((list) => {
        setDevices(list);
        if (list.length > 0 && !selectedDeviceId) setSelectedDeviceId(list[0].id);
      })
      .catch(() => addToast('error', 'Không thể tải danh sách thiết bị.'));
  }, [user, selectedDeviceId, addToast]);

  const computeTimeRange = useCallback(() => {
    if (!dateFilter) return { from: undefined, to: undefined };
    // Convert Asia/Ho_Chi_Minh (+07:00) local date/time filter to ISO UTC
    const fromIso = new Date(`${dateFilter}T${fromTime || '00:00'}:00+07:00`).toISOString();
    const toIso = new Date(`${dateFilter}T${toTime || '23:59'}:59+07:00`).toISOString();
    return { from: fromIso, to: toIso };
  }, [dateFilter, fromTime, toTime]);

  useEffect(() => {
    let cancelled = false;
    setShowMapMatched(false);
    setFilteredPolylines([]);
    setMatchedPolylines([]);
    setMatchedConfidence(null);
    setMatchedDistanceM(null);
    setMatchedStatus(null);

    if (!user || !selectedDeviceId || !historyData || historyData.items.length < 2) return;

    setMapMatchingLoading(true);
    const { from, to } = computeTimeRange();
    api
      .compareAnalysis({
        device_id: selectedDeviceId,
        from,
        to,
        algorithms: ['kalman_rts_smoother', 'kalman_adaptive_drift_map_matching'],
      })
      .then((res) => {
        if (cancelled) return;
        const flt = res.results['kalman_rts_smoother'];
        if (flt && flt.segments.length > 0) {
          const byId = new Map(flt.points.map((p) => [p.event_id, p]));
          const fltSegs = flt.segments
            .map((ids) =>
              ids
                .map((id) => byId.get(id))
                .filter((p): p is NonNullable<typeof p> => Boolean(p))
                .map((p) => [p.latitude, p.longitude] as [number, number])
            )
            .filter((pts) => pts.length >= 2);
          setFilteredPolylines(fltSegs);
        }
        const mm = res.results['kalman_adaptive_drift_map_matching'];
        if (mm && mm.matched_route_polylines && mm.matched_route_polylines.length > 0) {
          setMatchedPolylines(mm.matched_route_polylines);
          setMatchedConfidence(mm.metrics.map_match_confidence ?? null);
          setMatchedDistanceM(mm.metrics.matched_route_distance_m ?? null);
          setMatchedStatus(mm.metrics.map_match_status ?? null);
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
  }, [user, selectedDeviceId, dateFilter, fromTime, toTime, historyData?.items.length, computeTimeRange]);

  const handleToggleMapMatched = useCallback(async () => {
    if (showMapMatched) {
      setShowMapMatched(false);
      return;
    }
    if (!selectedDeviceId) return;
    if (matchedPolylines.length > 0) {
      setShowMapMatched(true);
      return;
    }
    setMapMatchingLoading(true);
    try {
      const { from, to } = computeTimeRange();
      const res = await api.compareAnalysis({
        device_id: selectedDeviceId,
        from,
        to,
        algorithms: ['kalman_adaptive_drift_map_matching'],
      });
      const mm = res.results['kalman_adaptive_drift_map_matching'];
      if (mm && mm.matched_route_polylines && mm.matched_route_polylines.length > 0) {
        setMatchedPolylines(mm.matched_route_polylines);
        setMatchedConfidence(mm.metrics.map_match_confidence ?? null);
        setMatchedDistanceM(mm.metrics.matched_route_distance_m ?? null);
        setMatchedStatus(mm.metrics.map_match_status ?? null);
        setShowMapMatched(true);
      } else {
        addToast('info', mm?.metrics.map_match_status || 'Chưa có đủ dữ liệu đường bộ OSM cục bộ cho khoảng này.');
      }
    } catch {
      addToast('error', 'Không thể tính lộ trình bám đường OSM cục bộ.');
    } finally {
      setMapMatchingLoading(false);
    }
  }, [showMapMatched, selectedDeviceId, matchedPolylines.length, computeTimeRange, addToast]);

  const fetchHistory = useCallback(async () => {
    if (!user || !selectedDeviceId) return;
    setLoading(true);
    try {
      const { from, to } = computeTimeRange();
      const [h, s] = await Promise.all([
        api.getHistory(selectedDeviceId, { from, to, mode, page, page_size: 200 }),
        api.getSummary(selectedDeviceId, { from, to }),
      ]);
      setHistoryData(h);
      setSummary(s);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tải lịch sử di chuyển.');
    } finally {
      setLoading(false);
    }
  }, [user, selectedDeviceId, computeTimeRange, mode, page, addToast]);

  useEffect(() => {
    void fetchHistory();
  }, [fetchHistory]);

  const handleExportCsv = async () => {
    if (!selectedDeviceId) return;
    try {
      const { from, to } = computeTimeRange();
      const blob = await api.exportCsvBlob(selectedDeviceId, { from, to, mode });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `gps_history_${selectedDeviceId.slice(0, 8)}_${mode}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      addToast('success', 'Đã xuất file CSV lịch sử GPS.');
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Xuất CSV thất bại.');
    }
  };

  const chartData = useMemo(() => {
    if (!historyData?.items) return [];
    return historyData.items.map((item) => ({
      time: formatVietnamTime(item.recorded_at).split(' ')[0] || item.recorded_at,
      accuracy: item.accuracy_m ?? 0,
      outlier: item.is_outlier ? 'Bất thường' : 'Bình thường',
    }));
  }, [historyData]);

  if (!user) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center max-w-lg mx-auto space-y-3">
        <HistoryIcon className="h-10 w-10 text-blue-600 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">Vui lòng đăng nhập để xem lịch sử di chuyển</h2>
        <Link to="/" className="inline-block px-5 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-lg">
          Đăng nhập
        </Link>
      </div>
    );
  }

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId);

  return (
    <div className="space-y-5">
      {/* Filter Bar */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[200px] flex-1">
            <label htmlFor="hist-device" className="block text-xs font-medium text-slate-600 mb-1">
              Chọn thiết bị
            </label>
            <select
              id="hist-device"
              value={selectedDeviceId}
              onChange={(e) => {
                setSelectedDeviceId(e.target.value);
                setPage(1);
                setSelectedPoint(null);
              }}
              className="w-full px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
            >
              {devices.length === 0 && <option value="">Chưa có thiết bị</option>}
              {devices.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="hist-date" className="block text-xs font-medium text-slate-600 mb-1">
              Chọn ngày (tùy chọn)
            </label>
            <input
              id="hist-date"
              type="date"
              value={dateFilter}
              onChange={(e) => {
                setDateFilter(e.target.value);
                setPage(1);
              }}
              className="px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
            />
          </div>

          {dateFilter && (
            <>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Từ giờ</label>
                <input
                  type="time"
                  value={fromTime}
                  onChange={(e) => setFromTime(e.target.value)}
                  className="px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Đến giờ</label>
                <input
                  type="time"
                  value={toTime}
                  onChange={(e) => setToTime(e.target.value)}
                  className="px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
                />
              </div>
              <button
                type="button"
                onClick={() => setDateFilter('')}
                className="px-3 py-2 text-xs text-slate-600 hover:bg-slate-100 rounded-lg border border-slate-200"
              >
                Xóa lọc ngày
              </button>
            </>
          )}

          {showAdvanced && (
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Chế độ dữ liệu (Nâng cao)</label>
              <div className="inline-flex rounded-lg border border-slate-300 overflow-hidden bg-slate-50">
                <button
                  type="button"
                  onClick={() => {
                    setMode('filtered');
                    setPage(1);
                  }}
                  className={`px-3 py-2 text-xs font-semibold ${
                    mode === 'filtered' ? 'bg-blue-600 text-white' : 'text-slate-700 hover:bg-slate-100'
                  }`}
                >
                  Đã lọc (RTS)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMode('raw');
                    setPage(1);
                  }}
                  className={`px-3 py-2 text-xs font-semibold ${
                    mode === 'raw' ? 'bg-blue-600 text-white' : 'text-slate-700 hover:bg-slate-100'
                  }`}
                >
                  Dữ liệu gốc (Raw)
                </button>
              </div>
            </div>
          )}

          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="px-3 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg border border-slate-200"
          >
            {showAdvanced ? 'Ẩn nâng cao' : 'Chế độ nâng cao'}
          </button>

          <button
            type="button"
            onClick={handleExportCsv}
            disabled={!selectedDeviceId}
            className="flex items-center gap-1.5 px-4 py-2 bg-teal-600 hover:bg-teal-700 text-white text-sm font-semibold rounded-lg disabled:opacity-50"
          >
            <Download className="h-4 w-4" /> Xuất CSV
          </button>
        </div>
      </div>

      {/* Human-friendly Trip Summary */}
      {summary && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
            <div className="text-xs text-slate-500">Thời gian bắt đầu</div>
            <div className="text-sm font-bold text-slate-900 mt-1">
              {summary.first_recorded_at ? formatVietnamTime(summary.first_recorded_at) : '—'}
            </div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
            <div className="text-xs text-slate-500">Thời gian kết thúc</div>
            <div className="text-sm font-bold text-slate-900 mt-1">
              {summary.last_recorded_at ? formatVietnamTime(summary.last_recorded_at) : '—'}
            </div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
            <div className="text-xs text-slate-500">Quãng đường ước tính</div>
            <div className="text-lg font-bold text-teal-700 mt-0.5">{formatDistance(summary.estimated_distance_m)}</div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
            <div className="text-xs text-slate-500">Số chặng di chuyển</div>
            <div className="text-lg font-bold text-slate-900 mt-0.5">{summary.segment_count} chặng</div>
          </div>
        </div>
      )}

      {/* Map + Chart Grid */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2">
          <GpsMap
            deviceName={selectedDevice?.device_name}
            isSimulated={selectedDevice?.is_simulated}
            connectionStatus={selectedDevice?.status?.connection_status || 'UNKNOWN'}
            estimatedDistanceM={summary?.estimated_distance_m ?? null}
            latestLocation={selectedPoint}
            historyRecords={historyData?.items || []}
            segments={historyData?.segments}
            gaps={historyData?.gaps || []}
            filteredPolylines={filteredPolylines}
            matchedPolylines={matchedPolylines}
            matchedConfidence={matchedConfidence}
            matchedDistanceM={matchedDistanceM}
            matchedStatus={matchedStatus}
            showMapMatched={showMapMatched}
            onToggleMapMatched={() => void handleToggleMapMatched()}
            mapMatchingLoading={mapMatchingLoading}
            heightClass="h-[460px]"
          />
          {historyData && historyData.segments.length > 1 && (
            <div className="mt-2 text-xs text-slate-600 flex items-center gap-1.5">
              <Info className="h-3.5 w-3.5 text-blue-600" />
              Hành trình được tách thành {historyData.segments.length} đoạn riêng biệt vì có khoảng mất dữ liệu trên{' '}
              {historyData.segment_gap_seconds} giây (không vẽ đường nối gây hiểu nhầm).
            </div>
          )}
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-col">
          <h3 className="text-sm font-bold text-slate-800 mb-3 flex items-center gap-2">
            <Filter className="h-4 w-4 text-blue-600" />
            Biểu đồ sai số GPS theo thời gian (m)
          </h3>
          {chartData.length > 0 ? (
            <div className="h-[340px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 11 }} unit="m" />
                  <Tooltip />
                  <Line
                    type="monotone"
                    dataKey="accuracy"
                    name="Sai số (m)"
                    stroke="#0284c7"
                    strokeWidth={2}
                    dot={{ r: 2.5 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="flex-1 flex items-center justify-center text-sm text-slate-400">
              Chưa có dữ liệu để vẽ biểu đồ.
            </div>
          )}
        </div>
      </div>

      {/* Records Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
          <h3 className="text-sm font-bold text-slate-800">
            Danh sách bản ghi GPS ({historyData?.total ?? 0})
          </h3>
          {historyData && historyData.total_pages > 1 && (
            <div className="flex items-center gap-2 text-xs">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="p-1.5 rounded border border-slate-300 disabled:opacity-40"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <span>
                Trang {historyData.page} / {historyData.total_pages}
              </span>
              <button
                type="button"
                disabled={page >= historyData.total_pages}
                onClick={() => setPage((p) => p + 1)}
                className="p-1.5 rounded border border-slate-300 disabled:opacity-40"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 border-b border-slate-200">
              <tr>
                <th className="px-4 py-2.5">Thời gian ghi nhận</th>
                <th className="px-4 py-2.5">Tọa độ (Lat, Lon)</th>
                <th className="px-4 py-2.5">Sai số</th>
                <th className="px-4 py-2.5">Chất lượng</th>
                <th className="px-4 py-2.5">Tốc độ</th>
                <th className="px-4 py-2.5">Điểm nhảy</th>
                <th className="px-4 py-2.5">Nguồn</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                    Đang tải lịch sử...
                  </td>
                </tr>
              ) : !historyData?.items.length ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                    Không có bản ghi GPS nào phù hợp bộ lọc.
                  </td>
                </tr>
              ) : (
                historyData.items.map((r) => {
                  const q = getQualityLabel(r.quality_status);
                  const active = selectedPoint?.event_id === r.event_id;
                  return (
                    <tr
                      key={r.event_id}
                      onClick={() => setSelectedPoint(r)}
                      className={`cursor-pointer hover:bg-blue-50/60 ${active ? 'bg-blue-50' : ''}`}
                    >
                      <td className="px-4 py-2.5 font-medium text-slate-800 whitespace-nowrap">
                        {formatVietnamTime(r.recorded_at)}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-700 whitespace-nowrap">
                        {formatCoordinate(r.latitude)}, {formatCoordinate(r.longitude)}
                      </td>
                      <td className="px-4 py-2.5 whitespace-nowrap">
                        {r.accuracy_m !== null ? `${r.accuracy_m.toFixed(1)} m` : '—'}
                      </td>
                      <td className="px-4 py-2.5 whitespace-nowrap">
                        <span className={`px-2 py-0.5 rounded border text-[11px] font-medium ${q.colorClass}`}>
                          {q.label}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 whitespace-nowrap">{formatSpeed(r.speed_mps)}</td>
                      <td className="px-4 py-2.5">
                        {r.is_outlier ? (
                          <span className="text-red-600 font-semibold" title={r.rejection_reason || ''}>
                            Bất thường
                          </span>
                        ) : (
                          <span className="text-teal-700">Hợp lệ</span>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-slate-500">{r.source}</td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
