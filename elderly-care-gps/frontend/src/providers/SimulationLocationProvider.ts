export type SimMovementMode = 'stationary' | 'walking' | 'vehicle';

export interface Waypoint {
  name: string;
  lat: number;
  lon: number;
}

export interface SimRoutePreset {
  id: string;
  label: string;
  description: string;
  waypoints: Waypoint[];
}

/**
 * Selectable real-world start/end route presets for Simulation Mode.
 * Every route is snapped to real OpenStreetMap roads via Backend Routing Engine
 * (NEVER connected by straight lines across lakes or buildings).
 */
export const SIM_ROUTE_PRESETS: SimRoutePreset[] = [
  {
    id: 'metri_trunghoa',
    label: 'Phố Đỗ Đức Dục → Phạm Hùng → KĐT Trung Hòa (Mặc định mới)',
    description: 'Đường phố lớn & khu dân cư phía Tây Hà Nội (bám đường OSM)',
    waypoints: [
      { name: 'Phố Đỗ Đức Dục', lat: 21.0086, lon: 105.7848 },
      { name: 'Ngã tư Đỗ Đức Dục - Phạm Hùng', lat: 21.0124, lon: 105.7878 },
      { name: 'KĐT Trung Hòa', lat: 21.0135, lon: 105.7920 },
    ],
  },
  {
    id: 'congvien_thongnhat',
    label: 'Công viên Thống Nhất → Trần Nhân Tông → Ga Hà Nội',
    description: 'Lối đi bộ công viên & đường phố trung tâm',
    waypoints: [
      { name: 'Công viên Thống Nhất', lat: 21.0155, lon: 105.8452 },
      { name: 'Cổng Trần Nhân Tông', lat: 21.0178, lon: 105.8442 },
      { name: 'Ga Hà Nội - Lê Duẩn', lat: 21.0244, lon: 105.8412 },
    ],
  },
  {
    id: 'vanmieu_badinh',
    label: 'Văn Miếu - Quốc Tử Giám → Quảng trường Ba Đình',
    description: 'Tuyến đi bộ qua các phố lớn quận Ba Đình',
    waypoints: [
      { name: 'Văn Miếu - Quốc Tử Giám', lat: 21.0277, lon: 105.8355 },
      { name: 'Phố Nguyễn Thái Học', lat: 21.0308, lon: 105.8352 },
      { name: 'Quảng trường Ba Đình', lat: 21.0368, lon: 105.8347 },
    ],
  },
  {
    id: 'hoankiem_thehuc',
    label: 'Hồ Hoàn Kiếm (Cầu Thê Húc) → Vườn hoa Lý Thái Tổ → Tràng Tiền',
    description: 'Bám đúng Cầu Thê Húc & lối đi bộ ven hồ (không cắt qua nước)',
    waypoints: [
      { name: 'Đền Ngọc Sơn (Cầu Thê Húc)', lat: 21.0307, lon: 105.8523 },
      { name: 'Vườn hoa Lý Thái Tổ', lat: 21.0285, lon: 105.8542 },
      { name: 'Phố Tràng Tiền', lat: 21.0252, lon: 105.8558 },
    ],
  },
];

// Keep export for backward compatibility with existing unit tests
export const HANOI_PUBLIC_ROUTE: Waypoint[] = SIM_ROUTE_PRESETS[0].waypoints;

function haversineMeters(a: [number, number], b: [number, number]): number {
  const R = 6371000;
  const dLat = ((b[0] - a[0]) * Math.PI) / 180;
  const dLon = ((b[1] - a[1]) * Math.PI) / 180;
  const lat1 = (a[0] * Math.PI) / 180;
  const lat2 = (b[0] * Math.PI) / 180;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

function bearingDeg(a: [number, number], b: [number, number]): number {
  const lat1 = (a[0] * Math.PI) / 180;
  const lat2 = (b[0] * Math.PI) / 180;
  const dLon = ((b[1] - a[1]) * Math.PI) / 180;
  const y = Math.sin(dLon) * Math.cos(lat2);
  const x = Math.cos(lat1) * Math.sin(lat2) - Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon);
  return Math.round((((Math.atan2(y, x) * 180) / Math.PI) + 360) % 360);
}

