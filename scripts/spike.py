"""Phase-1 integration spike: RF-DETR Nano -> trackers ByteTrack -> supervision render -> FFmpeg MP4.

Run:  .venv/Scripts/python.exe scripts/spike.py samples/e18_lysaker_02.mp4 --frames 90
Writes into spike_out/.  This is a throwaway feasibility check, not part of the app.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("RF_HOME", str(ROOT / "models"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import psutil  # noqa: E402
import supervision as sv  # noqa: E402
import torch  # noqa: E402
from trackers import ByteTrackTracker  # noqa: E402

VEHICLE_IDS = {3: "car", 4: "motorcycle", 6: "bus", 8: "truck"}


def rss_mb() -> float:
    return psutil.Process().memory_info().rss / 1e6


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--frames", type=int, default=90)
    ap.add_argument("--shape", type=int, default=384, help="detector input side (multiple of 32)")
    ap.add_argument("--threshold", type=float, default=0.4)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compile", action="store_true", help="use model.inference(compile=True) snapshot")
    args = ap.parse_args()

    out = ROOT / "spike_out"
    out.mkdir(exist_ok=True)
    report: dict = {"torch": torch.__version__, "threads": torch.get_num_threads(), "device": args.device}

    t0 = time.perf_counter()
    from rfdetr import RFDETRNano

    model = RFDETRNano(device=args.device)
    report["model_load_s"] = round(time.perf_counter() - t0, 2)
    report["rss_after_load_mb"] = round(rss_mb())
    predictor = model
    if args.compile:
        t1 = time.perf_counter()
        predictor = model.inference(compile=True)
        report["compile_s"] = round(time.perf_counter() - t1, 2)

    cap = cv2.VideoCapture(args.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    tracker = ByteTrackTracker(frame_rate=fps)
    box = sv.BoxAnnotator(thickness=2)
    label = sv.LabelAnnotator(text_scale=0.5, text_padding=4)

    enc = subprocess.Popen(
        [
            "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
            "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / "spike.mp4"),
        ],
        stdin=subprocess.PIPE,
    )

    infer_ms: list[float] = []
    track_ms: list[float] = []
    n_det = n_tracked = 0
    ids: set[int] = set()
    classes_seen: dict[str, int] = {}
    for i in range(args.frames):
        ok, frame = cap.read()
        if not ok:
            break
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        ta = time.perf_counter()
        det = predictor.predict(rgb, threshold=args.threshold, shape=(args.shape, args.shape), include_source_image=False)
        tb = time.perf_counter()
        det = det[np.isin(det.class_id, list(VEHICLE_IDS))]
        tracked = tracker.update(det, timestamp=i / fps)
        tc = time.perf_counter()
        if i >= 3:  # skip warm-up frames
            infer_ms.append((tb - ta) * 1000)
            track_ms.append((tc - tb) * 1000)
        n_det += len(det)
        tracked = tracked[tracked.tracker_id >= 0]
        n_tracked += len(tracked)
        ids.update(int(t) for t in tracked.tracker_id)
        for c in det.class_id:
            classes_seen[VEHICLE_IDS[int(c)]] = classes_seen.get(VEHICLE_IDS[int(c)], 0) + 1
        labels = [f"#{t} {VEHICLE_IDS[int(c)]} {p:.2f}" for t, c, p in zip(tracked.tracker_id, tracked.class_id, tracked.confidence)]
        vis = box.annotate(frame.copy(), tracked)
        vis = label.annotate(vis, tracked, labels)
        if i == min(args.frames - 1, 45):
            cv2.imwrite(str(out / "spike_frame.png"), vis)
        enc.stdin.write(vis.tobytes())
    enc.stdin.close()
    enc.wait()
    cap.release()

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,pix_fmt,width,height,nb_frames:format=duration",
         "-of", "json", str(out / "spike.mp4")], capture_output=True, text=True, check=True)
    report.update(
        frames=i + 1, src_fps=fps, src_size=[w, h], detector_shape=args.shape, threshold=args.threshold,
        infer_ms_median=round(float(np.median(infer_ms)), 1), infer_ms_p90=round(float(np.percentile(infer_ms, 90)), 1),
        track_ms_median=round(float(np.median(track_ms)), 2), detections=n_det, tracked_rows=n_tracked,
        unique_ids=len(ids), classes_seen=classes_seen, peak_rss_mb=round(rss_mb()),
        encoder_rc=enc.returncode, output_probe=json.loads(probe.stdout),
    )
    print(json.dumps(report, indent=2))
    (out / f"spike_report_{args.device}_{args.shape}{'_compiled' if args.compile else ''}.json").write_text(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
