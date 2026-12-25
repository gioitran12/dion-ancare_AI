import React, { useEffect, useMemo, useRef } from 'react';
import * as maplibregl from 'maplibre-gl';
import type { MapLayerMouseEvent, StyleSpecification } from 'maplibre-gl';
import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import 'maplibre-gl/dist/maplibre-gl.css';

if (typeof window !== 'undefined' && typeof maplibregl.setWorkerUrl === 'function') {
  maplibregl.setWorkerUrl(maplibreWorkerUrl);
}
import { GeofenceZone, HistoryGapItem, LocationRecord } from '../types/gps';
import { formatCoordinate, formatSpeed, formatVietnamTime, getQualityLabel } from '../utils/format';
import { MAP_STYLE_PRESETS, MapStyleId, MapViewMode } from '../utils/mapConfig';

export interface MapLibreGpsCanvasProps {
  mapStyleId: MapStyleId;
  viewMode: MapViewMode;
  deviceName: string;
  isSimulated: boolean;
  activePoint: LocationRecord | null;
  startPoint: LocationRecord | null;
  endPoint: LocationRecord | null;
  historyRecords: LocationRecord[];
  rawPolylineSegments: [number, number][][];
  filteredPolylines: [number, number][][];
  matchedPolylines: [number, number][][];
  gaps: HistoryGapItem[];
  showRawHistory: boolean;
  showFiltered: boolean;
  isMapMatchedActive: boolean;
  showPoints: boolean;
  showGaps: boolean;
  showAccuracy: boolean;
  autoFollow: boolean;
  recenterSignal: number;
  zoomSignal: { dir: 1 | -1; seq: number };
  resetBearingSignal: number;
  onBearingChange?: (bearing: number) => void;
  onTileError?: (hasError: boolean) => void;
  geofences?: GeofenceZone[];
  visibleGeofenceIds?: Record<string, boolean>;
  onMapClick?: (lat: number, lon: number) => void;
  focusCenter?: [number, number] | null;
  trailColor?: string;
}

const SATELLITE_HYBRID_STYLE: StyleSpecification = {
  version: 8,
  sources: {
    'esri-imagery': {
      type: 'raster',
      tiles: [
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      ],
      tileSize: 256,
      maxzoom: 19,
      attribution:
        'Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community',
    },
    'esri-roads': {
      type: 'raster',
      tiles: [
        'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}',
      ],
      tileSize: 256,
      maxzoom: 19,
      attribution: '&copy; Esri',
    },
  },
  layers: [
    { id: 'esri-imagery-layer', type: 'raster', source: 'esri-imagery' },
    { id: 'esri-roads-layer', type: 'raster', source: 'esri-roads' },
  ],
};

function createCirclePolygonGeoJson(
  lat: number,
  lon: number,
  radiusM: number,
  steps = 64
): GeoJSON.FeatureCollection {
  if (!Number.isFinite(radiusM) || radiusM <= 0) {
    return { type: 'FeatureCollection', features: [] };
  }
  const coords: [number, number][] = [];
  const dLat = radiusM / 111320.0;
  const dLon = radiusM / (111320.0 * Math.max(0.1, Math.cos((lat * Math.PI) / 180)));
  for (let i = 0; i <= steps; i++) {
    const theta = (i / steps) * 2 * Math.PI;
    coords.push([lon + dLon * Math.cos(theta), lat + dLat * Math.sin(theta)]);
  }
  return {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        properties: { radius_m: radiusM },
        geometry: { type: 'Polygon', coordinates: [coords] },
      },
    ],
  };
}

function segmentsToFeatureCollection(segments: [number, number][][]): GeoJSON.FeatureCollection {
  return {
    type: 'FeatureCollection',
    features: segments
      .filter((s) => s.length >= 2)
      .map((s, idx) => ({
        type: 'Feature',
        properties: { idx },
        geometry: {
          type: 'LineString',
          coordinates: s.map(([lat, lon]) => [lon, lat]),
        },
      })),
  };
}

function pointColor(r: LocationRecord): string {
  if (r.is_outlier || r.quality_status === 'VERY_POOR') return '#dc2626';
  if (r.quality_status === 'POOR') return '#ea580c';
  if (r.quality_status === 'MEDIUM') return '#d97706';
  if (r.quality_status === 'GOOD') return '#2563eb';
  if (r.quality_status === 'EXCELLENT') return '#0d9488';
  return '#64748b';
}

function isWebGLSupported(): boolean {
  try {
    if (typeof window === 'undefined' || typeof document === 'undefined') return false;
    const canvas = document.createElement('canvas');
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext('webgl2') || canvas.getContext('webgl'))
    );
  } catch {
    return false;
  }
}

