export interface MapProviderConfig {
  name: string;
  tileUrl: string;
  attribution: string;
  maxZoom: number;
  subdomains?: string;
  labelOverlayUrl?: string;
  labelOverlayAttribution?: string;
  detectRetina?: boolean;
}

export type MapViewMode = '2d' | '3d';
export type MapStyleId = 'bright' | 'liberty' | 'satellite';

export interface MapStylePreset extends MapProviderConfig {
  id: MapStyleId;
  shortLabel: string;
  badgeLabel: string;
  description: string;
  /** MapLibre GL JS vector style URL (OpenFreeMap, 100% free, no API key). Undefined for raster hybrid. */
  vectorStyleUrl?: string;
  supports3DBuildings: boolean;
}

const STORAGE_KEY = 'gps_map_provider_config';
const STYLE_STORAGE_KEY = 'gps_map_style_id_v2';
const VIEW_MODE_STORAGE_KEY = 'gps_map_view_mode';

export const MAP_STYLE_PRESETS: Record<MapStyleId, MapStylePreset> = {
  bright: {
    id: 'bright',
    shortLabel: 'Modern',
    badgeLabel: 'Sáng hiện đại',
    description:
      'OpenFreeMap Bright (Vector) — nền sáng hiện đại, đường trắng sắc nét, công viên xanh dịu, sông hồ xanh nhạt, icon POI trực quan & hỗ trợ khối nhà 3D (miễn phí, mã nguồn mở)',
    name: 'OpenFreeMap Bright (Vector 2D/3D)',
    vectorStyleUrl: 'https://tiles.openfreemap.org/styles/bright',
    supports3DBuildings: true,
    // Raster fallback for Leaflet views (e.g. AnalysisLabPage)
    tileUrl: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
    attribution:
      '&copy; <a href="https://openfreemap.org">OpenFreeMap</a> &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
    detectRetina: true,
  },
  liberty: {
    id: 'liberty',
    shortLabel: 'Detailed',
    badgeLabel: 'Chi tiết 3D',
    description:
      'OpenFreeMap Liberty (Vector 3D) — hiển thị chi tiết ngõ nhỏ, khối nhà 3D mặc định và phân cấp đường rõ nét tại Việt Nam',
    name: 'OpenFreeMap Liberty (Vector 3D)',
    vectorStyleUrl: 'https://tiles.openfreemap.org/styles/liberty',
    supports3DBuildings: true,
    tileUrl: import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution:
      '&copy; <a href="https://openfreemap.org">OpenFreeMap</a> &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
    detectRetina: true,
  },
  satellite: {
    id: 'satellite',
    shortLabel: 'Satellite',
    badgeLabel: 'Vệ tinh Hybrid',
    description:
      'Esri World Imagery + Nhãn đường giao thông tiếng Việt — ảnh vệ tinh chân thật độ phân giải cao hỗ trợ nghiêng 3D',
    name: 'Esri World Imagery Hybrid (2D/3D)',
    supports3DBuildings: false,
    tileUrl: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution:
      'Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community',
    labelOverlayUrl:
      'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}',
    labelOverlayAttribution: '&copy; Esri',
    maxZoom: 19,
    detectRetina: false,
  },
};

export const MAP_STYLE_LIST: MapStylePreset[] = [
  MAP_STYLE_PRESETS.bright,
  MAP_STYLE_PRESETS.liberty,
  MAP_STYLE_PRESETS.satellite,
];

export const DEFAULT_MAP_CONFIG: MapProviderConfig = MAP_STYLE_PRESETS.bright;

export function getSavedMapStyleId(): MapStyleId {
  try {
    const saved = localStorage.getItem(STYLE_STORAGE_KEY) as MapStyleId | null;
    if (saved && saved in MAP_STYLE_PRESETS) {
      return saved;
    }
  } catch {
    // ignore storage errors
  }
  return 'bright';
}

export function saveMapStyleId(styleId: MapStyleId): void {
  try {
    localStorage.setItem(STYLE_STORAGE_KEY, styleId);
  } catch {
    // ignore storage errors
  }
}

export function getSavedMapViewMode(): MapViewMode {
  try {
    const saved = localStorage.getItem(VIEW_MODE_STORAGE_KEY) as MapViewMode | null;
    if (saved === '2d' || saved === '3d') return saved;
  } catch {
    // ignore storage errors
  }
  return '2d';
}

export function saveMapViewMode(mode: MapViewMode): void {
  try {
    localStorage.setItem(VIEW_MODE_STORAGE_KEY, mode);
  } catch {
    // ignore storage errors
  }
}

export function getMapProviderConfig(): MapProviderConfig {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed.tileUrl && parsed.attribution) {
        return { ...DEFAULT_MAP_CONFIG, ...parsed };
      }
    }
  } catch {
    // ignore storage errors
  }
  return MAP_STYLE_PRESETS[getSavedMapStyleId()];
}

export function saveMapProviderConfig(config: MapProviderConfig): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
}

export function resetMapProviderConfig(): MapProviderConfig {
  localStorage.removeItem(STORAGE_KEY);
  localStorage.removeItem(STYLE_STORAGE_KEY);
  localStorage.removeItem(VIEW_MODE_STORAGE_KEY);
  return DEFAULT_MAP_CONFIG;
}
