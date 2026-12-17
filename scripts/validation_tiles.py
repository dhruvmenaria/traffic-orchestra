"""Make contact sheets for MANUAL crossing labelling of a short segment.

Crops the working video around the counting line, draws the line, and tiles frames every --step seconds with
timestamps. A human counts vehicles crossing the line per direction; compare with events.csv.

  python scripts/validation_tiles.py JOB_DIR --start 4 --end 10 --step 0.2 --out validation/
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
    ap.add_argument("--start", type=float, default=4.0)
    ap.add_argument("--end", type=float, default=10.0)
    ap.add_argument("--step", type=float, default=0.2)
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--rows", type=int, default=3)
    ap.add_argument("--out", default="validation")
    args = ap.parse_args()
    jd = Path(args.job_dir)
    s = json.loads((jd / "outputs" / "summary.json").read_text())
    a, b = s["line"]["a_px"], s["line"]["b_px"]
    W, H = s["clip"]["width"], s["clip"]["height"]
    pad = 150
    x1, x2 = int(max(0, min(a[0], b[0]) - pad)), int(min(W, max(a[0], b[0]) + pad))
    y1, y2 = int(max(0, min(a[1], b[1]) - 40)), int(min(H, max(a[1], b[1]) + 10))
    cap = cv2.VideoCapture(str(jd / "work" / "working.mp4"))
    fps = s["clip"]["fps"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tiles = []
    t = args.start
    while t <= args.end + 1e-6:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(t * fps)))
        ok, fr = cap.read()
        if not ok:
            break
        crop = fr[y1:y2, x1:x2].copy()
        cv2.line(crop, (int(a[0] - x1), int(a[1] - y1)), (int(b[0] - x1), int(b[1] - y1)), (238, 211, 34), 2, cv2.LINE_AA)
        crop = cv2.resize(crop, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
        cv2.rectangle(crop, (0, 0), (92, 24), (0, 0, 0), -1)
        cv2.putText(crop, f"{t:5.1f}s", (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(crop)
        t += args.step
    cap.release()
    per = args.cols * args.rows
    for si in range(0, len(tiles), per):
        chunk = tiles[si:si + per]
        while len(chunk) < per:
            chunk.append(np.zeros_like(tiles[0]))
        rows = [np.hstack(chunk[r * args.cols:(r + 1) * args.cols]) for r in range(args.rows)]
        cv2.imwrite(str(out / f"sheet_{si // per:02d}.jpg"), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 88])
    print(f"{len(tiles)} tiles -> {out}")


if __name__ == "__main__":
    main()
