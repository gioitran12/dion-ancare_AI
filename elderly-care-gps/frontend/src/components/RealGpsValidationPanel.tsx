import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Database,
  Download,
  Play,
  Radio,
  ShieldCheck,
  Sliders,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { routineLabApi } from '../services/routineLabApi';
import { Device } from '../types/gps';

export const RealGpsValidationPanel: React.FC = () => {
  const { addToast } = useAuth();
  const [datasets, setDatasets] = useState<
    Array<{ dataset_id: string; label: string; source: string; format: string; available: boolean }>
  >([]);
  const [selectedDataset, setSelectedDataset] = useState('geolife_153');
  const [maxDays, setMaxDays] = useState(30);
  const [trainDays, setTrainDays] = useState(14);
  const [valDays, setValDays] = useState(7);
  const [replayMode, setReplayMode] = useState<'virtual_time' | '10x' | '100x' | 'realtime'>('virtual_time');
  const [faultEnabled, setFaultEnabled] = useState(false);
  const [noiseM, setNoiseM] = useState(0);
  const [driftM, setDriftM] = useState(0);
  const [gapMin, setGapMin] = useState(0);
  const [oooRate, setOooRate] = useState(0);
  const [dupRate, setDupRate] = useState(0);
  const [simRestart, setSimRestart] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Record<string, any> | null>(null);

  // Shadow Mode (Stage J)
  const [realDevices, setRealDevices] = useState<Device[]>([]);
  const [shadowDeviceId, setShadowDeviceId] = useState('');
  const [shadowResult, setShadowResult] = useState<any | null>(null);
  const [runningShadow, setRunningShadow] = useState(false);

  useEffect(() => {
    void routineLabApi
      .listRealGpsDatasets()
      .then((res) => setDatasets(res.datasets))
      .catch(() => {});
    void api
      .listDevices(false)
      .then((list) => {
        setRealDevices(list);
        if (list.length > 0) setShadowDeviceId(list[0].id);
      })
      .catch(() => {});
  }, []);

  const handleRunReplay = async () => {
    setRunning(true);
    try {
      const res = await routineLabApi.runRealGpsReplay({
        dataset_id: selectedDataset,
        max_days: maxDays,
        train_days: trainDays,
        val_days: valDays,
        replay_mode: replayMode,
        min_interval_sec: 60,
        include_controlled_eval_events: true,
        fault_config: {
          enabled: faultEnabled,
          position_noise_m: noiseM,
          stationary_drift_m: driftM,
          signal_loss_gap_minutes: gapMin,
          out_of_order_rate: oooRate,
          duplicate_event_rate: dupRate,
          simulate_backend_restart: simRestart,
        },
      });
      setResult(res);
      addToast('success', `Hoàn tất kiểm định GPS thật (${res.dataset_id}) trong ${res.elapsed_wall_sec}s.`);
    } catch (err: any) {
      addToast('error', err?.message || 'Lỗi khi chạy kiểm định GPS thật.');
    } finally {
      setRunning(false);
    }
  };

  const handleExportJson = () => {
    if (!result) return;
    const blob = new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `phase81_real_gps_${result.dataset_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExportCsv = () => {
    if (!result) return;
    const headers = [
      'dataset_id',
      'is_fault_injected',
      'fault_description',
      'total_days_with_data',
      'ingested_points',
      'profile_status_after_train',
      'learned_places_count',
      'learned_routes_count',
      'tp',
      'fp',
      'fn',
      'tn',
      'precision',
      'recall',
      'f1_score',
      'false_alerts_per_person_day',
      'median_detection_latency_sec',
    ];
    const row = headers.map((h) => JSON.stringify(result[h] ?? '')).join(',');
    const csv = `${headers.join(',')}\n${row}\n`;
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `phase81_real_gps_${result.dataset_id}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleRunShadow = async () => {
    if (!shadowDeviceId) return;
    setRunningShadow(true);
    try {
      const res = await routineLabApi.evaluateShadowMode({ device_id: shadowDeviceId, lookback_hours: 24 });
      setShadowResult(res);
      addToast('info', `Shadow Mode kiểm tra ${res.points_inspected} điểm GPS (0 cảnh báo thật gửi đi).`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể chạy Shadow Mode.');
    } finally {
      setRunningShadow(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Dataset Manager + Replay + Fault Injection Controls */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 sm:p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Database className="w-4 h-4 text-slate-700" />
            <h2 className="text-sm font-bold text-slate-900">
              Dataset Manager & Real GPS Replay (Phase 8.1)
            </h2>
          </div>
          <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700">
            <ShieldCheck className="w-3.5 h-3.5" /> In-memory Sandbox · Không gửi Web Push thật
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="md:col-span-2">
            <label className="block text-xs font-semibold text-slate-700 mb-1">Bộ dữ liệu GPS thật</label>
            <select
              value={selectedDataset}
              onChange={(e) => setSelectedDataset(e.target.value)}
              className="w-full h-9 rounded-lg border border-slate-200 bg-slate-50 px-2.5 text-xs text-slate-800"
            >
              {datasets.map((d) => (
                <option key={d.dataset_id} value={d.dataset_id} disabled={!d.available}>
                  {d.label} ({d.format.toUpperCase()}) {!d.available ? '[Chưa tải]' : ''}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-700 mb-1">Chế độ Replay</label>
            <select
              value={replayMode}
              onChange={(e) => setReplayMode(e.target.value as any)}
              className="w-full h-9 rounded-lg border border-slate-200 bg-slate-50 px-2.5 text-xs text-slate-800"
            >
              <option value="virtual_time">Virtual Time (Tăng tốc tối đa)</option>
              <option value="100x">100x Replay</option>
              <option value="10x">10x Replay</option>
              <option value="realtime">Thời gian thực</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-700 mb-1">Chia ngày (Train / Val / Tổng)</label>
            <div className="grid grid-cols-3 gap-1">
              <input
                type="number"
                min={1}
                max={45}
                value={trainDays}
                onChange={(e) => setTrainDays(Number(e.target.value))}
                className="h-9 rounded-lg border border-slate-200 px-2 text-xs"
                title="Train days"
              />
              <input
                type="number"
                min={0}
                max={14}
                value={valDays}
                onChange={(e) => setValDays(Number(e.target.value))}
                className="h-9 rounded-lg border border-slate-200 px-2 text-xs"
                title="Val days"
              />
              <input
                type="number"
                min={1}
                max={60}
                value={maxDays}
                onChange={(e) => setMaxDays(Number(e.target.value))}
                className="h-9 rounded-lg border border-slate-200 px-2 text-xs"
                title="Max days"
              />
            </div>
          </div>
        </div>

        {/* Fault Injection Stress Testing */}
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-3">
          <div className="flex items-center justify-between">
            <label className="inline-flex items-center gap-2 text-xs font-bold text-slate-800 cursor-pointer">
              <input
                type="checkbox"
                checked={faultEnabled}
                onChange={(e) => setFaultEnabled(e.target.checked)}
                className="rounded border-slate-300"
              />
              <Sliders className="w-3.5 h-3.5 text-slate-600" />
              Bật Real GPS Fault Injection (Stress Test — tách riêng khỏi Benchmark tự nhiên)
            </label>
          </div>
          {faultEnabled && (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
              <div>
                <label className="block text-[11px] text-slate-600 mb-0.5">Nhiễu vị trí (m)</label>
                <select
                  value={noiseM}
                  onChange={(e) => setNoiseM(Number(e.target.value))}
                  className="w-full h-8 rounded border border-slate-200 bg-white px-2 text-xs"
                >
                  {[0, 5, 10, 20, 30, 50, 100].map((v) => (
                    <option key={v} value={v}>
                      {v} m
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-600 mb-0.5">GPS Drift đứng yên (m)</label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={driftM}
                  onChange={(e) => setDriftM(Number(e.target.value))}
                  className="w-full h-8 rounded border border-slate-200 bg-white px-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-600 mb-0.5">Mất tín hiệu (phút)</label>
                <select
                  value={gapMin}
                  onChange={(e) => setGapMin(Number(e.target.value))}
                  className="w-full h-8 rounded border border-slate-200 bg-white px-2 text-xs"
                >
                  {[0, 1, 5, 15, 30].map((v) => (
                    <option key={v} value={v}>
                      {v} phút
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-600 mb-0.5">Sai thứ tự (%)</label>
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={0.5}
                  value={oooRate}
                  onChange={(e) => setOooRate(Number(e.target.value))}
                  className="w-full h-8 rounded border border-slate-200 bg-white px-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-600 mb-0.5">Trùng event_id (%)</label>
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={0.5}
                  value={dupRate}
                  onChange={(e) => setDupRate(Number(e.target.value))}
                  className="w-full h-8 rounded border border-slate-200 bg-white px-2 text-xs"
                />
              </div>
              <label className="flex items-center gap-1.5 pt-4 text-[11px] text-slate-700">
                <input
                  type="checkbox"
                  checked={simRestart}
                  onChange={(e) => setSimRestart(e.target.checked)}
                />
                Restart Backend giữa hành trình
              </label>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={running}
            onClick={() => void handleRunReplay()}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            {running ? 'Đang chạy Replay qua Production Services...' : 'Chạy kiểm định GPS thật'}
          </button>
          {result && (
            <>
              <button
                type="button"
                onClick={handleExportCsv}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700"
              >
                <Download className="w-3.5 h-3.5" /> Xuất CSV
              </button>
              <button
                type="button"
                onClick={handleExportJson}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700"
              >
                <Download className="w-3.5 h-3.5" /> Xuất JSON
              </button>
            </>
          )}
        </div>
      </div>

      {/* Benchmark Report & Confusion Matrix */}
      {result && (
        <div className="bg-white border border-slate-200 rounded-2xl p-4 sm:p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
              <Activity className="w-4 h-4 text-slate-700" />
              Kết quả Benchmark: {result.dataset_id} ({result.is_fault_injected ? `Stress: ${result.fault_description}` : 'GPS thật tự nhiên'})
            </h3>
            <span className="text-xs text-slate-500">
              Thời gian chạy: {result.elapsed_wall_sec}s · Trạng thái hồ sơ: <strong>{result.profile_status_after_train}</strong>
            </span>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2.5">
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">Precision / Recall / F1</div>
              <div className="text-sm font-bold text-slate-900 mt-1">
                {(result.precision * 100).toFixed(0)}% / {(result.recall * 100).toFixed(0)}% / {(result.f1_score * 100).toFixed(0)}%
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">Confusion (TP/FP/FN/TN)</div>
              <div className="text-sm font-bold text-slate-900 mt-1">
                {result.tp} / {result.fp} / {result.fn} / {result.tn}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">False Alerts / ngày</div>
              <div className="text-sm font-bold text-slate-900 mt-1">{result.false_alerts_per_person_day}</div>
            </div>
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">Độ trễ Median / P95</div>
              <div className="text-sm font-bold text-slate-900 mt-1">
                {result.median_detection_latency_sec ?? '—'}s / {result.p95_detection_latency_sec ?? '—'}s
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">Địa điểm / Tuyến học được</div>
              <div className="text-sm font-bold text-slate-900 mt-1">
                {result.learned_places_count} ({result.familiar_places_count} quen) · {result.learned_routes_count} tuyến
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 p-3">
              <div className="text-[11px] text-slate-500">Điểm GPS / Coverage</div>
              <div className="text-sm font-bold text-slate-900 mt-1">
                {result.ingested_points} · {(result.data_coverage_ratio * 100).toFixed(0)}%
              </div>
            </div>
          </div>

          {Array.isArray(result.alerts_triggered) && result.alerts_triggered.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-xs font-bold text-slate-700">Timeline cảnh báo phát hiện ({result.alerts_triggered.length})</div>
              <div className="divide-y divide-slate-100 rounded-xl border border-slate-200">
                {result.alerts_triggered.map((al: any) => (
                  <div key={al.alert_id} className="px-3 py-2 flex items-center justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <span className="font-semibold text-slate-900">{al.title}</span>
                      <span className="ml-2 text-slate-500">({al.alert_type})</span>
                    </div>
                    <span className="text-[11px] text-slate-500 shrink-0">{al.detected_at}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Stage J – Shadow Mode for Real iPhone / Android Devices */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 sm:p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Radio className="w-4 h-4 text-slate-700" />
            <h3 className="text-sm font-bold text-slate-900">Shadow Mode – Kiểm thử trên điện thoại thật (iPhone/Android)</h3>
          </div>
          <span className="text-[11px] text-slate-500">Ghi nhận dự đoán bất thường, KHÔNG gửi thông báo tới người thân</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={shadowDeviceId}
            onChange={(e) => setShadowDeviceId(e.target.value)}
            className="h-9 rounded-lg border border-slate-200 bg-slate-50 px-2.5 text-xs text-slate-800 min-w-[240px]"
          >
            {realDevices.length === 0 && <option value="">Chưa có thiết bị điện thoại thật nào kết nối</option>}
            {realDevices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name} ({d.source_type})
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!shadowDeviceId || runningShadow}
            onClick={() => void handleRunShadow()}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold disabled:opacity-40"
          >
            {runningShadow ? 'Đang đánh giá...' : 'Chạy Shadow Mode (24h gần nhất)'}
          </button>
        </div>
        {shadowResult && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs space-y-2">
            <div className="flex items-center gap-2 text-slate-700">
              <CheckCircle2 className="w-4 h-4 text-emerald-600" />
              Đã kiểm tra <strong>{shadowResult.points_inspected}</strong> điểm GPS · Hồ sơ:{' '}
              <strong>{shadowResult.profile_status}</strong> · Cảnh báo thật đã gửi: <strong>0</strong> · Web Push: <strong>0</strong>
            </div>
            {shadowResult.predictions.length === 0 ? (
              <div className="text-slate-500">Không có dự đoán bất thường nào trong 24h gần nhất.</div>
            ) : (
              shadowResult.predictions.map((p: any) => (
                <div key={p.prediction_id} className="bg-white rounded-lg border border-slate-200 p-2.5 flex flex-wrap items-center justify-between gap-2">
                  <div className="text-slate-800">
                    <AlertTriangle className="w-3.5 h-3.5 inline mr-1 text-amber-600" />
                    <strong>{p.anomaly_type}</strong>: {p.detail}
                  </div>
                  <div className="flex gap-1.5">
                    {(['TRUE_POSITIVE', 'FALSE_POSITIVE', 'UNCERTAIN'] as const).map((v) => (
                      <button
                        key={v}
                        type="button"
                        onClick={() => {
                          void routineLabApi
                            .submitShadowFeedback({
                              prediction_id: p.prediction_id,
                              device_id: p.device_id,
                              anomaly_type: p.anomaly_type,
                              verdict: v,
                            })
                            .then(() => addToast('success', `Đã ghi nhận nhãn Shadow Mode: ${v}`));
                        }}
                        className="px-2 py-1 rounded border border-slate-200 hover:bg-slate-100 text-[11px] font-semibold"
                      >
                        {v === 'TRUE_POSITIVE' ? 'Đúng' : v === 'FALSE_POSITIVE' ? 'Báo giả' : 'Chưa rõ'}
                      </button>
                    ))}
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
};