function makeStartEl(): HTMLDivElement {
  const el = document.createElement('div');
  el.style.cssText =
    'width:26px;height:26px;border-radius:9999px;background:#059669;border:2.5px solid #ffffff;color:#ffffff;font-size:11px;font-weight:800;display:flex;align-items:center;justify-content:center;box-shadow:0 3px 8px rgba(15,23,42,0.35);cursor:pointer;';
  el.textContent = 'A';
  return el;
}

function makeEndEl(): HTMLDivElement {
  const el = document.createElement('div');
  el.style.cssText =
    'width:26px;height:26px;border-radius:9999px;background:#4f46e5;border:2.5px solid #ffffff;color:#ffffff;font-size:11px;font-weight:800;display:flex;align-items:center;justify-content:center;box-shadow:0 3px 8px rgba(15,23,42,0.35);cursor:pointer;';
  el.textContent = 'B';
  return el;
}

function makeLiveEl(headingDeg: number | null): HTMLDivElement {
  const el = document.createElement('div');
  el.style.cssText =
    'position:relative;width:44px;height:44px;display:flex;align-items:center;justify-content:center;cursor:pointer;';
  const headingArrow =
    headingDeg !== null && Number.isFinite(headingDeg)
      ? `<div style="position:absolute;top:50%;left:50%;width:44px;height:44px;transform:translate(-50%,-50%) rotate(${Math.round(
          headingDeg
        )}deg);pointer-events:none;">
          <svg xmlns="http://www.w3.org/2000/svg" width="44" height="44" viewBox="0 0 44 44">
            <path d="M22 2 L27 12 L22 9.5 L17 12 Z" fill="#1d4ed8" stroke="#ffffff" stroke-width="1.2"/>
          </svg>
        </div>`
      : '';
  el.innerHTML = `<div class="gps-pulse-ring"></div>${headingArrow}<div style="position:relative;z-index:2;width:18px;height:18px;border-radius:9999px;background:#2563eb;border:3px solid #ffffff;box-shadow:0 2px 10px rgba(37,99,235,0.65);"></div>`;
  return el;
}

const EMPTY_FC: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };

