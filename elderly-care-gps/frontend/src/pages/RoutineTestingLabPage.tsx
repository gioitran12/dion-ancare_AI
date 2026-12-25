import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  BarChart3,
  Calendar,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  FlaskConical,
  ListChecks,
  Lock,
  Map as MapIcon,
  Pause,
  Play,
  Plus,
  Radio,
  RotateCcw,
  Send,
  ShieldCheck,
  Sliders,
  Sparkles,
  Trash2,
  Zap,
} from 'lucide-react';
import { GpsMap } from '../components/GpsMap';
import { LiveRoutineSandbox } from '../components/LiveRoutineSandbox';
import { RealGpsValidationPanel } from '../components/RealGpsValidationPanel';
import { useAuth } from '../providers/AuthContext';
import {
  LabDay,
  LabDayStream,
  LabEvaluation,
  LabNoiseConfig,
  LabProfile,
  LabRun,
  LabSchedule,
  routineLabApi,
} from '../services/routineLabApi';
import { GeofenceZone, LocationRecord } from '../types/gps';

const DAY_PRESETS = [
  { days: 7, splitLabel: '4 TRAIN · 1 VAL · 2 TEST' },
  { days: 14, splitLabel: '9 TRAIN · 2 VAL · 3 TEST' },
  { days: 30, splitLabel: '20 TRAIN · 4 VAL · 6 TEST' },
  { days: 60, splitLabel: '40 TRAIN · 8 VAL · 12 TEST' },
];

const SENSITIVITY_PRESETS = [
  { id: 'sensitive', label: 'Nhạy (30p · 120m)', stay: 30, dist: 120, samples: 3, grace: 30 },
  { id: 'default', label: 'Chuẩn – Phương án B (60p · 180m)', stay: 60, dist: 180, samples: 4, grace: 45 },
  { id: 'strict', label: 'Chặt (90p · 250m)', stay: 90, dist: 250, samples: 6, grace: 75 },
] as const;

const SCENARIO_CATALOG = [
  { code: 'C_UNUSUAL_LONG_STAY', group: 'F', label: 'Dừng lâu tại địa điểm mới (75p)', expected: true },
  { code: 'B_NEW_LOCATION', group: 'D', label: 'Địa điểm mới dừng ngắn (18p – Không cảnh báo)', expected: false },
  { code: 'D_ROUTE_DEVIATION', group: 'E', label: 'Đi lệch tuyến quen thuộc kéo dài', expected: true },
  { code: 'E_ALTERNATIVE_ROUTE', group: 'C/E', label: 'Đi tuyến thay thế hợp lệ (Không cảnh báo)', expected: false },
  { code: 'G_UNUSUAL_RETURN', group: 'G', label: 'Về nhà muộn bất thường', expected: true },
  { code: 'H_GPS_SIGNAL_LOSS', group: 'F/H', label: 'Mất tín hiệu GPS giữa hành trình (Chống báo giả)', expected: false },
  { code: 'I_GPS_DRIFT', group: 'A/H', label: 'GPS Drift khi đứng yên (Chống báo giả)', expected: false },
  { code: 'J_MULTIPLE_ANOMALIES', group: 'H', label: 'Nhiều bất thường trong cùng 1 ngày (Lệch tuyến + Dừng lâu)', expected: true },
  { code: 'A_NORMAL_ROUTINE', group: 'B', label: 'Ngày sinh hoạt bình thường (Đối chứng)', expected: false },
];

