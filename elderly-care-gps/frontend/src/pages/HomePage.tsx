import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Activity,
  Cpu,
  FlaskConical,
  HeartHandshake,
  History,
  MapPin,
  Radio,
  Settings,
  Shield,
  ShieldCheck,
  UserCheck,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { ApiError } from '../services/api';

const ROLE_OPTIONS: Array<{
  role: 'caregiver' | 'elderly' | 'admin';
  title: string;
  desc: string;
  targetPath: string;
  badgeClass: string;
  icon: React.FC<{ className?: string }>;
}> = [
  {
    role: 'caregiver',
    title: 'Người thân (Caregiver)',
    desc: 'Theo dõi bản đồ thời gian thực, quản lý thiết bị, xem lịch sử & Analysis Lab.',
    targetPath: '/dashboard',
    badgeClass: 'bg-blue-600 hover:bg-blue-700 text-white',
    icon: HeartHandshake,
  },
  {
    role: 'elderly',
    title: 'Người cao tuổi (Elderly)',
    desc: 'Mở nhanh giao diện Tracker chữ lớn để chia sẻ vị trí GPS.',
    targetPath: '/tracker',
    badgeClass: 'bg-teal-600 hover:bg-teal-700 text-white',
    icon: UserCheck,
  },
  {
    role: 'admin',
    title: 'Quản trị hệ thống (Admin)',
    desc: 'Toàn quyền quản lý thiết bị, phân quyền, phân tích và kiểm thử.',
    targetPath: '/dashboard',
    badgeClass: 'bg-slate-800 hover:bg-slate-900 text-white',
    icon: Shield,
  },
];

export const HomePage: React.FC = () => {
  const { user, selectRole, addToast } = useAuth();
  const navigate = useNavigate();
  const [busyRole, setBusyRole] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSelectRole = async (role: 'caregiver' | 'elderly' | 'admin', targetPath: string) => {
    setError(null);
    setBusyRole(role);
    try {
      await selectRole(role);
      navigate(targetPath);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Không thể chuyển vai trò.';
      setError(msg);
      addToast('error', msg);
    } finally {
      setBusyRole(null);
    }
  };

  return (
    <div className="space-y-8 max-w-6xl mx-auto">
      {/* Hero + Quick Role Picker */}
      <section className="bg-white rounded-2xl border border-slate-200 p-6 sm:p-8 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-6">
          <div className="space-y-3 max-w-2xl">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-50 text-blue-700 text-xs font-semibold border border-blue-100">
              <ShieldCheck className="h-4 w-4" />
              Elderly Care GPS Tracking Module (Phase 1 & 2)
            </div>
            <h2 className="text-2xl sm:text-3xl font-bold text-slate-900 tracking-tight">
              Hệ thống Theo dõi Vị trí GPS Hỗ trợ Chăm sóc Người cao tuổi
            </h2>
            <p className="text-slate-600 text-sm sm:text-base leading-relaxed">
              Chọn nhanh vai trò bên cạnh để vào sử dụng ngay — không cần nhập tài khoản mật khẩu trong chế độ demo cục
              bộ (Backend vẫn xác thực JWT và phân quyền theo từng thiết bị đầy đủ).
            </p>
            {user && (
              <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-teal-50 border border-teal-200 text-xs text-teal-900 font-semibold">
                Vai trò đang hoạt động: <span className="uppercase">{user.role}</span> ({user.username})
              </div>
            )}
          </div>

          <div className="w-full lg:w-[400px] bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-2.5">
            <div className="text-sm font-bold text-slate-800">Chọn vai trò để vào hệ thống</div>
            {error && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-xs text-red-700">
                {error}
              </div>
            )}
            <div className="space-y-2">
              {ROLE_OPTIONS.map((opt) => {
                const Icon = opt.icon;
                const active = user?.role === opt.role;
                return (
                  <button
                    key={opt.role}
                    type="button"
                    disabled={busyRole !== null}
                    onClick={() => void handleSelectRole(opt.role, opt.targetPath)}
                    className={`w-full text-left p-3 rounded-xl border transition flex items-start gap-3 disabled:opacity-50 ${
                      active
                        ? 'bg-blue-50 border-blue-400 ring-1 ring-blue-300'
                        : 'bg-white border-slate-200 hover:border-blue-300 hover:shadow-sm'
                    }`}
                  >
                    <div className={`p-2 rounded-lg shrink-0 ${opt.badgeClass}`}>
                      <Icon className="h-4 w-4" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-sm font-bold text-slate-900 flex items-center justify-between gap-2">
                        <span>{opt.title}</span>
                        {busyRole === opt.role && (
                          <span className="text-[11px] font-medium text-blue-600">Đang vào...</span>
                        )}
                      </div>
                      <div className="text-xs text-slate-500 mt-0.5 leading-snug">{opt.desc}</div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* Mode Selection Grid */}
      <section className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        <Link
          to="/tracker"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-teal-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-teal-50 text-teal-600 flex items-center justify-center mb-3 group-hover:bg-teal-600 group-hover:text-white transition-colors">
            <Radio className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Thiết bị gửi vị trí (Tracker)</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            Giao diện chữ lớn ưu tiên smartphone. Thu thập GPS thật qua HTML5 Geolocation, lưu đệm IndexedDB khi mất
            mạng.
          </p>
        </Link>

        <Link
          to="/dashboard"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-blue-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-blue-50 text-blue-600 flex items-center justify-center mb-3 group-hover:bg-blue-600 group-hover:text-white transition-colors">
            <MapPin className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Bảng theo dõi (Dashboard)</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            Quan sát vị trí theo thời gian thực trên OpenStreetMap qua WebSocket, hiển thị vòng sai số và hành trình.
          </p>
        </Link>

        <Link
          to="/analysis"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-teal-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-teal-50 text-teal-600 flex items-center justify-center mb-3 group-hover:bg-teal-600 group-hover:text-white transition-colors">
            <FlaskConical className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Phòng thí nghiệm GPS (Analysis Lab)</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            So sánh Raw GPS, Moving Average, Median, Standard & Adaptive-R 2D Kalman và DriftGuard trên cùng bản đồ.
          </p>
        </Link>

        <Link
          to="/history"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-blue-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-slate-100 text-slate-700 flex items-center justify-center mb-3">
            <History className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Lịch sử di chuyển & Thống kê</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            Lọc theo ngày giờ, so sánh dữ liệu gốc và đã lọc, xem biểu đồ sai số và xuất CSV.
          </p>
        </Link>

        <Link
          to="/devices"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-blue-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-slate-100 text-slate-700 flex items-center justify-center mb-3">
            <Cpu className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Quản lý & Ghép nối Thiết bị</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            Tách biệt thiết bị thật và thiết bị mô phỏng, tạo mã ghép nối, thu hồi quyền và xóa dữ liệu thử nghiệm.
          </p>
        </Link>

        <Link
          to="/simulation"
          className="group bg-white rounded-xl border border-slate-200 p-5 hover:border-amber-400 hover:shadow-md transition-all"
        >
          <div className="h-11 w-11 rounded-xl bg-amber-50 text-amber-600 flex items-center justify-center mb-3 group-hover:bg-amber-600 group-hover:text-white transition-colors">
            <Activity className="h-6 w-6" />
          </div>
          <h3 className="font-bold text-slate-900 mb-1">Chế độ Mô phỏng GPS</h3>
          <p className="text-xs text-slate-600 leading-relaxed">
            Giả lập hành trình Hà Nội có seed, nhiễu GPS, điểm nhảy, trùng lặp và mất mạng để kiểm thử Backend.
          </p>
        </Link>
      </section>
    </div>
  );
};
