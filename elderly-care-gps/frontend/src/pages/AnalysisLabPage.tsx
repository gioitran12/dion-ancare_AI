import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import 'leaflet/dist/leaflet.css';
import {
  CircleMarker,
  MapContainer,
  Polyline,
  Popup,
  TileLayer,
  useMap,
} from 'react-leaflet';
import {
  AlertTriangle,
  Download,
  Eye,
  EyeOff,
  FlaskConical,
  Info,
  Play,
  Sliders,
  Upload,
} from 'lucide-react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { useAuth } from '../providers/AuthContext';
import { api, ApiError } from '../services/api';
import {
  AlgorithmKey,
  AnalysisCompareResponse,
  AnalysisParams,
  Device,
  ExternalDatasetParseResponse,
} from '../types/gps';
import { formatDistance, formatVietnamTime } from '../utils/format';
import {
  getSavedMapStyleId,
  MAP_STYLE_LIST,
  MAP_STYLE_PRESETS,
  MapStyleId,
  saveMapStyleId,
} from '../utils/mapConfig';

const ALL_ALGORITHMS: Array<{ key: AlgorithmKey; label: string; color: string }> = [
  { key: 'raw', label: 'Raw GPS (Gốc)', color: '#64748b' },
  { key: 'phase1_rules', label: 'Phase 1 Rules', color: '#0284c7' },
  { key: 'moving_average', label: 'Moving Average', color: '#8b5cf6' },
  { key: 'median', label: 'Median Filter', color: '#ec4899' },
  { key: 'kalman_standard', label: 'Standard 2D Kalman', color: '#f59e0b' },
  { key: 'kalman_adaptive', label: 'Adaptive-R 2D Kalman (Gating + Vel)', color: '#0d9488' },
  { key: 'kalman_adaptive_drift', label: 'Adaptive-R Kalman + DriftGuard', color: '#059669' },
  { key: 'kalman_rts_smoother', label: 'RTS Smoother (0-lag History)', color: '#2563eb' },
  { key: 'map_matching', label: 'Local HMM Map Matching', color: '#e11d48' },
  { key: 'kalman_adaptive_map_matching', label: 'Adaptive-R Kalman + Map Matching', color: '#7c3aed' },
  { key: 'kalman_adaptive_drift_map_matching', label: 'Adaptive-R + DriftGuard + Map Matching', color: '#0f766e' },
];

const DEFAULT_PARAMS: AnalysisParams = {
  ma_window: 3,
  ma_weighted: true,
  median_window: 3,
  max_window_sec: 20.0,
  process_noise_a: 0.6,
  standard_r_m: 10.0,
  adaptive_r_scale: 0.7071,
  min_r_m: 3.0,
  max_r_m: 100.0,
  default_r_m: 20.0,
  gap_reset_sec: 60.0,
  stationary_drift_suppression: false,
  drift_radius_m: 6.0,
  drift_speed_threshold_mps: 0.4,
};

const FitBoundsHelper: React.FC<{ points: [number, number][] }> = ({ points }) => {
  const map = useMap();
  useEffect(() => {
    if (points.length >= 2) {
      map.fitBounds(points, { padding: [30, 30], maxZoom: 17 });
    } else if (points.length === 1) {
      map.setView(points[0], 16);
    }
  }, [points.length, points[0]?.[0], points[0]?.[1], map]);
  return null;
};

