"""The camera-motion limitation must be visible in BOTH exported videos when motion was detected, and only then."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from traffic_orchestra.pipeline import camera_note_for_video
from traffic_orchestra.render import HudPainter, RenderInputs


def _write_motion(job_dir: Path, summary: dict) -> None:
    (job_dir / "work").mkdir(parents=True, exist_ok=True)
    (job_dir / "work" / "camera_motion_summary.json").write_text(json.dumps(summary))


def test_camera_note_only_when_motion_was_detected(tmp_path):
    assert camera_note_for_video(tmp_path) is None  # no estimate at all (compensation off)
    _write_motion(tmp_path, {"camera_moved": False, "max_displacement_px": 0.5,
                             "max_displacement_frac_of_diagonal": 0.0003, "scale_range": [1.0, 1.0]})
    assert camera_note_for_video(tmp_path) is None
    _write_motion(tmp_path, {"camera_moved": True, "max_displacement_px": 84.3,
                             "max_displacement_frac_of_diagonal": 0.0574, "scale_range": [0.997, 1.001]})
    note = camera_note_for_video(tmp_path)
    assert "84 px" in note and "fixed to the image" in note and "Only stationary episodes" in note
    _write_motion(tmp_path, {"camera_moved": True, "max_displacement_px": 214.0,
                             "max_displacement_frac_of_diagonal": 0.146, "scale_range": [0.95, 1.04]})
    assert "approximate" in camera_note_for_video(tmp_path)


def _inputs(note: str | None) -> RenderInputs:
    tl = {"classes": ["car"], "crossings_a": {"car": [0]}, "crossings_b": {"car": [0]}, "visible": {"car": [0]},
          "stationary_now": [0], "n_frames": 1}
    return RenderInputs(working=Path("unused.mp4"), width=1280, height=720, fps=30.0, fps_rational="30/1", n_frames=1,
                        overlay_frames=[[]], events=[], timeline=tl, line_px=((0, 0), (1, 1)), label_a="Towards camera",
                        label_b="Away from camera", region_px=None, stationary_threshold_s=3.0, classes=["car"],
                        camera_note=note)


def test_annotated_hud_states_the_fixed_line_when_the_camera_moved():
    plain, noted = HudPainter(_inputs(None)), HudPainter(_inputs("Camera drifted up to 84 px: ..."))
    assert plain.cam_text is None and "fixed to the image" in noted.cam_text
    a = plain.paint(np.zeros((720, 1280, 3), np.uint8), 0)
    b = noted.paint(np.zeros((720, 1280, 3), np.uint8), 0)
    band = slice(14 + plain.h + 2, 14 + noted.h)  # the extra line below the plain panel
    assert not a[band].any() and b[band].any()
    # amber text (BGR: high red and green, low blue) is present only in the noted HUD
    amber = (b[band][..., 2] > 150) & (b[band][..., 1] > 120) & (b[band][..., 0] < 90)
    assert amber.sum() > 50