function haversineM(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function ensureUtcIso(iso: string): string {
  return /[Zz]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
}

export interface RoutineTestingLabPageProps {
  embeddedBatchOnly?: boolean;
}

export const RoutineTestingLabPage: React.FC<RoutineTestingLabPageProps> = ({ embeddedBatchOnly = false }) => {
  const { user, addToast } = useAuth();
  const navigate = useNavigate();
  const isAdmin = user?.role === 'admin';

  // Primary mode: 'batch' (8-step Group 4 testing) vs secondary 'live' (2-tab live demo)
  const [labMode, setLabMode] = useState<'batch' | 'live' | 'real_gps'>('batch');
  const [resultTab, setResultTab] = useState<'overview' | 'map' | 'timeline' | 'benchmark'>('overview');

  // Step 1–4 configuration
  const [profiles, setProfiles] = useState<LabProfile[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState<string>('');
  const [newProfileName, setNewProfileName] = useState('');
  const [totalDays, setTotalDays] = useState<number>(30);
  const [scheduleMode, setScheduleMode] = useState<'AUTO' | 'MANUAL'>('AUTO');
  const [seed, setSeed] = useState<number>(42);
  const [selectedScenarios, setSelectedScenarios] = useState<string[]>([
    'C_UNUSUAL_LONG_STAY',
    'B_NEW_LOCATION',
    'D_ROUTE_DEVIATION',
    'H_GPS_SIGNAL_LOSS',
    'G_UNUSUAL_RETURN',
    'J_MULTIPLE_ANOMALIES',
  ]);
  const [noiseCfg, setNoiseCfg] = useState<LabNoiseConfig>({
    noise_level: 'low',
    gps_drift_enabled: true,
    outlier_jump_enabled: false,
    signal_loss_enabled: false,
    duplicate_enabled: false,
    out_of_order_enabled: false,
    accuracy_m: 8.0,
    sampling_interval_sec: 15,
  });
  const [showNoiseAdvanced, setShowNoiseAdvanced] = useState(false);

  // Active schedule / run / evaluation
  const [activeSchedule, setActiveSchedule] = useState<LabSchedule | null>(null);
  const [activeRun, setActiveRun] = useState<LabRun | null>(null);
  const [evaluations, setEvaluations] = useState<LabEvaluation[]>([]);
  const [selectedSensitivity, setSelectedSensitivity] = useState<'sensitive' | 'default' | 'strict'>('default');
  const [evalTargetSplit, setEvalTargetSplit] = useState<'VAL' | 'TEST'>('TEST');

  // Manual day edit
  const [editingDayIdx, setEditingDayIdx] = useState<number>(0);

  // Map & Timeline day viewer
  const [viewDayIdx, setViewDayIdx] = useState<number>(0);
  const [dayStream, setDayStream] = useState<LabDayStream | null>(null);
  const [playIdx, setPlayIdx] = useState<number>(0);
  const [playState, setPlayState] = useState<'idle' | 'playing' | 'paused'>('idle');
  const [showFamiliarRoutes, setShowFamiliarRoutes] = useState(true);
  const [showTodayPath, setShowTodayPath] = useState(true);
  const [showRawLayer, setShowRawLayer] = useState(true);
  const [showLearnedZones, setShowLearnedZones] = useState(true);
  const playTimerRef = useRef<number | null>(null);

  // Busy states
  const [runningPipeline, setRunningPipeline] = useState(false);
  const [pipelineMessage, setPipelineMessage] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState(false);
  const [syncingDemo, setSyncingDemo] = useState(false);

  const loadProfiles = useCallback(async () => {
    if (!isAdmin) return;
    try {
      const list = await routineLabApi.listProfiles();
      setProfiles(list);
      if (list.length > 0 && !selectedProfileId) {
        setSelectedProfileId(list[0].id);
      }
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể tải danh sách hồ sơ mô phỏng.');
    }
  }, [isAdmin, selectedProfileId, addToast]);

  const loadLatestForProfile = useCallback(
    async (pid: string) => {
      if (!isAdmin || !pid) return;
      try {
        const scheds = await routineLabApi.listSchedules(pid);
        if (scheds.length > 0) {
          const full = await routineLabApi.getSchedule(scheds[0].id);
          setActiveSchedule(full);
          setTotalDays(full.total_days);
          const runs = await routineLabApi.listRuns(full.id);
          if (runs.length > 0) {
            setActiveRun(runs[0]);
            const firstTestDay = full.days.find((d) => d.split_role === 'TEST')?.day_index ?? 0;
            setViewDayIdx(firstTestDay);
            setEditingDayIdx(firstTestDay);
          } else {
            setActiveRun(null);
            setEvaluations([]);
          }
        } else {
          setActiveSchedule(null);
          setActiveRun(null);
          setEvaluations([]);
        }
      } catch {
        // ignore
      }
    },
    [isAdmin]
  );

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  useEffect(() => {
    if (selectedProfileId) void loadLatestForProfile(selectedProfileId);
  }, [selectedProfileId, loadLatestForProfile]);

  useEffect(() => {
    if (!activeRun?.id) {
      setEvaluations([]);
      setDayStream(null);
      return;
    }
    void routineLabApi.listEvaluations(activeRun.id).then(setEvaluations).catch(() => {});
    void routineLabApi
      .getDayStream(activeRun.id, viewDayIdx)
      .then((s) => {
        setDayStream(s);
        setPlayIdx(s.ground_truth.length > 0 ? s.ground_truth.length - 1 : 0);
        setPlayState('idle');
      })
      .catch(() => {});
  }, [activeRun?.id, viewDayIdx]);

  useEffect(() => {
    if (playState !== 'playing' || !dayStream || dayStream.ground_truth.length === 0) {
      if (playTimerRef.current) {
        window.clearInterval(playTimerRef.current);
        playTimerRef.current = null;
      }
      return;
    }
    playTimerRef.current = window.setInterval(() => {
      setPlayIdx((idx) => {
        if (idx >= dayStream.ground_truth.length - 1) {
          setPlayState('idle');
          return idx;
        }
        return idx + 1;
      });
    }, 90);
    return () => {
      if (playTimerRef.current) window.clearInterval(playTimerRef.current);
    };
  }, [playState, dayStream]);

  const selectedProfile = useMemo(
    () => profiles.find((p) => p.id === selectedProfileId) || null,
    [profiles, selectedProfileId]
  );

  const latestEval = evaluations[0] || null;
  const editingDay: LabDay | null = activeSchedule?.days[editingDayIdx] || null;

  const toggleScenario = (code: string) => {
    setSelectedScenarios((prev) =>
      prev.includes(code) ? (prev.length > 1 ? prev.filter((c) => c !== code) : prev) : [...prev, code]
    );
  };

  const handleCreateProfile = async () => {
    const nm = newProfileName.trim();
    if (!nm) return;
    try {
      const created = await routineLabApi.createProfile({
        name: nm,
        region: 'Hà Nội',
        home_latitude: selectedProfile?.home_latitude ?? 21.0086,
        home_longitude: selectedProfile?.home_longitude ?? 105.7848,
        places: selectedProfile?.places || [],
      });
      setProfiles((prev) => [created, ...prev]);
      setSelectedProfileId(created.id);
      setNewProfileName('');
      addToast('success', `Đã tạo hồ sơ giả lập "${created.name}".`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể tạo hồ sơ mới.');
    }
  };

  const handleGenerateScheduleOnly = async () => {
    if (!selectedProfileId) return;
    setRunningPipeline(true);
    setPipelineMessage(`Đang sinh lịch trình ${totalDays} ngày bám đường OSM...`);
    try {
      const sched = await routineLabApi.autoGenerateSchedule({
        profile_id: selectedProfileId,
        total_days: totalDays,
        start_date_vn: '2026-11-01',
        seed,
        noise_config: noiseCfg,
        auto_inject_test_anomalies: true,
        selected_scenarios: selectedScenarios,
      });
      setActiveSchedule(sched);
      const firstTest = sched.days.find((d) => d.split_role === 'TEST')?.day_index ?? 0;
      setEditingDayIdx(firstTest);
      setViewDayIdx(firstTest);
      addToast('success', `Đã tạo lịch trình ${sched.total_days} ngày (${sched.train_days} TRAIN / ${sched.val_days} VAL / ${sched.test_days} TEST).`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể sinh lịch trình.');
    } finally {
      setRunningPipeline(false);
      setPipelineMessage(null);
    }
  };

  // Full 1-click guided pipeline: Steps 3 -> 5 -> 6 -> 7 -> 8
  const handleRunFullTest = async (reuseCurrentSchedule = false) => {
    if (!selectedProfileId) return;
    setRunningPipeline(true);
    try {
      let sched = reuseCurrentSchedule ? activeSchedule : null;
      if (!sched) {
        setPipelineMessage(`Bước 3–4: Đang tạo lịch trình ${totalDays} ngày (OSM) & gắn kịch bản vào tập TEST...`);
        sched = await routineLabApi.autoGenerateSchedule({
          profile_id: selectedProfileId,
          total_days: totalDays,
          start_date_vn: '2026-11-01',
          seed,
          noise_config: noiseCfg,
          auto_inject_test_anomalies: true,
          selected_scenarios: selectedScenarios,
        });
        setActiveSchedule(sched);
      }

      setPipelineMessage(`Bước 5: Đang sinh dữ liệu GPS Ground Truth & Simulated Raw (${sched.total_days} ngày)...`);
      const run = await routineLabApi.runSimulation(sched.id, {
        speed_multiplier: 120,
        noise_config: noiseCfg,
      });
      setActiveRun(run);

      const preset = SENSITIVITY_PRESETS.find((p) => p.id === selectedSensitivity) || SENSITIVITY_PRESETS[1];
      setPipelineMessage(`Bước 6–7: Đang chạy 4 Service Production (Học TRAIN → Đánh giá ${evalTargetSplit}) trong Sandbox...`);
      const ev = await routineLabApi.evaluateRun(run.id, {
        config_name: preset.label,
        target_split: evalTargetSplit,
        new_place_long_stay_minutes: preset.stay,
        route_deviation_distance_m: preset.dist,
        route_deviation_min_samples: preset.samples,
        late_return_grace_minutes: preset.grace,
        max_accuracy_m: Math.max(50, noiseCfg.accuracy_m * 3),
      });

      const updatedRuns = await routineLabApi.listRuns(sched.id);
      if (updatedRuns.length > 0) setActiveRun(updatedRuns[0]);
      setEvaluations((prev) => [ev, ...prev.filter((x) => x.id !== ev.id)]);
      const firstTest = sched.days.find((d) => d.split_role === evalTargetSplit)?.day_index ?? 0;
      setViewDayIdx(firstTest);
      setResultTab('overview');
      addToast(
        'success',
        `Hoàn tất kiểm thử ${sched.total_days} ngày! TP=${ev.tp}, FP=${ev.fp}, FN=${ev.fn}, F1=${(ev.f1_score * 100).toFixed(1)}%.`
      );
    } catch (err: any) {
      addToast('error', err?.message || 'Lỗi khi chạy quy trình kiểm thử.');
    } finally {
      setRunningPipeline(false);
      setPipelineMessage(null);
    }
  };

  const handleEvaluateOnly = async (target: 'VAL' | 'TEST', presetId: 'sensitive' | 'default' | 'strict') => {
    if (!activeRun) return;
    setEvaluating(true);
    setSelectedSensitivity(presetId);
    setEvalTargetSplit(target);
    const preset = SENSITIVITY_PRESETS.find((p) => p.id === presetId) || SENSITIVITY_PRESETS[1];
    try {
      const ev = await routineLabApi.evaluateRun(activeRun.id, {
        config_name: preset.label,
        target_split: target,
        new_place_long_stay_minutes: preset.stay,
        route_deviation_distance_m: preset.dist,
        route_deviation_min_samples: preset.samples,
        late_return_grace_minutes: preset.grace,
      });
      setEvaluations((prev) => [ev, ...prev.filter((x) => x.id !== ev.id)]);
      if (activeSchedule) {
        const updatedRuns = await routineLabApi.listRuns(activeSchedule.id);
        if (updatedRuns.length > 0) setActiveRun(updatedRuns[0]);
      }
      addToast('success', `Đã đánh giá trên tập ${target}: Precision ${(ev.precision * 100).toFixed(0)}% · Recall ${(ev.recall * 100).toFixed(0)}%.`);
    } catch (err: any) {
      addToast('error', err?.message || 'Lỗi khi đánh giá cấu hình.');
    } finally {
      setEvaluating(false);
    }
  };

  const handleDeleteCurrentRun = async () => {
    if (!activeRun) return;
    if (!window.confirm('Xóa phiên mô phỏng này (Ground Truth, GPS nhiễu và kết quả đánh giá)? Dữ liệu GPS thật sẽ không bị ảnh hưởng.')) return;
    try {
      await routineLabApi.deleteRun(activeRun.id);
      setActiveRun(null);
      setEvaluations([]);
      setDayStream(null);
      addToast('success', 'Đã xóa sạch phiên mô phỏng.');
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể xóa phiên mô phỏng.');
    }
  };

  const handleDeleteAllSimData = async () => {
    if (!window.confirm('Xóa TOÀN BỘ lịch trình, phiên chạy và bản ghi GPS mô phỏng trong Routine Testing Lab? (Giữ nguyên hồ sơ mẫu & 100% dữ liệu GPS thật)')) return;
    try {
      const res = await routineLabApi.deleteAllSimulationData();
      setActiveSchedule(null);
      setActiveRun(null);
      setEvaluations([]);
      setDayStream(null);
      addToast('success', `Đã dọn sạch ${res.runs_deleted ?? 0} phiên chạy & ${res.raw_gps_deleted ?? 0} bản ghi GPS mô phỏng.`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể xóa dữ liệu mô phỏng.');
    }
  };

  const handleExport = async (fmt: 'csv' | 'json') => {
    if (!activeRun) return;
    try {
      const blob = await routineLabApi.exportEvaluationsBlob(activeRun.id, fmt);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `routine_lab_benchmark_${activeRun.id.slice(0, 8)}.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể xuất file.');
    }
  };

  const handleSyncToRoutinePage = async () => {
    if (!activeRun) return;
    setSyncingDemo(true);
    try {
      const res = await routineLabApi.syncDemoDevice(activeRun.id);
      addToast('success', `Đã đồng bộ ${res.places_synced} địa điểm & ${res.routes_synced} tuyến sang "${res.device_name}".`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể đồng bộ sang trang Thói quen.');
    } finally {
      setSyncingDemo(false);
    }
  };

  const handleManualToggleRest = async () => {
    if (!editingDay || !activeSchedule) return;
    try {
      const updated = await routineLabApi.updateDay(editingDay.id, { is_rest_day: !editingDay.is_rest_day });
      setActiveSchedule({
        ...activeSchedule,
        days: activeSchedule.days.map((d) => (d.id === updated.id ? updated : d)),
      });
    } catch {
      // ignore
    }
  };

  const handleManualInjectDayScenario = async (code: string, expected: boolean) => {
    if (!editingDay || !activeSchedule) return;
    if (editingDay.split_role === 'TRAIN') {
      addToast('error', 'Không được chèn kịch bản bất thường vào tập TRAIN để tránh Data Leakage!');
      return;
    }
    try {
      const updated = await routineLabApi.updateDay(editingDay.id, {
        anomalies: [
          ...editingDay.anomalies,
          {
            scenario_code: code,
            expected_alert: expected,
            trigger_min: 570 + editingDay.anomalies.length * 90,
            duration_min: code === 'C_UNUSUAL_LONG_STAY' || code === 'J_MULTIPLE_ANOMALIES' ? 75 : 20,
            note: `Chèn thủ công ${code}`,
          },
        ],
      });
      setActiveSchedule({
        ...activeSchedule,
        days: activeSchedule.days.map((d) => (d.id === updated.id ? updated : d)),
      });
      addToast('success', `Đã thêm kịch bản ${code} vào Ngày ${editingDay.day_index + 1} (${editingDay.split_role}).`);
    } catch (err: any) {
      addToast('error', err?.message || 'Không thể thêm kịch bản.');
    }
  };

  const handleManualClearDayAnomalies = async () => {
    if (!editingDay || !activeSchedule) return;
    try {
      const updated = await routineLabApi.updateDay(editingDay.id, { anomalies: [] });
      setActiveSchedule({
        ...activeSchedule,
        days: activeSchedule.days.map((d) => (d.id === updated.id ? updated : d)),
      });
    } catch {
      // ignore
    }
  };

  // Map rendering data
  const learnedMapZones = useMemo<GeofenceZone[]>(() => {
    if (!showLearnedZones) return [];
    const fps = activeRun?.learned_routine?.familiar_places || [];
    const metaPlaces = selectedProfile?.places || [];
    return fps.map((fp) => {
      let readableName = fp.name;
      if (readableName.startsWith('Địa điểm')) {
        const matched = metaPlaces.find((mp) => haversineM(fp.lat, fp.lon, mp.latitude, mp.longitude) <= 130);
        if (matched) readableName = matched.name;
      }
      return {
        id: `lab-fp-${fp.id}`,
        device_id: 'routine-lab-sim',
        device_name: 'Lab Sim',
        elderly_id: null,
        name: `${readableName} (${fp.visits} lần)`,
        description: null,
        category: fp.category === 'HOME' ? 'HOME' : 'PARK',
        center_latitude: fp.lat,
        center_longitude: fp.lon,
        radius_m: fp.radius_m,
        area_m2: Math.PI * fp.radius_m * fp.radius_m,
        alert_on_enter: false,
        alert_on_exit: false,
        is_active: true,
        is_primary_home: fp.category === 'HOME',
        prolonged_absence_enabled: false,
        max_absence_minutes: 180,
        entry_buffer_m: null,
        exit_buffer_m: null,
        effective_entry_buffer_m: 10,
        effective_exit_buffer_m: 15,
        enter_confirm_samples: 2,
        exit_confirm_samples: 2,
        confirm_duration_sec: 15,
        max_accuracy_m: 50,
        stale_timeout_sec: 300,
        created_by_user_id: null,
        updated_by_user_id: null,
        state: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
    });
  }, [showLearnedZones, activeRun, selectedProfile]);

  const mapData = useMemo(() => {
    const gt = dayStream?.ground_truth || [];
    const raw = dayStream?.simulated_raw || [];
    const visibleGt = gt.slice(0, Math.max(1, playIdx + 1));
    const currentGt = visibleGt[visibleGt.length - 1] || null;

    const latest: LocationRecord | null = currentGt
      ? {
          id: 'lab-cur',
          event_id: 'lab-cur',
          device_id: 'routine-lab-sim',
          session_id: null,
          schema_version: 1,
          source: 'simulated',
          latitude: currentGt.latitude,
          longitude: currentGt.longitude,
          accuracy_m: 6,
          altitude_m: null,
          speed_mps: currentGt.speed_mps,
          heading_deg: currentGt.heading_deg,
          recorded_at: ensureUtcIso(currentGt.virtual_ts),
          received_at: ensureUtcIso(currentGt.virtual_ts),
          quality_status: 'GOOD',
          is_outlier: false,
          rejection_reason: null,
          is_simulated: true,
        }
      : null;

    const history: LocationRecord[] = showRawLayer
      ? raw.slice(0, Math.min(raw.length, Math.max(1, playIdx + 1))).map((r, i) => ({
          id: `lab-raw-${i}`,
          event_id: `lab-raw-${i}`,
          device_id: 'routine-lab-sim',
          session_id: null,
          schema_version: 1,
          source: 'simulated',
          latitude: r.latitude,
          longitude: r.longitude,
          accuracy_m: r.accuracy_m,
          altitude_m: null,
          speed_mps: r.speed_mps,
          heading_deg: r.heading_deg,
          recorded_at: ensureUtcIso(r.virtual_ts),
          received_at: ensureUtcIso(r.virtual_ts),
          quality_status: r.is_outlier ? 'VERY_POOR' : 'GOOD',
          is_outlier: r.is_outlier,
          rejection_reason: null,
          is_simulated: true,
        }))
      : [];

    const familiarRoutes = activeRun?.learned_routine?.familiar_routes || [];
    const primaryLine: [number, number][] = showTodayPath
      ? visibleGt.map((p) => [p.latitude, p.longitude])
      : [];
    const famOverlay: [number, number][] =
      showFamiliarRoutes && familiarRoutes.length > 0 ? familiarRoutes[0].polyline : [];

    return { latest, history, primaryLine, famOverlay };
  }, [dayStream, playIdx, showRawLayer, showTodayPath, showFamiliarRoutes, activeRun]);

  if (!isAdmin) {
    return (
      <div className="max-w-xl mx-auto mt-10 bg-white rounded-2xl border border-slate-200 p-8 text-center">
        <Lock className="w-10 h-10 text-slate-400 mx-auto mb-3" />
        <h2 className="text-lg font-bold text-slate-900">Chỉ dành cho Quản trị viên (Admin)</h2>
        <p className="text-sm text-slate-600 mt-1">
          Routine Testing Lab là phòng thí nghiệm mô phỏng & kiểm thử thuật toán Nhóm 4, cách ly hoàn toàn với người thân và người cao tuổi.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4 max-w-full min-w-0">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 bg-white border border-slate-200 rounded-2xl p-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <FlaskConical className="w-5 h-5 text-blue-600 shrink-0" />
            <h1 className="text-lg font-bold text-slate-900 truncate">Routine Testing Lab – Kiểm thử Nhóm 4</h1>
            <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
              <ShieldCheck className="w-3.5 h-3.5" /> Sandbox cách ly 100%
            </span>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Chạy trực tiếp 4 Service Production (FamiliarPlace · RoutineLearning · FamiliarRoute · RoutineAnomaly) trên dữ liệu OSM 7/14/30/60 ngày. Không ảnh hưởng 176 bản ghi GPS iPhone thật.
          </p>
        </div>

        {!embeddedBatchOnly && (
          <div className="inline-flex rounded-xl bg-slate-100 p-1 self-start sm:self-auto shrink-0">
            <button
              type="button"
              onClick={() => setLabMode('batch')}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                labMode === 'batch' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Kiểm thử Nhóm 4 (8 bước)
            </button>
            <button
              type="button"
              onClick={() => setLabMode('live')}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition inline-flex items-center gap-1 ${
                labMode === 'live' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <Radio className="w-3.5 h-3.5" /> Demo trực tiếp (2 Tab)
            </button>
            <button
              type="button"
              onClick={() => setLabMode('real_gps')}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition inline-flex items-center gap-1 ${
                labMode === 'real_gps' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <ShieldCheck className="w-3.5 h-3.5" /> GPS thật (Phase 8.1)
            </button>
          </div>
        )}
      </div>

      {labMode === 'real_gps' && !embeddedBatchOnly ? (
        <RealGpsValidationPanel />
      ) : labMode === 'live' && !embeddedBatchOnly ? (
        <LiveRoutineSandbox />
      ) : (
        <div className="space-y-4">
          {/* Guided Setup Card (Steps 1 - 7) */}
          <div className="bg-white border border-slate-200 rounded-2xl p-4 sm:p-5 space-y-4">
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              {/* Step 1: Profile */}
              <div className="space-y-2 min-w-0">
                <label className="text-xs font-bold uppercase tracking-wide text-slate-500 flex items-center gap-1.5">
                  <span className="w-5 h-5 rounded-full bg-blue-600 text-white text-[11px] inline-flex items-center justify-center">1</span>
                  Hồ sơ người cao tuổi giả lập
                </label>
                <select
                  value={selectedProfileId}
                  onChange={(e) => setSelectedProfileId(e.target.value)}
                  className="w-full max-w-full min-w-0 h-10 rounded-xl border border-slate-200 bg-slate-50 px-3 text-sm text-slate-800 truncate"
                >
                  {profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.places.length} địa điểm)
                    </option>
                  ))}
                </select>
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={newProfileName}
                    onChange={(e) => setNewProfileName(e.target.value)}
                    placeholder="Tên hồ sơ mới..."
                    className="flex-1 min-w-0 h-8 rounded-lg border border-slate-200 px-2.5 text-xs"
                  />
                  <button
                    type="button"
                    onClick={handleCreateProfile}
                    className="h-8 px-2.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold inline-flex items-center gap-1 shrink-0"
                  >
                    <Plus className="w-3.5 h-3.5" /> Tạo
                  </button>
                </div>
              </div>

              {/* Step 2: Days & Split */}
              <div className="space-y-2 min-w-0">
                <label className="text-xs font-bold uppercase tracking-wide text-slate-500 flex items-center gap-1.5">
                  <span className="w-5 h-5 rounded-full bg-blue-600 text-white text-[11px] inline-flex items-center justify-center">2</span>
                  Số ngày dữ liệu & Chia tập
                </label>
                <div className="grid grid-cols-4 gap-1.5">
                  {DAY_PRESETS.map((p) => (
                    <button
                      key={p.days}
                      type="button"
                      onClick={() => setTotalDays(p.days)}
                      className={`h-10 rounded-xl text-xs font-bold border transition ${
                        totalDays === p.days
                          ? 'bg-blue-600 text-white border-blue-600'
                          : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
                      }`}
                    >
                      {p.days} ngày
                    </button>
                  ))}
                </div>
                <p className="text-[11px] text-slate-500">
                  Phân tập chuẩn:{' '}
                  <strong className="text-slate-700">
                    {DAY_PRESETS.find((d) => d.days === totalDays)?.splitLabel || '67% TRAIN · 13% VAL · 20% TEST'}
                  </strong>
                </p>
              </div>

              {/* Step 3: Schedule Mode + Seed */}
              <div className="space-y-2 min-w-0">
                <label className="text-xs font-bold uppercase tracking-wide text-slate-500 flex items-center gap-1.5">
                  <span className="w-5 h-5 rounded-full bg-blue-600 text-white text-[11px] inline-flex items-center justify-center">3</span>
                  Cách tạo lịch trình & Seed
                </label>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => setScheduleMode('AUTO')}
                    className={`flex-1 h-10 rounded-xl text-xs font-semibold border transition ${
                      scheduleMode === 'AUTO'
                        ? 'bg-blue-50 text-blue-700 border-blue-300'
                        : 'bg-white text-slate-600 border-slate-200'
                    }`}
                  >
                    Tự động sinh (OSM)
                  </button>
                  <button
                    type="button"
                    onClick={() => setScheduleMode('MANUAL')}
                    className={`flex-1 h-10 rounded-xl text-xs font-semibold border transition ${
                      scheduleMode === 'MANUAL'
                        ? 'bg-blue-50 text-blue-700 border-blue-300'
                        : 'bg-white text-slate-600 border-slate-200'
                    }`}
                  >
                    Tự chỉnh từng ngày
                  </button>
                </div>
                <div className="flex items-center gap-2 text-xs text-slate-600">
                  <span>Seed tái lập:</span>
                  <input
                    type="number"
                    value={seed}
                    onChange={(e) => setSeed(Number(e.target.value) || 42)}
                    className="w-20 h-8 rounded-lg border border-slate-200 px-2 text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => setShowNoiseAdvanced((v) => !v)}
                    className="ml-auto text-xs font-semibold text-blue-600 hover:underline inline-flex items-center gap-1"
                  >
                    <Sliders className="w-3.5 h-3.5" /> Nhiễu GPS ({noiseCfg.noise_level})
                  </button>
                </div>
              </div>
            </div>

            {/* Optional GPS Noise Controls */}
            {showNoiseAdvanced && (
              <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                <div>
                  <span className="font-semibold text-slate-700 block mb-1">Mức nhiễu GPS</span>
                  <select
                    value={noiseCfg.noise_level}
                    onChange={(e) =>
                      setNoiseCfg({ ...noiseCfg, noise_level: e.target.value as LabNoiseConfig['noise_level'] })
                    }
                    className="w-full h-8 rounded-lg border border-slate-200 bg-white px-2"
                  >
                    <option value="none">Không nhiễu (0m)</option>
                    <option value="low">Thấp (~3.5m)</option>
                    <option value="medium">Trung bình (~9m)</option>
                    <option value="high">Cao (~20m)</option>
                  </select>
                </div>
                <div>
                  <span className="font-semibold text-slate-700 block mb-1">Chu kỳ lấy mẫu (giây)</span>
                  <input
                    type="number"
                    min={5}
                    max={60}
                    value={noiseCfg.sampling_interval_sec}
                    onChange={(e) =>
                      setNoiseCfg({ ...noiseCfg, sampling_interval_sec: Math.max(5, Number(e.target.value) || 15) })
                    }
                    className="w-full h-8 rounded-lg border border-slate-200 bg-white px-2"
                  />
                </div>
                <label className="flex items-center gap-2 cursor-pointer pt-5">
                  <input
                    type="checkbox"
                    checked={noiseCfg.gps_drift_enabled}
                    onChange={(e) => setNoiseCfg({ ...noiseCfg, gps_drift_enabled: e.target.checked })}
                  />
                  GPS Drift khi đứng yên
                </label>
                <label className="flex items-center gap-2 cursor-pointer pt-5">
                  <input
                    type="checkbox"
                    checked={noiseCfg.outlier_jump_enabled}
                    onChange={(e) => setNoiseCfg({ ...noiseCfg, outlier_jump_enabled: e.target.checked })}
                  />
                  Tiêm điểm nhảy Outlier
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseCfg.signal_loss_enabled}
                    onChange={(e) => setNoiseCfg({ ...noiseCfg, signal_loss_enabled: e.target.checked })}
                  />
                  Mất tín hiệu ngẫu nhiên
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={noiseCfg.out_of_order_enabled}
                    onChange={(e) => setNoiseCfg({ ...noiseCfg, out_of_order_enabled: e.target.checked })}
                  />
                  Timestamp sai thứ tự
                </label>
              </div>
            )}

            {/* Step 4: Scenario Picker */}
            <div className="space-y-2">
              <label className="text-xs font-bold uppercase tracking-wide text-slate-500 flex items-center gap-1.5">
                <span className="w-5 h-5 rounded-full bg-blue-600 text-white text-[11px] inline-flex items-center justify-center">4</span>
                Chọn kịch bản kiểm thử chèn vào tập TEST (Tuyệt đối không chèn vào TRAIN)
              </label>
              <div className="flex flex-wrap gap-1.5">
                {SCENARIO_CATALOG.map((sc) => {
                  const active = selectedScenarios.includes(sc.code);
                  return (
                    <button
                      key={sc.code}
                      type="button"
                      onClick={() => toggleScenario(sc.code)}
                      className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border transition ${
                        active
                          ? sc.expected
                            ? 'bg-rose-50 text-rose-700 border-rose-300'
                            : 'bg-blue-50 text-blue-700 border-blue-300'
                          : 'bg-white text-slate-500 border-slate-200 hover:bg-slate-50'
                      }`}
                    >
                      <span className="font-bold mr-1">[{sc.group}]</span>
                      {sc.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Optional Manual Schedule Editor */}
            {scheduleMode === 'MANUAL' && (
              <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-bold text-slate-800">
                    Trình chỉnh sửa lịch trình thủ công từng ngày
                  </span>
                  <button
                    type="button"
                    onClick={handleGenerateScheduleOnly}
                    disabled={runningPipeline}
                    className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                  >
                    Khởi tạo khung {totalDays} ngày để chỉnh tay
                  </button>
                </div>
                {activeSchedule && editingDay && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        value={editingDayIdx}
                        onChange={(e) => setEditingDayIdx(Number(e.target.value))}
                        className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold"
                      >
                        {activeSchedule.days.map((d) => (
                          <option key={d.id} value={d.day_index}>
                            Ngày {d.day_index + 1} ({d.virtual_date_vn}) · [{d.split_role}]
                            {d.anomalies.length > 0 ? ` · ${d.anomalies.length} sự kiện` : ''}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={handleManualToggleRest}
                        className={`h-9 px-3 rounded-lg text-xs font-semibold border ${
                          editingDay.is_rest_day
                            ? 'bg-amber-50 text-amber-800 border-amber-300'
                            : 'bg-white text-slate-700 border-slate-200'
                        }`}
                      >
                        {editingDay.is_rest_day ? 'Đang là Ngày nghỉ ở nhà' : 'Đặt làm Ngày nghỉ ở nhà'}
                      </button>
                      {editingDay.anomalies.length > 0 && (
                        <button
                          type="button"
                          onClick={handleManualClearDayAnomalies}
                          className="h-9 px-2.5 rounded-lg bg-white border border-rose-200 text-rose-600 text-xs font-semibold"
                        >
                          Gỡ {editingDay.anomalies.length} kịch bản ngày này
                        </button>
                      )}
                    </div>
                    {editingDay.split_role !== 'TRAIN' && (
                      <div className="flex flex-wrap gap-1.5">
                        {SCENARIO_CATALOG.slice(0, 6).map((sc) => (
                          <button
                            key={sc.code}
                            type="button"
                            onClick={() => handleManualInjectDayScenario(sc.code, sc.expected)}
                            className="px-2 py-1 rounded-md bg-white border border-slate-200 hover:border-blue-400 text-[11px] text-slate-700"
                          >
                            + {sc.label}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* Step 5–7: Action Bar */}
            <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100">
              <button
                type="button"
                disabled={runningPipeline || !selectedProfileId}
                onClick={() => handleRunFullTest(scheduleMode === 'MANUAL' && Boolean(activeSchedule))}
                className="h-10 px-4 rounded-xl bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-bold inline-flex items-center gap-2 shadow-sm"
              >
                <Zap className="w-4 h-4" />
                {runningPipeline
                  ? 'Đang chạy kiểm thử...'
                  : `Chạy kiểm thử ${totalDays} ngày (Sinh GPS → Học TRAIN → Chấm ${evalTargetSplit})`}
              </button>

              {activeRun && (
                <>
                  <button
                    type="button"
                    disabled={evaluating}
                    onClick={() => handleEvaluateOnly('VAL', selectedSensitivity)}
                    className="h-10 px-3 rounded-xl bg-amber-50 hover:bg-amber-100 text-amber-800 border border-amber-200 text-xs font-semibold"
                  >
                    Chỉnh ngưỡng trên VAL
                  </button>
                  <button
                    type="button"
                    disabled={evaluating}
                    onClick={() => handleEvaluateOnly('TEST', selectedSensitivity)}
                    className="h-10 px-3 rounded-xl bg-emerald-50 hover:bg-emerald-100 text-emerald-800 border border-emerald-200 text-xs font-semibold"
                  >
                    Chấm độc lập trên TEST
                  </button>
                  <button
                    type="button"
                    disabled={syncingDemo}
                    onClick={handleSyncToRoutinePage}
                    className="h-10 px-3 rounded-xl bg-white hover:bg-slate-50 text-slate-700 border border-slate-200 text-xs font-semibold inline-flex items-center gap-1.5"
                  >
                    <Send className="w-3.5 h-3.5 text-blue-600" />
                    {syncingDemo ? 'Đang đồng bộ...' : 'Đồng bộ sang /routine'}
                  </button>
                </>
              )}

              <div className="ml-auto flex items-center gap-1.5">
                {activeRun && (
                  <button
                    type="button"
                    onClick={handleDeleteCurrentRun}
                    className="h-9 px-2.5 rounded-lg border border-rose-200 text-rose-600 hover:bg-rose-50 text-xs font-semibold inline-flex items-center gap-1"
                    title="Xóa phiên chạy hiện tại"
                  >
                    <Trash2 className="w-3.5 h-3.5" /> Xóa phiên này
                  </button>
                )}
                <button
                  type="button"
                  onClick={handleDeleteAllSimData}
                  className="h-9 px-2.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100 text-xs font-semibold inline-flex items-center gap-1"
                  title="Dọn sạch toàn bộ dữ liệu mô phỏng trong Lab (không ảnh hưởng GPS thật)"
                >
                  <RotateCcw className="w-3.5 h-3.5" /> Dọn sạch Lab
                </button>
              </div>
            </div>

            {pipelineMessage && (
              <div className="rounded-xl bg-blue-50 border border-blue-200 px-3.5 py-2.5 text-xs font-medium text-blue-800 flex items-center gap-2">
                <Sparkles className="w-4 h-4 animate-pulse shrink-0" />
                {pipelineMessage}
              </div>
            )}
          </div>

          {/* Step 8: 4-Tab Visual Results Panel */}
          {activeRun && (
            <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-200 bg-slate-50/70">
                <div className="flex flex-wrap gap-1">
                  {[
                    { id: 'overview', label: '1. Tổng quan', icon: Sparkles },
                    { id: 'map', label: '2. Bản đồ', icon: MapIcon },
                    { id: 'timeline', label: '3. Timeline ngày', icon: Clock },
                    { id: 'benchmark', label: '4. Đánh giá thuật toán (A–H)', icon: BarChart3 },
                  ].map((t) => {
                    const Icon = t.icon;
                    return (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => setResultTab(t.id as typeof resultTab)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-semibold inline-flex items-center gap-1.5 transition ${
                          resultTab === t.id
                            ? 'bg-blue-600 text-white shadow-sm'
                            : 'text-slate-600 hover:bg-white hover:text-slate-900'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5" />
                        {t.label}
                      </button>
                    );
                  })}
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => navigate('/routine')}
                    className="px-2.5 py-1 rounded-lg text-xs font-semibold text-blue-700 bg-blue-50 hover:bg-blue-100 inline-flex items-center gap-1"
                  >
                    Mở trang Thói quen <ExternalLink className="w-3 h-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleExport('csv')}
                    className="px-2.5 py-1 rounded-lg text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 inline-flex items-center gap-1"
                  >
                    <Download className="w-3 h-3" /> CSV
                  </button>
                  <button
                    type="button"
                    onClick={() => handleExport('json')}
                    className="px-2.5 py-1 rounded-lg text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 inline-flex items-center gap-1"
                  >
                    <Download className="w-3 h-3" /> JSON
                  </button>
                </div>
              </div>

              {/* TAB 1: OVERVIEW */}
              {resultTab === 'overview' && (
                <div className="p-4 sm:p-5 space-y-4">
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                    <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200">
                      <div className="text-[11px] font-semibold text-slate-500">Số ngày mô phỏng</div>
                      <div className="text-xl font-bold text-slate-900 mt-0.5">{activeRun.total_days} ngày</div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        {activeSchedule
                          ? `${activeSchedule.train_days} TRAIN · ${activeSchedule.val_days} VAL · ${activeSchedule.test_days} TEST`
                          : 'Virtual Time'}
                      </div>
                    </div>
                    <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200">
                      <div className="text-[11px] font-semibold text-slate-500">Bản ghi GPS (GT / Raw)</div>
                      <div className="text-xl font-bold text-slate-900 mt-0.5">
                        {activeRun.total_raw_points.toLocaleString()}
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        Ground Truth: {activeRun.total_gt_points.toLocaleString()} điểm
                      </div>
                    </div>
                    <div className="p-3.5 rounded-xl bg-emerald-50/70 border border-emerald-200">
                      <div className="text-[11px] font-semibold text-emerald-700">Đã học từ tập TRAIN</div>
                      <div className="text-xl font-bold text-emerald-900 mt-0.5">
                        {activeRun.learned_routine?.familiar_places?.length ?? 0} địa điểm ·{' '}
                        {activeRun.learned_routine?.familiar_routes?.length ?? 0} tuyến
                      </div>
                      <div className="text-[11px] text-emerald-700 mt-0.5">
                        Trạng thái: {activeRun.learned_routine?.status || 'Chưa chạy'} · Rời{' '}
                        {activeRun.learned_routine?.typical_exit_str || '--:--'} / Về{' '}
                        {activeRun.learned_routine?.typical_return_str || '--:--'}
                      </div>
                    </div>
                    <div className="p-3.5 rounded-xl bg-blue-50/70 border border-blue-200">
                      <div className="text-[11px] font-semibold text-blue-700">Kết quả phát hiện ({latestEval?.details?.target_split || 'TEST'})</div>
                      <div className="text-xl font-bold text-blue-900 mt-0.5">
                        {latestEval ? `TP ${latestEval.tp} · FP ${latestEval.fp} · FN ${latestEval.fn}` : 'Chưa chấm'}
                      </div>
                      <div className="text-[11px] text-blue-700 mt-0.5">
                        {latestEval
                          ? `F1: ${(latestEval.f1_score * 100).toFixed(1)}% · Trễ TB: ${latestEval.avg_detection_latency_sec}s`
                          : 'Bấm Chấm độc lập trên TEST'}
                      </div>
                    </div>
                  </div>

                  {latestEval?.details?.data_leakage_check && (
                    <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3.5 text-xs text-emerald-900 space-y-1">
                      <div className="font-bold flex items-center gap-1.5">
                        <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                        Xác minh chống Data Leakage & Chạy đúng Service Production
                      </div>
                      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px]">
                        <span>
                          Thời gian TRAIN &lt; TEST:{' '}
                          <strong>{latestEval.details.data_leakage_check.temporal_split_valid ? 'Hợp lệ' : 'Lỗi'}</strong>
                        </span>
                        <span>
                          Bất thường trong TRAIN:{' '}
                          <strong>{latestEval.details.data_leakage_check.train_anomalies_injected}</strong>
                        </span>
                        <span>
                          Sandbox cách ly:{' '}
                          <strong>{latestEval.details.data_leakage_check.isolated_sandbox_used ? 'SQLite In-Memory' : 'Không'}</strong>
                        </span>
                        <span>
                          Production Services:{' '}
                          <strong>{latestEval.details.data_leakage_check.production_services_invoked.join(' → ')}</strong>
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* TAB 2: MAP */}
              {resultTab === 'map' && (
                <div className="p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Calendar className="w-4 h-4 text-slate-500" />
                      <select
                        value={viewDayIdx}
                        onChange={(e) => setViewDayIdx(Number(e.target.value))}
                        className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold"
                      >
                        {(activeSchedule?.days || []).map((d) => (
                          <option key={d.id} value={d.day_index}>
                            Ngày {d.day_index + 1} ({d.virtual_date_vn}) · [{d.split_role}]
                            {d.anomalies.length > 0 ? ` · ${d.anomalies.map((a) => a.scenario_code).join(', ')}` : ''}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={() => setPlayState((s) => (s === 'playing' ? 'paused' : 'playing'))}
                        className="h-9 px-3 rounded-lg bg-blue-600 text-white text-xs font-semibold inline-flex items-center gap-1"
                      >
                        {playState === 'playing' ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                        {playState === 'playing' ? 'Tạm dừng' : 'Phát lại'}
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-2 text-xs">
                      <label className="inline-flex items-center gap-1 cursor-pointer">
                        <input type="checkbox" checked={showTodayPath} onChange={(e) => setShowTodayPath(e.target.checked)} />
                        Hành trình GT
                      </label>
                      <label className="inline-flex items-center gap-1 cursor-pointer">
                        <input type="checkbox" checked={showRawLayer} onChange={(e) => setShowRawLayer(e.target.checked)} />
                        GPS nhiễu
                      </label>
                      <label className="inline-flex items-center gap-1 cursor-pointer">
                        <input type="checkbox" checked={showFamiliarRoutes} onChange={(e) => setShowFamiliarRoutes(e.target.checked)} />
                        Tuyến quen
                      </label>
                      <label className="inline-flex items-center gap-1 cursor-pointer">
                        <input type="checkbox" checked={showLearnedZones} onChange={(e) => setShowLearnedZones(e.target.checked)} />
                        Địa điểm học
                      </label>
                    </div>
                  </div>
                  <div className="h-[460px] rounded-xl overflow-hidden border border-slate-200">
                    <GpsMap
                      latestLocation={mapData.latest}
                      historyRecords={mapData.history}
                      geofences={learnedMapZones}
                      filteredPolylines={mapData.famOverlay.length >= 2 ? [mapData.famOverlay] : []}
                      matchedPolylines={mapData.primaryLine.length >= 2 ? [mapData.primaryLine] : []}
                      showMapMatched={true}
                      isSimulated={true}
                      deviceName={`Mô phỏng · Ngày ${viewDayIdx + 1} (${dayStream?.split_role || ''})`}
                      heightClass="h-[460px]"
                    />
                  </div>
                </div>
              )}

              {/* TAB 3: DAILY TIMELINE */}
              {resultTab === 'timeline' && (
                <div className="p-4 sm:p-5 space-y-3">
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <select
                      value={viewDayIdx}
                      onChange={(e) => setViewDayIdx(Number(e.target.value))}
                      className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold"
                    >
                      {(activeSchedule?.days || []).map((d) => (
                        <option key={d.id} value={d.day_index}>
                          Ngày {d.day_index + 1} ({d.virtual_date_vn}) · [{d.split_role}]
                        </option>
                      ))}
                    </select>
                    <span className="text-xs text-slate-500">
                      Tổng {dayStream?.timeline?.length ?? 0} chặng hoạt động & sự kiện
                    </span>
                  </div>

                  <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl overflow-hidden">
                    {(dayStream?.timeline || []).map((item) => {
                      const isAnom = item.anomaly_label && item.anomaly_label !== 'NORMAL';
                      return (
                        <div
                          key={item.id}
                          className={`p-3 flex items-center justify-between gap-3 text-xs ${
                            isAnom ? 'bg-rose-50/70' : 'bg-white'
                          }`}
                        >
                          <div className="flex items-center gap-3 min-w-0">
                            <span className="font-mono font-bold text-slate-700 shrink-0">
                              {item.start_time} – {item.end_time}
                            </span>
                            <div className="min-w-0">
                              <div className="font-semibold text-slate-900 truncate">{item.place_name}</div>
                              <div className="text-[11px] text-slate-500">
                                {item.activity_state} · {item.duration_min} phút
                                {item.is_alternative_route ? ' · Tuyến thay thế hợp lệ' : ''}
                              </div>
                            </div>
                          </div>
                          {isAnom && (
                            <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-rose-100 text-rose-700 shrink-0">
                              {item.anomaly_label}
                            </span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* TAB 4: BENCHMARK A-H */}
              {resultTab === 'benchmark' && (
                <div className="p-4 sm:p-5 space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-slate-600">Chạy so sánh cấu hình trên:</span>
                    <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
                      {(['VAL', 'TEST'] as const).map((sp) => (
                        <button
                          key={sp}
                          type="button"
                          onClick={() => setEvalTargetSplit(sp)}
                          className={`px-2.5 py-1 rounded-md text-xs font-bold ${
                            evalTargetSplit === sp ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600'
                          }`}
                        >
                          {sp}
                        </button>
                      ))}
                    </div>
                    {SENSITIVITY_PRESETS.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        disabled={evaluating}
                        onClick={() => handleEvaluateOnly(evalTargetSplit, p.id)}
                        className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-blue-50 hover:border-blue-300 text-xs font-semibold text-slate-700"
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>

                  {/* Metrics Table */}
                  <div className="overflow-x-auto border border-slate-200 rounded-xl">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-slate-50 text-slate-600 border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-3">Cấu hình</th>
                          <th className="py-2.5 px-2 text-right">TP/FP/TN/FN</th>
                          <th className="py-2.5 px-2 text-right">Precision</th>
                          <th className="py-2.5 px-2 text-right">Recall</th>
                          <th className="py-2.5 px-2 text-right">F1</th>
                          <th className="py-2.5 px-2 text-right">FPR</th>
                          <th className="py-2.5 px-2 text-right">FP/Ngày</th>
                          <th className="py-2.5 px-2 text-right">Trễ TB / P90</th>
                          <th className="py-2.5 px-2 text-right">Unknown</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {evaluations.map((ev) => (
                          <tr key={ev.id} className="hover:bg-slate-50/70">
                            <td className="py-2.5 px-3 font-semibold text-slate-800">{ev.config_name}</td>
                            <td className="py-2.5 px-2 text-right font-mono">
                              {ev.tp}/{ev.fp}/{ev.tn}/{ev.fn}
                            </td>
                            <td className="py-2.5 px-2 text-right font-semibold text-blue-700">
                              {(ev.precision * 100).toFixed(1)}%
                            </td>
                            <td className="py-2.5 px-2 text-right font-semibold text-emerald-700">
                              {(ev.recall * 100).toFixed(1)}%
                            </td>
                            <td className="py-2.5 px-2 text-right font-bold">{(ev.f1_score * 100).toFixed(1)}%</td>
                            <td className="py-2.5 px-2 text-right">{(ev.fpr * 100).toFixed(1)}%</td>
                            <td className="py-2.5 px-2 text-right">{ev.false_alerts_per_day.toFixed(2)}</td>
                            <td className="py-2.5 px-2 text-right font-mono">
                              {ev.avg_detection_latency_sec}s / {ev.details?.p90_detection_latency_sec ?? 0}s
                            </td>
                            <td className="py-2.5 px-2 text-right">{(ev.unknown_rate * 100).toFixed(1)}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Per-Scenario Breakdown */}
                  {latestEval?.details?.scenario_breakdown && (
                    <div className="space-y-2">
                      <h3 className="text-xs font-bold text-slate-700 flex items-center gap-1.5">
                        <ListChecks className="w-4 h-4 text-blue-600" />
                        Phân rã theo từng kịch bản (Chi tiết sự kiện)
                      </h3>
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                        {Object.entries(latestEval.details.scenario_breakdown).map(([code, m]) => {
                          const ok = m.fp === 0 && m.fn === 0;
                          return (
                            <div
                              key={code}
                              className={`p-2.5 rounded-xl border text-xs flex items-center justify-between ${
                                ok ? 'bg-emerald-50/50 border-emerald-200' : 'bg-amber-50/60 border-amber-200'
                              }`}
                            >
                              <span className="font-semibold text-slate-800 truncate">{code}</span>
                              <span className="font-mono text-[11px] shrink-0 ml-2">
                                TP:{m.tp} FP:{m.fp} TN:{m.tn} FN:{m.fn}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {/* Silent New Places & Missed Events */}
                  {latestEval?.details?.silent_new_places && latestEval.details.silent_new_places.length > 0 && (
                    <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs">
                      <div className="font-bold text-slate-700 mb-1">
                        Địa điểm mới ghi nhận im lặng (Phương án B – 0 cảnh báo):{' '}
                        {latestEval.details.silent_new_places.length} sự kiện
                      </div>
                      <div className="text-[11px] text-slate-600 space-y-0.5">
                        {latestEval.details.silent_new_places.slice(0, 5).map((sp, i) => (
                          <div key={i}>
                            • Ngày {sp.day_index + 1} ({sp.virtual_date_vn}): {sp.title_vi}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {latestEval?.details?.missed_events && latestEval.details.missed_events.length > 0 && (
                    <div className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-xs">
                      <div className="font-bold text-amber-800 flex items-center gap-1 mb-1">
                        <AlertTriangle className="w-3.5 h-3.5" /> Sự kiện bỏ sót ({latestEval.details.missed_events.length})
                      </div>
                      {latestEval.details.missed_events.map((m, i) => (
                        <div key={i} className="text-[11px] text-amber-900">
                          • Ngày {m.day_index + 1} ({m.gt_scenario}): {m.reason}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
