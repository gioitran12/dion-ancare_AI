const DEFAULT_TIMEZONE = import.meta.env.VITE_DISPLAY_TIMEZONE || 'Asia/Ho_Chi_Minh';

export function formatVietnamTime(isoString: string | null | undefined): string {
  if (!isoString) return 'Chưa có dữ liệu';
  try {
    // SQLite may serialize UTC timestamps without trailing 'Z'; treat naive ISO strings as UTC
    const hasTz = /([zZ]|[+-]\d{2}:?\d{2})$/.test(isoString);
    const normalized = hasTz ? isoString : `${isoString}Z`;
    const d = new Date(normalized);
    if (Number.isNaN(d.getTime())) return 'Không hợp lệ';
    return new Intl.DateTimeFormat('vi-VN', {
      timeZone: DEFAULT_TIMEZONE,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(d);
  } catch {
    return isoString;
  }
}

export function formatDistance(meters: number | null | undefined): string {
  if (meters === null || meters === undefined || Number.isNaN(meters)) return '—';
  if (meters < 1000) return `${meters.toFixed(1)} m`;
  return `${(meters / 1000).toFixed(2)} km`;
}

export function formatSpeed(mps: number | null | undefined): string {
  if (mps === null || mps === undefined || Number.isNaN(mps)) return 'Không khả dụng';
  const kmh = mps * 3.6;
  return `${mps.toFixed(1)} m/s (${kmh.toFixed(1)} km/h)`;
}

export function formatCoordinate(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return val.toFixed(6);
}

export function getQualityLabel(status: string): { label: string; colorClass: string; tooltip: string } {
  switch (status) {
    case 'EXCELLENT':
      return {
        label: 'Rất tốt (≤ 10m)',
        colorClass: 'bg-teal-100 text-teal-800 border-teal-200',
        tooltip: 'Sai số ước tính ≤ 10m theo ngưỡng thử nghiệm. Không phải sai số thực tế đã đo kiểm.',
      };
    case 'GOOD':
      return {
        label: 'Tốt (10–30m)',
        colorClass: 'bg-blue-100 text-blue-800 border-blue-200',
        tooltip: 'Sai số ước tính từ 10m đến 30m theo ngưỡng thử nghiệm.',
      };
    case 'MEDIUM':
      return {
        label: 'Trung bình (30–50m)',
        colorClass: 'bg-slate-100 text-slate-700 border-slate-200',
        tooltip: 'Sai số ước tính từ 30m đến 50m; có thể bị ảnh hưởng bởi tòa nhà hoặc Wi-Fi.',
      };
    case 'POOR':
      return {
        label: 'Kém (50–100m)',
        colorClass: 'bg-amber-100 text-amber-800 border-amber-200',
        tooltip: 'Sai số ước tính 50–100m. Dữ liệu vẫn được lưu nhưng cần thận trọng khi quan sát.',
      };
    case 'VERY_POOR':
      return {
        label: 'Rất kém (> 100m)',
        colorClass: 'bg-red-100 text-red-800 border-red-200',
        tooltip: 'Sai số ước tính > 100m. Không được cộng vào tổng quãng đường ước tính.',
      };
    default:
      return {
        label: 'Không rõ',
        colorClass: 'bg-slate-100 text-slate-600 border-slate-200',
        tooltip: 'Thiết bị hoặc trình duyệt không cung cấp thông tin sai số.',
      };
  }
}

export function getConnectionLabel(status: string): { label: string; colorClass: string; tooltip: string } {
  switch (status) {
    case 'ONLINE':
      return {
        label: 'Trực tuyến',
        colorClass: 'bg-teal-100 text-teal-800 border-teal-200',
        tooltip: 'Thiết bị có gửi tín hiệu gần đây. Lưu ý: Trực tuyến không đồng nghĩa người cao tuổi đang an toàn.',
      };
    case 'OFFLINE':
      return {
        label: 'Mất kết nối',
        colorClass: 'bg-amber-100 text-amber-800 border-amber-200',
        tooltip: 'Quá thời gian chờ heartbeat. Mất kết nối có thể do hết pin, tắt màn hình hoặc mất mạng — không tự suy luận gặp nguy hiểm.',
      };
    default:
      return {
        label: 'Chưa xác định',
        colorClass: 'bg-slate-100 text-slate-600 border-slate-200',
        tooltip: 'Chưa nhận được tín hiệu heartbeat nào từ thiết bị.',
      };
  }
}

export function getTrackingLabel(status: string): { label: string; colorClass: string } {
  switch (status) {
    case 'ACTIVE':
      return { label: 'Đang chia sẻ', colorClass: 'bg-blue-100 text-blue-800 border-blue-200' };
    case 'PAUSED':
      return { label: 'Tạm dừng', colorClass: 'bg-amber-100 text-amber-800 border-amber-200' };
    case 'STOPPED':
      return { label: 'Đã dừng', colorClass: 'bg-slate-100 text-slate-700 border-slate-200' };
    default:
      return { label: 'Chưa rõ', colorClass: 'bg-slate-100 text-slate-600 border-slate-200' };
  }
}

export function getLocationStatusLabel(status: string): { label: string; colorClass: string } {
  switch (status) {
    case 'FRESH':
      return { label: 'Vị trí mới', colorClass: 'bg-teal-100 text-teal-800 border-teal-200' };
    case 'STALE':
      return { label: 'Vị trí cũ', colorClass: 'bg-amber-100 text-amber-800 border-amber-200' };
    case 'POOR_ACCURACY':
      return { label: 'Sai số cao', colorClass: 'bg-orange-100 text-orange-800 border-orange-200' };
    default:
      return { label: 'Chưa có vị trí', colorClass: 'bg-slate-100 text-slate-600 border-slate-200' };
  }
}

export function generateUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}
