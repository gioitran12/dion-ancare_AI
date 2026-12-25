import React, { useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Activity,
  Bell,
  ChevronLeft,
  ChevronRight,
  Cpu,
  History,
  LayoutDashboard,
  LogOut,
  Map,
  Menu,
  Radio,
  Settings,
  ShieldCheck,
  X,
} from 'lucide-react';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';

// Caregiver Primary Navigation: clean & focused
const primaryNavItems = [
  { to: '/dashboard', label: 'Tổng quan', icon: LayoutDashboard },
  { to: '/map', label: 'Bản đồ & Thói quen', icon: Map },
  { to: '/alerts', label: 'Cảnh báo', icon: Bell, showBadge: true },
  { to: '/geofences', label: 'Vùng an toàn', icon: ShieldCheck },
  { to: '/history', label: 'Lịch sử', icon: History },
  { to: '/devices', label: 'Thiết bị', icon: Cpu },
  { to: '/settings', label: 'Cài đặt', icon: Settings },
];

// Essential testing tool (redundant internal labs & duplicate links removed from sidebar)
const advancedNavItems = [
  { to: '/simulation', label: 'Mô phỏng GPS', icon: Activity },
];

// Mobile bottom bar: 5 thumb-friendly primary actions
const mobileBottomItems = [
  { to: '/dashboard', label: 'Tổng quan', icon: LayoutDashboard },
  { to: '/map', label: 'Bản đồ', icon: Map },
  { to: '/alerts', label: 'Cảnh báo', icon: Bell, showBadge: true },
  { to: '/geofences', label: 'Vùng an toàn', icon: ShieldCheck },
  { to: '/history', label: 'Lịch sử', icon: History },
];

