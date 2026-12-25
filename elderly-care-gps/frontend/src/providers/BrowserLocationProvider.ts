export interface CapturedPosition {
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  altitude_m: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string;
}

export interface BrowserLocationError {
  code: 'UNSUPPORTED' | 'INSECURE_CONTEXT' | 'PERMISSION_DENIED' | 'POSITION_UNAVAILABLE' | 'TIMEOUT' | 'UNKNOWN';
  message: string;
}

function mapPosition(pos: GeolocationPosition): CapturedPosition {
  const c = pos.coords;
  return {
    latitude: c.latitude,
    longitude: c.longitude,
    accuracy_m: typeof c.accuracy === 'number' && Number.isFinite(c.accuracy) ? c.accuracy : null,
    altitude_m: typeof c.altitude === 'number' && Number.isFinite(c.altitude) ? c.altitude : null,
    speed_mps: typeof c.speed === 'number' && Number.isFinite(c.speed) && c.speed >= 0 ? c.speed : null,
    heading_deg:
      typeof c.heading === 'number' && Number.isFinite(c.heading) && c.heading >= 0 && c.heading <= 360
        ? c.heading
        : null,
    recorded_at: new Date(pos.timestamp || Date.now()).toISOString(),
  };
}

function mapGeoError(err: GeolocationPositionError): BrowserLocationError {
  switch (err.code) {
    case err.PERMISSION_DENIED:
      return {
        code: 'PERMISSION_DENIED',
        message: 'Người dùng đã từ chối quyền truy cập vị trí. Vui lòng cấp quyền trong cài đặt trình duyệt.',
      };
    case err.POSITION_UNAVAILABLE:
      return {
        code: 'POSITION_UNAVAILABLE',
        message: 'Không thể xác định vị trí hiện tại (mất tín hiệu GPS/Wi-Fi hoặc dịch vụ định vị đang tắt).',
      };
    case err.TIMEOUT:
      return {
        code: 'TIMEOUT',
        message: 'Quá thời gian chờ lấy vị trí GPS. Hãy thử lại ở nơi thoáng hơn.',
      };
    default:
      return {
        code: 'UNKNOWN',
        message: err.message || 'Lỗi không xác định khi lấy vị trí.',
      };
  }
}

export class BrowserLocationProvider {
  private watchId: number | null = null;
  private lastEmitMs = 0;

  isSupported(): boolean {
    return typeof navigator !== 'undefined' && 'geolocation' in navigator;
  }

  isSecureContextOk(): boolean {
    if (typeof window === 'undefined') return true;
    const host = window.location.hostname;
    return window.isSecureContext || host === 'localhost' || host === '127.0.0.1';
  }

  getCurrentPosition(): Promise<CapturedPosition> {
    return new Promise((resolve, reject) => {
      if (!this.isSupported()) {
        reject({
          code: 'UNSUPPORTED',
          message: 'Trình duyệt này không hỗ trợ HTML5 Geolocation API.',
        } as BrowserLocationError);
        return;
      }
      if (!this.isSecureContextOk()) {
        reject({
          code: 'INSECURE_CONTEXT',
          message:
            'Trang web chưa chạy trong ngữ cảnh bảo mật (HTTPS hoặc localhost). Trình duyệt sẽ chặn lấy vị trí trên smartphone qua HTTP LAN.',
        } as BrowserLocationError);
        return;
      }

      navigator.geolocation.getCurrentPosition(
        (pos) => resolve(mapPosition(pos)),
        (err) => reject(mapGeoError(err)),
        {
          enableHighAccuracy: true,
          timeout: 15000,
          maximumAge: 0,
        }
      );
    });
  }

  startWatch(
    onPosition: (pos: CapturedPosition) => void,
    onError: (err: BrowserLocationError) => void,
    minIntervalMs = 4000
  ): boolean {
    // Prevent duplicate watchers
    if (this.watchId !== null) {
      return true;
    }

    if (!this.isSupported()) {
      onError({
        code: 'UNSUPPORTED',
        message: 'Trình duyệt này không hỗ trợ HTML5 Geolocation API.',
      });
      return false;
    }

    if (!this.isSecureContextOk()) {
      onError({
        code: 'INSECURE_CONTEXT',
        message:
          'Trang web chưa chạy trên HTTPS (secure context). Cần bật HTTPS local để lấy vị trí trên smartphone.',
      });
      return false;
    }

    this.lastEmitMs = 0;
    this.watchId = navigator.geolocation.watchPosition(
      (pos) => {
        const now = Date.now();
        if (now - this.lastEmitMs < minIntervalMs) {
          return;
        }
        this.lastEmitMs = now;
        onPosition(mapPosition(pos));
      },
      (err) => onError(mapGeoError(err)),
      {
        enableHighAccuracy: true,
        timeout: 20000,
        maximumAge: 5000,
      }
    );
    return true;
  }

  stopWatch(): void {
    if (this.watchId !== null && this.isSupported()) {
      navigator.geolocation.clearWatch(this.watchId);
    }
    this.watchId = null;
    this.lastEmitMs = 0;
  }

  isWatching(): boolean {
    return this.watchId !== null;
  }
}
