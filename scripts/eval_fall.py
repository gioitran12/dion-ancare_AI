"""Evaluate fall detection on labeled video clips and export annotated videos & snapshots.

Usage (inside Docker worker_rtm container):
    python -m scripts.eval_fall --input /media/eval/urfall --output /media/eval/output
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import time

import cv2

from ancare.inference.tracking import PersonTracker
from ancare.workers.camera import _draw_track


def infer_label(path: Path) -> str:
    name = path.name.lower()
    if name.startswith("fall"):
        return "fall"
    if name.startswith(("adl", "normal", "neg")):
        return "adl"
    return "unknown"


def load_estimator(model_name: str):
    if model_name == "rtmpose-s":
        from ancare.inference.rtmpose import RTMPoseEstimator
        return RTMPoseEstimator()
    from ancare.inference.pose import PoseEstimator
    return PoseEstimator()


def _to_h264(path: Path):
    """Re-encode mp4v output to browser-compatible H.264 when ffmpeg or avconvert is available."""
    tmp = path.with_suffix(".h264.mp4")
    if shutil.which("ffmpeg"):
        cmd = ["ffmpeg", "-y", "-i", str(path), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)]
    elif shutil.which("avconvert"):
        cmd = ["avconvert", "--preset", "Preset640x480", "--source", str(path), "--output", str(tmp), "--replace"]
    else:
        return
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
        tmp.replace(path)
    elif tmp.exists():
        tmp.unlink()


def draw_hud(frame, label, t, active_fall, events):
    h, w = frame.shape[:2]
    bar_h = max(26, min(36, round(h * 0.11)))
    scale = max(0.42, min(0.62, w / 540.0))
    thick = 1 if scale < 0.52 else 2
    banner_color = (28, 36, 220) if active_fall else (30, 38, 42)
    cv2.rectangle(frame, (0, 0), (w, bar_h), banner_color, -1)
    status = "FALL DETECTED!" if active_fall else f"OK ({len(events)} ev)"
    text = f"GT:{label.upper()} | {t:4.1f}s | {status}"
    cv2.putText(frame, text, (8, bar_h - 8), cv2.FONT_HERSHEY_SIMPLEX, scale, (245, 250, 250), thick, cv2.LINE_AA)


def evaluate_clip(path: Path, estimator, out_dir: Path, save_video: bool, crop_right: bool = False):
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    raw_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    width = raw_w - raw_w // 2 if crop_right else raw_w
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    label = infer_label(path)

    writer = None
    video_out = None
    if save_video:
        video_out = out_dir / "videos" / f"{path.stem}_ai.mp4"
        video_out.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(str(video_out), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))

    tracker = PersonTracker()
    tracks = []
    events = []
    snapshots = []
    idx = 0
    due = 0.0
    samples = 0
    infer_s = 0.0

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if crop_right:
                frame = frame[:, frame.shape[1] // 2:]
            t = idx / fps
            idx += 1
            emitted_now = []
            if t + 1e-8 >= due:
                due = t + 0.20
                t0 = time.perf_counter()
                poses = estimator.predict_many(frame, tracker.recent_poses)
                tracks = tracker.update(t, poses)
                infer_s += time.perf_counter() - t0
                samples += 1
                for tr in tracks:
                    if tr.onset is not None:
                        ev = {"onset_s": round(tr.onset, 2), "detected_s": round(t, 2), "track_id": tr.number}
                        events.append(ev)
                        emitted_now.append(ev)

            if writer is not None or emitted_now:
                annotated = frame.copy()
                active_fall = any(tr.detector.latched for tr in tracks) or bool(events)
                for tr in tracks:
                    _draw_track(annotated, tr)
                draw_hud(annotated, label, t, active_fall, events)
                if writer is not None:
                    writer.write(annotated)
                if emitted_now:
                    snap_dir = out_dir / "snapshots"
                    snap_dir.mkdir(parents=True, exist_ok=True)
                    snap_path = snap_dir / f"{path.stem}_ev{len(events)}.jpg"
                    cv2.imwrite(str(snap_path), annotated, [cv2.IMWRITE_JPEG_QUALITY, 88])
                    snapshots.append(snap_path.name)
    finally:
        cap.release()
        if writer is not None:
            writer.release()
            _to_h264(video_out)

    duration_s = idx / fps if fps > 0 else 0.0
    pending_at_eof = any(tr.detector.pending is not None for tr in tracker.tracks)
    predicted_fall = bool(events)
    if label == "fall":
        outcome = "TP" if predicted_fall else "FN"
    elif label == "adl":
        outcome = "FP" if predicted_fall else "TN"
    else:
        outcome = "EVENT" if predicted_fall else "NONE"

    return {
        "clip": path.name,
        "label": label,
        "duration_s": round(duration_s, 2),
        "samples": samples,
        "infer_fps": round(samples / infer_s, 2) if infer_s > 0 else 0.0,
        "total_ids": tracker.next_id - 1,
        "events": events,
        "pending_at_eof": pending_at_eof,
        "outcome": outcome,
        "video": video_out.name if video_out else None,
        "snapshots": snapshots,
    }


def main():
    parser = argparse.ArgumentParser(description="Benchmark Ancare fall detection on labeled clips")
    parser.add_argument("--input", required=True, help="Directory with .mp4 clips")
    parser.add_argument("--output", required=True, help="Directory for reports, videos, snapshots")
    parser.add_argument("--model", default="rtmpose-s", choices=("rtmpose-s", "keypointrcnn"))
    parser.add_argument("--no-video", action="store_true", help="Skip rendering annotated .mp4 files")
    parser.add_argument("--crop-right", action="store_true", help="Keep right RGB half (for side-by-side Depth+RGB datasets like UR Fall)")
    args = parser.parse_args()

    in_dir = Path(args.input)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    clips = sorted(in_dir.glob("*.mp4"))
    if not clips:
        raise SystemExit(f"No .mp4 files found in {in_dir}")

    estimator = load_estimator(args.model)
    results = []
    for clip in clips:
        row = evaluate_clip(clip, estimator, out_dir, save_video=not args.no_video, crop_right=args.crop_right)
        results.append(row)
        pend_tag = " [pending@EOF]" if (row["outcome"] == "FN" and row["pending_at_eof"]) else ""
        print(
            f"{row['clip']:20s} | GT={row['label']:4s} | {row['outcome']:2s} | "
            f"events={len(row['events'])} | ids={row['total_ids']:2d} | {row['infer_fps']:4.1f} FPS{pend_tag}",
            flush=True,
        )

    tp = sum(r["outcome"] == "TP" for r in results)
    fn = sum(r["outcome"] == "FN" for r in results)
    fp = sum(r["outcome"] == "FP" for r in results)
    tn = sum(r["outcome"] == "TN" for r in results)
    adl_hours = sum(r["duration_s"] for r in results if r["label"] == "adl") / 3600.0
    total_fp_events = sum(len(r["events"]) for r in results if r["label"] == "adl")
    avg_fps = sum(r["infer_fps"] for r in results) / len(results)
    latencies = [
        ev["detected_s"] - ev["onset_s"]
        for r in results
        if r["outcome"] == "TP"
        for ev in r["events"][:1]
    ]
    summary = {
        "model": estimator.version,
        "clips": len(results),
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "recall": round(tp / (tp + fn), 4) if (tp + fn) else None,
        "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
        "false_alarms_per_adl_hour": round(total_fp_events / adl_hours, 2) if adl_hours > 0 else None,
        "avg_confirm_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "avg_infer_fps": round(avg_fps, 2),
        "avg_ids_per_clip": round(sum(r["total_ids"] for r in results) / len(results), 2),
        "results": results,
    }
    (out_dir / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")

    lines = [
        f"# Báo cáo Benchmark Té ngã ({estimator.version})",
        "",
        f"- **Tổng số clip:** {len(results)} (`fall`: {tp + fn}, `adl`: {fp + tn})",
        f"- **Phát hiện đúng (TP / Recall):** {tp}/{tp + fn} ({(summary['recall'] or 0)*100:.1f}%)",
        f"- **Bỏ sót (FN):** {fn}",
        f"- **Báo nhầm trên clip sinh hoạt thường (FP):** {fp}/{fp + tn}",
        f"- **Độ chính xác (Precision):** {(summary['precision'] or 0)*100:.1f}%",
        f"- **Độ trễ xác nhận trung bình (từ lúc ngã → phát cảnh báo):** {summary['avg_confirm_latency_s']}s",
        f"- **Tốc độ suy luận CPU trung bình:** {summary['avg_infer_fps']} FPS",
        f"- **Số track ID trung bình / clip:** {summary['avg_ids_per_clip']}",
        "",
        "| Clip | Nhãn gốc | Kết quả | Thời lượng (s) | Sự kiện (onset → báo) | Số ID | FPS | Snapshot |",
        "|---|---|---|---:|---|---:|---:|---|",
    ]
    for r in results:
        ev_txt = ", ".join(f"{e['onset_s']}s→{e['detected_s']}s" for e in r["events"]) or "—"
        snaps = ", ".join(r["snapshots"]) or "—"
        lines.append(
            f"| {r['clip']} | {r['label']} | **{r['outcome']}** | {r['duration_s']} | {ev_txt} | {r['total_ids']} | {r['infer_fps']} | {snaps} |"
        )
    (out_dir / "report.md").write_text("\n".join(lines) + "\n")
    print("\n--- SUMMARY ---")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))


if __name__ == "__main__":
    main()
