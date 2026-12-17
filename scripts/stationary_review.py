"""Visual review sheets for MANUAL checking of stationary episodes.

For every episode in outputs/summary.json, the frames at {start-1s, start, middle, end, end+1s} are warped into the
reference frame with the job's camera-motion transforms (so camera drift does not look like vehicle motion), cropped
around the vehicle, and tiled with the track's box drawn. A fixed red cross marks the episode's start position, so any
real movement is visible against it.

Optionally, --times renders whole-frame stabilised tiles at given times (e.g. red-light phases) to look for vehicles
that waited but were NOT reported (misses).

  python scripts/stationary_review.py JOB_DIR --out validation/stationary
  python scripts/stationary_review.py JOB_DIR --times 2,4,6,8,10 --out validation/stationary
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_dir")
    ap.add_argument("--out", default="validation/stationary")
    ap.add_argument("--times", default="", help="comma-separated seconds for whole-frame miss review")
    args = ap.parse_args()
    jd = Path(args.job_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    summary = json.loads((jd / "outputs" / "summary.json").read_text())
    ov = json.loads((jd / "work" / "overlay.json").read_text())
    fps, W, H = ov["fps"], ov["width"], ov["height"]
    cm = jd / "work" / "camera_motion.json"
    T = [np.array(m, np.float64).reshape(2, 3) for m in json.loads(cm.read_text())["transforms"]] if cm.exists() else None
    cap = cv2.VideoCapture(str(jd / "work" / "working.mp4"))

    def frame(fi: int) -> np.ndarray | None:
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, f = cap.read()
        return f if ok else None

    def stabilise(img: np.ndarray, fi: int) -> np.ndarray:
        return cv2.warpAffine(img, T[fi], (W, H)) if T is not None and fi < len(T) else img

    def box_of(fi: int, tid: int):
        return next((r for r in ov["frames"][fi] if r[0] == tid), None) if fi < len(ov["frames"]) else None

    for k, ep in enumerate(summary["stationary"]["items"]):
        tid = ep["track_id"]
        s0, s1 = int(ep["start_s"] * fps), int(ep["end_s"] * fps)
        b = box_of(s0, tid)
        if b is None:
            continue
        cx, cy = (b[2] + b[4]) / 2, b[5]
        if T is not None:
            cx, cy = (T[s0][0, 0] * cx + T[s0][0, 1] * cy + T[s0][0, 2], T[s0][1, 0] * cx + T[s0][1, 1] * cy + T[s0][1, 2])
        side = int(min(max(160, 4 * (b[5] - b[3])), H // 2, W // 2))
        x0, y0 = int(np.clip(cx - side, 0, W - 2 * side)), int(np.clip(cy - side, 0, H - 2 * side))
        tiles = []
        for label, fi in (("start-1s", s0 - int(fps)), ("start", s0), ("middle", (s0 + s1) // 2), ("end", s1),
                          ("end+1s", s1 + int(fps))):
            fi = int(np.clip(fi, 0, len(ov["frames"]) - 1))
            img = frame(fi)
            if img is None:
                continue
            img = img.copy()
            bb = box_of(fi, tid)
            if bb:
                cv2.rectangle(img, (bb[2], bb[3]), (bb[4], bb[5]), (0, 255, 0), 2)
            st = stabilise(img, fi)
            cv2.drawMarker(st, (int(cx), int(cy)), (0, 0, 255), cv2.MARKER_CROSS, 18, 2)
            crop = st[y0:y0 + 2 * side, x0:x0 + 2 * side]
            crop = cv2.resize(crop, (320, int(320 * crop.shape[0] / max(1, crop.shape[1]))))
            cv2.putText(crop, f"{label} {fi / fps:.1f}s", (5, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
            tiles.append(crop)
        h = min(t.shape[0] for t in tiles)
        sheet = np.hstack([t[:h] for t in tiles])
        name = f"episode_{k:02d}_track{tid}_{ep['class']}_{ep['start_s']:.1f}-{ep['end_s']:.1f}s.jpg"
        cv2.imwrite(str(out / name), sheet)
        print(name, f"stationary {ep['stationary_s']:.1f}s")

    if args.times:
        tiles = []
        for t in (float(v) for v in args.times.split(",")):
            fi = int(t * fps)
            img = frame(fi)
            if img is None:
                continue
            img = img.copy()
            for r in ov["frames"][fi]:
                col = (0, 191, 251) if r[7] >= summary["stationary"]["threshold_s"] else (200, 200, 200)
                cv2.rectangle(img, (r[2], r[3]), (r[4], r[5]), col, 2)
                cv2.putText(img, f"#{r[0]}", (r[2], r[3] - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1)
            img = cv2.resize(stabilise(img, fi), (640, int(640 * H / W)))
            cv2.putText(img, f"{t:.1f}s", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            tiles.append(img)
        rows = [np.hstack(tiles[i:i + 3] + [np.zeros_like(tiles[0])] * (3 - len(tiles[i:i + 3])))
                for i in range(0, len(tiles), 3)]
        cv2.imwrite(str(out / "miss_review.jpg"), np.vstack(rows))
        print("miss_review.jpg (amber boxes = currently reported stationary)")


if __name__ == "__main__":
    main()
