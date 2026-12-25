"""
Read-only comprehensive analysis of real smartphone GPS records for Phase 2 preparation.
- Opens SQLite in read-only mode (never modifies or deletes raw data).
- Strictly separates real records (is_simulated = 0) from simulated records (is_simulated = 1).
- Exports real GPS CSV for research and generates SVG data-quality charts.
"""
import csv
import json
import math
import os
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "backend" / "elderly_care_gps.db"
RESEARCH_DIR = ROOT / "research"
CHARTS_DIR = RESEARCH_DIR / "charts"
CSV_OUT = RESEARCH_DIR / "real_gps_dataset_20261208.csv"
SUMMARY_JSON = RESEARCH_DIR / "analysis_summary.json"

EARTH_RADIUS_M = 6371000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def parse_utc(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    s = s.strip().replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def percentile(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    xs = sorted(values)
    k = (len(xs) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(xs[int(k)], 3)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


def basic_stats(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"count": 0, "mean": None, "median": None, "min": None, "max": None, "stdev": None, "p95": None}
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "stdev": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
        "p95": percentile(values, 95),
    }


def make_line_svg(
    title: str,
    subtitle: str,
    x_vals: List[float],
    series: List[Dict[str, Any]],
    x_label: str,
    y_label: str,
    hlines: Optional[List[Dict[str, Any]]] = None,
    width: int = 860,
    height: int = 380,
) -> str:
    ml, mr, mt, mb = 70, 30, 58, 56
    pw, ph = width - ml - mr, height - mt - mb

    all_y = [y for s in series for y in s["y"] if y is not None]
    if hlines:
        all_y.extend(h["y"] for h in hlines)
    ymin = 0.0
    ymax = max(all_y) * 1.12 if all_y else 1.0
    if ymax <= ymin:
        ymax = 1.0

    xmin = min(x_vals) if x_vals else 0.0
    xmax = max(x_vals) if x_vals else 1.0
    if xmax <= xmin:
        xmax = xmin + 1.0

    def sx(x: float) -> float:
        return ml + (x - xmin) / (xmax - xmin) * pw

    def sy(y: float) -> float:
        return mt + ph - (y - ymin) / (ymax - ymin) * ph

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{ml}" y="26" font-family="Segoe UI, Arial" font-size="16" font-weight="700" fill="#0f172a">{title}</text>',
        f'<text x="{ml}" y="44" font-family="Segoe UI, Arial" font-size="11.5" fill="#64748b">{subtitle}</text>',
    ]

    # Grid + Y ticks
    for i in range(6):
        yv = ymin + (ymax - ymin) * i / 5.0
        yp = sy(yv)
        parts.append(f'<line x1="{ml}" y1="{yp:.1f}" x2="{width - mr}" y2="{yp:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{ml - 8}" y="{yp + 4:.1f}" text-anchor="end" font-family="Segoe UI, Arial" font-size="10.5" fill="#475569">{yv:.1f}</text>')

    # X ticks
    for i in range(6):
        xv = xmin + (xmax - xmin) * i / 5.0
        xp = sx(xv)
        parts.append(f'<line x1="{xp:.1f}" y1="{mt}" x2="{xp:.1f}" y2="{mt + ph}" stroke="#f1f5f9" stroke-width="1"/>')
        parts.append(f'<text x="{xp:.1f}" y="{mt + ph + 18}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="10.5" fill="#475569">{xv:.1f}</text>')

    # Axes
    parts.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" stroke="#94a3b8" stroke-width="1.2"/>')
    parts.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{width - mr}" y2="{mt + ph}" stroke="#94a3b8" stroke-width="1.2"/>')
    parts.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 12}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="11.5" fill="#334155">{x_label}</text>')
    parts.append(f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="11.5" fill="#334155" transform="rotate(-90 18 {mt + ph / 2:.1f})">{y_label}</text>')

    # Threshold hlines
    if hlines:
        for h in hlines:
            yp = sy(h["y"])
            parts.append(
                f'<line x1="{ml}" y1="{yp:.1f}" x2="{width - mr}" y2="{yp:.1f}" stroke="{h["color"]}" stroke-width="1.2" stroke-dasharray="5,4"/>'
            )
            parts.append(
                f'<text x="{width - mr - 4}" y="{yp - 4:.1f}" text-anchor="end" font-family="Segoe UI, Arial" font-size="10" fill="{h["color"]}">{h["label"]}</text>'
            )

    # Series
    lx = ml + 10
    for s in series:
        pts = []
        for xv, yv in zip(x_vals, s["y"]):
            if yv is not None:
                pts.append(f"{sx(xv):.1f},{sy(yv):.1f}")
        if pts:
            parts.append(
                f'<polyline fill="none" stroke="{s["color"]}" stroke-width="2" points="{" ".join(pts)}"/>'
            )
            for p in pts:
                px, py = p.split(",")
                parts.append(f'<circle cx="{px}" cy="{py}" r="2.2" fill="{s["color"]}"/>')
        parts.append(f'<rect x="{lx}" y="{mt - 14}" width="12" height="4" fill="{s["color"]}"/>')
        parts.append(f'<text x="{lx + 16}" y="{mt - 9}" font-family="Segoe UI, Arial" font-size="10.5" fill="#334155">{s["name"]}</text>')
        lx += 165

    parts.append("</svg>")
    return "\n".join(parts)


def make_trajectory_svg(east_m: List[float], north_m: List[float], qualities: List[str]) -> str:
    width, height = 760, 520
    ml, mr, mt, mb = 70, 40, 58, 56
    pw, ph = width - ml - mr, height - mt - mb

    xmin, xmax = min(east_m), max(east_m)
    ymin, ymax = min(north_m), max(north_m)
    span = max(xmax - xmin, ymax - ymin, 10.0) * 1.12
    cx, cy = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
    # Equal aspect ratio in meters
    scale = min(pw, ph) / span

    def sx(e: float) -> float:
        return ml + pw / 2.0 + (e - cx) * scale

    def sy(n: float) -> float:
        return mt + ph / 2.0 - (n - cy) * scale

    q_colors = {
        "EXCELLENT": "#0d9488",
        "GOOD": "#2563eb",
        "MEDIUM": "#64748b",
        "POOR": "#d97706",
        "VERY_POOR": "#dc2626",
        "UNKNOWN": "#94a3b8",
    }

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{ml}" y="26" font-family="Segoe UI, Arial" font-size="16" font-weight="700" fill="#0f172a">Hanh trinh GPS That (He toa do tuong doi ENU theo met)</text>',
        f'<text x="{ml}" y="44" font-family="Segoe UI, Arial" font-size="11.5" fill="#64748b">Goc (0,0) la diem bat dau (da an danh toa do tuyet doi); mau diem theo muc chat luong accuracy</text>',
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="#f8fafc" stroke="#cbd5e1"/>',
    ]

    poly = " ".join(f"{sx(e):.1f},{sy(n):.1f}" for e, n in zip(east_m, north_m))
    parts.append(f'<polyline fill="none" stroke="#94a3b8" stroke-width="1.6" points="{poly}"/>')

    for i, (e, n, q) in enumerate(zip(east_m, north_m, qualities)):
        col = q_colors.get(q, "#64748b")
        r = 5 if i in (0, len(east_m) - 1) else 2.8
        parts.append(f'<circle cx="{sx(e):.1f}" cy="{sy(n):.1f}" r="{r}" fill="{col}" stroke="#ffffff" stroke-width="0.6"/>')

    parts.append(f'<text x="{sx(east_m[0]) + 8:.1f}" y="{sy(north_m[0]) + 4:.1f}" font-family="Segoe UI, Arial" font-size="11" font-weight="700" fill="#0f766e">START (0,0)</text>')
    parts.append(f'<text x="{sx(east_m[-1]) + 8:.1f}" y="{sy(north_m[-1]) + 4:.1f}" font-family="Segoe UI, Arial" font-size="11" font-weight="700" fill="#1d4ed8">END</text>')

    # Legend
    lx = ml
    for label, col in [("EXCELLENT <=10m", "#0d9488"), ("GOOD 10-30m", "#2563eb"), ("MEDIUM 30-50m", "#64748b"), ("POOR >50m", "#d97706")]:
        parts.append(f'<circle cx="{lx + 5}" cy="{height - 20}" r="4" fill="{col}"/>')
        parts.append(f'<text x="{lx + 14}" y="{height - 16}" font-family="Segoe UI, Arial" font-size="10.5" fill="#334155">{label}</text>')
        lx += 150

    parts.append("</svg>")
    return "\n".join(parts)


