"""Benchmark RF-DETR Nano on real frames: latency and vehicle-detection counts per input size.

Run: .venv/Scripts/python.exe scripts/bench_detector.py samples/e18_lysaker_02.mp4 --frames 20 --device cpu
Prints JSON; used to pick defaults recorded in RESEARCH.md.  Counts are raw detections, not accuracy.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("RF_HOME", str(ROOT / "models"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

VEHICLE_IDS = [3, 4, 6, 8]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--shapes", default="384,512,576")
    ap.add_argument("--compile", action="store_true")
    args = ap.parse_args()

    from rfdetr import RFDETRNano

    t0 = time.perf_counter()
    model = RFDETRNano(device=args.device)
    load_s = time.perf_counter() - t0

    cap = cv2.VideoCapture(args.video)
    frames = []
    step = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) // args.frames)
    for i in range(args.frames):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i * step)
        ok, f = cap.read()
        if ok:
            frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
    cap.release()

    results = {"device": args.device, "torch": torch.__version__, "cpu": platform.processor(),
               "threads": torch.get_num_threads(), "model_load_s": round(load_s, 2), "frames": len(frames), "runs": []}
    if args.device.startswith("cuda"):
        results["gpu"] = torch.cuda.get_device_name(0)
    for shape in [int(s) for s in args.shapes.split(",")]:
        predictor = model
        label = "eager"
        if args.compile:
            # compiled snapshots are fixed-resolution: rebuild per shape
            model.model_config.resolution = shape  # type: ignore[attr-defined]
            t1 = time.perf_counter()
            predictor = model.inference(compile=os.environ.get("BENCH_COMPILE", "1") == "1")
            label = f"inference(compile={os.environ.get('BENCH_COMPILE', '1') == '1'}) {time.perf_counter() - t1:.1f}s"
        for f in frames[:2]:
            predictor.predict(f, threshold=0.3, shape=(shape, shape), include_source_image=False)
        lat, n30, n50, confs = [], 0, 0, []
        for f in frames:
            if args.device.startswith("cuda"):
                torch.cuda.synchronize()
            ta = time.perf_counter()
            d = predictor.predict(f, threshold=0.3, shape=(shape, shape), include_source_image=False)
            if args.device.startswith("cuda"):
                torch.cuda.synchronize()
            lat.append((time.perf_counter() - ta) * 1000)
            d = d[np.isin(d.class_id, VEHICLE_IDS)]
            n30 += len(d)
            n50 += int((d.confidence >= 0.5).sum())
            confs.extend(d.confidence.tolist())
        results["runs"].append({
            "shape": shape, "mode": label,
            "ms_median": round(float(np.median(lat)), 1), "ms_p90": round(float(np.percentile(lat, 90)), 1),
            "fps_equiv": round(1000 / float(np.median(lat)), 2),
            "vehicles_per_frame_conf>=0.3": round(n30 / len(frames), 1),
            "vehicles_per_frame_conf>=0.5": round(n50 / len(frames), 1),
            "conf_quartiles": [round(float(q), 2) for q in np.percentile(confs, [25, 50, 75])] if confs else [],
        })
        print(json.dumps(results["runs"][-1]), flush=True)
    print(json.dumps(results, indent=2))
    out = ROOT / "spike_out"
    out.mkdir(exist_ok=True)
    (out / f"bench_{args.device.replace(':', '')}{'_compiled' if args.compile else ''}.json").write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
