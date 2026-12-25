import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Box,
  ChevronDown,
  ChevronUp,
  Compass,
  Crosshair,
  Layers,
  Map as MapIcon,
  Minus,
  Navigation,
  Plus,
  X,
} from 'lucide-react';
import { GeofenceZone, HistoryGapItem, LocationRecord } from '../types/gps';
import {
  formatCoordinate,
  formatDistance,
  formatSpeed,
  formatVietnamTime,
  getConnectionLabel,
} from '../utils/format';
import {
  getSavedMapStyleId,
  getSavedMapViewMode,
  MAP_STYLE_LIST,
  MapStyleId,
  MapViewMode,
  saveMapStyleId,
  saveMapViewMode,
} from '../utils/mapConfig';
import { MapLibreGpsCanvas } from './MapLibreGpsCanvas';

function formatHeadingText(headingDeg: number | null | undefined): string {
  if (headingDeg === null || headingDeg === undefined || !Number.isFinite(headingDeg)) {
    return 'N/A';
  }
  const dirs = ['B', 'ĐB', 'Đ', 'ĐN', 'N', 'TN', 'T', 'TB'];
  const idx = Math.round((((headingDeg % 360) + 360) % 360) / 45) % 8;
  return `${Math.round(headingDeg)}° (${dirs[idx]})`;
}

export interface GpsMapProps {
  deviceName?: string;
  isSimulated?: boolean;
  connectionStatus?: string;
  estimatedDistanceM?: number | null;
  latestLocation: LocationRecord | null;
  historyRecords?: LocationRecord[];
  segments?: string[][];
  gaps?: HistoryGapItem[];
  filteredPolylines?: [number, number][][];
  matchedPolylines?: [number, number][][];
  matchedConfidence?: number | null;
  matchedDistanceM?: number | null;
  matchedStatus?: string | null;
  showMapMatched?: boolean;
  onToggleMapMatched?: () => void;
  mapMatchingLoading?: boolean;
  heightClass?: string;
  showControls?: boolean;
  geofences?: GeofenceZone[];
  visibleGeofenceIds?: Record<string, boolean>;
  onMapClick?: (lat: number, lon: number) => void;
  focusCenter?: [number, number] | null;
  trailColor?: string;
}