def main() -> None:
    RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    # 1. Devices inventory
    devices = [dict(r) for r in conn.execute("SELECT id, device_name, device_type, source_type, is_simulated, is_active, created_at, last_seen_at FROM devices ORDER BY created_at")]
    real_devices = [d for d in devices if not d["is_simulated"]]
    sim_devices = [d for d in devices if d["is_simulated"]]

    # 2. Strictly real records (is_simulated = 0)
    real_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT lr.*, d.device_name
            FROM location_records lr
            JOIN devices d ON d.id = lr.device_id
            WHERE lr.is_simulated = 0 AND d.is_simulated = 0
            ORDER BY lr.device_id, lr.recorded_at ASC
            """
        )
    ]
    sim_count = conn.execute("SELECT COUNT(*) FROM location_records WHERE is_simulated = 1").fetchone()[0]
    conn.close()

    # Check event_id duplicates
    event_ids = [r["event_id"] for r in real_rows]
    dup_event_ids = len(event_ids) - len(set(event_ids))

    # Group by device
    by_dev: Dict[str, List[Dict[str, Any]]] = {}
    for r in real_rows:
        by_dev.setdefault(r["device_id"], []).append(r)

    summary: Dict[str, Any] = {
        "database_path": str(DB_PATH),
        "total_devices": len(devices),
        "real_devices": [{"id": d["id"], "name": d["device_name"], "source_type": d["source_type"]} for d in real_devices],
        "simulated_devices_count": len(sim_devices),
        "real_records_total": len(real_rows),
        "simulated_records_total": sim_count,
        "duplicate_event_ids": dup_event_ids,
        "per_device": {},
    }

    csv_rows: List[List[Any]] = []

    for dev_id, recs in by_dev.items():
        dev_name = recs[0]["device_name"]
        t0 = parse_utc(recs[0]["recorded_at"])
        t_end = parse_utc(recs[-1]["recorded_at"])
        assert t0 is not None and t_end is not None
        duration_sec = (t_end - t0).total_seconds()

        dts: List[float] = []
        step_dists: List[float] = []
        derived_speeds: List[float] = []
        latencies: List[float] = []
        online_latencies: List[float] = []
        offline_latencies: List[float] = []
        accuracies: List[float] = []
        reported_speeds: List[float] = []

        missing = {
            "accuracy_m": 0,
            "altitude_m": 0,
            "speed_mps": 0,
            "heading_deg": 0,
            "session_id": 0,
        }
        quality_dist: Dict[str, int] = {}
        outlier_count = 0
        identical_coord_steps = 0
        identical_ts_steps = 0
        out_of_order_received = 0
        high_speed_steps_15 = []

        raw_distance_m = 0.0
        phase1_filtered_distance_m = 0.0
        segment_breaks_300s = 0
        gaps_over_30s = 0

        # For charts
        elapsed_min: List[float] = []
        acc_series: List[Optional[float]] = []
        dt_series: List[Optional[float]] = []
        lat_series: List[Optional[float]] = []
        der_spd_series: List[Optional[float]] = []
        rep_spd_series: List[Optional[float]] = []
        east_m: List[float] = []
        north_m: List[float] = []
        qualities: List[str] = []

        lat0, lon0 = recs[0]["latitude"], recs[0]["longitude"]
        m_per_deg_lat = 111320.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(lat0))

        prev_rec = None
        prev_valid = None
        prev_received = None

        for idx, r in enumerate(recs):
            rec_t = parse_utc(r["recorded_at"])
            rcv_t = parse_utc(r["received_at"])
            assert rec_t is not None and rcv_t is not None

            for k in missing:
                if r[k] is None:
                    missing[k] += 1

            q = r["quality_status"] or "UNKNOWN"
            quality_dist[q] = quality_dist.get(q, 0) + 1
            if r["is_outlier"]:
                outlier_count += 1
            if r["accuracy_m"] is not None:
                accuracies.append(float(r["accuracy_m"]))
            if r["speed_mps"] is not None:
                reported_speeds.append(float(r["speed_mps"]))

            lat_sec = (rcv_t - rec_t).total_seconds()
            latencies.append(lat_sec)
            if lat_sec < 30.0:
                online_latencies.append(lat_sec)
            else:
                offline_latencies.append(lat_sec)

            if prev_received is not None and rcv_t < prev_received:
                out_of_order_received += 1
            prev_received = rcv_t

            dt_sec: Optional[float] = None
            step_d: Optional[float] = None
            der_spd: Optional[float] = None

            if prev_rec is not None:
                prev_t = parse_utc(prev_rec["recorded_at"])
                assert prev_t is not None
                dt_sec = (rec_t - prev_t).total_seconds()
                step_d = haversine_m(prev_rec["latitude"], prev_rec["longitude"], r["latitude"], r["longitude"])
                raw_distance_m += step_d
                dts.append(dt_sec)
                step_dists.append(step_d)

                if dt_sec == 0:
                    identical_ts_steps += 1
                if step_d == 0:
                    identical_coord_steps += 1
                if dt_sec > 30:
                    gaps_over_30s += 1
                if dt_sec > 300:
                    segment_breaks_300s += 1
                if dt_sec > 0:
                    der_spd = step_d / dt_sec
                    derived_speeds.append(der_spd)
                    if der_spd > 15.0:
                        high_speed_steps_15.append({"index": idx, "dt_s": round(dt_sec, 2), "dist_m": round(step_d, 2), "speed_mps": round(der_spd, 2)})

            if not r["is_outlier"]:
                if prev_valid is not None:
                    pv_t = parse_utc(prev_valid["recorded_at"])
                    assert pv_t is not None
                    v_dt = (rec_t - pv_t).total_seconds()
                    if v_dt <= 300 and r["quality_status"] != "VERY_POOR" and prev_valid["quality_status"] != "VERY_POOR":
                        phase1_filtered_distance_m += haversine_m(
                            prev_valid["latitude"], prev_valid["longitude"], r["latitude"], r["longitude"]
                        )
                prev_valid = r

            prev_rec = r

            elapsed_min.append(round((rec_t - t0).total_seconds() / 60.0, 3))
            acc_series.append(r["accuracy_m"])
            dt_series.append(dt_sec)
            lat_series.append(lat_sec)
            der_spd_series.append(der_spd)
            rep_spd_series.append(r["speed_mps"])
            east_m.append((r["longitude"] - lon0) * m_per_deg_lon)
            north_m.append((r["latitude"] - lat0) * m_per_deg_lat)
            qualities.append(q)

            csv_rows.append([
                r["event_id"], r["device_id"], dev_name, r["session_id"] or "",
                r["source"], r["is_simulated"], r["latitude"], r["longitude"],
                "" if r["accuracy_m"] is None else r["accuracy_m"],
                "" if r["altitude_m"] is None else r["altitude_m"],
                "" if r["speed_mps"] is None else r["speed_mps"],
                "" if r["heading_deg"] is None else r["heading_deg"],
                r["quality_status"], r["is_outlier"], r["rejection_reason"] or "",
                rec_t.isoformat(), rcv_t.isoformat(),
                "" if dt_sec is None else round(dt_sec, 3),
                "" if step_d is None else round(step_d, 3),
                "" if der_spd is None else round(der_spd, 3),
                round(lat_sec, 3),
            ])

        # Stationary GPS Drift detection:
        # Find contiguous runs of >= 3 points where reported speed_mps == 0 OR step_d < 5.0m
        stationary_runs: List[List[int]] = []
        curr_run: List[int] = []
        for idx, r in enumerate(recs):
            is_stat = False
            if r["speed_mps"] is not None and float(r["speed_mps"]) <= 0.3:
                is_stat = True
            elif idx > 0 and step_dists[idx - 1] < 5.0 and (dts[idx - 1] >= 2.0):
                is_stat = True

            if is_stat:
                curr_run.append(idx)
            else:
                if len(curr_run) >= 3:
                    stationary_runs.append(curr_run)
                curr_run = []
        if len(curr_run) >= 3:
            stationary_runs.append(curr_run)

        drift_windows = []
        total_spurious_stationary_dist_m = 0.0
        for run in stationary_runs:
            sub = [recs[i] for i in run]
            c_lat = statistics.mean(p["latitude"] for p in sub)
            c_lon = statistics.mean(p["longitude"] for p in sub)
            radii = [haversine_m(c_lat, c_lon, p["latitude"], p["longitude"]) for p in sub]
            spurious_d = sum(
                haversine_m(sub[i - 1]["latitude"], sub[i - 1]["longitude"], sub[i]["latitude"], sub[i]["longitude"])
                for i in range(1, len(sub))
            )
            total_spurious_stationary_dist_m += spurious_d
            st_t0 = parse_utc(sub[0]["recorded_at"])
            st_t1 = parse_utc(sub[-1]["recorded_at"])
            assert st_t0 and st_t1
            drift_windows.append({
                "start_index": run[0],
                "end_index": run[-1],
                "point_count": len(run),
                "duration_sec": round((st_t1 - st_t0).total_seconds(), 1),
                "mean_radius_from_centroid_m": round(statistics.mean(radii), 2),
                "max_radius_from_centroid_m": round(max(radii), 2),
                "p95_radius_from_centroid_m": percentile(radii, 95),
                "spurious_cumulative_dist_m": round(spurious_d, 2),
                "mean_reported_accuracy_m": round(statistics.mean(p["accuracy_m"] for p in sub if p["accuracy_m"] is not None), 2),
            })

        straight_line_m = haversine_m(recs[0]["latitude"], recs[0]["longitude"], recs[-1]["latitude"], recs[-1]["longitude"])

        summary["per_device"][dev_name] = {
            "device_id": dev_id,
            "record_count": len(recs),
            "first_recorded_utc": t0.isoformat(),
            "last_recorded_utc": t_end.isoformat(),
            "duration_sec": round(duration_sec, 1),
            "duration_min": round(duration_sec / 60.0, 2),
            "sampling_interval_sec": basic_stats(dts),
            "gaps_over_30s": gaps_over_30s,
            "segment_breaks_over_300s": segment_breaks_300s,
            "accuracy_m": basic_stats(accuracies),
            "quality_distribution": quality_dist,
            "transmission_latency_sec": {
                "all": basic_stats(latencies),
                "online_under_30s": basic_stats(online_latencies),
                "offline_batch_ge_30s": basic_stats(offline_latencies),
            },
            "missing_fields": missing,
            "outlier_count_phase1": outlier_count,
            "derived_speed_mps": basic_stats(derived_speeds),
            "reported_speed_mps": basic_stats(reported_speeds),
            "high_speed_steps_over_15mps": high_speed_steps_15,
            "identical_coord_steps": identical_coord_steps,
            "identical_ts_steps": identical_ts_steps,
            "out_of_order_received": out_of_order_received,
            "distance_comparison": {
                "raw_haversine_m": round(raw_distance_m, 2),
                "phase1_filtered_m": round(phase1_filtered_distance_m, 2),
                "difference_m": round(raw_distance_m - phase1_filtered_distance_m, 2),
                "straight_line_displacement_m": round(straight_line_m, 2),
                "tortuosity_ratio": round(raw_distance_m / straight_line_m, 2) if straight_line_m > 0 else None,
                "avg_trip_speed_kmh": round((phase1_filtered_distance_m / 1000.0) / (duration_sec / 3600.0), 2) if duration_sec > 0 else None,
            },
            "stationary_drift": {
                "windows_detected": len(drift_windows),
                "total_spurious_distance_m": round(total_spurious_stationary_dist_m, 2),
                "windows": drift_windows,
            },
        }

        # Generate charts for the primary dataset
        if len(recs) >= 10:
            (CHARTS_DIR / "01_accuracy_over_time.svg").write_text(
                make_line_svg(
                    title="Sai so uoc tinh (accuracy_m) theo thoi gian — Du lieu GPS that",
                    subtitle="Luu y: Day la sai so do thiet bi/OS uoc luong, KHONG phai sai so thuc te so voi ground truth",
                    x_vals=elapsed_min,
                    series=[{"name": "accuracy_m (m)", "y": acc_series, "color": "#2563eb"}],
                    x_label="Thoi gian tu luc bat dau (phut)",
                    y_label="accuracy_m (met)",
                    hlines=[
                        {"y": 10.0, "label": "EXCELLENT (10m)", "color": "#0d9488"},
                        {"y": 30.0, "label": "GOOD (30m)", "color": "#0284c7"},
                        {"y": 50.0, "label": "MEDIUM (50m)", "color": "#d97706"},
                    ],
                ),
                encoding="utf-8",
            )
            (CHARTS_DIR / "02_sampling_interval_and_latency.svg").write_text(
                make_line_svg(
                    title="Do tre truyen du lieu (Latency) & Chu ky lay mau (dt)",
                    subtitle="Do tre cao (>30s) phan anh giai doan mat ket noi duoc luu dem IndexedDB va dong bo batch",
                    x_vals=elapsed_min,
                    series=[
                        {"name": "Latency (s)", "y": lat_series, "color": "#d97706"},
                        {"name": "Sampling dt (s)", "y": dt_series, "color": "#0d9488"},
                    ],
                    x_label="Thoi gian tu luc bat dau (phut)",
                    y_label="Giay (s)",
                ),
                encoding="utf-8",
            )
            (CHARTS_DIR / "03_speed_profile.svg").write_text(
                make_line_svg(
                    title="Toc do suy ra (Haversine/dt) vs Toc do thiet bi bao cao",
                    subtitle="Kiem tra tinh hop ly toc do va phat hien cac gai toc do nho duoi nguong 45 m/s",
                    x_vals=elapsed_min,
                    series=[
                        {"name": "Derived speed (m/s)", "y": der_spd_series, "color": "#2563eb"},
                        {"name": "Device speed (m/s)", "y": rep_spd_series, "color": "#0d9488"},
                    ],
                    x_label="Thoi gian tu luc bat dau (phut)",
                    y_label="Toc do (m/s)",
                ),
                encoding="utf-8",
            )
            (CHARTS_DIR / "04_trajectory_2d_meters.svg").write_text(
                make_trajectory_svg(east_m, north_m, qualities),
                encoding="utf-8",
            )

    # Export CSV (UTF-8 BOM)
    with open(CSV_OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "event_id", "device_id", "device_name", "session_id", "source", "is_simulated",
            "latitude", "longitude", "accuracy_m", "altitude_m", "speed_mps", "heading_deg",
            "quality_status", "is_outlier", "rejection_reason",
            "recorded_at_utc", "received_at_utc",
            "dt_sec", "step_distance_m", "derived_speed_mps", "latency_sec",
        ])
        w.writerows(csv_rows)

    SUMMARY_JSON.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
