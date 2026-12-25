import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { RefreshCw, Route, Shield, SlidersHorizontal } from 'lucide-react';
import { GpsMap } from '../components/GpsMap';
import { useAuth } from '../providers/AuthContext';
import { api } from '../services/api';
import { GpsWebSocketClient } from '../services/wsClient';
import {
  Device,
  GeofenceSummary,
  HistoryGapItem,
  LocationRecord,
  LocationSummary,
  WsEventEnvelope,
} from '../types/gps';

export const MapPage: React.FC = () => {
  const { user, addToast } = useAuth();
  const [devices, setDevices] = useState<Device[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [latest, setLatest] = useState<LocationRecord | null>(null);
  const [history, setHistory] = useState<LocationRecord[]>([]);
  const [segments, setSegments] = useState<string[][]>([]);
  const [gaps, setGaps] = useState<HistoryGapItem[]>([]);
  const [summary, setSummary] = useState<LocationSummary | null>(null);
  const [geofenceSummary, setGeofenceSummary] = useState<GeofenceSummary | null>(null);
  const [showZones, setShowZones] = useState(true);
  const [showRoute, setShowRoute] = useState(true);
  const [showMapMatched, setShowMapMatched] = useState(false);
  const [filteredPolylines, setFilteredPolylines] = useState<[number, number][][]>([]);
  const [matchedPolylines, setMatchedPolylines] = useState<[number, number][][]>([]);
  const [matchedConfidence, setMatchedConfidence] = useState<number | null>(null);
  const [matchedDistanceM, setMatchedDistanceM] = useState<number | null>(null);
  const [mapMatchingLoading, setMapMatchingLoading] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const wsRef = useRef<GpsWebSocketClient | null>(null);

  const loadDevices = useCallback(async () => {
    if (!user) return;
    try {
      const list = await api.listDevices();
      setDevices(list);
      if (list.length > 0 && !selectedDeviceId) {
        const real = list.find((d) => !d.is_simulated) || list[0];
        setSelectedDeviceId(real.id);
      }
    } catch {
      addToast('error', 'Không thể tải danh sách thiết bị.');
    }
  }, [user, selectedDeviceId, addToast]);

  const loadData = useCallback(async (devId: string) => {
    if (!devId) return;
    try {
      const [loc, hist, sum, gf] = await Promise.all([
        api.getLatestLocation(devId),
        api.getHistory(devId, { mode: 'filtered', page: 1, page_size: 300 }),
        api.getSummary(devId),
        api.getGeofenceSummary(devId).catch(() => null),
      ]);
      setLatest(loc);
      setHistory(hist.items);
      setSegments(hist.segments);
      setGaps(hist.gaps || []);
      setSummary(sum);
      setGeofenceSummary(gf);
    } catch {
      // handled gracefully
    }
  }, []);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  useEffect(() => {
    if (user && selectedDeviceId) void loadData(selectedDeviceId);
  }, [user, selectedDeviceId, loadData]);

  // Load best road-following / smoothed route cleanly for end users
  useEffect(() => {
    let cancelled = false;
    setFilteredPolylines([]);
    setMatchedPolylines([]);
    setShowMapMatched(false);
    if (!user || !selectedDeviceId || history.length < 2) return;
    setMapMatchingLoading(true);
    api
      .compareAnalysis({
        device_id: selectedDeviceId,
        algorithms: ['kalman_adaptive_drift', 'kalman_adaptive_drift_map_matching'],
      })
      .then((res) => {
        if (cancelled) return;
        const flt = res.results['kalman_adaptive_drift'];
        if (flt && flt.segments.length > 0) {
          const byId = new Map(flt.points.map((p) => [p.event_id, p]));
          setFilteredPolylines(
            flt.segments
              .map((ids) =>
                ids
                  .map((id) => byId.get(id))
                  .filter((p): p is NonNullable<typeof p> => Boolean(p))
                  .map((p) => [p.latitude, p.longitude] as [number, number])
              )
              .filter((pts) => pts.length >= 2)
          );
        }
        const mm = res.results['kalman_adaptive_drift_map_matching'];
        if (mm && mm.matched_route_polylines && mm.matched_route_polylines.length > 0) {
          setMatchedPolylines(mm.matched_route_polylines);
          setMatchedConfidence(mm.metrics.map_match_confidence ?? null);
          setMatchedDistanceM(mm.metrics.matched_route_distance_m ?? null);
          setShowMapMatched(true);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setMapMatchingLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [user, selectedDeviceId, history.length]);

  useEffect(() => {
    if (!user || !selectedDeviceId) return;
    const client = new GpsWebSocketClient({
      deviceId: selectedDeviceId,
      onStateChange: () => {},
      onResyncNeeded: () => {
        void loadData(selectedDeviceId);
      },
      onEvent: (ev: WsEventEnvelope) => {
        if (ev.event_type === 'LOCATION_UPDATED' && ev.payload.location) {
          setLatest(ev.payload.location as unknown as LocationRecord);
          void loadData(selectedDeviceId);
        }
      },
    });
    wsRef.current = client;
    void client.connect();
    return () => {
      client.disconnect();
      wsRef.current = null;
    };
  }, [user, selectedDeviceId, loadData]);

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId);

  return (
    <div className="space-y-3">
      {/* Compact Top Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <select
            aria-label="Chọn thiết bị theo dõi"
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            className="px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm font-semibold text-slate-900"
          >
            {devices.length === 0 && <option value="">Chưa có thiết bị</option>}
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.device_name}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setShowZones((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
              showZones
                ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                : 'bg-white text-slate-600 border-slate-200'
            }`}
          >
            <Shield className="h-3.5 w-3.5" /> Vùng an toàn
          </button>

          <button
            type="button"
            onClick={() => setShowRoute((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
              showRoute
                ? 'bg-blue-50 text-blue-800 border-blue-200'
                : 'bg-white text-slate-600 border-slate-200'
            }`}
          >
            <Route className="h-3.5 w-3.5" /> Hành trình
          </button>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setAdvancedOpen((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-medium text-slate-600"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" /> Nâng cao
          </button>
          <button
            type="button"
            onClick={() => selectedDeviceId && void loadData(selectedDeviceId)}
            className="p-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600"
            title="Làm mới"
          >
            <RefreshCw className="h-4 w-4" />
          </button>
        </div>
      </div>

      {advancedOpen && (
        <div className="bg-slate-50 border border-slate-200 rounded-xl px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
          <span>
            Mặc định bản đồ hiển thị lộ trình tối ưu nhất cho người thân. Để so sánh Raw GPS, Kalman Filter, RTS Smoother và HMM Map Matching, mở công cụ phân tích:
          </span>
          <Link to="/analysis" className="font-semibold text-blue-600 hover:underline">
            Mở GPS Analysis Lab →
          </Link>
        </div>
      )}

      {/* Full-Height Focused Map */}
      <GpsMap
        deviceName={selectedDevice?.device_name}
        isSimulated={selectedDevice?.is_simulated}
        connectionStatus={selectedDevice?.status?.connection_status || 'UNKNOWN'}
        estimatedDistanceM={summary?.estimated_distance_m ?? null}
        latestLocation={latest}
        historyRecords={showRoute ? history : []}
        segments={showRoute ? segments : []}
        gaps={showRoute ? gaps : []}
        filteredPolylines={showRoute ? filteredPolylines : []}
        matchedPolylines={showRoute ? matchedPolylines : []}
        matchedConfidence={matchedConfidence}
        matchedDistanceM={matchedDistanceM}
        showMapMatched={showRoute && showMapMatched}
        onToggleMapMatched={() => setShowMapMatched((v) => !v)}
        mapMatchingLoading={mapMatchingLoading}
        geofences={showZones ? geofenceSummary?.zones || [] : []}
        heightClass="h-[calc(100vh-12.5rem)] min-h-[480px]"
      />
    </div>
  );
};
