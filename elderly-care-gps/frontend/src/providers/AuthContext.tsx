import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api, getUserToken, setUserToken } from '../services/api';
import { User } from '../types/gps';

export interface ToastMessage {
  id: number;
  type: 'info' | 'success' | 'warning' | 'error';
  text: string;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  selectRole: (role: 'caregiver' | 'elderly' | 'admin') => Promise<void>;
  logout: () => Promise<void>;
  toasts: ToastMessage[];
  addToast: (type: ToastMessage['type'], text: string) => void;
  removeToast: (id: number) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const removeToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const addToast = useCallback(
    (type: ToastMessage['type'], text: string) => {
      const id = Date.now() + Math.floor(Math.random() * 1000);
      setToasts((prev) => [...prev.slice(-4), { id, type, text }]);
      window.setTimeout(() => removeToast(id), 4500);
    },
    [removeToast]
  );

  useEffect(() => {
    const token = getUserToken();
    if (!token) {
      setLoading(false);
      return;
    }
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => {
        setUserToken(null);
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, []);

  const login = async (username: string, password: string) => {
    const res = await api.login(username, password);
    setUserToken(res.access_token);
    setUser(res.user);
    addToast('success', `Xin chào ${res.user.username}!`);
  };

  const selectRole = async (role: 'caregiver' | 'elderly' | 'admin') => {
    const res = await api.loginByRole(role);
    setUserToken(res.access_token);
    setUser(res.user);
    const labels = {
      caregiver: 'Người thân (Caregiver)',
      elderly: 'Người cao tuổi (Elderly)',
      admin: 'Quản trị (Admin)',
    };
    addToast('success', `Đã chuyển sang vai trò: ${labels[role]}`);
  };

  const logout = async () => {
    try {
      await api.logout();
    } catch {
      // ignore
    }
    setUserToken(null);
    setUser(null);
    addToast('info', 'Đã thoát vai trò hiện tại.');
  };

  return (
    <AuthContext.Provider value={{ user, loading, login, selectRole, logout, toasts, addToast, removeToast }}>
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
