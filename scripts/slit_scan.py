"""Time-space ("slit-scan") image along the counting line, for MANUAL crossing counts.

Every frame of the working copy is sampled along the counting segment A->B; rows are stacked over time.
A vehicle crossing the line shows up as a blob; its position along the line separates carriageways.
Writes an unmarked image (label this first, blind) and a second image with the model's crossing events overlaid.

  python scripts/slit_scan.py JOB_DIR --start 0 --end 10 --out validation/
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_dir")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=10.0)
    ap.add_argument("--xscale", type=int, default=3, help="horizontal pixels per frame")
    ap.add_argument("--out", default="validation")
    args = ap.parse_args()
    jd = Path(args.job_dir)
    s = json.loads((jd / "outputs" / "summary.json").read_text())
    a, b = np.array(s["line"]["a_px"], float), np.array(s["line"]["b_px"], float)
    fps = s["clip"]["fps"]
    L = int(np.hypot(*(b - a)))
    u = np.linspace(0, 1, L)
    pts = a[None, :] + u[:, None] * (b - a)[None, :]
    mapx = pts[:, 0].astype(np.float32)[None, :]
    mapy = pts[:, 1].astype(np.float32)[None, :]
    cap = cv2.VideoCapture(str(jd / "work" / "working.mp4"))
    f0, f1 = int(args.start * fps), int(args.end * fps)
    cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
    cols = []
    for _ in range(f0, f1):
        ok, fr = cap.read()
        if not ok:
            break
        cols.append(cv2.remap(fr, mapx, mapy, cv2.INTER_LINEAR)[0])  # (L, 3) along the line
    cap.release()
    img = np.stack(cols, axis=1)  # (L, T, 3): y = position along line (A at top), x = time
    img = cv2.resize(img, (img.shape[1] * args.xscale, L * 1), interpolation=cv2.INTER_NEAREST)
    pad_top = 30
    canvas = np.full((L + pad_top + 20, img.shape[1] + 60, 3), 18, np.uint8)
    canvas[pad_top:pad_top + L, 60:] = img
    for sec in range(int(np.ceil(args.start)), int(args.end) + 1):
        x = 60 + int((sec - args.start) * fps * args.xscale)
        cv2.line(canvas, (x, pad_top - 6), (x, pad_top), (200, 200, 200), 1)
        cv2.putText(canvas, f"{sec}s", (x - 8, pad_top - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1, cv2.LINE_AA)
    cv2.putText(canvas, "A", (40, pad_top + 12), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (238, 211, 34), 1)
    cv2.putText(canvas, "B", (40, pad_top + L - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (238, 211, 34), 1)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{args.start:g}-{args.end:g}s"
    cv2.imwrite(str(out / f"slit_{tag}_blind.png"), canvas)
    marked = canvas.copy()
    with open(jd / "outputs" / "events.csv", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["event_type"] != "crossing":
                continue
            t = float(r["time_s"])
            if not args.start <= t < args.end:
                continue
            p = np.array([float(r["x_px"]), float(r["y_px"])])
            uu = float(np.dot(p - a, b - a) / np.dot(b - a, b - a))
            x = 60 + int((t - args.start) * fps * args.xscale)
            y = pad_top + int(uu * (L - 1))
            col = (238, 211, 34) if r["direction"] == "a" else (250, 139, 167)
            cv2.circle(marked, (x, y), 7, col, 2, cv2.LINE_AA)
            cv2.putText(marked, r["track_id"], (x + 8, y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, col, 1, cv2.LINE_AA)
    cv2.imwrite(str(out / f"slit_{tag}_with_model_events.png"), marked)
    print(f"slit image {canvas.shape[1]}x{canvas.shape[0]} -> {out}")


if __name__ == "__main__":
    main()
