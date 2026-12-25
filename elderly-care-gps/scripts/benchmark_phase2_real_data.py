"""
Read-only Phase 2 benchmark on the 102 real smartphone GPS records ('Đường về trọ').
- Runs all 6 algorithms (with and without independent Stationary Drift Suppression).
- Exports comparison summary JSON + CSV and generates an ENU overlay SVG chart.
- Never modifies or deletes raw database records.
"""
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from app.database.session import create_db_engine  # noqa: E402
from app.models import Device  # noqa: E402
from app.schemas.analysis import AnalysisCompareRequest, AnalysisParamsSchema  # noqa: E402
from app.services.analysis_service import AnalysisService  # noqa: E402
from app.utils.enu import LocalENUProjector  # noqa: E402

RESEARCH_DIR = ROOT / "research"
CHARTS_DIR = RESEARCH_DIR / "charts"
DB_FILE = ROOT / "backend" / "elderly_care_gps.db"
ALGORITHMS = ["raw", "phase1_rules", "moving_average", "median", "kalman_standard", "kalman_adaptive"]


def make_overlay_svg(comp_no_drift) -> str:
    raw_pts = comp_no_drift.results["raw"].points
    proj = LocalENUProjector(raw_pts[0].raw_latitude, raw_pts[0].raw_longitude)

    series_colors = {
        "raw": ("#94a3b8", "Raw GPS", "5,4"),
        "moving_average": ("#8b5cf6", "Moving Avg (w=3)", None),
        "median": ("#ec4899", "Median (w=3)", None),
        "kalman_standard": ("#f59e0b", "Std Kalman (R=10m)", None),
        "kalman_adaptive": ("#0d9488", "Adaptive-R Kalman", None),
    }

    all_e, all_n = [], []
    projected = {}
    for k in series_colors:
        pts = [p for p in comp_no_drift.results[k].points if not p.was_dropped]
        coords = [proj.to_enu(p.latitude, p.longitude) for p in pts]
        projected[k] = coords
        for e, n in coords:
            all_e.append(e)
            all_n.append(n)

    width, height = 820, 560
    ml, mr, mt, mb = 64, 32, 60, 56
    pw, ph = width - ml - mr, height - mt - mb
    xmin, xmax = min(all_e), max(all_e)
    ymin, ymax = min(all_n), max(all_n)
    span = max(xmax - xmin, ymax - ymin, 10.0) * 1.1
    cx, cy = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
    scale = min(pw, ph) / span

    def sx(e: float) -> float:
        return ml + pw / 2.0 + (e - cx) * scale

    def sy(n: float) -> float:
        return mt + ph / 2.0 - (n - cy) * scale

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{ml}" y="26" font-family="Segoe UI, Arial" font-size="16" font-weight="700" fill="#0f172a">So sanh quy dao Raw GPS vs cac bo loc Phase 2 (102 diem that, he ENU met)</text>',
        f'<text x="{ml}" y="44" font-family="Segoe UI, Arial" font-size="11.5" fill="#64748b">Da an danh toa do tuyet doi; luu y chua co Ground Truth de tinh RMSE tuyet doi</text>',
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="#f8fafc" stroke="#cbd5e1"/>',
    ]

    for k, (color, _label, dash) in series_colors.items():
        pts = projected[k]
        poly = " ".join(f"{sx(e):.1f},{sy(n):.1f}" for e, n in pts)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        w = "2.2" if k == "kalman_adaptive" else "1.6"
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="{w}"{dash_attr} points="{poly}"/>')

    lx = ml
    for k, (color, label, _dash) in series_colors.items():
        parts.append(f'<line x1="{lx}" y1="{height - 20}" x2="{lx + 16}" y2="{height - 20}" stroke="{color}" stroke-width="2.5"/>')
        parts.append(f'<text x="{lx + 22}" y="{height - 16}" font-family="Segoe UI, Arial" font-size="10.5" fill="#334155">{label}</text>')
        lx += 145

    parts.append("</svg>")
    return "\n".join(parts)


def main() -> None:
    RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    engine = create_db_engine(f"sqlite:///{DB_FILE.as_posix()}")
    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    try:
        dev = db.scalar(select(Device).where(Device.is_simulated.is_(False), Device.device_name == "Đường về trọ"))
        if not dev:
            raise RuntimeError("Khong tim thay thiet bi that 'Duong ve tro'")

        svc = AnalysisService(db)
        req_base = AnalysisCompareRequest(
            device_id=dev.id,
            algorithms=ALGORITHMS,
            params=AnalysisParamsSchema(stationary_drift_suppression=False),
        )
        comp_base = svc.compare_algorithms(dev, req_base)

        req_drift = AnalysisCompareRequest(
            device_id=dev.id,
            algorithms=ALGORITHMS,
            params=AnalysisParamsSchema(stationary_drift_suppression=True),
        )
        comp_drift = svc.compare_algorithms(dev, req_drift)

        rows = []
        for mode_label, comp in [("without_drift_guard", comp_base), ("with_drift_guard", comp_drift)]:
            for algo in ALGORITHMS:
                if mode_label == "with_drift_guard" and algo == "raw":
                    continue
                m = comp.results[algo].metrics
                rows.append({"mode": mode_label, **m.model_dump()})

        (RESEARCH_DIR / "phase2_comparison_real_102.json").write_text(
            json.dumps(
                {
                    "device_name": dev.device_name,
                    "record_count": comp_base.record_count,
                    "has_ground_truth": False,
                    "data_gaps_over_30s": len(comp_base.data_gaps),
                    "stationary_windows": comp_base.stationary_window_count,
                    "rows": rows,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        with open(RESEARCH_DIR / "phase2_comparison_real_102.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

        (CHARTS_DIR / "05_phase2_filter_comparison_enu.svg").write_text(
            make_overlay_svg(comp_base), encoding="utf-8"
        )

        print(json.dumps(rows, indent=2, ensure_ascii=False))
    finally:
        db.close()


if __name__ == "__main__":
    main()