export const GpsMap: React.FC<GpsMapProps> = ({
  deviceName = 'Thiết bị',
  isSimulated = false,
  connectionStatus = 'UNKNOWN',
  estimatedDistanceM = null,
  latestLocation,
  historyRecords = [],
  segments,
  gaps = [],
  filteredPolylines = [],
  matchedPolylines = [],
  matchedConfidence = null,
  matchedDistanceM = null,
  showMapMatched = false,
  onToggleMapMatched,
  mapMatchingLoading = false,
  heightClass = 'h-[560px]',
  showControls = true,
  geofences = [],
  visibleGeofenceIds,
  onMapClick,
  focusCenter = null,
  trailColor,
}) => {
  const [mapStyleId, setMapStyleId] = useState<MapStyleId>(() => getSavedMapStyleId());
  const [viewMode, setViewMode] = useState<MapViewMode>(() => getSavedMapViewMode());

  const [autoFollow, setAutoFollow] = useState(true);
  const [showAccuracy, setShowAccuracy] = useState(true);
  const [showRawHistory, setShowRawHistory] = useState(true);
  const [showFiltered, setShowFiltered] = useState(filteredPolylines.length > 0);
  const [showGaps, setShowGaps] = useState(true);
  const [showPoints, setShowPoints] = useState(false);

  useEffect(() => {
    setShowFiltered(filteredPolylines.length > 0);
  }, [filteredPolylines.length]);

  const [layerPopoverOpen, setLayerPopoverOpen] = useState(false);
  const [telemetryExpanded, setTelemetryExpanded] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 640 : true
  );
  const [recenterSignal, setRecenterSignal] = useState(0);
  const [zoomSignal, setZoomSignal] = useState<{ dir: 1 | -1; seq: number }>({ dir: 1, seq: 0 });
  const [resetBearingSignal, setResetBearingSignal] = useState(0);
  const [cameraBearing, setCameraBearing] = useState(0);
  const [tileError, setTileError] = useState(false);

  const isMapMatchedActive = showMapMatched && matchedPolylines.length > 0;

  useEffect(() => {
    if (isMapMatchedActive) {
      setShowRawHistory(false);
      setShowGaps(false);
    } else {
      setShowRawHistory(true);
      setShowGaps(true);
    }
  }, [isMapMatchedActive]);

  const handleSelectStyle = (id: MapStyleId) => {
    setMapStyleId(id);
    saveMapStyleId(id);
    setTileError(false);
  };

  const handleSelectViewMode = (mode: MapViewMode) => {
    setViewMode(mode);
    saveMapViewMode(mode);
  };

  const rawPolylineSegments = useMemo(() => {
    if (!historyRecords.length) return [];
    if (segments && segments.length > 0) {
      const byId = new Map(historyRecords.map((r) => [r.event_id, r]));
      return segments
        .map((ids) =>
          ids
            .map((id) => byId.get(id))
            .filter((r): r is LocationRecord => Boolean(r))
            .map((r) => [r.latitude, r.longitude] as [number, number])
        )
        .filter((pts) => pts.length >= 2);
    }
    if (historyRecords.length < 2) return [];
    return [historyRecords.map((r) => [r.latitude, r.longitude] as [number, number])];
  }, [historyRecords, segments]);

  const startPoint = historyRecords.length > 0 ? historyRecords[0] : null;
  const endPoint = historyRecords.length > 1 ? historyRecords[historyRecords.length - 1] : null;
  const activePoint = latestLocation || endPoint || startPoint;

  const activeLayerCount = [
    isMapMatchedActive,
    showFiltered && filteredPolylines.length > 0,
    showRawHistory,
    showPoints,
    showGaps && gaps.length > 0,
    showAccuracy,
  ].filter(Boolean).length;

  const connBadge = getConnectionLabel(connectionStatus);
  const displayDistanceM = isMapMatchedActive && matchedDistanceM != null ? matchedDistanceM : estimatedDistanceM;

  return (
    <div className="relative rounded-2xl border border-slate-200/90 overflow-hidden bg-slate-100 shadow-sm">
      {/* Top-Left Minimal Mode & Source Badges */}
      <div className="absolute top-3 left-3 z-[400] flex flex-wrap items-center gap-1.5 pointer-events-none max-w-[60%]">
        {activePoint && (
          <span
            className={`px-2.5 py-1 rounded-full text-[11px] font-semibold shadow-sm border backdrop-blur-md ${
              isSimulated || activePoint.is_simulated
                ? 'bg-amber-50/95 text-amber-900 border-amber-300'
                : 'bg-teal-600/95 text-white border-teal-700/80'
            }`}
          >
            {isSimulated || activePoint.is_simulated ? 'Dữ liệu Mô phỏng (Simulated)' : 'Dữ liệu Thật (Real)'}
          </span>
        )}
        {isMapMatchedActive && (
          <span className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-blue-600/95 text-white border border-blue-700/80 shadow-sm backdrop-blur-md">
            Bám đường OSM
            {matchedConfidence != null ? ` · ${Math.round(matchedConfidence * 100)}%` : ''}
          </span>
        )}
        {!activePoint && (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-medium bg-white/95 text-slate-700 border border-slate-300 shadow-sm">
            Chưa có tọa độ GPS nào từ thiết bị
          </span>
        )}
      </div>

      {/* Top-Right Prominent 2D / 3D Switcher + Sleek Primary Control Dock */}
      {showControls && (
        <div className="absolute top-3 right-3 z-[450] flex flex-col items-end gap-2">
          {/* Crisp 2D / 3D Segmented Toggle */}
          <div
            role="group"
            aria-label="Chuyển chế độ 2D và 3D"
            className="inline-flex items-center p-0.5 rounded-xl bg-white/95 backdrop-blur-md border border-slate-200/90 shadow-lg"
          >
            <button
              type="button"
              onClick={() => handleSelectViewMode('2d')}
              aria-pressed={viewMode === '2d'}
              className={`flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-bold transition ${
                viewMode === '2d'
                  ? 'bg-slate-900 text-white shadow-sm'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <MapIcon className="h-3.5 w-3.5" />
              <span>2D</span>
            </button>
            <button
              type="button"
              onClick={() => handleSelectViewMode('3d')}
              aria-pressed={viewMode === '3d'}
              className={`flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-bold transition ${
                viewMode === '3d'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <Box className="h-3.5 w-3.5" />
              <span>3D</span>
            </button>
          </div>

          {/* Compact Vertical Primary Control Dock */}
          <div className="flex flex-col bg-white/95 backdrop-blur-md rounded-xl border border-slate-200/90 shadow-lg overflow-hidden divide-y divide-slate-100">
            <button
              type="button"
              onClick={() => setZoomSignal((s) => ({ dir: 1, seq: s.seq + 1 }))}
              title="Phóng to"
              aria-label="Phóng to"
              className="w-9 h-9 flex items-center justify-center text-slate-700 hover:bg-slate-100 hover:text-slate-950 transition"
            >
              <Plus className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setZoomSignal((s) => ({ dir: -1, seq: s.seq + 1 }))}
              title="Thu nhỏ"
              aria-label="Thu nhỏ"
              className="w-9 h-9 flex items-center justify-center text-slate-700 hover:bg-slate-100 hover:text-slate-950 transition"
            >
              <Minus className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setRecenterSignal((s) => s + 1)}
              disabled={!activePoint}
              title="Về vị trí thiết bị"
              aria-label="Về vị trí thiết bị"
              className="w-9 h-9 flex items-center justify-center text-blue-600 hover:bg-blue-50 transition disabled:opacity-40"
            >
              <Crosshair className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setAutoFollow((v) => !v)}
              title={autoFollow ? 'Đang tự động bám theo thiết bị (nhấn để tắt)' : 'Bật tự động bám theo thiết bị'}
              aria-label="Tự động bám theo"
              className={`w-9 h-9 flex items-center justify-center transition ${
                autoFollow ? 'bg-blue-600 text-white hover:bg-blue-700' : 'text-slate-700 hover:bg-slate-100'
              }`}
            >
              <Navigation className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setResetBearingSignal((s) => s + 1)}
              title={`La bàn (nhấn để xoay về hướng Bắc) | Hướng thiết bị: ${formatHeadingText(activePoint?.heading_deg)}`}
              aria-label="La bàn"
              className="w-9 h-9 flex items-center justify-center text-slate-600 hover:bg-slate-100 transition"
            >
              <Compass
                className="h-4 w-4 transition-transform duration-200"
                style={{
                  transform: `rotate(${Math.round(-cameraBearing)}deg)`,
                  color: Math.abs(cameraBearing) > 2 ? '#2563eb' : undefined,
                }}
              />
            </button>
          </div>

          {/* Layers & Style Popover Trigger */}
          <button
            type="button"
            onClick={() => setLayerPopoverOpen((v) => !v)}
            title="Chế độ bản đồ & Lớp dữ liệu GPS"
            aria-label="Mở lớp bản đồ"
            className={`relative h-9 px-2.5 flex items-center gap-1.5 rounded-xl border shadow-lg backdrop-blur-md text-xs font-semibold transition ${
              layerPopoverOpen
                ? 'bg-slate-900 text-white border-slate-900'
                : 'bg-white/95 text-slate-700 border-slate-200/90 hover:bg-slate-50'
            }`}
          >
            <Layers className="h-4 w-4" />
            <span className="hidden sm:inline">Lớp bản đồ</span>
            <span
              className={`px-1.5 py-0.5 rounded-full text-[10px] font-bold ${
                layerPopoverOpen ? 'bg-blue-500 text-white' : 'bg-blue-100 text-blue-700'
              }`}
            >
              {activeLayerCount}
            </span>
          </button>

          {/* Floating Layers & Style Popover */}
          {layerPopoverOpen && (
            <div className="w-72 max-w-[calc(100vw-2rem)] bg-white/95 backdrop-blur-xl rounded-2xl border border-slate-200 shadow-2xl p-3.5 space-y-3.5 text-xs">
              <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                <span className="font-bold text-slate-900 flex items-center gap-1.5">
                  <Layers className="h-3.5 w-3.5 text-blue-600" />
                  Tùy chỉnh bản đồ {viewMode.toUpperCase()}
                </span>
                <button
                  type="button"
                  onClick={() => setLayerPopoverOpen(false)}
                  aria-label="Đóng bảng lớp"
                  className="p-1 rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              {/* 3 Map Styles: Modern (Bright) / Detailed (Liberty 3D) / Satellite Hybrid */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wide">Phong cách nền</div>
                <div className="grid grid-cols-3 gap-1 p-1 bg-slate-100 rounded-xl">
                  {MAP_STYLE_LIST.map((preset) => {
                    const active = mapStyleId === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => handleSelectStyle(preset.id)}
                        title={preset.description}
                        className={`py-1.5 px-1 rounded-lg text-[11px] font-semibold transition flex flex-col items-center ${
                          active ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        <span>{preset.shortLabel}</span>
                        <span className="text-[9px] font-normal text-slate-400">{preset.badgeLabel}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* GPS Layers Group */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wide">
                  Lớp hành trình GPS
                </div>
                <div className="space-y-1">
                  {onToggleMapMatched && (
                    <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                      <span className="flex items-center gap-2 font-medium text-slate-800">
                        <span className="w-3.5 h-1.5 rounded-full bg-blue-600 ring-1 ring-slate-300" />
                        Map Matching (OSM)
                      </span>
                      <input
                        type="checkbox"
                        checked={showMapMatched}
                        disabled={mapMatchingLoading}
                        onChange={onToggleMapMatched}
                        className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                      />
                    </label>
                  )}

                  {filteredPolylines.length > 0 && (
                    <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                      <span className="flex items-center gap-2 font-medium text-slate-800">
                        <span className="w-3.5 h-1.5 rounded-full bg-emerald-500" />
                        GPS sau lọc (Kalman)
                      </span>
                      <input
                        type="checkbox"
                        checked={showFiltered}
                        onChange={() => setShowFiltered((v) => !v)}
                        className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                      />
                    </label>
                  )}

                  <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                    <span className="flex items-center gap-2 font-medium text-slate-800">
                      <span className="w-3.5 h-0.5 border-t-2 border-dashed border-sky-600" />
                      GPS gốc (Raw)
                    </span>
                    <input
                      type="checkbox"
                      checked={showRawHistory}
                      onChange={() => setShowRawHistory((v) => !v)}
                      className="rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                    />
                  </label>

                  <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                    <span className="flex items-center gap-2 font-medium text-slate-800">
                      <span className="w-2.5 h-2.5 rounded-full bg-teal-500 border border-white shadow-sm" />
                      Điểm GPS ({historyRecords.length})
                    </span>
                    <input
                      type="checkbox"
                      checked={showPoints}
                      onChange={() => setShowPoints((v) => !v)}
                      className="rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                    />
                  </label>

                  {gaps.length > 0 && (
                    <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                      <span className="flex items-center gap-2 font-medium text-slate-800">
                        <span className="w-3.5 h-0.5 border-t-2 border-dashed border-amber-500" />
                        Mất tín hiệu ({gaps.length})
                      </span>
                      <input
                        type="checkbox"
                        checked={showGaps}
                        onChange={() => setShowGaps((v) => !v)}
                        className="rounded border-slate-300 text-amber-500 focus:ring-amber-500"
                      />
                    </label>
                  )}

                  <label className="flex items-center justify-between px-2 py-1.5 rounded-lg hover:bg-slate-50 cursor-pointer">
                    <span className="flex items-center gap-2 font-medium text-slate-800">
                      <span className="w-3 h-3 rounded-full bg-sky-400/30 border border-sky-500" />
                      Vòng tròn sai số
                    </span>
                    <input
                      type="checkbox"
                      checked={showAccuracy}
                      onChange={() => setShowAccuracy((v) => !v)}
                      className="rounded border-slate-300 text-slate-700 focus:ring-slate-500"
                    />
                  </label>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Floating Telemetry Info Card (bottom-left, collapsible on Mobile & Desktop, 100% real Backend data) */}
      {showControls && (
        <div className="absolute bottom-3 left-3 z-[400] max-w-[calc(100vw-6rem)] sm:max-w-[330px]">
          <div className="bg-white/95 backdrop-blur-md rounded-xl border border-slate-200/90 shadow-lg overflow-hidden">
            <button
              type="button"
              onClick={() => setTelemetryExpanded((v) => !v)}
              className="w-full px-3 py-2 flex items-center justify-between gap-3 text-left hover:bg-slate-50/80 transition"
            >
              <div className="flex items-center gap-2 min-w-0">
                <span
                  className={`h-2 w-2 rounded-full shrink-0 ${
                    connectionStatus === 'ONLINE'
                      ? 'bg-emerald-500'
                      : connectionStatus === 'OFFLINE'
                      ? 'bg-amber-500'
                      : 'bg-slate-400'
                  }`}
                />
                <span className="text-xs font-bold text-slate-900 truncate">{deviceName}</span>
                <span className="text-[10px] font-medium text-slate-500 shrink-0">{connBadge.label}</span>
              </div>
              {telemetryExpanded ? (
                <ChevronDown className="h-3.5 w-3.5 text-slate-400 shrink-0" />
              ) : (
                <ChevronUp className="h-3.5 w-3.5 text-slate-400 shrink-0" />
              )}
            </button>

            {telemetryExpanded && (
              <div className="px-3 pb-2.5 pt-1 border-t border-slate-100 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
                <div className="col-span-2 flex items-center justify-between gap-2">
                  <span className="text-slate-500 shrink-0">Tọa độ (WGS84)</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {activePoint
                      ? `${formatCoordinate(activePoint.latitude)}, ${formatCoordinate(activePoint.longitude)}`
                      : 'N/A'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-500 shrink-0">Sai số</span>
                  <span className="font-semibold text-slate-800">
                    {activePoint?.accuracy_m != null ? `${activePoint.accuracy_m.toFixed(1)} m` : 'N/A'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-500 shrink-0">Tốc độ</span>
                  <span className="font-semibold text-slate-800 truncate">
                    {activePoint?.speed_mps != null ? formatSpeed(activePoint.speed_mps) : 'N/A'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-500 shrink-0">Hướng</span>
                  <span className="font-semibold text-slate-800">
                    {formatHeadingText(activePoint?.heading_deg)}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-500 shrink-0">Quãng đường</span>
                  <span className="font-semibold text-slate-800">
                    {displayDistanceM != null ? formatDistance(displayDistanceM) : 'N/A'}
                  </span>
                </div>
                <div className="col-span-2 flex items-center justify-between pt-1 border-t border-slate-100 text-[10px]">
                  <span className="text-slate-500">Cập nhật</span>
                  <span className="font-medium text-slate-700">
                    {activePoint?.recorded_at ? formatVietnamTime(activePoint.recorded_at) : 'N/A'}
                  </span>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {tileError && (
        <div className="absolute top-14 left-3 right-20 z-[400] bg-amber-50/95 border border-amber-300 text-amber-900 px-3 py-2 rounded-xl text-xs flex items-center gap-2 shadow">
          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />
          <span>Không thể tải một phần lớp bản đồ nền. Dữ liệu GPS vẫn được lưu trữ và cập nhật bình thường.</span>
        </div>
      )}

      <div className={heightClass} data-testid="gps-map-container">
        <MapLibreGpsCanvas
          mapStyleId={mapStyleId}
          viewMode={viewMode}
          deviceName={deviceName}
          isSimulated={isSimulated}
          activePoint={activePoint}
          startPoint={startPoint}
          endPoint={endPoint}
          historyRecords={historyRecords}
          rawPolylineSegments={rawPolylineSegments}
          filteredPolylines={filteredPolylines}
          matchedPolylines={matchedPolylines}
          gaps={gaps}
          showRawHistory={showRawHistory}
          showFiltered={showFiltered}
          isMapMatchedActive={isMapMatchedActive}
          showPoints={showPoints}
          showGaps={showGaps}
          showAccuracy={showAccuracy}
          autoFollow={autoFollow}
          recenterSignal={recenterSignal}
          zoomSignal={zoomSignal}
          resetBearingSignal={resetBearingSignal}
          onBearingChange={setCameraBearing}
          onTileError={setTileError}
          geofences={geofences}
          visibleGeofenceIds={visibleGeofenceIds}
          onMapClick={onMapClick}
          focusCenter={focusCenter}
          trailColor={trailColor}
        />
      </div>
    </div>
  );
};