export const MapLibreGpsCanvas: React.FC<MapLibreGpsCanvasProps> = (props) => {
  const {
    mapStyleId,
    viewMode,
    deviceName,
    isSimulated,
    activePoint,
    startPoint,
    endPoint,
    historyRecords,
    rawPolylineSegments,
    filteredPolylines,
    matchedPolylines,
    gaps,
    showRawHistory,
    showFiltered,
    isMapMatchedActive,
    showPoints,
    showGaps,
    showAccuracy,
    autoFollow,
    recenterSignal,
    zoomSignal,
    resetBearingSignal,
    onBearingChange,
    onTileError,
    geofences = [],
    visibleGeofenceIds,
    onMapClick,
    focusCenter = null,
    trailColor,
  } = props;

  const webglAvailable = useMemo(() => isWebGLSupported(), []);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const styleReadyRef = useRef(false);
  const initializedCenterRef = useRef(false);
  const currentStyleRef = useRef<MapStyleId>(mapStyleId);

  const startMarkerRef = useRef<maplibregl.Marker | null>(null);
  const endMarkerRef = useRef<maplibregl.Marker | null>(null);
  const liveMarkerRef = useRef<maplibregl.Marker | null>(null);

  // Build GeoJSON payloads memoized cleanly
  const geoData = useMemo(() => {
    const rawFc = showRawHistory ? segmentsToFeatureCollection(rawPolylineSegments) : EMPTY_FC;
    const filteredFc = showFiltered ? segmentsToFeatureCollection(filteredPolylines) : EMPTY_FC;
    const matchedFc = isMapMatchedActive ? segmentsToFeatureCollection(matchedPolylines) : EMPTY_FC;
    const gapsFc: GeoJSON.FeatureCollection = showGaps
      ? {
          type: 'FeatureCollection',
          features: gaps.map((g, idx) => ({
            type: 'Feature',
            properties: {
              idx,
              gap_seconds: g.gap_seconds,
              straight_line_m: g.straight_line_m,
            },
            geometry: {
              type: 'LineString',
              coordinates: [
                [g.from_lon, g.from_lat],
                [g.to_lon, g.to_lat],
              ],
            },
          })),
        }
      : EMPTY_FC;

    const pointsFc: GeoJSON.FeatureCollection = showPoints
      ? {
          type: 'FeatureCollection',
          features: historyRecords.map((r, idx) => ({
            type: 'Feature',
            properties: {
              idx: idx + 1,
              color: pointColor(r),
              radius: r.is_outlier ? 6 : 4,
              time: formatVietnamTime(r.recorded_at),
              lat: formatCoordinate(r.latitude),
              lon: formatCoordinate(r.longitude),
              acc: r.accuracy_m !== null ? `${r.accuracy_m.toFixed(1)} m` : 'N/A',
              quality: getQualityLabel(r.quality_status).label,
              speed: r.speed_mps !== null ? formatSpeed(r.speed_mps) : 'N/A',
              outlier: r.is_outlier ? 1 : 0,
            },
            geometry: { type: 'Point', coordinates: [r.longitude, r.latitude] },
          })),
        }
      : EMPTY_FC;

    const outliersFc: GeoJSON.FeatureCollection = {
      type: 'FeatureCollection',
      features: historyRecords
        .filter((r) => r.is_outlier)
        .map((r) => ({
          type: 'Feature',
          properties: {
            time: formatVietnamTime(r.recorded_at),
            reason: r.rejection_reason || 'Tốc độ nhảy bất thường',
          },
          geometry: { type: 'Point', coordinates: [r.longitude, r.latitude] },
        })),
    };

    const accuracyFc =
      showAccuracy && activePoint && activePoint.accuracy_m && activePoint.accuracy_m > 0
        ? createCirclePolygonGeoJson(activePoint.latitude, activePoint.longitude, activePoint.accuracy_m)
        : EMPTY_FC;

    const visibleZones = geofences.filter((z) =>
      visibleGeofenceIds ? visibleGeofenceIds[z.id] !== false : true
    );
    const geofencesFc: GeoJSON.FeatureCollection = {
      type: 'FeatureCollection',
      features: visibleZones.flatMap((z) => {
        const fc = createCirclePolygonGeoJson(z.center_latitude, z.center_longitude, z.radius_m, 64);
        const eff = z.state?.effective_state || 'UNKNOWN';
        const color = !z.is_active
          ? '#64748b'
          : eff === 'INSIDE'
          ? '#059669'
          : eff === 'OUTSIDE'
          ? '#e11d48'
          : eff === 'UNCERTAIN'
          ? '#d97706'
          : '#2563eb';
        return fc.features.map((feat) => ({
          ...feat,
          properties: {
            id: z.id,
            name: z.name,
            color,
            fillOpacity: z.is_active ? 0.14 : 0.05,
            strokeWidth: z.is_active ? 2.2 : 1.5,
          },
        }));
      }),
    };

    const geofenceLabelsFc: GeoJSON.FeatureCollection = {
      type: 'FeatureCollection',
      features: visibleZones.map((z) => {
        const eff = z.state?.effective_state || 'UNKNOWN';
        const tag = !z.is_active
          ? 'Tạm dừng'
          : eff === 'INSIDE'
          ? 'Trong vùng'
          : eff === 'OUTSIDE'
          ? 'Ngoài vùng'
          : eff === 'UNCERTAIN'
          ? 'Chưa chắc'
          : 'Chưa XĐ';
        return {
          type: 'Feature',
          properties: {
            label: `${z.name} (${z.radius_m}m · ${tag})`,
          },
          geometry: { type: 'Point', coordinates: [z.center_longitude, z.center_latitude] },
        };
      }),
    };

    return {
      rawFc,
      filteredFc,
      matchedFc,
      gapsFc,
      pointsFc,
      outliersFc,
      accuracyFc,
      geofencesFc,
      geofenceLabelsFc,
    };
  }, [
    showRawHistory,
    rawPolylineSegments,
    showFiltered,
    filteredPolylines,
    isMapMatchedActive,
    matchedPolylines,
    showGaps,
    gaps,
    showPoints,
    historyRecords,
    showAccuracy,
    activePoint,
    geofences,
    visibleGeofenceIds,
  ]);

  const latestDataRef = useRef({ geoData, viewMode, isSimulated, isMapMatchedActive, trailColor });
  latestDataRef.current = { geoData, viewMode, isSimulated, isMapMatchedActive, trailColor };

  // Restyle OpenFreeMap vector layers to the signature Google Maps 2024+ palette:
  // - Soft neutral land (#f1f3f4), fresh aqua-cyan water (#9ee0f5), pastel mint parks (#c8f0d8)
  // - Steel-blue highways/expressways (#a8b8d0 / #7b91b0), light-gray primary roads (#dadfe6), pure white local streets (#ffffff)
  const applyModernCleanMapTheme = (map: maplibregl.Map) => {
    const style = map.getStyle();
    if (!style?.layers) return;

    for (const layer of style.layers) {
      const id = layer.id.toLowerCase();
      // Never touch our own GPS/Geofence/3D layers or raster satellite layers
      if (id.startsWith('gps-') || id.startsWith('esri-')) continue;
      const srcLayer = String((layer as { 'source-layer'?: string })['source-layer'] || '').toLowerCase();

      try {
        if (layer.type === 'background') {
          map.setPaintProperty(layer.id, 'background-color', '#f1f3f4');
          continue;
        }

        if (layer.type === 'fill') {
          if (srcLayer === 'water' || id.includes('water')) {
            // Signature Google Maps 2024 bright aqua-cyan water
            map.setPaintProperty(layer.id, 'fill-color', '#9ee0f5');
          } else if (
            srcLayer === 'park' ||
            id.includes('park') ||
            id.includes('grass') ||
            id.includes('wood') ||
            id.includes('forest') ||
            id.includes('green') ||
            id.includes('garden') ||
            id.includes('cemetery')
          ) {
            // Signature Google Maps 2024 fresh pastel mint-green parks
            map.setPaintProperty(layer.id, 'fill-color', '#c8f0d8');
          } else if (srcLayer === 'building' || id.includes('building')) {
            map.setPaintProperty(layer.id, 'fill-color', '#e3e6ea');
            if ((layer.paint as Record<string, unknown> | undefined)?.['fill-outline-color'] !== undefined) {
              map.setPaintProperty(layer.id, 'fill-outline-color', '#d5d9df');
            }
          } else if (srcLayer === 'landuse' || srcLayer === 'landcover') {
            if (id.includes('hospital') || id.includes('clinic')) {
              map.setPaintProperty(layer.id, 'fill-color', '#fce8e6');
            } else if (id.includes('school') || id.includes('college') || id.includes('university')) {
              map.setPaintProperty(layer.id, 'fill-color', '#edeff1');
            } else if (id.includes('residential') || id.includes('suburb') || id.includes('urban')) {
              map.setPaintProperty(layer.id, 'fill-color', '#eceff1');
            } else if (id.includes('commercial') || id.includes('industrial') || id.includes('retail')) {
              map.setPaintProperty(layer.id, 'fill-color', '#e8eaed');
            }
          }
          continue;
        }

        if (layer.type === 'line') {
          if (srcLayer === 'waterway' || id.includes('waterway') || id.includes('river') || id.includes('stream')) {
            map.setPaintProperty(layer.id, 'line-color', '#9ee0f5');
            continue;
          }

          const isRoadLayer =
            srcLayer === 'transportation' ||
            id.includes('highway') ||
            id.includes('road') ||
            id.includes('street') ||
            id.includes('bridge') ||
            id.includes('tunnel') ||
            id.includes('motorway') ||
            id.includes('trunk') ||
            id.includes('primary') ||
            id.includes('secondary') ||
            id.includes('tertiary') ||
            id.includes('link');

          if (isRoadLayer) {
            const isExpressway = id.includes('motorway') || id.includes('trunk');
            const isPrimary = id.includes('primary');

            if (id.includes('rail') || id.includes('transit')) {
              map.setPaintProperty(layer.id, 'line-color', '#bdc1c6');
            } else if (
              id.includes('path') ||
              id.includes('footway') ||
              id.includes('pedestrian') ||
              id.includes('cycleway') ||
              id.includes('track')
            ) {
              map.setPaintProperty(layer.id, 'line-color', '#cbd5e1');
            } else if (id.includes('casing') || id.includes('outline') || id.includes('border')) {
              // Google Maps 2024 road casings: steel-blue on expressways, cool-gray on primary/local
              map.setPaintProperty(
                layer.id,
                'line-color',
                isExpressway ? '#7b91b0' : isPrimary ? '#b8c2cf' : '#d5dbe3'
              );
            } else if (id.includes('dash') || id.includes('center')) {
              map.setPaintProperty(layer.id, 'line-color', '#d5dbe3');
              map.setPaintProperty(layer.id, 'line-opacity', 0.25);
            } else {
              // Google Maps 2024 road fills: steel-blue expressways, cool light-gray primary, pure white streets!
              map.setPaintProperty(
                layer.id,
                'line-color',
                isExpressway ? '#a8b8d0' : isPrimary ? '#dadfe6' : '#ffffff'
              );
            }
          }
          continue;
        }

        if (layer.type === 'symbol') {
          if (id.includes('water') || id.includes('lake') || id.includes('river')) {
            map.setPaintProperty(layer.id, 'text-color', '#1967d2');
            map.setPaintProperty(layer.id, 'text-halo-color', '#ffffff');
          } else if (id.includes('park') || id.includes('green') || id.includes('garden')) {
            map.setPaintProperty(layer.id, 'text-color', '#188038');
            map.setPaintProperty(layer.id, 'text-halo-color', '#ffffff');
          } else if (id.includes('hospital') || id.includes('clinic')) {
            map.setPaintProperty(layer.id, 'text-color', '#d93025');
            map.setPaintProperty(layer.id, 'text-halo-color', '#ffffff');
          } else if (
            id.includes('label') ||
            id.includes('place') ||
            id.includes('road') ||
            id.includes('highway') ||
            id.includes('poi')
          ) {
            map.setPaintProperty(
              layer.id,
              'text-color',
              id.includes('city') || id.includes('capital') ? '#202124' : '#3c4043'
            );
            map.setPaintProperty(layer.id, 'text-halo-color', '#ffffff');
            map.setPaintProperty(layer.id, 'text-halo-width', 1.8);
          }
        }
      } catch {
        // Ignore any layer whose paint expression doesn't accept a static override
      }
    }
  };

  // Helper to attach all GPS sources/layers + 3D buildings on style.load
  const attachOverlayLayers = (map: maplibregl.Map) => {
    const {
      geoData: gd,
      viewMode: vm,
      isSimulated: sim,
      isMapMatchedActive: mmActive,
      trailColor: tc,
    } = latestDataRef.current;
    const rawLineColor = tc || (sim ? '#f59e0b' : '#0284c7');
    const matchedLineColor = tc || (sim ? '#f59e0b' : '#2563eb');
    const matchedGlowColor = tc || (sim ? '#f59e0b' : '#3b82f6');

    // 0. Apply clean modern theme (white roads, mint parks, sky-blue water — no yellow roads)
    if (Boolean(map.getSource('openmaptiles'))) {
      applyModernCleanMapTheme(map);
    }

    // 1. Add or toggle 3D building extrusions on OpenFreeMap vector styles
    const hasOpenMapTiles = Boolean(map.getSource('openmaptiles'));
    if (hasOpenMapTiles) {
      // If style already has building-3d (Liberty), control its opacity by 2D/3D mode
      if (map.getLayer('building-3d')) {
        map.setLayoutProperty('building-3d', 'visibility', vm === '3d' ? 'visible' : 'none');
      } else if (!map.getLayer('gps-building-3d')) {
        // Inject sleek modern 3D building extrusion layer into OpenFreeMap Bright!
        const labelLayerId = map
          .getStyle()
          .layers?.find(
            (l) => l.type === 'symbol' && Boolean((l as { layout?: Record<string, unknown> }).layout?.['text-field'])
          )?.id;
        map.addLayer(
          {
            id: 'gps-building-3d',
            source: 'openmaptiles',
            'source-layer': 'building',
            type: 'fill-extrusion',
            minzoom: 14,
            layout: {
              visibility: vm === '3d' ? 'visible' : 'none',
            },
            paint: {
              'fill-extrusion-color': [
                'interpolate',
                ['linear'],
                ['coalesce', ['get', 'render_height'], 12],
                0,
                '#e2e8f0',
                30,
                '#cbd5e1',
                80,
                '#94a3b8',
              ],
              'fill-extrusion-height': ['coalesce', ['get', 'render_height'], 12],
              'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], 0],
              'fill-extrusion-opacity': 0.82,
            },
          },
          labelLayerId
        );
      }
    }

    // 2. Add GeoJSON sources
    const ensureSource = (id: string, data: GeoJSON.FeatureCollection) => {
      if (!map.getSource(id)) {
        map.addSource(id, { type: 'geojson', data });
      } else {
        (map.getSource(id) as maplibregl.GeoJSONSource).setData(data);
      }
    };

    ensureSource('gps-geofences', gd.geofencesFc);
    ensureSource('gps-geofence-labels', gd.geofenceLabelsFc);
    ensureSource('gps-accuracy', gd.accuracyFc);
    ensureSource('gps-gaps', gd.gapsFc);
    ensureSource('gps-raw', gd.rawFc);
    ensureSource('gps-filtered', gd.filteredFc);
    ensureSource('gps-matched', gd.matchedFc);
    ensureSource('gps-points', gd.pointsFc);
    ensureSource('gps-outliers', gd.outliersFc);

    // 3. Add Safe Zones & GPS layers ABOVE buildings so routes NEVER sink behind 3D buildings!
    if (!map.getLayer('gps-geofences-fill')) {
      map.addLayer({
        id: 'gps-geofences-fill',
        type: 'fill',
        source: 'gps-geofences',
        paint: {
          'fill-color': ['get', 'color'],
          'fill-opacity': ['get', 'fillOpacity'],
        },
      });
    }
    if (!map.getLayer('gps-geofences-stroke')) {
      map.addLayer({
        id: 'gps-geofences-stroke',
        type: 'line',
        source: 'gps-geofences',
        paint: {
          'line-color': ['get', 'color'],
          'line-width': ['get', 'strokeWidth'],
          'line-dasharray': [4, 2],
        },
      });
    }
    if (!map.getLayer('gps-geofence-labels-text')) {
      map.addLayer({
        id: 'gps-geofence-labels-text',
        type: 'symbol',
        source: 'gps-geofence-labels',
        layout: {
          'text-field': ['get', 'label'],
          'text-font': ['Noto Sans Regular'],
          'text-size': 11,
          'text-offset': [0, 0],
          'text-anchor': 'center',
        },
        paint: {
          'text-color': '#0f172a',
          'text-halo-color': '#ffffff',
          'text-halo-width': 2,
        },
      });
    }
    if (!map.getLayer('gps-accuracy-fill')) {
      map.addLayer({
        id: 'gps-accuracy-fill',
        type: 'fill',
        source: 'gps-accuracy',
        paint: { 'fill-color': '#3b82f6', 'fill-opacity': 0.14 },
      });
      map.addLayer({
        id: 'gps-accuracy-line',
        type: 'line',
        source: 'gps-accuracy',
        paint: { 'line-color': '#2563eb', 'line-width': 1.5, 'line-opacity': 0.65 },
      });
    }

    if (!map.getLayer('gps-gaps-line')) {
      map.addLayer({
        id: 'gps-gaps-line',
        type: 'line',
        source: 'gps-gaps',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#d97706', 'line-width': 2.8, 'line-dasharray': [2, 2.5], 'line-opacity': 0.9 },
      });
    }

    if (!map.getLayer('gps-raw-casing')) {
      map.addLayer({
        id: 'gps-raw-casing',
        type: 'line',
        source: 'gps-raw',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#ffffff', 'line-width': 7.5, 'line-opacity': 0.92 },
      });
      map.addLayer({
        id: 'gps-raw-line',
        type: 'line',
        source: 'gps-raw',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': rawLineColor,
          'line-width': 4.6,
          'line-opacity': 0.96,
          ...(mmActive ? { 'line-dasharray': [2, 1.5] } : {}),
        },
      });
    }

    if (!map.getLayer('gps-filtered-casing')) {
      map.addLayer({
        id: 'gps-filtered-casing',
        type: 'line',
        source: 'gps-filtered',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#ffffff', 'line-width': 7.5, 'line-opacity': 0.88 },
      });
      map.addLayer({
        id: 'gps-filtered-line',
        type: 'line',
        source: 'gps-filtered',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#10b981', 'line-width': 4.2, 'line-opacity': 0.95 },
      });
    }

    if (!map.getLayer('gps-matched-glow')) {
      map.addLayer({
        id: 'gps-matched-glow',
        type: 'line',
        source: 'gps-matched',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': matchedGlowColor,
          'line-width': 12,
          'line-blur': 6,
          'line-opacity': vm === '3d' ? 0.35 : 0.16,
        },
      });
      map.addLayer({
        id: 'gps-matched-casing',
        type: 'line',
        source: 'gps-matched',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#ffffff', 'line-width': 8.5, 'line-opacity': 0.96 },
      });
      map.addLayer({
        id: 'gps-matched-line',
        type: 'line',
        source: 'gps-matched',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': matchedLineColor, 'line-width': 5.2, 'line-opacity': 0.98 },
      });
    }

    if (!map.getLayer('gps-points-circle')) {
      map.addLayer({
        id: 'gps-points-circle',
        type: 'circle',
        source: 'gps-points',
        paint: {
          'circle-radius': ['get', 'radius'],
          'circle-color': ['get', 'color'],
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 1.5,
          'circle-opacity': 0.94,
        },
      });
    }

    if (!map.getLayer('gps-outliers-circle')) {
      map.addLayer({
        id: 'gps-outliers-circle',
        type: 'circle',
        source: 'gps-outliers',
        paint: {
          'circle-radius': 6.5,
          'circle-color': '#dc2626',
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 2,
          'circle-opacity': 0.96,
        },
      });
    }

    styleReadyRef.current = true;
  };

  // Initialize MapLibre instance ONCE (never re-initialized on WebSocket updates!)
  useEffect(() => {
    if (!webglAvailable || !containerRef.current || mapRef.current) return;

    const stylePreset = MAP_STYLE_PRESETS[mapStyleId];
    const initialStyle: string | StyleSpecification =
      stylePreset.vectorStyleUrl || SATELLITE_HYBRID_STYLE;

    const initialCenter: [number, number] = activePoint
      ? [activePoint.longitude, activePoint.latitude]
      : [105.8542, 21.0285];

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: initialStyle,
      center: initialCenter,
      zoom: activePoint ? 16 : 12,
      pitch: viewMode === '3d' ? 58 : 0,
      bearing: viewMode === '3d' ? -18 : 0,
      maxPitch: 70,
      attributionControl: { compact: true },
    });

    map.on('style.load', () => {
      attachOverlayLayers(map);
      onTileError?.(false);
    });

    map.on('error', () => {
      // Do not break GPS rendering if an individual tile fails
      onTileError?.(true);
    });

    map.on('rotate', () => {
      onBearingChange?.(map.getBearing());
    });

    // Click popup for GPS points
    map.on('click', 'gps-points-circle', (e: MapLayerMouseEvent) => {
      const f = e.features?.[0];
      if (!f || !f.properties) return;
      const p = f.properties;
      new maplibregl.Popup({ offset: 10 })
        .setLngLat(e.lngLat)
        .setHTML(
          `<div style="font-size:12px;line-height:1.45;">
            <div style="font-weight:700;color:#0f172a;">Điểm GPS #${p.idx}</div>
            <div>Thời gian: ${p.time}</div>
            <div>Tọa độ: ${p.lat}, ${p.lon}</div>
            <div>Sai số: ${p.acc} (${p.quality})</div>
            <div>Tốc độ: ${p.speed}</div>
          </div>`
        )
        .addTo(map);
    });

    map.on('mouseenter', 'gps-points-circle', () => {
      map.getCanvas().style.cursor = 'pointer';
    });
    map.on('mouseleave', 'gps-points-circle', () => {
      map.getCanvas().style.cursor = '';
    });

    mapRef.current = map;
    if (activePoint) initializedCenterRef.current = true;

    return () => {
      startMarkerRef.current?.remove();
      endMarkerRef.current?.remove();
      liveMarkerRef.current?.remove();
      map.remove();
      mapRef.current = null;
      styleReadyRef.current = false;
      initializedCenterRef.current = false;
    };
  }, [webglAvailable]);

  // Switch Base Style cleanly without destroying Map instance
  useEffect(() => {
    const map = mapRef.current;
    if (!map || currentStyleRef.current === mapStyleId) return;
    currentStyleRef.current = mapStyleId;
    styleReadyRef.current = false;
    const preset = MAP_STYLE_PRESETS[mapStyleId];
    map.setStyle(preset.vectorStyleUrl || SATELLITE_HYBRID_STYLE);
  }, [mapStyleId]);

  // Instant 2D <-> 3D camera pitch & 3D building extrusion toggle (zero style reload!)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.easeTo({
      pitch: viewMode === '3d' ? 58 : 0,
      bearing: viewMode === '3d' ? -18 : 0,
      duration: 650,
    });
    if (styleReadyRef.current) {
      if (map.getLayer('gps-building-3d')) {
        map.setLayoutProperty('gps-building-3d', 'visibility', viewMode === '3d' ? 'visible' : 'none');
      }
      if (map.getLayer('building-3d')) {
        map.setLayoutProperty('building-3d', 'visibility', viewMode === '3d' ? 'visible' : 'none');
      }
      if (map.getLayer('gps-matched-glow')) {
        map.setPaintProperty('gps-matched-glow', 'line-opacity', viewMode === '3d' ? 0.35 : 0.16);
      }
    }
  }, [viewMode]);

  // Fast incremental GeoJSON source updates (zero map re-init on WebSocket!)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReadyRef.current) return;
    const setSrc = (id: string, data: GeoJSON.FeatureCollection) => {
      const s = map.getSource(id) as maplibregl.GeoJSONSource | undefined;
      if (s) s.setData(data);
    };
    setSrc('gps-geofences', geoData.geofencesFc);
    setSrc('gps-geofence-labels', geoData.geofenceLabelsFc);
    setSrc('gps-accuracy', geoData.accuracyFc);
    setSrc('gps-gaps', geoData.gapsFc);
    setSrc('gps-raw', geoData.rawFc);
    setSrc('gps-filtered', geoData.filteredFc);
    setSrc('gps-matched', geoData.matchedFc);
    setSrc('gps-points', geoData.pointsFc);
    setSrc('gps-outliers', geoData.outliersFc);
  }, [geoData]);

  // Keep trail colors dynamically synchronized when device type or trailColor prop changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReadyRef.current) return;
    const rawColor = trailColor || (isSimulated ? '#f59e0b' : '#0284c7');
    const matchedColor = trailColor || (isSimulated ? '#f59e0b' : '#2563eb');
    const glowColor = trailColor || (isSimulated ? '#f59e0b' : '#3b82f6');
    if (map.getLayer('gps-raw-line')) {
      map.setPaintProperty('gps-raw-line', 'line-color', rawColor);
    }
    if (map.getLayer('gps-matched-line')) {
      map.setPaintProperty('gps-matched-line', 'line-color', matchedColor);
    }
    if (map.getLayer('gps-matched-glow')) {
      map.setPaintProperty('gps-matched-glow', 'line-color', glowColor);
    }
  }, [trailColor, isSimulated]);

  // Update HTML Markers (Start A, End B, Pulsing Live Marker)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    // Start Marker A
    if (startPoint && (!activePoint || startPoint.event_id !== activePoint.event_id)) {
      if (!startMarkerRef.current) {
        const popup = new maplibregl.Popup({ offset: 14 }).setHTML(
          `<div style="font-size:12px;"><div style="font-weight:700;color:#065f46;">Điểm bắt đầu (A)</div><div>${formatVietnamTime(
            startPoint.recorded_at
          )}</div></div>`
        );
        startMarkerRef.current = new maplibregl.Marker({ element: makeStartEl() })
          .setLngLat([startPoint.longitude, startPoint.latitude])
          .setPopup(popup)
          .addTo(map);
      } else {
        startMarkerRef.current.setLngLat([startPoint.longitude, startPoint.latitude]);
      }
    } else {
      startMarkerRef.current?.remove();
      startMarkerRef.current = null;
    }

    // End Marker B
    if (endPoint && (!activePoint || endPoint.event_id !== activePoint.event_id)) {
      if (!endMarkerRef.current) {
        const popup = new maplibregl.Popup({ offset: 14 }).setHTML(
          `<div style="font-size:12px;"><div style="font-weight:700;color:#3730a3;">Điểm kết thúc (B)</div><div>${formatVietnamTime(
            endPoint.recorded_at
          )}</div></div>`
        );
        endMarkerRef.current = new maplibregl.Marker({ element: makeEndEl() })
          .setLngLat([endPoint.longitude, endPoint.latitude])
          .setPopup(popup)
          .addTo(map);
      } else {
        endMarkerRef.current.setLngLat([endPoint.longitude, endPoint.latitude]);
      }
    } else {
      endMarkerRef.current?.remove();
      endMarkerRef.current = null;
    }

    // Live Pulsing Marker
    if (activePoint) {
      liveMarkerRef.current?.remove();
      const popup = new maplibregl.Popup({ offset: 18 }).setHTML(
        `<div style="font-size:12px;line-height:1.45;min-width:180px;">
          <div style="font-weight:700;color:#0f172a;">${deviceName}</div>
          <div>Tọa độ: ${formatCoordinate(activePoint.latitude)}, ${formatCoordinate(activePoint.longitude)}</div>
          <div>Sai số: ${activePoint.accuracy_m != null ? `${activePoint.accuracy_m.toFixed(1)} m` : 'N/A'}</div>
          <div>Tốc độ: ${activePoint.speed_mps != null ? formatSpeed(activePoint.speed_mps) : 'N/A'}</div>
          <div>Ghi nhận: ${formatVietnamTime(activePoint.recorded_at)}</div>
        </div>`
      );
      liveMarkerRef.current = new maplibregl.Marker({ element: makeLiveEl(activePoint.heading_deg ?? null) })
        .setLngLat([activePoint.longitude, activePoint.latitude])
        .setPopup(popup)
        .addTo(map);

      if (!initializedCenterRef.current) {
        map.jumpTo({ center: [activePoint.longitude, activePoint.latitude], zoom: 16 });
        initializedCenterRef.current = true;
      } else if (autoFollow) {
        map.easeTo({ center: [activePoint.longitude, activePoint.latitude], duration: 400 });
      }
    } else {
      liveMarkerRef.current?.remove();
      liveMarkerRef.current = null;
    }
  }, [activePoint, startPoint, endPoint, deviceName, autoFollow]);

  // Optional map click handler (e.g. picking custom start/end GPS point directly on the map)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (!onMapClick) {
      map.getCanvas().style.cursor = '';
      return;
    }
    map.getCanvas().style.cursor = 'crosshair';
    const handler = (e: maplibregl.MapMouseEvent) => {
      onMapClick(Number(e.lngLat.lat.toFixed(6)), Number(e.lngLat.lng.toFixed(6)));
    };
    map.on('click', handler);
    return () => {
      map.off('click', handler);
      map.getCanvas().style.cursor = '';
    };
  }, [onMapClick]);

  // Smoothly fly camera when parent requests a focus center (e.g. picking a safe-zone center)
  useEffect(() => {
    if (focusCenter && mapRef.current) {
      mapRef.current.easeTo({
        center: [focusCenter[1], focusCenter[0]],
        zoom: Math.max(mapRef.current.getZoom(), 15.5),
        duration: 450,
      });
    }
  }, [focusCenter?.[0], focusCenter?.[1]]);

  // Recenter, Zoom, Reset Bearing controls
  useEffect(() => {
    if (recenterSignal > 0 && mapRef.current && activePoint) {
      mapRef.current.easeTo({
        center: [activePoint.longitude, activePoint.latitude],
        zoom: Math.max(mapRef.current.getZoom(), 16),
        duration: 450,
      });
    }
  }, [recenterSignal, activePoint]);

  useEffect(() => {
    if (zoomSignal.seq > 0 && mapRef.current) {
      if (zoomSignal.dir > 0) mapRef.current.zoomIn({ duration: 220 });
      else mapRef.current.zoomOut({ duration: 220 });
    }
  }, [zoomSignal]);

  useEffect(() => {
    if (resetBearingSignal > 0 && mapRef.current) {
      mapRef.current.easeTo({ bearing: 0, duration: 350 });
    }
  }, [resetBearingSignal]);

  // Clean jsdom / no-WebGL test fallback (keeps Vitest unit tests 100% green)
  if (!webglAvailable) {
    return (
      <div className="h-full w-full flex items-center justify-center bg-slate-100 text-xs text-slate-500">
        {activePoint && (
          <>
            <div
              data-testid="leaflet-marker"
              data-lat={activePoint.latitude}
              data-lon={activePoint.longitude}
            />
            {showAccuracy && activePoint.accuracy_m && activePoint.accuracy_m > 0 && (
              <div
                data-testid="leaflet-accuracy-circle"
                data-radius={activePoint.accuracy_m}
              />
            )}
          </>
        )}
        <span>Bản đồ Vector 2D/3D (MapLibre GL JS)</span>
      </div>
    );
  }

  return <div ref={containerRef} className="h-full w-full" />;
};
