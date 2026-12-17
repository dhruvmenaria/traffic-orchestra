"""Camera-motion estimation on SYNTHETIC frames (a random texture moved by a known transform, plus moving blobs)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from fixtures import obs
from traffic_orchestra.analytics import StationaryEstimator
from traffic_orchestra.motion import IDENTITY, apply, estimate_motion

W, H = 640, 360


def _texture(seed=0, w=W + 200, h=H + 200):
    rng = np.random.default_rng(seed)
    t = rng.integers(0, 255, (h // 4, w // 4), dtype=np.uint8)
    t = cv2.resize(t, (w, h), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(t, (3, 3), 0)


def _scene(n, drift=(0.5, -0.4), zoom_per_frame=0.0, blobs=True):
    """Frame i shows the texture moved by drift*i (and scaled by 1+zoom*i about the centre). The true
    frame->reference map is the inverse of that motion. Two bright 'vehicles' cross the scene independently."""
    tex = _texture()
    frames, truth, boxes = [], [], []
    cx, cy = W / 2, H / 2
    for i in range(n):
        s = 1.0 + zoom_per_frame * i
        dx, dy = drift[0] * i, drift[1] * i
        # forward map reference -> frame: x' = s (x - c) + c + d
        fwd = np.array([[s, 0, (1 - s) * cx + dx], [0, s, (1 - s) * cy + dy]], np.float64)
        canvas = cv2.warpAffine(tex[100:100 + H, 100:100 + W], fwd, (W, H), borderMode=cv2.BORDER_REFLECT)
        bx = []
        if blobs:
            for k, (x0, y0, vx) in enumerate(((40, 120, 7.0), (600, 250, -9.0))):
                x = x0 + vx * i
                x1, y1, x2, y2 = int(x), y0, int(x) + 70, y0 + 40
                cv2.rectangle(canvas, (x1, y1), (x2, y2), 255 - 80 * k, -1)
                cv2.rectangle(canvas, (x1 + 10, y1 + 8), (x2 - 10, y2 - 8), 30, -1)
                bx.append((x1, y1, x2, y2))
        inv = cv2.invertAffineTransform(fwd)
        frames.append(canvas)
        truth.append(inv)
        boxes.append(bx)
    return frames, truth, boxes


def _residual(est, truth, pts=((100, 80), (540, 80), (320, 180), (100, 300), (540, 300))):
    return max(np.hypot(*(np.subtract(apply(e, *p), apply(t, *p)))) for e, t in zip(est, truth) for p in pts)


def test_recovers_drift_despite_moving_vehicles():
    frames, truth, boxes = _scene(120)
    res = estimate_motion(frames, 1.0, lambda i: boxes[i])
    assert all(res.reliable)
    assert _residual(res.transforms, truth) < 0.5  # px, over 60 px of drift
    s = res.summary(W, H)
    assert s["camera_moved"] and 70 < s["max_displacement_px"] < 80


def test_recovers_slow_zoom():
    frames, truth, boxes = _scene(90, drift=(0.2, 0.1), zoom_per_frame=0.0004)
    res = estimate_motion(frames, 1.0, lambda i: boxes[i])
    assert _residual(res.transforms, truth) < 0.7
    lo, hi = res.summary(W, H)["scale_range"]
    assert lo < 0.975  # frame->reference shrinks as the camera zooms in (1/1.036)


def test_downscaled_input_returns_working_pixel_transforms():
    frames, truth, boxes = _scene(60)
    small = [cv2.resize(f, (W // 2, H // 2), interpolation=cv2.INTER_AREA) for f in frames]
    res = estimate_motion(small, 0.5, lambda i: boxes[i])
    assert _residual(res.transforms, truth) < 1.0


def test_static_camera_is_identity_and_not_flagged():
    frames, truth, boxes = _scene(60, drift=(0.0, 0.0))
    res = estimate_motion(frames, 1.0, lambda i: boxes[i])
    assert _residual(res.transforms, [IDENTITY] * len(truth)) < 0.2
    assert res.summary(W, H)["camera_moved"] is False


def test_featureless_frames_fall_back_to_previous_transform():
    flat = [np.full((H, W), 120, np.uint8) for _ in range(10)]
    res = estimate_motion(flat, 1.0)
    assert len(res.transforms) == 10
    assert not any(res.reliable[1:])
    assert all(np.allclose(m, IDENTITY) for m in res.transforms)


def test_parked_vehicle_under_drifting_camera_is_stationary_only_with_compensation():
    """Regression for the E18 clip: the camera drifted ~2 px/s; a parked car moved in IMAGE space only."""
    fps = 30.0
    drift = (2.0 / fps, -2.0 / fps)  # px per frame
    est_plain = StationaryEstimator(fps, 1.0, 0.08, 3.0)
    est_comp = StationaryEstimator(fps, 1.0, 0.08, 3.0)
    for i in range(int(20 * fps)):
        # the car is fixed in the scene at (300, 300); the camera motion moves it in the image
        ox, oy = drift[0] * i, drift[1] * i
        o = obs(i, fps, 7, 300 + ox, 300 + oy, h=30)
        cam = np.array([[1, 0, -ox], [0, 1, -oy]], np.float64)  # frame -> reference
        est_plain.update(o)
        est_comp.update(o, apply(cam, *o.anchor))
    est_plain.finish()
    est_comp.finish()
    assert est_plain.episodes == []
    assert len(est_comp.episodes) == 1 and est_comp.episodes[0].stationary_s == pytest.approx(19.0, abs=0.3)


def test_camera_motion_grading_uses_measured_real_clip_values():
    from traffic_orchestra.pipeline import grade_camera_motion

    static = grade_camera_motion({"camera_moved": False, "max_displacement_frac_of_diagonal": 0.001, "scale_range": [1, 1]})
    assert static["level"] == "none" and "warning" not in static
    # E18 Lysaker (measured): 84 px drift = 5.7% of the diagonal, scale 0.997-1.001 -> moderate
    e18 = grade_camera_motion({"camera_moved": True, "max_displacement_px": 84.3, "max_displacement_frac_of_diagonal": 0.0574,
                               "scale_range": [0.9969, 1.0009], "compensated": ["stationary_estimate"]})
    assert e18["level"] == "moderate" and "compensates" in e18["warning"] and "handheld" not in e18["warning"]
    # Berlin handheld night clip (measured): 164 px = 11%, scale 0.955-1.033 -> strong
    berlin = grade_camera_motion({"camera_moved": True, "max_displacement_px": 163.7, "max_displacement_frac_of_diagonal": 0.1115,
                                  "scale_range": [0.9546, 1.0333], "compensated": []})
    assert berlin["level"] == "strong" and "handheld" in berlin["warning"] and "switched off" in berlin["warning"]
