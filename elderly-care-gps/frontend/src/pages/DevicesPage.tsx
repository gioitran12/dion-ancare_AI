import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Copy,
  Cpu,
  Edit3,
  KeyRound,
  Plus,
  ShieldOff,
  Trash2,
  UserPlus,
} from 'lucide-react';
import { ConfirmModal } from '../components/ConfirmModal';
import { useAuth } from '../providers/AuthContext';
import { api, ApiError } from '../services/api';
import { Device } from '../types/gps';
import { formatVietnamTime, getConnectionLabel, getTrackingLabel } from '../utils/format';

export const DevicesPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [devices, setDevices] = useState<Device[]>([]);
  const [tab, setTab] = useState<'real' | 'simulated'>('real');
  const [loading, setLoading] = useState(true);

  // Create form
  const [newName, setNewName] = useState('');
  const [newExtId, setNewExtId] = useState('');
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Pairing display
  const [pairResult, setPairResult] = useState<{ deviceId: string; code: string; expiresAt: string } | null>(null);

  // Rename state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState('');

  // Grant user access
  const [grantDeviceId, setGrantDeviceId] = useState<string | null>(null);
  const [grantUsername, setGrantUsername] = useState('elderly');
  const [grantRole, setGrantRole] = useState<'sender' | 'viewer' | 'manager'>('sender');

  // Confirm modal
  const [confirmState, setConfirmState] = useState<{
    open: boolean;
    title: string;
    description: string;
    action: () => Promise<void>;
  } | null>(null);

  const loadDevices = useCallback(async () => {
    if (!user) {
      setLoading(false);
      return;
    }
    try {
      const list = await api.listDevices();
      setDevices(list);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tải danh sách thiết bị.');
    } finally {
      setLoading(false);
    }
  }, [user, addToast]);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    setFormError(null);
    try {
      await api.createDevice({
        device_name: newName.trim(),
        external_device_id: newExtId.trim() || null,
        is_simulated: tab === 'simulated',
        source_type: tab === 'simulated' ? 'simulated' : 'browser_real',
        device_type: tab === 'simulated' ? 'simulated_tracker' : 'smartphone_web',
      });
      setNewName('');
      setNewExtId('');
      addToast('success', 'Đã thêm thiết bị mới.');
      await loadDevices();
    } catch (err) {
      const detail =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? `Không thể tạo thiết bị: ${err.message}`
          : 'Không thể tạo thiết bị (lỗi không xác định).';
      console.error('[DevicesPage] createDevice failed:', err);
      setFormError(detail);
      addToast('error', detail);
    } finally {
      setCreating(false);
    }
  };

  const handleRename = async (deviceId: string) => {
    if (!editName.trim()) return;
    try {
      await api.updateDevice(deviceId, { device_name: editName.trim() });
      setEditingId(null);
      addToast('success', 'Đã đổi tên thiết bị.');
      await loadDevices();
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Đổi tên thất bại.');
    }
  };

  const handleGeneratePairCode = async (deviceId: string) => {
    try {
      const res = await api.generatePairingCode(deviceId);
      setPairResult({ deviceId, code: res.pairing_code, expiresAt: res.expires_at });
      addToast('success', 'Đã tạo mã ghép nối có hiệu lực 15 phút.');
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể tạo mã ghép nối.');
    }
  };

  const handleGrantUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!grantDeviceId || !grantUsername.trim()) return;
    try {
      const res = await api.grantDeviceUser(grantDeviceId, grantUsername.trim(), grantRole);
      addToast('success', res.message);
      setGrantDeviceId(null);
    } catch (err) {
      addToast('error', err instanceof ApiError ? err.message : 'Không thể cấp quyền.');
    }
  };

  if (!user) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center max-w-lg mx-auto space-y-3">
        <Cpu className="h-10 w-10 text-blue-600 mx-auto" />
        <h2 className="text-lg font-bold text-slate-900">Vui lòng đăng nhập để quản lý thiết bị</h2>
        <Link to="/" className="inline-block px-5 py-2.5 bg-blue-600 text-white text-sm font-semibold rounded-lg">
          Đăng nhập
        </Link>
      </div>
    );
  }

  const filteredDevices = devices.filter((d) => (tab === 'simulated' ? d.is_simulated : !d.is_simulated));

  return (
    <div className="space-y-5 max-w-5xl mx-auto">
      {/* Real vs Simulated Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setTab('real')}
            className={`px-4 py-2 rounded-lg text-sm font-semibold transition ${
              tab === 'real' ? 'bg-blue-600 text-white' : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            Thiết bị Thật ({devices.filter((d) => !d.is_simulated).length})
          </button>
          <button
            type="button"
            onClick={() => setTab('simulated')}
            className={`px-4 py-2 rounded-lg text-sm font-semibold transition ${
              tab === 'simulated' ? 'bg-amber-500 text-white' : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            Thiết bị Mô phỏng ({devices.filter((d) => d.is_simulated).length})
          </button>
        </div>
      </div>

      {/* Add Device Form */}
      <form
        onSubmit={handleCreate}
        className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3"
      >
        <div className="flex flex-col sm:flex-row gap-3 items-end">
          <div className="flex-1 w-full">
            <label className="block text-xs font-medium text-slate-600 mb-1">
              Tên {tab === 'simulated' ? 'thiết bị mô phỏng' : 'thiết bị thật'}
            </label>
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={tab === 'simulated' ? 'Ví dụ: Mô phỏng Hành trình Hà Nội' : 'Ví dụ: Điện thoại Ông Nội'}
              required
              className="w-full px-3 py-2 text-sm border border-slate-300 rounded-lg"
            />
          </div>
          <div className="sm:w-56 w-full">
            <label className="block text-xs font-medium text-slate-600 mb-1">
              Mã ánh xạ ngoài (elderly_id, tùy chọn)
            </label>
            <input
              type="text"
              value={newExtId}
              onChange={(e) => setNewExtId(e.target.value)}
              placeholder="ELDERLY-001"
              className="w-full px-3 py-2 text-sm border border-slate-300 rounded-lg"
            />
          </div>
          <button
            type="submit"
            disabled={creating}
            className="w-full sm:w-auto flex items-center justify-center gap-1.5 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold rounded-lg disabled:opacity-50"
          >
            <Plus className="h-4 w-4" /> {creating ? 'Đang tạo...' : 'Thêm thiết bị'}
          </button>
        </div>
        {formError && (
          <div
            role="alert"
            className="p-3 rounded-lg bg-red-50 border border-red-200 text-xs text-red-800 font-medium"
          >
            {formError}
          </div>
        )}
      </form>

      {/* Pairing Code Banner */}
      {pairResult && (
        <div className="bg-teal-50 border border-teal-300 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="space-y-1 text-sm">
            <div className="font-bold text-teal-900">Mã ghép nối đã được tạo (dùng 1 lần trong 15 phút)</div>
            <div className="text-xs text-teal-800">
              Mã thiết bị (UUID): <code className="bg-white px-1.5 py-0.5 rounded border">{pairResult.deviceId}</code>
            </div>
            <div className="text-xs text-teal-800">
              Mã ghép nối: <strong className="text-lg font-mono tracking-widest bg-white px-2 py-0.5 rounded border">{pairResult.code}</strong>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              void navigator.clipboard?.writeText(`Device ID: ${pairResult.deviceId}\nCode: ${pairResult.code}`);
              addToast('info', 'Đã sao chép thông tin ghép nối.');
            }}
            className="flex items-center gap-1.5 px-3 py-2 bg-teal-600 text-white text-xs font-semibold rounded-lg self-start"
          >
            <Copy className="h-3.5 w-3.5" /> Sao chép
          </button>
        </div>
      )}

      {/* Grant User Modal Inline */}
      {grantDeviceId && (
        <form
          onSubmit={handleGrantUser}
          className="bg-blue-50 border border-blue-200 rounded-xl p-4 flex flex-wrap items-end gap-3"
        >
          <div>
            <label className="block text-xs font-medium text-blue-900 mb-1">Tên tài khoản nhận quyền</label>
            <input
              type="text"
              value={grantUsername}
              onChange={(e) => setGrantUsername(e.target.value)}
              className="px-3 py-1.5 text-sm bg-white border border-blue-300 rounded-lg"
              required
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-blue-900 mb-1">Vai trò truy cập</label>
            <select
              value={grantRole}
              onChange={(e) => setGrantRole(e.target.value as 'sender' | 'viewer' | 'manager')}
              className="px-3 py-1.5 text-sm bg-white border border-blue-300 rounded-lg"
            >
              <option value="sender">Chỉ gửi vị trí (sender)</option>
              <option value="viewer">Chỉ xem vị trí (viewer)</option>
              <option value="manager">Quản lý thiết bị (manager)</option>
            </select>
          </div>
          <button type="submit" className="px-4 py-1.5 bg-blue-600 text-white text-sm font-semibold rounded-lg">
            Cấp quyền
          </button>
          <button
            type="button"
            onClick={() => setGrantDeviceId(null)}
            className="px-3 py-1.5 bg-white text-slate-700 text-sm rounded-lg border border-slate-300"
          >
            Đóng
          </button>
        </form>
      )}

      {/* Device List */}
      <div className="space-y-3">
        {loading ? (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
            Đang tải danh sách thiết bị...
          </div>
        ) : filteredDevices.length === 0 ? (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
            Chưa có {tab === 'simulated' ? 'thiết bị mô phỏng' : 'thiết bị thật'} nào.
          </div>
        ) : (
          filteredDevices.map((d) => {
            const conn = getConnectionLabel(d.status?.connection_status || 'UNKNOWN');
            const trk = getTrackingLabel(d.status?.tracking_status || 'UNKNOWN');
            return (
              <div
                key={d.id}
                className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-col lg:flex-row lg:items-center justify-between gap-4"
              >
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    {editingId === d.id ? (
                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          value={editName}
                          onChange={(e) => setEditName(e.target.value)}
                          className="px-2.5 py-1 text-sm border border-blue-400 rounded-lg"
                        />
                        <button
                          type="button"
                          onClick={() => void handleRename(d.id)}
                          className="px-2.5 py-1 bg-blue-600 text-white text-xs rounded-lg"
                        >
                          Lưu
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingId(null)}
                          className="px-2.5 py-1 bg-slate-100 text-slate-700 text-xs rounded-lg"
                        >
                          Hủy
                        </button>
                      </div>
                    ) : (
                      <h3 className="font-bold text-slate-900 text-base">{d.device_name}</h3>
                    )}
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${conn.colorClass}`}>
                      {conn.label}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${trk.colorClass}`}>
                      {trk.label}
                    </span>
                  </div>
                  <div className="text-xs text-slate-500 flex flex-wrap gap-x-4 gap-y-1">
                    {d.external_device_id && (
                      <span>
                        Người sử dụng: <strong className="text-slate-700">{d.external_device_id}</strong>
                      </span>
                    )}
                    <span>Cập nhật gần nhất: {formatVietnamTime(d.last_seen_at)}</span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingId(d.id);
                      setEditName(d.device_name);
                    }}
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg"
                  >
                    <Edit3 className="h-3.5 w-3.5" /> Đổi tên
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleGeneratePairCode(d.id)}
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-teal-800 bg-teal-50 hover:bg-teal-100 border border-teal-200 rounded-lg"
                  >
                    <KeyRound className="h-3.5 w-3.5" /> Mã ghép nối
                  </button>
                  <button
                    type="button"
                    onClick={() => setGrantDeviceId(d.id)}
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-blue-800 bg-blue-50 hover:bg-blue-100 border border-blue-200 rounded-lg"
                  >
                    <UserPlus className="h-3.5 w-3.5" /> Cấp quyền
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setConfirmState({
                        open: true,
                        title: 'Thu hồi quyền truy cập thiết bị',
                        description: `Thu hồi toàn bộ token gửi vị trí đã ghép nối và quyền chia sẻ phụ của "${d.device_name}"?`,
                        action: async () => {
                          await api.revokeDevice(d.id, true);
                          addToast('warning', 'Đã thu hồi quyền truy cập thiết bị.');
                          await loadDevices();
                        },
                      })
                    }
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-amber-800 bg-amber-50 hover:bg-amber-100 border border-amber-200 rounded-lg"
                  >
                    <ShieldOff className="h-3.5 w-3.5" /> Thu hồi
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setConfirmState({
                        open: true,
                        title: 'Xóa toàn bộ lịch sử GPS',
                        description: `Bạn có chắc muốn xóa toàn bộ dữ liệu tọa độ GPS đã lưu của "${d.device_name}"? Thao tác này không thể hoàn tác.`,
                        action: async () => {
                          const res = await api.deleteDeviceLocations(d.id);
                          addToast('info', res.message);
                        },
                      })
                    }
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-red-700 bg-red-50 hover:bg-red-100 border border-red-200 rounded-lg"
                  >
                    <Trash2 className="h-3.5 w-3.5" /> Xóa dữ liệu GPS
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setConfirmState({
                        open: true,
                        title: 'Xóa thiết bị vĩnh viễn',
                        description: `Xóa thiết bị "${d.device_name}" cùng toàn bộ lịch sử GPS và phiên theo dõi?`,
                        action: async () => {
                          await api.deleteDevice(d.id);
                          addToast('info', 'Đã xóa thiết bị.');
                          await loadDevices();
                        },
                      })
                    }
                    className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-white bg-red-600 hover:bg-red-700 rounded-lg"
                  >
                    <Trash2 className="h-3.5 w-3.5" /> Xóa
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      <ConfirmModal
        open={Boolean(confirmState?.open)}
        title={confirmState?.title || ''}
        description={confirmState?.description || ''}
        onCancel={() => setConfirmState(null)}
        onConfirm={() => {
          if (!confirmState) return;
          void confirmState
            .action()
            .catch((err) => addToast('error', err instanceof ApiError ? err.message : 'Thao tác thất bại.'))
            .finally(() => setConfirmState(null));
        }}
      />
    </div>
  );
};