export const AppLayout: React.FC = () => {
  const { user, selectRole, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [unreadAlerts, setUnreadAlerts] = useState(0);

  const isElderlyMinimalView = location.pathname === '/tracker';

  useEffect(() => {
    if (!user || isElderlyMinimalView) return;
    let active = true;
    const fetchStats = () => {
      api
        .getAlertStats()
        .then((s) => {
          if (active) setUnreadAlerts(s.unread_count);
        })
        .catch(() => {});
    };
    fetchStats();
    const t = window.setInterval(fetchStats, 30000);
    return () => {
      active = false;
      window.clearInterval(t);
    };
  }, [user, location.pathname, isElderlyMinimalView]);

  const handleLogout = async () => {
    await logout();
    navigate('/');
  };

  const handleQuickSwitchRole = async (role: 'caregiver' | 'elderly' | 'admin') => {
    try {
      await selectRole(role);
      if (role === 'elderly') navigate('/tracker');
      else if (location.pathname === '/' || location.pathname === '/tracker') navigate('/dashboard');
    } catch {
      // handled by toast
    }
  };

  // Distraction-free Elderly Tracker Shell
  if (isElderlyMinimalView) {
    return (
      <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
        <header className="h-14 bg-white border-b border-slate-200 px-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="h-8 w-8 rounded-lg bg-teal-600 flex items-center justify-center text-white">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <span className="font-bold text-slate-900 text-sm">Chia sẻ vị trí an toàn</span>
          </div>
          <Link
            to="/"
            className="text-xs font-medium text-slate-500 hover:text-slate-900 px-2.5 py-1.5 rounded-lg border border-slate-200"
          >
            Đổi chế độ
          </Link>
        </header>
        <main className="flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      {/* Mobile Drawer Overlay */}
      {mobileOpen && (
        <div
          className="fixed inset-0 bg-slate-900/40 z-40 lg:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Clean Minimal Sidebar (Pinned on desktop so scrolling right content never scrolls sidebar) */}
      <aside
        className={`fixed lg:sticky lg:top-0 lg:h-screen lg:shrink-0 inset-y-0 left-0 z-50 flex flex-col bg-white border-r border-slate-200/90 transition-all duration-200 ${
          collapsed ? 'w-[72px]' : 'w-60'
        } ${mobileOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}`}
      >
        <div className="h-16 flex items-center justify-between px-4 border-b border-slate-100">
          <Link to="/dashboard" className="flex items-center gap-2.5 overflow-hidden">
            <div className="h-9 w-9 rounded-xl bg-gradient-to-br from-blue-600 to-teal-500 flex items-center justify-center text-white shrink-0 shadow-sm">
              <ShieldCheck className="h-5 w-5" />
            </div>
            {!collapsed && (
              <div className="leading-tight truncate">
                <div className="font-bold text-sm text-slate-900">ElderlyCare</div>
                <div className="text-[11px] text-slate-500">Chăm sóc & An toàn</div>
              </div>
            )}
          </Link>
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            className="hidden lg:inline-flex p-1.5 rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Thu gọn thanh bên"
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="lg:hidden p-1.5 rounded-lg text-slate-500 hover:bg-slate-100"
            aria-label="Đóng menu"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
          {primaryNavItems.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  `flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition ${
                    isActive
                      ? 'bg-blue-50 text-blue-700 font-semibold'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`
                }
              >
                <span className="flex items-center gap-3 truncate">
                  <Icon className="h-4.5 w-4.5 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </span>
                {item.showBadge && unreadAlerts > 0 && !collapsed && (
                  <span className="px-1.5 py-0.5 rounded-full bg-rose-600 text-white text-[10px] font-bold">
                    {unreadAlerts > 99 ? '99+' : unreadAlerts}
                  </span>
                )}
              </NavLink>
            );
          })}

          {/* Clean Testing Tool Section */}
          <div className="pt-4 mt-4 border-t border-slate-100 space-y-1">
            {!collapsed && (
              <div className="px-3 py-1 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                Công cụ kiểm thử
              </div>
            )}
            {advancedNavItems.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  onClick={() => setMobileOpen(false)}
                  className={({ isActive }) =>
                    `flex items-center gap-3 px-3 py-2 rounded-xl text-sm font-medium transition ${
                      isActive
                        ? 'bg-slate-100 text-slate-900 font-semibold'
                        : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                    }`
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </NavLink>
              );
            })}
          </div>
        </nav>

        {/* User Role Footer */}
        <div className="p-3 border-t border-slate-100">
          {user ? (
            <div className="space-y-2">
              {!collapsed && (
                <div className="px-2">
                  <div className="text-xs font-semibold text-slate-800 truncate">{user.username}</div>
                  <div className="text-[11px] text-slate-500">
                    {user.role === 'caregiver'
                      ? 'Người thân'
                      : user.role === 'admin'
                      ? 'Quản trị viên'
                      : 'Người cao tuổi'}
                  </div>
                </div>
              )}
              <button
                type="button"
                onClick={handleLogout}
                className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-xl text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                <LogOut className="h-3.5 w-3.5" />
                {!collapsed && <span>Đổi vai trò</span>}
              </button>
            </div>
          ) : (
            !collapsed && (
              <div className="space-y-1.5">
                <button
                  type="button"
                  onClick={() => void handleQuickSwitchRole('caregiver')}
                  className="w-full py-2 px-3 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
                >
                  Vào vai Người thân
                </button>
                <button
                  type="button"
                  onClick={() => void handleQuickSwitchRole('elderly')}
                  className="w-full py-1.5 px-3 rounded-xl bg-teal-50 text-teal-800 hover:bg-teal-100 text-xs font-semibold"
                >
                  Chế độ Người cao tuổi
                </button>
              </div>
            )
          )}
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0 pb-16 lg:pb-0">
        <header className="h-14 bg-white/95 backdrop-blur border-b border-slate-200/80 px-4 lg:px-6 flex items-center justify-between sticky top-0 z-30">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-2 rounded-lg text-slate-600 hover:bg-slate-100"
              aria-label="Mở menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <h1 className="text-sm sm:text-base font-bold text-slate-900 truncate">
              ElderlyCare GPS
            </h1>
          </div>

          <div className="flex items-center gap-2">
            <Link
              to="/alerts"
              className="relative p-2 rounded-xl text-slate-600 hover:bg-slate-100"
              title="Trung tâm Cảnh báo"
            >
              <Bell className="h-4.5 w-4.5" />
              {unreadAlerts > 0 && (
                <span className="absolute -top-0.5 -right-0.5 h-4 min-w-[16px] px-1 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center">
                  {unreadAlerts > 9 ? '9+' : unreadAlerts}
                </span>
              )}
            </Link>
            <Link
              to="/tracker"
              className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal-50 text-teal-800 hover:bg-teal-100 text-xs font-semibold"
            >
              <Radio className="h-3.5 w-3.5" /> Giao diện Người cao tuổi
            </Link>
          </div>
        </header>

        <main className="flex-1 p-4 lg:p-6 max-w-[1440px] w-full mx-auto">
          <Outlet />
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <nav
        aria-label="Điều hướng di động"
        className="lg:hidden fixed bottom-0 inset-x-0 z-40 bg-white border-t border-slate-200 px-2 py-1.5 grid grid-cols-5 gap-1 shadow-lg"
      >
        {mobileBottomItems.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                `relative flex flex-col items-center justify-center py-1 rounded-lg text-[10px] font-medium transition ${
                  isActive ? 'text-blue-600 font-semibold' : 'text-slate-500'
                }`
              }
            >
              <Icon className="h-5 w-5 mb-0.5" />
              <span className="truncate">{item.label}</span>
              {item.showBadge && unreadAlerts > 0 && (
                <span className="absolute top-0.5 right-3 h-2 w-2 rounded-full bg-rose-600" />
              )}
            </NavLink>
          );
        })}
      </nav>
    </div>
  );
};