export const AnalysisLabPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [mapStyleId, setMapStyleId] = useState<MapStyleId>(() => getSavedMapStyleId());
  const mapConfig = MAP_STYLE_PRESETS[mapStyleId];

  const handleSelectStyle = (id: MapStyleId) => {
    setMapStyleId(id);
    saveMapStyleId(id);
  };

  const [devices, setDevices] = useState<Device[]>([]);
  const [sourceMode, setSourceMode] = useState<'device' | 'external'>('device');
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [externalDataset, setExternalDataset] = useState<ExternalDatasetParseResponse | null>(null);
  const [parsingExternal, setParsingExternal] = useState(false);
  const [dateFilter, setDateFilter] = useState('');
  const [selectedAlgos, setSelectedAlgos] = useState<AlgorithmKey[]>([
    'raw',
    'phase1_rules',
    'kalman_standard',
    'kalman_adaptive',
    'kalman_rts_smoother',
    'kalman_adaptive_map_matching',
  ]);
  const [visibleAlgos, setVisibleAlgos] = useState<Record<string, boolean>>({
    raw: true,
    phase1_rules: true,
    moving_average: true,
    median: true,
    kalman_standard: true,
    kalman_adaptive: true,
    kalman_adaptive_drift: true,
    kalman_rts_smoother: true,
    map_matching: true,
    kalman_adaptive_map_matching: true,
    kalman_adaptive_drift_map_matching: true,
  });
  const [showGaps, setShowGaps] = useState(true);
  const [showOutliers, setShowOutliers] = useState(true);
  const [params, setParams] = useState<AnalysisParams>(DEFAULT_PARAMS);

  const [result, setResult] = useState<AnalysisCompareResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    api
      .listDevices()
      .then((list) => {
        setDevices(list);
        if (list.length > 0 && !selectedDeviceId) {
          // Prefer real device first if available
          const realFirst = list.find((d) => !d.is_simulated) || list[0];
          setSelectedDeviceId(realFirst.id);
        }
      })
      .catch(() => addToast('error', 'Không thể tải danh sách thiết bị.'));
  }, [user, selectedDeviceId, addToast]);

  const buildTimeRange = useCallback(() => {
    if (!dateFilter) return { from: undefined, to: undefined };
    return {
      from: new Date(`${dateFilter}T00:00:00+07:00`).toISOString(),
      to: new Date(`${dateFilter}T23:59:59+07:00`).toISOString(),
    };
  }, [dateFilter]);

  const runComparison = useCallback(async () => {
    if (!user || selectedAlgos.length === 0) return;
    if (sourceMode === 'device' && !selectedDeviceId) return;
    if (sourceMode === 'external' && (!externalDataset || externalDataset.records.length === 0)) return;
    setLoading(true);
    setError(null);
    try {
      if (sourceMode === 'external' && externalDataset) {
        const res = await api.compareExternalDataset({
          dataset_name: externalDataset.dataset_name,
          records: externalDataset.records,
          algorithms: selectedAlgos,
          params,
        });
        setResult(res);
      } else {
        const { from, to } = buildTimeRange();
        const res = await api.compareAnalysis({
          device_id: selectedDeviceId,
          from,
          to,
          algorithms: selectedAlgos,
          params,
        });
        setResult(res);
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Không thể chạy phân tích so sánh.';
      setError(msg);
      addToast('error', msg);
    } finally {
      setLoading(false);
    }
  }, [user, sourceMode, selectedDeviceId, externalDataset, selectedAlgos, params, buildTimeRange, addToast]);

  const handleExternalFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setParsingExternal(true);
    setError(null);
    try {
      const parsed = await api.parseExternalDataset(file);
      setExternalDataset(parsed);
      setSourceMode('external');
      addToast(
        'success',
        `Đã đọc ${parsed.valid_points_count}/${parsed.total_raw_points} điểm hợp lệ từ ${parsed.dataset_name} (${parsed.file_format.toUpperCase()}).`
      );
      const res = await api.compareExternalDataset({
        dataset_name: parsed.dataset_name,
        records: parsed.records,
        algorithms: selectedAlgos,
        params,
      });
      setResult(res);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Không thể nhập file dữ liệu GPS.';
      setError(msg);
      addToast('error', msg);
    } finally {
      setParsingExternal(false);
      e.target.value = '';
    }
  };

  useEffect(() => {
    if (user && sourceMode === 'device' && selectedDeviceId) {
      void runComparison();
    }
  }, [user, sourceMode, selectedDeviceId]);

  const toggleAlgo = (key: AlgorithmKey) => {
    setSelectedAlgos((prev) =>
      prev.includes(key) ? (prev.length > 1 ? prev.filter((k) => k !== key) : prev) : [...prev, key]
    );
  };

  const handleExport = async (format: 'csv' | 'json') => {
    if (!selectedAlgos.length) return;
    try {
      let blob: Blob;
      let filename: string;
      if (sourceMode === 'external' && externalDataset) {
        blob = await api.exportExternalDatasetBlob({
          dataset_name: externalDataset.dataset_name,
          records: externalDataset.records,
          algorithms: selectedAlgos,
          params,
          format,
        });
        filename = `external_analysis_${externalDataset.dataset_name.replace(/[^a-zA-Z0-9_-]/g, '_')}.${format}`;
      } else {
        if (!selectedDeviceId) return;
        const { from, to } = buildTimeRange();
        blob = await api.exportAnalysisBlob({
          device_id: selectedDeviceId,
          from,
          to,
          algorithms: selectedAlgos,
          params,
          format,
        });
        filename = `gps_analysis_${selectedDeviceId.slice(0, 8)}.${format}`;
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      addToast('success', `Đã xuất kết quả so sánh dạng ${format.toUpperCase()}.`);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Xuất dữ liệu thất bại.');
    }
  };

  // Reference points for charts (based on first available result, preferring raw)
  const chartData = useMemo(() => {
    if (!result) return [];
    const baseKey = result.results.raw ? 'raw' : Object.keys(result.results)[0];
    if (!baseKey) return [];
    const basePts = result.results[baseKey].points;
    const kalmanAdapPts = result.results.kalman_adaptive?.points;
    const kalmanStdPts = result.results.kalman_standard?.points;
    const maPts = result.results.moving_average?.points;
    const medPts = result.results.median?.points;

    return basePts.map((pt, i) => ({
      idx: i + 1,
      time: formatVietnamTime(pt.recorded_at).split(' ')[0] || String(i + 1),
      accuracy: pt.accuracy_m ?? null,
      dt: pt.dt_sec ?? null,
      raw_speed: pt.derived_speed_mps ?? null,
      kalman_speed: kalmanAdapPts?.[i]?.derived_speed_mps ?? null,
      disp_ma: maPts?.[i]?.displacement_from_raw_m ?? null,
      disp_med: medPts?.[i]?.displacement_from_raw_m ?? null,
      disp_kstd: kalmanStdPts?.[i]?.displacement_from_raw_m ?? null,
      disp_kadap: kalmanAdapPts?.[i]?.displacement_from_raw_m ?? null,
    }));
  }, [result]);

  const mapBoundsPoints = useMemo(() => {
    if (!result) return [];
    const firstKey = result.results.raw ? 'raw' : Object.keys(result.results)[0];
    if (!firstKey) return [];
    return result.results[firstKey].points
      .filter((p) => !p.was_dropped)
      .map((p) => [p.latitude, p.longitude] as [number, number]);
  }, [result]);

  const outlierPoints = useMemo(() => {
    if (!result) return [];
    const firstKey = Object.keys(result.results)[0];
    if (!firstKey) return [];
    return result.results[firstKey].points.filter((p) => p.is_outlier);
  }, [result]);

  if (!user) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center max-w-lg mx-auto space-y-3">
        <FlaskConical className="h-10 w-10 text-blue-600 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">Vui lòng đăng nhập để sử dụng GPS Analysis Lab</h2>
        <Link to="/" className="inline-block px-5 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-lg">
          Đăng nhập
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* Header & Ground Truth Disclaimer */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
              <FlaskConical className="h-5 w-5 text-teal-600" />
              GPS Analysis Lab — So sánh Thuật toán Lọc (Phase 2)
            </h2>
            <p className="text-xs text-slate-600">
              Chế độ phân tích chỉ-đọc (read-only). Dữ liệu GPS gốc trong Database được bảo toàn nguyên vẹn.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void runComparison()}
              disabled={loading || !selectedDeviceId}
              className="flex items-center gap-1.5 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold rounded-lg disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" /> {loading ? 'Đang chạy...' : 'Chạy so sánh'}
            </button>
            <button
              type="button"
              onClick={() => void handleExport('csv')}
              disabled={!result}
              className="flex items-center gap-1.5 px-3 py-2 bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold rounded-lg disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" /> Xuất CSV
            </button>
            <button
              type="button"
              onClick={() => void handleExport('json')}
              disabled={!result}
              className="flex items-center gap-1.5 px-3 py-2 bg-slate-700 hover:bg-slate-800 text-white text-xs font-semibold rounded-lg disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" /> Xuất JSON
            </button>
          </div>
        </div>

        <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900 flex items-start gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
          <span>
            <strong>Lưu ý khoa học (Chưa có Ground Truth):</strong> Khoảng cách giữa Raw GPS và Filtered GPS chỉ là{' '}
            <em>độ dịch chuyển do bộ lọc</em>, <strong>không phải sai số thực tế hay RMSE</strong>. Không chọn thuật
            toán chỉ vì đường vẽ trông mượt hơn hoặc quãng đường ngắn hơn.
          </span>
        </div>
      </div>

      {/* Controls Grid: Device + Algorithms + Parameters */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Device OR External Dataset Import selection */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 w-full text-xs">
            <button
              type="button"
              onClick={() => setSourceMode('device')}
              className={`flex-1 py-1.5 px-2 rounded-md font-semibold transition ${
                sourceMode === 'device' ? 'bg-blue-600 text-white shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Thiết bị hệ thống
            </button>
            <button
              type="button"
              onClick={() => setSourceMode('external')}
              className={`flex-1 py-1.5 px-2 rounded-md font-semibold transition ${
                sourceMode === 'external' ? 'bg-purple-600 text-white shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Nhập GPX / CSV / JSON
            </button>
          </div>

          {sourceMode === 'device' ? (
            <div className="space-y-2">
              <label htmlFor="lab-device" className="block text-xs font-semibold text-slate-700">
                Thiết bị phân tích
              </label>
              <select
                id="lab-device"
                value={selectedDeviceId}
                onChange={(e) => setSelectedDeviceId(e.target.value)}
                className="w-full px-3 py-2 text-sm bg-slate-50 border border-slate-300 rounded-lg"
              >
                {devices.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
                  </option>
                ))}
              </select>
              <input
                type="date"
                value={dateFilter}
                onChange={(e) => setDateFilter(e.target.value)}
                aria-label="Lọc theo ngày"
                className="w-full px-3 py-1.5 text-xs bg-slate-50 border border-slate-300 rounded-lg"
              />
            </div>
          ) : (
            <div className="space-y-2">
              <label className="block text-xs font-semibold text-purple-900">
                Nhập dữ liệu GPS bên ngoài (tách biệt hoàn toàn)
              </label>
              <label className="flex flex-col items-center justify-center gap-1.5 px-3 py-4 border-2 border-dashed border-purple-300 rounded-xl bg-purple-50/60 hover:bg-purple-50 cursor-pointer text-center">
                <Upload className="h-5 w-5 text-purple-600" />
                <span className="text-xs font-semibold text-purple-900">
                  {parsingExternal ? 'Đang đọc và kiểm tra file...' : 'Chọn file .GPX, .CSV hoặc .JSON'}
                </span>
                <span className="text-[11px] text-slate-500">Không lưu vào DB giám sát người cao tuổi</span>
                <input
                  type="file"
                  accept=".gpx,.xml,.csv,.json,.gz"
                  onChange={handleExternalFileChange}
                  className="hidden"
                />
              </label>
              {externalDataset && (
                <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] space-y-1 text-slate-700">
                  <div className="font-bold text-slate-900 truncate">{externalDataset.dataset_name}</div>
                  <div>
                    Hợp lệ: <strong>{externalDataset.valid_points_count}/{externalDataset.total_raw_points}</strong> | Loại:{' '}
                    <strong>{externalDataset.rejected_points_count}</strong> | Trùng giờ: {externalDataset.duplicate_timestamps_count}
                  </div>
                  <div>
                    Quãng đường gốc: <strong>{formatDistance(externalDataset.raw_distance_m)}</strong> | Thiếu accuracy:{' '}
                    {externalDataset.missing_accuracy_count}
                  </div>
                  {externalDataset.rejection_reasons.length > 0 && (
                    <div className="text-amber-700">
                      Lý do loại: {externalDataset.rejection_reasons.slice(0, 2).join('; ')}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="pt-2 border-t border-slate-100 space-y-1.5">
            <div className="text-xs font-semibold text-slate-700">Chọn thuật toán so sánh</div>
            {ALL_ALGORITHMS.map((a) => (
              <label key={a.key} className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={selectedAlgos.includes(a.key)}
                  onChange={() => toggleAlgo(a.key)}
                  className="rounded border-slate-300"
                />
                <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: a.color }} />
                <span>{a.label}</span>
              </label>
            ))}
          </div>

          <div className="pt-2 border-t border-slate-100">
            <label className="flex items-start gap-2 text-xs font-semibold text-teal-800 cursor-pointer">
              <input
                type="checkbox"
                checked={params.stationary_drift_suppression}
                onChange={(e) =>
                  setParams((p) => ({ ...p, stationary_drift_suppression: e.target.checked }))
                }
                className="mt-0.5 rounded border-teal-400"
              />
              <span>Bật Stationary Drift Suppression (tùy chọn độc lập)</span>
            </label>
          </div>
        </div>

        {/* Parameter Tuning */}
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold text-slate-800 uppercase flex items-center gap-1.5">
              <Sliders className="h-4 w-4 text-blue-600" /> Tham số thuật toán (Causal & ENU mét)
            </h3>
            <button
              type="button"
              onClick={() => setParams(DEFAULT_PARAMS)}
              className="text-xs text-blue-600 hover:underline"
            >
              Đặt lại mặc định
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs">
            <div>
              <label className="block text-slate-600 mb-1">MA Window ({params.ma_window} mẫu)</label>
              <input
                type="range"
                min={1}
                max={9}
                value={params.ma_window}
                onChange={(e) => setParams((p) => ({ ...p, ma_window: Number(e.target.value) }))}
                className="w-full"
              />
              <label className="flex items-center gap-1.5 mt-1 text-[11px] text-slate-600">
                <input
                  type="checkbox"
                  checked={params.ma_weighted}
                  onChange={(e) => setParams((p) => ({ ...p, ma_weighted: e.target.checked }))}
                />
                Trọng số 1/accuracy²
              </label>
            </div>

            <div>
              <label className="block text-slate-600 mb-1">
                Median ({params.median_window} mẫu) / Giới hạn cửa sổ ({params.max_window_sec}s)
              </label>
              <input
                type="range"
                min={1}
                max={9}
                step={2}
                value={params.median_window}
                onChange={(e) => setParams((p) => ({ ...p, median_window: Number(e.target.value) }))}
                className="w-full"
              />
              <input
                type="number"
                min={0}
                max={600}
                value={params.max_window_sec}
                onChange={(e) => setParams((p) => ({ ...p, max_window_sec: Number(e.target.value) }))}
                title="Giới hạn thời gian tối đa của cửa sổ MA/Median (0 = không giới hạn thời gian)"
                className="mt-1 w-full px-2 py-0.5 border border-slate-300 rounded text-[11px]"
              />
            </div>

            <div>
              <label className="block text-slate-600 mb-1">
                Kalman Process Noise σ_a ({params.process_noise_a} m/s²)
              </label>
              <input
                type="range"
                min={0.1}
                max={3.0}
                step={0.1}
                value={params.process_noise_a}
                onChange={(e) => setParams((p) => ({ ...p, process_noise_a: Number(e.target.value) }))}
                className="w-full"
              />
            </div>

            <div>
              <label className="block text-slate-600 mb-1">
                Standard Kalman Fixed R ({params.standard_r_m} m)
              </label>
              <input
                type="range"
                min={3}
                max={40}
                step={1}
                value={params.standard_r_m}
                onChange={(e) => setParams((p) => ({ ...p, standard_r_m: Number(e.target.value) }))}
                className="w-full"
              />
            </div>

            <div>
              <label className="block text-slate-600 mb-1">
                Adaptive-R Scale ({params.adaptive_r_scale.toFixed(2)} × acc)
              </label>
              <input
                type="range"
                min={0.3}
                max={1.5}
                step={0.05}
                value={params.adaptive_r_scale}
                onChange={(e) => setParams((p) => ({ ...p, adaptive_r_scale: Number(e.target.value) }))}
                className="w-full"
              />
            </div>

            <div>
              <label className="block text-slate-600 mb-1">
                Gap Reset ({params.gap_reset_sec}s) & Drift R ({params.drift_radius_m}m)
              </label>
              <div className="flex gap-2">
                <input
                  type="number"
                  min={15}
                  max={600}
                  value={params.gap_reset_sec}
                  onChange={(e) => setParams((p) => ({ ...p, gap_reset_sec: Number(e.target.value) || 120 }))}
                  className="w-1/2 px-2 py-1 border border-slate-300 rounded"
                />
                <input
                  type="number"
                  min={2}
                  max={25}
                  value={params.drift_radius_m}
                  onChange={(e) => setParams((p) => ({ ...p, drift_radius_m: Number(e.target.value) || 6 }))}
                  className="w-1/2 px-2 py-1 border border-slate-300 rounded"
                />
              </div>
            </div>
          </div>

          <div className="text-[11px] text-slate-500 flex items-center gap-1.5 pt-1">
            <Info className="h-3.5 w-3.5 text-slate-400 shrink-0" />
            <span>
              Giả định Adaptive-R: <code className="bg-slate-100 px-1 rounded">σ_r = clamp(scale × accuracy_m, 3m, 100m)</code>{' '}
              (mặc định scale = 1/√2 ≈ 0.71, không coi accuracy_m là độ lệch chuẩn tuyệt đối đã đo kiểm).
            </span>
          </div>
        </div>
      </div>

      {error && (
        <div role="alert" className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-800">
          {error}
        </div>
      )}

      {/* External Dataset Preview & Validation Table (Phase 2.4) */}
      {sourceMode === 'external' && externalDataset && (
        <div className="bg-white rounded-xl border border-purple-200 p-4 shadow-sm space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-bold text-purple-900">
              Xem trước bộ dữ liệu bên ngoài: {externalDataset.dataset_name} ({externalDataset.file_format.toUpperCase()})
            </div>
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-purple-100 text-purple-800 border border-purple-200">
              Cô lập hoàn toàn — không ghi vào DB giám sát realtime
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2 text-xs">
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Điểm hợp lệ</div>
              <div className="font-bold text-slate-900">
                {externalDataset.valid_points_count} / {externalDataset.total_raw_points}
              </div>
            </div>
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Bị loại / Sai thứ tự</div>
              <div className="font-bold text-slate-900">
                {externalDataset.rejected_points_count} / {externalDataset.out_of_order_count}
              </div>
            </div>
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Trùng giờ / Trùng tọa độ</div>
              <div className="font-bold text-slate-900">
                {externalDataset.duplicate_timestamps_count} / {externalDataset.duplicate_coords_count}
              </div>
            </div>
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Thiếu Accuracy / Speed</div>
              <div className="font-bold text-slate-900">
                {externalDataset.missing_accuracy_count} / {externalDataset.missing_speed_count}
              </div>
            </div>
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Quãng đường gốc</div>
              <div className="font-bold text-slate-900">{formatDistance(externalDataset.raw_distance_m)}</div>
            </div>
            <div className="p-2 rounded-lg bg-slate-50 border border-slate-200">
              <div className="text-[11px] text-slate-500">Bắt đầu (VN)</div>
              <div className="font-bold text-slate-900 truncate">
                {externalDataset.start_time ? formatVietnamTime(externalDataset.start_time) : '—'}
              </div>
            </div>
          </div>
          <div className="max-h-44 overflow-auto border border-slate-200 rounded-lg">
            <table className="w-full text-[11px] text-left">
              <thead className="bg-slate-50 text-slate-600 sticky top-0">
                <tr>
                  <th className="px-2.5 py-1.5">#</th>
                  <th className="px-2.5 py-1.5">Thời gian (VN)</th>
                  <th className="px-2.5 py-1.5">Vĩ độ</th>
                  <th className="px-2.5 py-1.5">Kinh độ</th>
                  <th className="px-2.5 py-1.5">Độ cao (m)</th>
                  <th className="px-2.5 py-1.5">Sai số nguồn</th>
                  <th className="px-2.5 py-1.5">Tốc độ suy ra (m/s)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {externalDataset.records.slice(0, 30).map((r, i) => (
                  <tr key={r.event_id}>
                    <td className="px-2.5 py-1 text-slate-500">{i + 1}</td>
                    <td className="px-2.5 py-1">{formatVietnamTime(r.recorded_at)}</td>
                    <td className="px-2.5 py-1 font-mono">{r.latitude.toFixed(6)}</td>
                    <td className="px-2.5 py-1 font-mono">{r.longitude.toFixed(6)}</td>
                    <td className="px-2.5 py-1">{r.altitude_m != null ? r.altitude_m.toFixed(1) : 'null'}</td>
                    <td className="px-2.5 py-1">{r.accuracy_m != null ? `${r.accuracy_m.toFixed(1)} m` : 'null'}</td>
                    <td className="px-2.5 py-1">
                      {r.derived_speed_mps != null ? r.derived_speed_mps.toFixed(2) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {externalDataset.records.length > 30 && (
            <div className="text-[11px] text-slate-500">
              Đang hiển thị 30/{externalDataset.records.length} điểm đầu tiên để xem trước. Toàn bộ điểm đều được đưa vào tính toán.
            </div>
          )}
        </div>
      )}

      {/* Map Comparison Section */}
      {result && (
        <>
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`px-2.5 py-1 rounded-full text-xs font-semibold border ${
                    result.is_simulated
                      ? 'bg-amber-100 text-amber-900 border-amber-300'
                      : 'bg-teal-600 text-white border-teal-700'
                  }`}
                >
                  {result.is_simulated ? 'Dữ liệu Mô phỏng' : 'Dữ liệu Thật (Real)'} — {result.record_count} điểm
                </span>
                <span className="px-2.5 py-1 rounded-full text-xs font-medium bg-blue-50 text-blue-800 border border-blue-200">
                  Khoảng trống &gt;30s: {result.data_gaps.length} | Cửa sổ đứng yên: {result.stationary_window_count}
                </span>
              </div>

              {/* Layer visibility toggles */}
              <div className="flex flex-wrap items-center gap-1.5">
                {ALL_ALGORITHMS.filter((a) => Boolean(result.results[a.key])).map((a) => {
                  const active = visibleAlgos[a.key] !== false;
                  return (
                    <button
                      key={a.key}
                      type="button"
                      onClick={() => setVisibleAlgos((v) => ({ ...v, [a.key]: !active }))}
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium border ${
                        active ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-500 border-slate-300'
                      }`}
                    >
                      <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: a.color }} />
                      {a.label}
                      {active ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
                    </button>
                  );
                })}
                <button
                  type="button"
                  onClick={() => setShowGaps((v) => !v)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-medium border ${
                    showGaps ? 'bg-amber-500 text-white border-amber-600' : 'bg-white text-slate-500 border-slate-300'
                  }`}
                >
                  Khoảng trống ({result.data_gaps.length})
                </button>
                <button
                  type="button"
                  onClick={() => setShowOutliers((v) => !v)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-medium border ${
                    showOutliers ? 'bg-red-600 text-white border-red-700' : 'bg-white text-slate-500 border-slate-300'
                  }`}
                >
                  Outliers ({outlierPoints.length})
                </button>
              </div>
            </div>

            <div className="relative h-[460px] rounded-xl overflow-hidden border border-slate-200" data-testid="analysis-map">
              <div className="absolute bottom-7 right-3 z-[400] flex items-center gap-1 p-1 rounded-xl bg-white/95 backdrop-blur-md border border-slate-200 shadow-lg">
                {MAP_STYLE_LIST.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => handleSelectStyle(preset.id)}
                    title={preset.description}
                    className={`px-2.5 py-1 text-[11px] font-semibold rounded-lg transition ${
                      mapStyleId === preset.id
                        ? 'bg-slate-900 text-white shadow-sm'
                        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                    }`}
                  >
                    {preset.shortLabel}
                  </button>
                ))}
              </div>
              <MapContainer
                center={[21.0285, 105.8542]}
                zoom={14}
                preferCanvas={true}
                scrollWheelZoom
                className="h-full w-full"
              >
                <TileLayer
                  key={`lab-base-${mapStyleId}`}
                  url={mapConfig.tileUrl}
                  attribution={mapConfig.attribution}
                  maxZoom={mapConfig.maxZoom}
                  subdomains={mapConfig.subdomains || 'abc'}
                  detectRetina={Boolean(mapConfig.detectRetina)}
                />
                {mapConfig.labelOverlayUrl && (
                  <TileLayer
                    key={`lab-labels-${mapStyleId}`}
                    url={mapConfig.labelOverlayUrl}
                    attribution={mapConfig.labelOverlayAttribution || ''}
                    maxZoom={mapConfig.maxZoom}
                    subdomains="abcd"
                    detectRetina={true}
                  />
                )}
                <FitBoundsHelper points={mapBoundsPoints} />

                {/* Draw each visible algorithm's segmented polylines (or road-following A* polylines for Map Matching) */}
                {ALL_ALGORITHMS.filter((a) => result.results[a.key] && visibleAlgos[a.key] !== false).map((a) => {
                  const algoRes = result.results[a.key];
                  if (
                    algoRes.matched_route_polylines &&
                    algoRes.matched_route_polylines.length > 0
                  ) {
                    return algoRes.matched_route_polylines.map((coords, idx) => {
                      if (coords.length < 2) return null;
                      return (
                        <Polyline
                          key={`${a.key}-road-${idx}`}
                          positions={coords}
                          pathOptions={{
                            color: a.color,
                            weight: 4.5,
                            opacity: 0.92,
                          }}
                        >
                          <Popup>
                            <div className="text-xs space-y-1">
                              <div className="font-bold text-purple-800">{a.label}</div>
                              <div>
                                Quãng đường theo đường bộ OSM: ~
                                {algoRes.metrics.matched_route_distance_m != null
                                  ? `${Math.round(algoRes.metrics.matched_route_distance_m)} m`
                                  : '—'}
                              </div>
                              {algoRes.metrics.map_match_status && (
                                <div className="text-slate-600">{algoRes.metrics.map_match_status}</div>
                              )}
                            </div>
                          </Popup>
                        </Polyline>
                      );
                    });
                  }
                  const byId = new Map(algoRes.points.map((p) => [p.event_id, p]));
                  return algoRes.segments.map((segIds, idx) => {
                    const coords = segIds
                      .map((id) => byId.get(id))
                      .filter((p): p is NonNullable<typeof p> => Boolean(p))
                      .map((p) => [p.latitude, p.longitude] as [number, number]);
                    if (coords.length < 2) return null;
                    return (
                      <Polyline
                        key={`${a.key}-seg-${idx}`}
                        positions={coords}
                        pathOptions={{
                          color: a.color,
                          weight: a.key === 'raw' ? 3 : 3.5,
                          opacity: a.key === 'raw' ? 0.65 : 0.9,
                          dashArray: a.key === 'raw' ? '6 4' : undefined,
                        }}
                      />
                    );
                  });
                })}

                {/* Highlight data gaps (> 30s) */}
                {showGaps &&
                  result.data_gaps.map((g, idx) => (
                    <Polyline
                      key={`gap-${idx}`}
                      positions={[
                        [g.from_lat, g.from_lon],
                        [g.to_lat, g.to_lon],
                      ]}
                      pathOptions={{ color: '#d97706', weight: 3, dashArray: '4 8', opacity: 0.9 }}
                    >
                      <Popup>
                        <div className="text-xs">
                          <div className="font-bold text-amber-800">Khoảng trống dữ liệu: {g.gap_seconds}s</div>
                          <div>{g.triggered_reset ? 'Đã reset trạng thái bộ lọc' : 'Dưới ngưỡng reset'}</div>
                        </div>
                      </Popup>
                    </Polyline>
                  ))}

                {/* Highlight outliers */}
                {showOutliers &&
                  outlierPoints.map((o) => (
                    <CircleMarker
                      key={`out-${o.event_id}`}
                      center={[o.raw_latitude, o.raw_longitude]}
                      radius={6}
                      pathOptions={{ color: '#b91c1c', fillColor: '#ef4444', fillOpacity: 0.9 }}
                    >
                      <Popup>
                        <div className="text-xs">
                          <div className="font-bold text-red-700">Điểm GPS nhảy bất thường</div>
                          <div>Thời gian: {formatVietnamTime(o.recorded_at)}</div>
                        </div>
                      </Popup>
                    </CircleMarker>
                  ))}
              </MapContainer>
            </div>
          </div>

          {/* Quantitative Comparison Table */}
          <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-800">Bảng so sánh định lượng giữa các thuật toán</h3>
              <span className="text-[11px] text-slate-500">
                Độ dịch chuyển so với Raw ≠ Sai số thực tế (chưa có Ground Truth)
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600 border-b border-slate-200">
                  <tr>
                    <th className="px-3 py-2.5">Thuật toán</th>
                    <th className="px-3 py-2.5">Tổng quãng đường</th>
                    <th className="px-3 py-2.5">Drift đứng yên (m / Max R)</th>
                    <th className="px-3 py-2.5">Dịch chuyển vs Raw (TB / P95 / Max)</th>
                    <th className="px-3 py-2.5">Góc rẽ TB</th>
                    <th className="px-3 py-2.5">Giữ / Sửa / Loại</th>
                    <th className="px-3 py-2.5">Thời gian xử lý</th>
                    <th className="px-3 py-2.5">Độ trễ lọc (mẫu)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {Object.values(result.results).map(({ metrics }) => (
                    <tr key={metrics.algorithm} className="hover:bg-slate-50">
                      <td className="px-3 py-2.5 font-semibold text-slate-900 whitespace-nowrap">
                        {metrics.label}
                        {metrics.stationary_drift_suppression && (
                          <span className="ml-1.5 px-1.5 py-0.5 text-[10px] bg-teal-50 text-teal-800 border border-teal-200 rounded">
                            +DriftGuard
                          </span>
                        )}
                        {metrics.map_match_confidence !== null && metrics.map_match_confidence !== undefined && (
                          <div className="text-[10px] font-normal text-slate-500 mt-0.5" title={metrics.map_match_status || ''}>
                            Độ tin cậy Map Match: <strong>{Math.round(metrics.map_match_confidence * 100)}%</strong>
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-bold text-slate-900 whitespace-nowrap">
                        {formatDistance(metrics.total_distance_m)}
                        {metrics.unobserved_gap_distance_m > 0 && (
                          <div className="text-[10px] font-normal text-amber-700">
                            +gap ẩn: {formatDistance(metrics.unobserved_gap_distance_m)}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {metrics.stationary_drift_distance_m.toFixed(2)} m / {metrics.stationary_max_radius_m.toFixed(2)} m
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {metrics.mean_displacement_from_raw_m.toFixed(2)} / {metrics.p95_displacement_from_raw_m.toFixed(2)} /{' '}
                        {metrics.max_displacement_from_raw_m.toFixed(2)} m
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {metrics.mean_turn_angle_deg !== null ? `${metrics.mean_turn_angle_deg}°` : '—'}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {metrics.points_retained} / {metrics.points_modified} / {metrics.points_dropped}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">{metrics.processing_time_ms.toFixed(2)} ms</td>
                      <td className="px-3 py-2.5 whitespace-nowrap">~{metrics.algorithmic_lag_samples}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* 4 Diagnostic Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <h4 className="text-xs font-bold text-slate-800 mb-2">1. Sai số thiết bị báo cáo (accuracy_m)</h4>
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                    <YAxis tick={{ fontSize: 10 }} unit="m" />
                    <Tooltip />
                    <Line type="monotone" dataKey="accuracy" name="accuracy_m" stroke="#2563eb" dot={false} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <h4 className="text-xs font-bold text-slate-800 mb-2">2. Chu kỳ lấy mẫu (Sampling Interval dt)</h4>
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                    <YAxis tick={{ fontSize: 10 }} unit="s" />
                    <Tooltip />
                    <Line type="monotone" dataKey="dt" name="dt (giây)" stroke="#d97706" dot={false} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <h4 className="text-xs font-bold text-slate-800 mb-2">3. Tốc độ suy ra (Raw vs Adaptive Kalman)</h4>
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                    <YAxis tick={{ fontSize: 10 }} unit="m/s" />
                    <Tooltip />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Line type="monotone" dataKey="raw_speed" name="Raw speed" stroke="#64748b" dot={false} strokeWidth={1.5} />
                    <Line type="monotone" dataKey="kalman_speed" name="Adaptive Kalman" stroke="#0d9488" dot={false} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <h4 className="text-xs font-bold text-slate-800 mb-2">
                4. Độ dịch chuyển giữa Raw GPS và Filtered GPS (m)
              </h4>
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                    <YAxis tick={{ fontSize: 10 }} unit="m" />
                    <Tooltip />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Line type="monotone" dataKey="disp_ma" name="Moving Avg" stroke="#8b5cf6" dot={false} />
                    <Line type="monotone" dataKey="disp_med" name="Median" stroke="#ec4899" dot={false} />
                    <Line type="monotone" dataKey="disp_kstd" name="Std Kalman" stroke="#f59e0b" dot={false} />
                    <Line type="monotone" dataKey="disp_kadap" name="Adaptive Kalman" stroke="#0d9488" dot={false} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
