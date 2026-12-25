import React, { useEffect, useState } from 'react';
import { BellRing, CheckCircle2, ExternalLink, Map, RotateCcw, Save, Server } from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { Device } from '../types/gps';
import { RoutineAlertSettingItem } from '../types/routine';
import {
  getMapProviderConfig,
  MapProviderConfig,
  resetMapProviderConfig,
  saveMapProviderConfig,
} from '../utils/mapConfig';

const STAY_PRESETS = [30, 60, 90, 120];

export const SettingsPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const canManage = Boolean(user && (user.role === 'caregiver' || user.role === 'admin'));

  const [mapConfig, setMapConfig] = useState<MapProviderConfig>(getMapProviderConfig());
  const [health, setHealth] = useState<{ status: string; database: string; service: string } | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  // Routine Alert Threshold Settings (Option B — moved cleanly from /map into /settings)
  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [draftSettings, setDraftSettings] = useState<RoutineAlertSettingItem | null>(null);
  const [loadingRoutineSettings, setLoadingRoutineSettings] = useState(false);
  const [savingRoutineSettings, setSavingRoutineSettings] = useState(false);

  useEffect(() => {
    api
      .health()
      .then((res) => {
        setHealth(res);
        setHealthError(null);
      })
      .catch(() => setHealthError('Không thể kết nối Backend API (/api/v1/gps/health).'));
  }, []);

  useEffect(() => {
    if (!user) return;
    let active = true;
    api
      .listDevices()
      .then((list) => {
        if (!active) return;
        setDevices(list);
        if (list.length > 0 && !selectedDeviceId) {
          const preferred =
            list.find((d) => !d.is_simulated && d.status?.connection_status === 'ONLINE') ||
            list.find((d) => d.status?.connection_status === 'ONLINE') ||
            list[0];
          setSelectedDeviceId(preferred.id);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [user, selectedDeviceId]);

  useEffect(() => {
    if (!user || !selectedDeviceId) return;
    let active = true;
    setLoadingRoutineSettings(true);
    api
      .getRoutineOverview(selectedDeviceId, false)
      .then((ov) => {
        if (active) setDraftSettings(ov.settings);
      })
      .catch(() => {
        if (active) setDraftSettings(null);
      })
      .finally(() => {
        if (active) setLoadingRoutineSettings(false);
      });
    return () => {
      active = false;
    };
  }, [user, selectedDeviceId]);

  const handleSaveRoutineSettings = async () => {
    if (!selectedDeviceId || !draftSettings) return;
    setSavingRoutineSettings(true);
    try {
      await api.updateRoutineSettings(selectedDeviceId, {
        new_place_long_stay_minutes: draftSettings.new_place_long_stay_minutes,
        route_deviation_distance_m: draftSettings.route_deviation_distance_m,
        late_return_grace_minutes: draftSettings.late_return_grace_minutes,
        alert_unusual_long_stay: draftSettings.alert_unusual_long_stay,
        alert_route_deviation: draftSettings.alert_route_deviation,
        alert_unusual_return: draftSettings.alert_unusual_return,
        alert_routine_deviation: draftSettings.alert_routine_deviation,
      });
      addToast('success', 'Đã lưu cài đặt ngưỡng cảnh báo thói quen (Phương án B).');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể lưu cài đặt ngưỡng cảnh báo.');
    } finally {
      setSavingRoutineSettings(false);
    }
  };

  const handleSaveMap = (e: React.FormEvent) => {
    e.preventDefault();
    saveMapProviderConfig(mapConfig);
    addToast('success', 'Đã lưu cấu hình Map Provider. Tải lại bản đồ để áp dụng.');
  };

  const handleResetMap = () => {
    const def = resetMapProviderConfig();
    setMapConfig(def);
    addToast('info', 'Đã khôi phục cấu hình OpenStreetMap mặc định.');
  };

  return (
    <div className="max-w-3xl mx-auto space-y-6 pb-16 lg:pb-8">
      {/* Routine Anomaly Threshold Settings (Option B) */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-bold text-slate-900 flex items-center gap-2 text-sm sm:text-base">
              <BellRing className="h-5 w-5 text-slate-700" />
              Ngưỡng cảnh báo thói quen (Phương án B)
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Tùy chỉnh ngưỡng phát hiện dừng lâu nơi lạ, đi lệch tuyến quen thuộc và về nhà muộn cho từng thiết bị.
            </p>
          </div>
          <select
            aria-label="Chọn thiết bị cài đặt ngưỡng"
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            className="px-3 py-2 bg-slate-50 border border-slate-300 rounded-xl text-xs font-medium text-slate-800"
          >
            {devices.length === 0 && <option value="">Chưa có thiết bị</option>}
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name} {d.is_simulated ? '[Mô phỏng]' : '[Thật]'}
              </option>
            ))}
          </select>
        </div>

        {loadingRoutineSettings && !draftSettings ? (
          <div className="text-xs text-slate-400 py-4">Đang tải cấu hình ngưỡng...</div>
        ) : draftSettings ? (
          <div className="space-y-4">
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-600">
              <strong className="text-slate-900">Nguyên tắc Phương án B:</strong> Hệ thống chỉ ghi nhận khi người cao
              tuổi đến địa điểm mới và chỉ phát cảnh báo khi vượt ngưỡng dừng lâu, lệch tuyến kéo dài hoặc về nhà muộn
              bất thường.
            </div>

            <div className="space-y-2">
              <label className="block text-xs font-semibold text-slate-800">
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
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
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

            <div className="space-y-2 pt-2 border-t border-slate-100 text-xs">
              <div className="font-semibold text-slate-800">Bật / tắt từng loại cảnh báo thói quen</div>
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
                    className="rounded border-slate-300 text-slate-900"
                  />
                  <span className="text-slate-700">{item.label}</span>
                </label>
              ))}
            </div>

            {canManage && (
              <button
                type="button"
                disabled={savingRoutineSettings}
                onClick={() => void handleSaveRoutineSettings()}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-semibold shadow-xs"
              >
                <Save className="h-4 w-4" />
                {savingRoutineSettings ? 'Đang lưu...' : 'Lưu cài đặt ngưỡng cảnh báo'}
              </button>
            )}
          </div>
        ) : (
          <div className="text-xs text-slate-400 py-2">
            Chọn thiết bị để xem và điều chỉnh ngưỡng cảnh báo thói quen.
          </div>
        )}
      </div>

      {/* Backend Health & OpenAPI */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-bold text-slate-900 flex items-center gap-2 text-sm sm:text-base">
            <Server className="h-5 w-5 text-slate-700" />
            Trạng thái Backend & Tài liệu Tích hợp API
          </h2>
          {health ? (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-100 text-slate-800 border border-slate-200">
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> Hoạt động ({health.database})
            </span>
          ) : (
            <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-rose-50 text-rose-700 border border-rose-200">
              Mất kết nối
            </span>
          )}
        </div>
        {healthError && <div className="text-xs text-rose-600">{healthError}</div>}
        <p className="text-xs text-slate-600 leading-relaxed">
          GPS Module được thiết kế theo kiến trúc API-first, hoàn toàn độc lập với giao diện React. Ứng dụng tổng thể
          (Android, iOS, Flutter, Java, Web) có thể tích hợp trực tiếp qua REST API và WebSocket.
        </p>
        <div className="flex flex-wrap gap-2.5 pt-1">
          <a
            href="/docs"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-4 py-2 bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold rounded-xl"
          >
            Mở Swagger UI (/docs) <ExternalLink className="h-3.5 w-3.5" />
          </a>
          <a
            href="/openapi.json"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-4 py-2 bg-white hover:bg-slate-50 text-slate-800 text-xs font-semibold rounded-xl border border-slate-200"
          >
            Tải OpenAPI JSON (/openapi.json) <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>

      {/* Map Provider Config */}
      <form
        onSubmit={handleSaveMap}
        className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4"
      >
        <h2 className="font-bold text-slate-900 flex items-center gap-2 text-sm sm:text-base">
          <Map className="h-5 w-5 text-slate-700" />
          Cấu hình Map Provider (OpenStreetMap)
        </h2>
        <p className="text-xs text-slate-600">
          Hệ thống mặc định sử dụng OpenStreetMap miễn phí (không cần API key trả phí). Chỉ sử dụng tile server công
          cộng ở quy mô demo tuân thủ chính sách sử dụng OSM; có thể đổi sang tile server nội bộ khi triển khai lớn.
        </p>
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">Tên Provider</label>
          <input
            type="text"
            value={mapConfig.name}
            onChange={(e) => setMapConfig({ ...mapConfig, name: e.target.value })}
            className="w-full px-3 py-2 text-sm border border-slate-300 rounded-xl"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">Tile Server URL</label>
          <input
            type="text"
            value={mapConfig.tileUrl}
            onChange={(e) => setMapConfig({ ...mapConfig, tileUrl: e.target.value })}
            className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-xl"
            required
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">Attribution (Bắt buộc với OSM)</label>
          <input
            type="text"
            value={mapConfig.attribution}
            onChange={(e) => setMapConfig({ ...mapConfig, attribution: e.target.value })}
            className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-xl"
            required
          />
        </div>
        <div className="flex gap-2">
          <button
            type="submit"
            className="flex items-center gap-1.5 px-4 py-2 bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold rounded-xl"
          >
            <Save className="h-4 w-4" /> Lưu cấu hình
          </button>
          <button
            type="button"
            onClick={handleResetMap}
            className="flex items-center gap-1.5 px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold rounded-xl"
          >
            <RotateCcw className="h-4 w-4" /> Mặc định OSM
          </button>
        </div>
      </form>
    </div>
  );
};