/** Deterministic Mulberry32 PRNG so test scenarios are 100% reproducible by seed */
export function createSeededRng(seed: number): () => number {
  let t = seed >>> 0;
  return () => {
    t += 0x6d2b79f5;
    let x = Math.imul(t ^ (t >>> 15), 1 | t);
    x ^= x + Math.imul(x ^ (x >>> 7), 61 | x);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

export interface SimulatedPoint {
  latitude: number;
  longitude: number;
  accuracy_m: number;
  altitude_m: number | null;
  speed_mps: number;
  heading_deg: number | null;
  recorded_at: string;
  landmark: string;
}

export class SimulationLocationProvider {
  private rng: () => number;
  private seed: number;
  private routedCoords: [number, number][] = [];
  private preservedHistoryCoords: [number, number][] = [];
  private preservedDistanceM = 0;
  private routeLabel = 'Tuyến bám đường OSM';
  private distAlongM = 0;
  private maxDistReachedM = 0;
  private totalLengthM = 0;
  private direction: 1 | -1 = 1;

  constructor(seed = 20261208) {
    this.seed = seed;
    this.rng = createSeededRng(seed);
  }

  /** Load an exact OpenStreetMap road-snapped polyline from Backend Routing Engine */
  setRoutedGeometry(coords: [number, number][], label = 'Tuyến bám đường OSM'): void {
    this.routedCoords = coords;
    this.preservedHistoryCoords = [];
    this.preservedDistanceM = 0;
    this.routeLabel = label;
    this.distAlongM = 0;
    this.maxDistReachedM = 0;
    this.direction = 1;
    let total = 0;
    for (let i = 1; i < coords.length; i++) {
      total += haversineMeters(coords[i - 1], coords[i]);
    }
    this.totalLengthM = total;
  }

  /**
   * Smoothly branch onto a new OSM road geometry from the current position WITHOUT
   * erasing the previously traveled trail or teleporting the marker!
   */
  branchRoute(newCoords: [number, number][], label = 'Nhánh rẽ bám đường OSM'): void {
    if (newCoords.length < 2) return;
    const traveledSoFar = this.getTraveledRoadGeometry();
    if (traveledSoFar.length > 0) {
      this.preservedHistoryCoords = traveledSoFar;
    }
    this.preservedDistanceM += Math.max(this.distAlongM, this.maxDistReachedM);
    this.routedCoords = newCoords;
    this.routeLabel = label;
    this.distAlongM = 0;
    this.maxDistReachedM = 0;
    this.direction = 1;
    let total = 0;
    for (let i = 1; i < newCoords.length; i++) {
      total += haversineMeters(newCoords[i - 1], newCoords[i]);
    }
    this.totalLengthM = total;
  }

  getCurrentPosition(): [number, number] | null {
    if (this.routedCoords.length === 0) return null;
    const p = this.interpolateAtDistance(this.distAlongM);
    return [p.lat, p.lon];
  }

  hasRoutedGeometry(): boolean {
    return this.routedCoords.length >= 2 && this.totalLengthM > 0;
  }

  /**
   * Return the exact OSM road-following polyline traveled so far (from 0m up to maxDistReachedM),
   * preserving EVERY road bend and 90° intersection vertex so the displayed trail never cuts corners!
   */
  getTraveledRoadGeometry(): [number, number][] {
    const pts = this.routedCoords;
    const currentSeg: [number, number][] = [];
    if (pts.length >= 2) {
      const targetM = Math.min(this.totalLengthM, Math.max(this.distAlongM, this.maxDistReachedM));
      if (targetM <= 0.1) {
        currentSeg.push(pts[0]);
      } else {
        currentSeg.push(pts[0]);
        let acc = 0;
        for (let i = 1; i < pts.length; i++) {
          const segD = haversineMeters(pts[i - 1], pts[i]);
          if (acc + segD < targetM) {
            currentSeg.push(pts[i]);
            acc += segD;
          } else {
            if (segD > 1e-4) {
              const frac = Math.max(0, Math.min(1, (targetM - acc) / segD));
              const lat = pts[i - 1][0] + frac * (pts[i][0] - pts[i - 1][0]);
              const lon = pts[i - 1][1] + frac * (pts[i][1] - pts[i - 1][1]);
              currentSeg.push([Number(lat.toFixed(6)), Number(lon.toFixed(6))]);
            }
            break;
          }
        }
      }
    }
    if (this.preservedHistoryCoords.length === 0) return currentSeg;
    if (currentSeg.length === 0) return [...this.preservedHistoryCoords];
    const lastHist = this.preservedHistoryCoords[this.preservedHistoryCoords.length - 1];
    const firstCur = currentSeg[0];
    const sameJunction = haversineMeters(lastHist, firstCur) < 1.5;
    return sameJunction
      ? [...this.preservedHistoryCoords, ...currentSeg.slice(1)]
      : [...this.preservedHistoryCoords, ...currentSeg];
  }

  getDistanceTraveledM(): number {
    return Math.round(this.preservedDistanceM + Math.max(this.distAlongM, this.maxDistReachedM));
  }

  reset(seed?: number): void {
    if (seed !== undefined) this.seed = seed;
    this.rng = createSeededRng(this.seed);
    this.preservedHistoryCoords = [];
    this.preservedDistanceM = 0;
    this.distAlongM = 0;
    this.maxDistReachedM = 0;
    this.direction = 1;
  }

  private randomClampedGaussian(): number {
    const u1 = Math.max(1e-7, this.rng());
    const u2 = this.rng();
    const g = Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2);
    return Math.max(-2.2, Math.min(2.2, g));
  }

  private interpolateAtDistance(targetM: number): { lat: number; lon: number; heading: number } {
    const pts = this.routedCoords;
    if (pts.length === 0) {
      const fb = HANOI_PUBLIC_ROUTE[0];
      return { lat: fb.lat, lon: fb.lon, heading: 0 };
    }
    if (pts.length === 1 || targetM <= 0) {
      const h = pts.length > 1 ? bearingDeg(pts[0], pts[1]) : 0;
      return { lat: pts[0][0], lon: pts[0][1], heading: h };
    }
    let acc = 0;
    for (let i = 1; i < pts.length; i++) {
      const segD = haversineMeters(pts[i - 1], pts[i]);
      if (acc + segD >= targetM && segD > 1e-4) {
        const frac = (targetM - acc) / segD;
        const lat = pts[i - 1][0] + frac * (pts[i][0] - pts[i - 1][0]);
        const lon = pts[i - 1][1] + frac * (pts[i][1] - pts[i - 1][1]);
        const h = this.direction === 1 ? bearingDeg(pts[i - 1], pts[i]) : bearingDeg(pts[i], pts[i - 1]);
        return { lat, lon, heading: h };
      }
      acc += segD;
    }
    const last = pts[pts.length - 1];
    const h = pts.length > 1 ? bearingDeg(pts[pts.length - 2], last) : 0;
    return { lat: last[0], lon: last[1], heading: h };
  }

  nextPoint(options: {
    mode: SimMovementMode;
    speedMultiplier: number;
    noiseMeters: number;
    intervalMs?: number;
    injectOutlier?: boolean;
    timestampOffsetSec?: number;
  }): SimulatedPoint {
    // Fallback only if unit test calls nextPoint() directly without setting routed geometry
    if (!this.hasRoutedGeometry()) {
      this.setRoutedGeometry(
        HANOI_PUBLIC_ROUTE.map((w) => [w.lat, w.lon]),
        HANOI_PUBLIC_ROUTE[0].name
      );
    }

    const dtSec = Math.max(0.5, (options.intervalMs ?? 2000) / 1000);
    let baseSpeedMps = 0;
    if (options.mode === 'walking') {
      baseSpeedMps = 1.4 * options.speedMultiplier;
    } else if (options.mode === 'vehicle') {
      baseSpeedMps = 8.5 * options.speedMultiplier;
    }

    if (options.mode !== 'stationary' && this.totalLengthM > 1) {
      const stepM = Math.max(2.0, baseSpeedMps * dtSec);
      this.distAlongM += this.direction * stepM;
      if (this.distAlongM >= this.totalLengthM) {
        this.distAlongM = this.totalLengthM;
        this.direction = -1; // Turn around smoothly along the same road instead of jumping back!
      } else if (this.distAlongM <= 0) {
        this.distAlongM = 0;
        this.direction = 1;
      }
      if (this.distAlongM > this.maxDistReachedM) {
        this.maxDistReachedM = this.distAlongM;
      }
    }

    const pos = this.interpolateAtDistance(this.distAlongM);
    let lat = pos.lat;
    let lon = pos.lon;

    // Optional bounded Gaussian GPS noise in meters (0m = exact road match!)
    if (options.noiseMeters > 0) {
      const metersPerDegLat = 111320;
      const metersPerDegLon = 111320 * Math.cos((lat * Math.PI) / 180);
      lat += (this.randomClampedGaussian() * options.noiseMeters) / metersPerDegLat;
      lon += (this.randomClampedGaussian() * options.noiseMeters) / metersPerDegLon;
    }

    if (options.injectOutlier) {
      lat += 0.04;
      lon += 0.025;
    }

    const accuracy =
      options.noiseMeters <= 0
        ? 4.0
        : Math.max(3, Math.round(options.noiseMeters * (0.8 + this.rng() * 0.6) * 10) / 10);
    const ts = new Date(Date.now() + (options.timestampOffsetSec || 0) * 1000).toISOString();

    return {
      latitude: Number(lat.toFixed(6)),
      longitude: Number(lon.toFixed(6)),
      accuracy_m: accuracy,
      altitude_m: 12.0,
      speed_mps: Number(baseSpeedMps.toFixed(2)),
      heading_deg: options.mode === 'stationary' ? null : pos.heading,
      recorded_at: ts,
      landmark: this.routeLabel,
    };
  }
}
