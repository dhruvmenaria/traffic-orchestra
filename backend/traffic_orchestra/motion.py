"""Global camera-motion estimation for "fixed" cameras that drift, shake or zoom slightly.

Real-world fixed cameras are rarely perfectly still. On the E18 validation clip the scene drifted about 60 px over
30 s, which hid a parked car from the stationary estimate. This module estimates, for every frame, the similarity
transform (translation + rotation + uniform scale) that maps that frame's pixel coordinates back to the reference
frame (frame 0):

* Background corners are detected on a keyframe (skipping pixels under tracked vehicle boxes), tracked into the
  current frame with pyramidal Lucas-Kanade optical flow, and checked with a forward-backward consistency test.
* Points that land on tracked vehicles are dropped. ``cv2.estimateAffinePartial2D`` with RANSAC fits the transform,
  so the remaining moving objects become outliers.
* The keyframe is refreshed when the inlier count falls or every ``rekey_every`` frames, and transforms are chained.
* A frame whose fit fails keeps the previous transform and is marked unreliable.

All transforms are 2x3 matrices in working-frame pixels: ref_xy = M[:, :2] @ xy + M[:, 2].
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

import cv2
import numpy as np

Box = tuple[float, float, float, float]
IDENTITY = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], np.float64)


def _compose(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Return the 2x3 transform x -> a(b(x))."""
    A = np.vstack([a, [0, 0, 1]])
    B = np.vstack([b, [0, 0, 1]])
    return (A @ B)[:2]


def apply(m: np.ndarray, x: float, y: float) -> tuple[float, float]:
    return (float(m[0, 0] * x + m[0, 1] * y + m[0, 2]), float(m[1, 0] * x + m[1, 1] * y + m[1, 2]))


@dataclass
class MotionResult:
    transforms: list[np.ndarray]  # per frame, frame -> reference (working px)
    reliable: list[bool]
    inliers: list[int] = field(default_factory=list)

    def summary(self, width: int, height: int) -> dict:
        disp = []
        scales = []
        cx, cy = width / 2, height / 2
        for m in self.transforms:
            rx, ry = apply(m, cx, cy)
            disp.append(np.hypot(rx - cx, ry - cy))
            scales.append(float(np.sqrt(abs(np.linalg.det(m[:, :2])))))
        final = apply(self.transforms[-1], cx, cy) if self.transforms else (cx, cy)
        diag = float(np.hypot(width, height))
        max_disp = float(max(disp)) if disp else 0.0
        out = {
            "max_displacement_px": round(max_disp, 1),
            "max_displacement_frac_of_diagonal": round(max_disp / diag, 4),
            "final_offset_px": [round(cx - final[0], 1), round(cy - final[1], 1)],
            "scale_range": [round(min(scales), 4), round(max(scales), 4)] if scales else [1.0, 1.0],
            "unreliable_frames": int(sum(1 for r in self.reliable if not r)),
            "median_inliers": int(np.median(self.inliers)) if self.inliers else 0,
        }
        out["camera_moved"] = max_disp > 0.005 * diag
        return out


def _mask_without_boxes(shape: tuple[int, int], boxes: Sequence[Box], scale: float, pad: float = 6.0) -> np.ndarray:
    mask = np.full(shape, 255, np.uint8)
    for x1, y1, x2, y2 in boxes:
        cv2.rectangle(mask, (int(x1 * scale - pad), int(y1 * scale - pad)), (int(x2 * scale + pad), int(y2 * scale + pad)), 0, -1)
    return mask


def _inside_any(pts: np.ndarray, boxes: Sequence[Box], scale: float) -> np.ndarray:
    if len(boxes) == 0 or len(pts) == 0:
        return np.zeros(len(pts), bool)
    b = np.asarray(boxes, np.float32) * scale
    x, y = pts[:, 0:1], pts[:, 1:2]
    return ((x >= b[:, 0]) & (x <= b[:, 2]) & (y >= b[:, 1]) & (y <= b[:, 3])).any(axis=1)


def estimate_motion(
    frames: Iterable[np.ndarray],
    scale: float,
    boxes_per_frame: Callable[[int], Sequence[Box]] | None = None,
    max_corners: int = 400,
    min_inliers: int = 25,
    rekey_every: int = 150,
    cancel: Callable[[], bool] | None = None,
) -> MotionResult:
    """Estimate frame -> reference transforms.

    ``frames`` are grayscale uint8 images already downscaled by ``scale`` relative to the working frame.
    ``boxes_per_frame(i)`` returns tracked vehicle boxes in WORKING-frame pixels (or nothing).
    """
    boxes_of = boxes_per_frame or (lambda _i: ())
    lk = dict(winSize=(21, 21), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
    transforms: list[np.ndarray] = []
    reliable: list[bool] = []
    inliers_log: list[int] = []
    key_img = key_pts = None
    key_to_ref = IDENTITY.copy()
    key_index = 0
    prev = IDENTITY.copy()

    def detect(img: np.ndarray, i: int) -> np.ndarray | None:
        m = _mask_without_boxes(img.shape, boxes_of(i), scale)
        p = cv2.goodFeaturesToTrack(img, maxCorners=max_corners, qualityLevel=0.01, minDistance=7, mask=m, blockSize=7)
        return p.reshape(-1, 2).astype(np.float32) if p is not None else None

    for i, img in enumerate(frames):
        if cancel is not None and i % 30 == 0 and cancel():
            from .media import Cancelled

            raise Cancelled()
        if key_img is None:
            key_img, key_pts, key_index = img, detect(img, i), i
            transforms.append(IDENTITY.copy())
            reliable.append(True)
            inliers_log.append(len(key_pts) if key_pts is not None else 0)
            continue
        cur_to_ref, ok, n_in = prev, False, 0
        if key_pts is not None and len(key_pts) >= min_inliers:
            nxt, st, _ = cv2.calcOpticalFlowPyrLK(key_img, img, key_pts.reshape(-1, 1, 2), None, **lk)
            back, st2, _ = cv2.calcOpticalFlowPyrLK(img, key_img, nxt, None, **lk)
            nxt, back = nxt.reshape(-1, 2), back.reshape(-1, 2)
            good = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm(back - key_pts, axis=1) < 1.0)
            good &= ~_inside_any(nxt, boxes_of(i), scale)
            src, dst = nxt[good], key_pts[good]
            if len(src) >= min_inliers:
                m, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=1.0,
                                                     maxIters=2000, confidence=0.995)
                if m is not None and inl is not None and int(inl.sum()) >= min_inliers:
                    n_in = int(inl.sum())
                    # convert from the scaled frame to working pixels: M_w = S^-1 M_s S
                    mw = m.astype(np.float64).copy()
                    mw[:, 2] /= scale
                    cur_to_ref = _compose(key_to_ref, mw)
                    ok = True
        transforms.append(cur_to_ref)
        reliable.append(ok)
        inliers_log.append(n_in)
        prev = cur_to_ref
        initial = len(key_pts) if key_pts is not None else 0
        if (not ok) or n_in < max(min_inliers * 2, 0.4 * initial) or i - key_index >= rekey_every:
            key_img, key_pts, key_index, key_to_ref = img, detect(img, i), i, cur_to_ref
    return MotionResult(transforms, reliable, inliers_log)
