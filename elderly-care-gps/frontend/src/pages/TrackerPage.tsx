import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  CloudOff,
  HelpCircle,
  MapPin,
  Play,
  RefreshCw,
  Settings2,
  ShieldAlert,
  Square,
  Wifi,
  WifiOff,
} from 'lucide-react';
import {
  BrowserLocationError,
  BrowserLocationProvider,
  CapturedPosition,
} from '../providers/BrowserLocationProvider';
import { useAuth } from '../providers/AuthContext';
import {
  api,
  ApiError,
  getDeviceSenderToken,
  getPairedDeviceId,
  setDeviceSenderToken,
} from '../services/api';
import { offlineQueue } from '../services/offlineQueue';
import { Device, LocationIngestPayload } from '../types/gps';
import { formatCoordinate, formatVietnamTime, generateUuid } from '../utils/format';

const COLD_START_WARMUP_MS = 12_000;
const COLD_START_MAX_ACCURACY_M = 30;

export const TrackerPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const providerRef = useRef<BrowserLocationProvider | null>(null);
  if (!providerRef.current) providerRef.current = new BrowserLocationProvider();

  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>(getPairedDeviceId() || '');
  const [deviceToken, setDeviceToken] = useState<string | null>(getDeviceSenderToken());

  // Pairing form (for Caregiver setup)
  const [pairDeviceId, setPairDeviceId] = useState('');
  const [pairCode, setPairCode] = useState('');
  const [pairingBusy, setPairingBusy] = useState(false);

  // Consent & Privacy
  const [consentChecked, setConsentChecked] = useState(false);
  const [clearQueueOnStop, setClearQueueOnStop] = useState(false);

  // Cold-start GNSS warm-up gate
  const [warmUpFilterEnabled, setWarmUpFilterEnabled] = useState(true);
  const [warmUpSkippedCount, setWarmUpSkippedCount] = useState(0);
  const [warmUpNotice, setWarmUpNotice] = useState<string | null>(null);
  const sharingStartedAtRef = useRef<number | null>(null);
  const warmUpFilterEnabledRef = useRef(warmUpFilterEnabled);
  warmUpFilterEnabledRef.current = warmUpFilterEnabled;

  // Tracking state
  const [isTracking, setIsTracking] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [permissionState, setPermissionState] = useState<string>('unknown');
  const [backendConnected, setBackendConnected] = useState<boolean>(true);
  const [isOnline, setIsOnline] = useState<boolean>(
    typeof navigator !== 'undefined' ? navigator.onLine : true
  );
  const [lastPos, setLastPos] = useState<CapturedPosition | null>(null);
  const [lastSentAt, setLastSentAt] = useState<string | null>(null);
  const [sentCount, setSentCount] = useState<number>(0);
  const [queuedCount, setQueuedCount] = useState<number>(0);
  const [geoError, setGeoError] = useState<BrowserLocationError | null>(null);

  const sessionIdRef = useRef<string | null>(null);
  sessionIdRef.current = sessionId;
  const activeToken = deviceToken || undefined;

  const refreshQueueCount = useCallback(async (devId: string) => {
    if (!devId) return;
    try {
      const c = await offlineQueue.countForDevice(devId);
      setQueuedCount(c);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (!user) return;
    api
      .listDevices(false)
      .then((list) => {
        setDevices(list);
        if (!selectedDeviceId && list.length > 0) setSelectedDeviceId(list[0].id);
      })
      .catch(() => {});
  }, [user, selectedDeviceId]);

  useEffect(() => {
    if (selectedDeviceId) void refreshQueueCount(selectedDeviceId);
  }, [selectedDeviceId, refreshQueueCount]);

  useEffect(() => {
    if (typeof navigator === 'undefined' || !('permissions' in navigator)) return;
    let statusObj: PermissionStatus | null = null;
    navigator.permissions
      .query({ name: 'geolocation' as PermissionName })
      .then((res) => {
        statusObj = res;
        setPermissionState(res.state);
        res.onchange = () => {
          setPermissionState(res.state);
          if (res.state === 'denied') {
            providerRef.current?.stopWatch();
            setIsTracking(false);
            setGeoError({
              code: 'PERMISSION_DENIED',
              message: 'Quyền truy cập vị trí đã bị tắt. Vui lòng xem hướng dẫn bên dưới để bật lại.',
            });
            if (selectedDeviceId) {
              void offlineQueue.clearForDevice(selectedDeviceId).then(() => setQueuedCount(0));
            }
          }
        };
      })
      .catch(() => setPermissionState('prompt'));
    return () => {
      if (statusObj) statusObj.onchange = null;
    };
  }, [selectedDeviceId]);

  const flushOfflineQueue = useCallback(async () => {
    if (!selectedDeviceId) return;
    const queued = await offlineQueue.listForDevice(selectedDeviceId);
    if (!queued.length) {
      setQueuedCount(0);
      return;
    }
    try {
      const res = await api.ingestLocationBatch(
        selectedDeviceId,
        queued.map((q) => q.payload),
        activeToken
      );
      const confirmedIds = res.results
        .filter((r) => r.status === 'accepted' || r.status === 'duplicate')
        .map((r) => r.event_id);
      const failedIds = res.results.filter((r) => r.status === 'rejected').map((r) => r.event_id);
      await offlineQueue.removeByEventIds(confirmedIds);
      if (failedIds.length) await offlineQueue.incrementRetries(failedIds);
      setSentCount((c) => c + res.accepted_count);
      setBackendConnected(true);
      if (confirmedIds.length > 0) {
        setLastSentAt(new Date().toISOString());
        addToast('success', `Đã gửi bổ sung ${confirmedIds.length} vị trí đã lưu tạm.`);
      }
      await refreshQueueCount(selectedDeviceId);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        providerRef.current?.stopWatch();
        setIsTracking(false);
        await offlineQueue.clearForDevice(selectedDeviceId);
        setQueuedCount(0);
        addToast('error', 'Quyền gửi vị trí đã bị thu hồi.');
      } else {
        setBackendConnected(false);
      }
    }
  }, [selectedDeviceId, activeToken, addToast, refreshQueueCount]);

  useEffect(() => {
    const onOnline = () => {
      setIsOnline(true);
      void flushOfflineQueue();
    };
    const onOffline = () => {
      setIsOnline(false);
      setBackendConnected(false);
    };
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, [flushOfflineQueue]);

  useEffect(() => {
    if (!isTracking || !selectedDeviceId) return;
    const timer = window.setInterval(() => {
      api
        .sendHeartbeat(selectedDeviceId, 'ACTIVE', activeToken)
        .then(() => {
          setBackendConnected(true);
          void flushOfflineQueue();
        })
        .catch(() => setBackendConnected(false));
    }, 30000);
    return () => window.clearInterval(timer);
  }, [isTracking, selectedDeviceId, activeToken, flushOfflineQueue]);

  useEffect(() => {
    return () => {
      providerRef.current?.stopWatch();
    };
  }, []);

  const sendCapturedPosition = useCallback(
    async (pos: CapturedPosition, isWatchUpdate = false) => {
      setLastPos(pos);
      setGeoError(null);
      if (!selectedDeviceId) return;

      if (isWatchUpdate && warmUpFilterEnabledRef.current && sharingStartedAtRef.current !== null) {
        const elapsedMs = Date.now() - sharingStartedAtRef.current;
        if (
          elapsedMs <= COLD_START_WARMUP_MS &&
          pos.accuracy_m !== null &&
          pos.accuracy_m > COLD_START_MAX_ACCURACY_M
        ) {
          const remainSec = Math.max(1, Math.ceil((COLD_START_WARMUP_MS - elapsedMs) / 1000));
          setWarmUpSkippedCount((c) => c + 1);
          setWarmUpNotice(`Đang ổn định tín hiệu GPS (${remainSec} giây)...`);
          return;
        }
        sharingStartedAtRef.current = null;
        setWarmUpNotice(null);
      }

      const payload: LocationIngestPayload = {
        schema_version: 1,
        event_id: generateUuid(),
        device_id: selectedDeviceId,
        session_id: sessionIdRef.current,
        source: 'browser_real',
        latitude: pos.latitude,
        longitude: pos.longitude,
        accuracy_m: pos.accuracy_m,
        altitude_m: pos.altitude_m,
        speed_mps: pos.speed_mps,
        heading_deg: pos.heading_deg,
        recorded_at: pos.recorded_at,
      };

      if (!navigator.onLine) {
        const count = await offlineQueue.enqueue(payload);
        setQueuedCount(count);
        setBackendConnected(false);
        return;
      }

      try {
        await api.ingestLocation(payload, activeToken);
        setBackendConnected(true);
        setSentCount((c) => c + 1);
        setLastSentAt(new Date().toISOString());
      } catch (err) {
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
          providerRef.current?.stopWatch();
          setIsTracking(false);
          await offlineQueue.clearForDevice(selectedDeviceId);
          setQueuedCount(0);
          addToast('error', 'Quyền chia sẻ đã bị thu hồi.');
          return;
        }
        const count = await offlineQueue.enqueue(payload);
        setQueuedCount(count);
        setBackendConnected(false);
      }
    },
    [selectedDeviceId, activeToken, addToast]
  );

  const handleStartSharing = async () => {
    if (!selectedDeviceId) {
      addToast('warning', 'Thiết bị chưa được ghép nối. Nhờ người thân mở mục Cài đặt bên dưới.');
      return;
    }
    if (!consentChecked) {
      addToast('warning', 'Vui lòng tích vào ô đồng ý chia sẻ vị trí trước.');
      return;
    }

    setGeoError(null);
    try {
      const session = await api.startTracking(selectedDeviceId, activeToken);
      setSessionId(session.id);
      setBackendConnected(true);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        addToast('error', err.message);
        return;
      }
      setBackendConnected(false);
    }

    sharingStartedAtRef.current = Date.now();
    setWarmUpSkippedCount(0);
    setWarmUpNotice(null);

    const started = providerRef.current!.startWatch(
      (pos) => {
        void sendCapturedPosition(pos, true);
      },
      (err) => {
        setGeoError(err);
        if (err.code === 'PERMISSION_DENIED' || err.code === 'UNSUPPORTED' || err.code === 'INSECURE_CONTEXT') {
          providerRef.current?.stopWatch();
          setIsTracking(false);
        }
      },
      4000
    );

    if (started) {
      setIsTracking(true);
      addToast('success', 'Đã bắt đầu chia sẻ vị trí.');
    }
  };

  const handleStopSharing = async () => {
    providerRef.current?.stopWatch();
    sharingStartedAtRef.current = null;
    setWarmUpNotice(null);
    setIsTracking(false);

    if (selectedDeviceId) {
      try {
        await api.stopTracking(selectedDeviceId, sessionIdRef.current, activeToken);
      } catch {
        // ignore if offline
      }
      if (clearQueueOnStop) {
        await offlineQueue.clearForDevice(selectedDeviceId);
        setQueuedCount(0);
      }
    }
    setSessionId(null);
    addToast('info', 'Đã dừng chia sẻ vị trí.');
  };

  const handleGetCurrentOnce = async () => {
    if (!selectedDeviceId || !consentChecked) {
      addToast('warning', 'Vui lòng ghép nối thiết bị và tích đồng ý chia sẻ trước.');
      return;
    }
    setGeoError(null);
    try {
      const pos = await providerRef.current!.getCurrentPosition();
      await sendCapturedPosition(pos, false);
      addToast('success', 'Đã gửi vị trí hiện tại.');
    } catch (err) {
      setGeoError(err as BrowserLocationError);
    }
  };

  const handleClaimPair = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pairDeviceId.trim() || !pairCode.trim()) return;
    setPairingBusy(true);
    try {
      const res = await api.claimPairingCode(pairDeviceId.trim(), pairCode.trim());
      setDeviceSenderToken(res.device_token, res.device_id);
      setDeviceToken(res.device_token);
      setSelectedDeviceId(res.device_id);
      setPairCode('');
      addToast('success', 'Ghép nối điện thoại thành công!');
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Ghép nối thất bại.');
    } finally {
      setPairingBusy(false);
    }
  };

  const handleUnpairLocal = () => {
    providerRef.current?.stopWatch();
    setIsTracking(false);
    setDeviceSenderToken(null, null);
    setDeviceToken(null);
    addToast('info', 'Đã hủy ghép nối trên điện thoại này.');
  };

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId);
  const gpsLabel =
    permissionState === 'denied' || geoError?.code === 'PERMISSION_DENIED'
      ? 'Đang bị chặn'
      : isTracking
      ? 'Đang hoạt động'
      : 'Sẵn sàng';

  return (
    <div className="max-w-md mx-auto space-y-5">
      {/* 1. Big High-Contrast Sharing Status Card */}
      <div
        role="status"
        className={`rounded-3xl p-6 text-center shadow-sm border-2 transition ${
          isTracking
            ? 'bg-emerald-600 text-white border-emerald-700'
            : 'bg-white text-slate-900 border-slate-200'
        }`}
      >
        <div
          className={`h-16 w-16 rounded-full mx-auto flex items-center justify-center mb-3 ${
            isTracking ? 'bg-white/20' : 'bg-slate-100 text-slate-500'
          }`}
        >
          {isTracking ? (
            <CheckCircle2 className="h-9 w-9 text-white" />
          ) : (
            <MapPin className="h-9 w-9" />
          )}
        </div>
        <div className="text-2xl font-extrabold tracking-tight">
          {isTracking ? 'ĐANG CHIA SẺ VỊ TRÍ' : 'CHƯA CHIA SẺ VỊ TRÍ'}
        </div>
        <p className={`text-sm mt-1.5 ${isTracking ? 'text-emerald-50' : 'text-slate-600'}`}>
          {isTracking
            ? 'Người thân có thể xem vị trí để hỗ trợ khi cần.'
            : 'Nhấn nút màu xanh bên dưới khi bạn muốn chia sẻ vị trí cho người thân.'}
        </p>
        {selectedDevice && (
          <div className={`mt-3 text-xs font-semibold ${isTracking ? 'text-emerald-100' : 'text-slate-500'}`}>
            Thiết bị: {selectedDevice.device_name}
          </div>
        )}
      </div>

      {/* 2. Consent Checkbox & Giant Start/Stop Button */}
      <div className="bg-white rounded-3xl border border-slate-200 p-5 shadow-sm space-y-4">
        <label className="flex items-start gap-3.5 p-4 rounded-2xl bg-blue-50/70 border border-blue-200 cursor-pointer">
          <input
            type="checkbox"
            checked={consentChecked}
            onChange={(e) => setConsentChecked(e.target.checked)}
            className="mt-0.5 h-6 w-6 rounded border-blue-400 text-blue-600 shrink-0"
          />
          <span className="text-base text-slate-900 leading-snug">
            <strong>Tôi đồng ý chủ động chia sẻ vị trí</strong> của tôi cho người thân.
          </span>
        </label>

        {!isTracking ? (
          <button
            type="button"
            onClick={handleStartSharing}
            className="w-full flex items-center justify-center gap-3 py-5 px-6 bg-emerald-600 hover:bg-emerald-700 text-white font-extrabold text-xl rounded-2xl shadow-md active:scale-[0.99] transition"
          >
            <Play className="h-7 w-7 fill-current" />
            Bắt đầu chia sẻ vị trí
          </button>
        ) : (
          <button
            type="button"
            onClick={handleStopSharing}
            className="w-full flex items-center justify-center gap-3 py-5 px-6 bg-rose-600 hover:bg-rose-700 text-white font-extrabold text-xl rounded-2xl shadow-md active:scale-[0.99] transition"
          >
            <Square className="h-7 w-7 fill-current" />
            Dừng chia sẻ vị trí
          </button>
        )}

        {warmUpNotice && (
          <div className="p-3 rounded-xl bg-sky-50 border border-sky-200 text-sky-900 text-sm flex items-center gap-2">
            <RefreshCw className="h-4 w-4 text-sky-600 animate-spin shrink-0" />
            <span>{warmUpNotice}</span>
          </div>
        )}
      </div>

      {/* 3. Simple 3-Item Everyday Status Strip (GPS, Internet, Last Updated) */}
      <div className="grid grid-cols-3 gap-2.5 text-center">
        <div className="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-sm">
          <div className="text-xs text-slate-500">GPS</div>
          <div
            className={`text-sm font-bold mt-1 ${
              gpsLabel === 'Đang bị chặn'
                ? 'text-rose-600'
                : isTracking
                ? 'text-emerald-700'
                : 'text-slate-800'
            }`}
          >
            {gpsLabel}
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-sm">
          <div className="text-xs text-slate-500">Internet</div>
          <div
            className={`text-sm font-bold mt-1 inline-flex items-center gap-1 ${
              isOnline && backendConnected ? 'text-emerald-700' : 'text-amber-700'
            }`}
          >
            {isOnline && backendConnected ? <Wifi className="h-4 w-4" /> : <WifiOff className="h-4 w-4" />}
            {isOnline && backendConnected ? 'Tốt' : 'Mất mạng'}
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 p-3.5 shadow-sm">
          <div className="text-xs text-slate-500">Cập nhật</div>
          <div className="text-xs font-bold text-slate-800 mt-1.5 truncate">
            {lastSentAt ? formatVietnamTime(lastSentAt).split(' ')[0] : 'Chưa gửi'}
          </div>
        </div>
      </div>

      {/* Offline Queue Friendly Notice */}
      {queuedCount > 0 && (
        <div className="p-4 rounded-2xl bg-amber-50 border border-amber-200 text-amber-950 text-sm flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <CloudOff className="h-5 w-5 text-amber-600 shrink-0" />
            <span>Có <strong>{queuedCount}</strong> vị trí đang chờ mạng để gửi.</span>
          </div>
          <button
            type="button"
            onClick={() => void flushOfflineQueue()}
            className="px-3 py-1.5 rounded-xl bg-amber-600 text-white text-xs font-bold shrink-0"
          >
            Gửi lại
          </button>
        </div>
      )}

      {/* 4. Clear Permission Recovery Guide when Denied or Error */}
      {(geoError || permissionState === 'denied') && (
        <div role="alert" className="bg-rose-50 border-2 border-rose-200 rounded-2xl p-4 space-y-2.5 text-rose-950">
          <div className="flex items-start gap-2.5">
            <ShieldAlert className="h-6 w-6 text-rose-600 shrink-0" />
            <div>
              <div className="font-bold text-base">
                Không lấy được vị trí {geoError ? `(${geoError.code})` : '(PERMISSION_DENIED)'}
              </div>
              <p className="text-sm text-rose-800 mt-0.5">
                {geoError?.message || 'Điện thoại đang chặn quyền chia sẻ vị trí.'}
              </p>
            </div>
          </div>

          <div className="bg-white rounded-xl p-3 text-sm text-slate-700 space-y-1.5 border border-rose-100">
            <div className="font-bold text-slate-900 flex items-center gap-1.5">
              <HelpCircle className="h-4 w-4 text-blue-600" /> Cách bật lại quyền vị trí:
            </div>
            <div><strong>Trên iPhone (Safari):</strong> Vào <em>Cài đặt → Quyền riêng tư → Dịch vụ định vị → Trang web Safari</em> → chọn <strong>Khi dùng ứng dụng</strong> và bật <strong>Vị trí chính xác</strong>.</div>
            <div><strong>Trên Android (Chrome):</strong> Nhấn biểu tượng ổ khóa trên thanh địa chỉ → <em>Quyền → Vị trí</em> → chọn <strong>Cho phép</strong>.</div>
          </div>
        </div>
      )}

      {/* 5. Collapsible Setup Drawer for Caregiver (hidden by default so Elderly UI stays ultra-clean) */}
      <details className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm text-xs text-slate-600">
        <summary className="cursor-pointer font-semibold text-slate-700 flex items-center gap-2">
          <Settings2 className="h-4 w-4 text-slate-400" /> Cài đặt thiết bị & Ghép nối (dành cho người thân)
        </summary>

        <div className="mt-4 space-y-4 border-t border-slate-100 pt-3">
          {user && devices.length > 0 && (
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Chọn thiết bị đã tạo</label>
              <select
                value={selectedDeviceId}
                onChange={(e) => setSelectedDeviceId(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-xl bg-white text-sm"
              >
                {devices.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.device_name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <form onSubmit={handleClaimPair} className="space-y-2">
            <div className="font-semibold text-slate-700">Ghép nối bằng mã từ Người thân</div>
            <input
              type="text"
              value={pairDeviceId}
              onChange={(e) => setPairDeviceId(e.target.value)}
              placeholder="Mã thiết bị (UUID)"
              className="w-full px-3 py-2 border border-slate-300 rounded-xl text-xs font-mono"
            />
            <input
              type="text"
              value={pairCode}
              onChange={(e) => setPairCode(e.target.value.toUpperCase())}
              placeholder="Mã ghép nối 6 ký tự"
              className="w-full px-3 py-2 border border-slate-300 rounded-xl text-xs uppercase font-mono"
            />
            <div className="flex gap-2">
              <button
                type="submit"
                disabled={pairingBusy}
                className="flex-1 py-2 bg-blue-600 text-white font-semibold rounded-xl"
              >
                {pairingBusy ? 'Đang ghép nối...' : 'Xác nhận ghép nối'}
              </button>
              {deviceToken && (
                <button
                  type="button"
                  onClick={handleUnpairLocal}
                  className="px-3 py-2 bg-slate-100 text-slate-700 font-semibold rounded-xl"
                >
                  Hủy ghép nối
                </button>
              )}
            </div>
          </form>

          <div className="space-y-2 border-t border-slate-100 pt-3">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={warmUpFilterEnabled}
                onChange={(e) => setWarmUpFilterEnabled(e.target.checked)}
              />
              <span>
                Lọc nhiễu khởi động lạnh GNSS (12 giây đầu ≤ {COLD_START_MAX_ACCURACY_M} m)
                {warmUpSkippedCount > 0 ? ` — đã chặn ${warmUpSkippedCount} mẫu` : ''}
              </span>
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={clearQueueOnStop}
                onChange={(e) => setClearQueueOnStop(e.target.checked)}
              />
              <span>Xóa hàng đợi chưa gửi khi nhấn Dừng chia sẻ</span>
            </label>
            <button
              type="button"
              onClick={handleGetCurrentOnce}
              className="w-full py-2 rounded-xl border border-blue-200 bg-blue-50 text-blue-700 font-semibold"
            >
              Gửi thử 1 vị trí ngay
            </button>
          </div>

          {lastPos && (
            <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200 font-mono text-[11px] space-y-0.5">
              <div>Tọa độ: {formatCoordinate(lastPos.latitude)}, {formatCoordinate(lastPos.longitude)}</div>
              <div>Sai số báo cáo: {lastPos.accuracy_m != null ? `±${lastPos.accuracy_m.toFixed(1)} m` : 'N/A'} · Đã gửi: {sentCount}</div>
            </div>
          )}
        </div>
      </details>
    </div>
  );
};
