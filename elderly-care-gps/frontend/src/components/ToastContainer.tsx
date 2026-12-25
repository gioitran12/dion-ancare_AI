import React from 'react';
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import { useAuth } from '../providers/AuthContext';

export const ToastContainer: React.FC = () => {
  const { toasts, removeToast } = useAuth();
  if (!toasts.length) return null;

  const styles = {
    info: 'bg-blue-50 border-blue-200 text-blue-900',
    success: 'bg-teal-50 border-teal-200 text-teal-900',
    warning: 'bg-amber-50 border-amber-200 text-amber-900',
    error: 'bg-red-50 border-red-200 text-red-900',
  };

  const icons = {
    info: <Info className="h-4 w-4 text-blue-600 shrink-0" />,
    success: <CheckCircle2 className="h-4 w-4 text-teal-600 shrink-0" />,
    warning: <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />,
    error: <XCircle className="h-4 w-4 text-red-600 shrink-0" />,
  };

  return (
    <div className="fixed bottom-4 right-4 z-[9999] flex flex-col gap-2 max-w-sm w-full px-4 sm:px-0">
      {toasts.map((t) => (
        <div
          key={t.id}
          role="status"
          className={`flex items-start gap-2.5 px-4 py-3 rounded-lg border shadow-md text-sm ${styles[t.type]}`}
        >
          {icons[t.type]}
          <span className="flex-1">{t.text}</span>
          <button
            type="button"
            onClick={() => removeToast(t.id)}
            aria-label="Đóng thông báo"
            className="opacity-60 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      ))}
    </div>
  );
};
