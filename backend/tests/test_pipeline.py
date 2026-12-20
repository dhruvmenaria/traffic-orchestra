"""Whole-pipeline tests (normalise -> track -> analytics -> render -> export) with a STUB detector.

The stub emits SYNTHETIC boxes on a generated test-pattern clip. It checks plumbing, timing, exports and
reconciliation only - it is NOT evidence that RF-DETR or the tracker work on real traffic.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
import supervision as sv

from media_fixtures import make_clip, needs_ffmpeg
from traffic_orchestra.media import Cancelled, pick_h264_encoder, probe
from traffic_orchestra.pipeline import OUTPUT_FILES, Progress, run_full, sha256_file
from traffic_orchestra.schemas import AnalysisConfig, LineConfig, RenderConfig

pytestmark = needs_ffmpeg


class StubDetector:
    """SYNTHETIC detector: car 1 moves top->bottom, car 2 bottom->top, crossing a horizontal mid line."""

    name = "stub (synthetic fixture)"

    def __init__(self, empty: bool = False):
        self.empty = empty
        self.calls = 0

    def detect(self, frame_bgr, threshold, class_ids, resolution):
        self.calls += 1
        h, w = frame_bgr.shape[:2]
        if self.empty:
            return sv.Detections.empty()
        i = self.calls - 1
        n = 90  # frames of travel
        f = min(1.0, i / n)
        y1 = 40 + f * (h - 80)  # anchor y for car 1 goes 40 -> h-40
        y2 = (h - 40) - f * (h - 80)
        boxes = np.array([[w * 0.3 - 30, y1 - 40, w * 0.3 + 30, y1], [w * 0.7 - 30, y2 - 40, w * 0.7 + 30, y2]], np.float32)
        return sv.Detections(xyxy=boxes, confidence=np.array([0.9, 0.85], np.float32), class_id=np.array([3, 8]))

    def describe(self):
        return {"detector": self.name, "device": "cpu"}


def _job(tmp_path: Path, seconds=4.0):
    src = make_clip(tmp_path / "clip.mp4", seconds=seconds, size="640x360", rate=30)
    jd = tmp_path / "job"
    jd.mkdir()
    (jd / "source.mp4").write_bytes(src.read_bytes())
    meta = {"probe": probe(src).to_dict(), "sha256": sha256_file(src), "stored_name": "source.mp4", "display_name": "clip.mp4"}
    return jd, meta


CFG = AnalysisConfig(line=LineConfig(a=(0.05, 0.5), b=(0.95, 0.5), label_a="Down", label_b="Up"))


def _run(jd, meta, cfg=CFG, det=None, cancel=lambda: False, rc=None):
    det = det or StubDetector()
    stages = []
    res = run_full(jd, meta, cfg, rc or RenderConfig(heatmap=True), encoder=pick_h264_encoder(), max_frames=3600,
                   min_free_mb=10, get_detector=lambda: det, prog=Progress(lambda s, o, f, m: stages.append((s, o))),
                   cancel=cancel)
    return res, det, stages


def test_full_pipeline_outputs_reconcile(tmp_path):
    jd, meta = _job(tmp_path)
    res, det, stages = _run(jd, meta)
    out = jd / "outputs"
    for name in OUTPUT_FILES:
        assert (out / name).exists(), name
    n = res["working"]["n_frames"]
    assert n == 120 and det.calls == 120
    # progress is monotonic and finishes at 1.0
    overall = [o for _, o in stages]
    assert overall == sorted(overall) and overall[-1] == pytest.approx(1.0)

    summary = json.loads((out / "summary.json").read_text())
    with open(out / "events.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    crossings = [r for r in rows if r["event_type"] == "crossing"]
    assert len(crossings) == summary["crossings"]["total"] == 2
    by_dir = {r["direction_label"]: 0 for r in crossings}
    for r in crossings:
        by_dir[r["direction_label"]] += 1
    assert by_dir == {k: v for k, v in summary["crossings"]["by_direction"].items() if v}
    assert {(r["direction_label"], r["class"]) for r in crossings} == {("Down", "car"), ("Up", "truck")}
    # crossings happen half-way through the 90-frame travel: ~1.5 s
    for r in crossings:
        assert 1.3 < float(r["time_s"]) < 1.7

    tl = json.loads((jd / "work" / "timeline.json").read_text())
    assert tl["crossings_a"]["car"][0] == 0 and tl["crossings_a"]["car"][-1] == 1  # time-aligned, not final totals

    from traffic_orchestra.verify import verify_job

    failed = [c for c in verify_job(jd) if not c["passed"]]
    assert not failed, failed

    manifest = json.loads((out / "run_manifest.json").read_text())
    assert manifest["source"]["sha256"] == meta["sha256"]
    for k in ("model", "tracker", "settings", "dependencies", "timings_s", "fps", "processing_resolution"):
        assert k in manifest
    for vid, dims in (("annotated.mp4", (640, 360)), ("comparison.mp4", (1920, 1080))):
        info = manifest["outputs"][vid]
        assert (info["width"], info["height"]) == dims
        assert info["frames"] == n and info["pix_fmt"] == "yuv420p" and info["codec"] == "h264"
        assert info["faststart"] and info["decodes_cleanly"] and not info["audio"]
        assert abs(info["duration_s"] - n / 30) < 0.05


def test_reanalysis_reuses_detections(tmp_path):
    jd, meta = _job(tmp_path)
    _run(jd, meta)
    det2 = StubDetector()
    # move the line so it only spans the left half: car 2 (right side) no longer counts
    cfg2 = AnalysisConfig(line=LineConfig(a=(0.05, 0.5), b=(0.5, 0.5), label_a="Down", label_b="Up"))
    res, det2, _ = _run(jd, meta, cfg=cfg2, det=det2)
    assert det2.calls == 0 and res["detections_reused"] is True
    assert res["headline"]["crossings_total"] == 1


def test_detector_settings_change_triggers_new_detection(tmp_path):
    jd, meta = _job(tmp_path)
    _run(jd, meta)
    cfg2 = CFG.model_copy(update={"confidence": 0.5})
    res, det2, _ = _run(jd, meta, cfg=cfg2)
    assert det2.calls > 0 and res["detections_reused"] is False


def test_no_vehicles_video(tmp_path):
    jd, meta = _job(tmp_path, seconds=2)
    res, _, _ = _run(jd, meta, det=StubDetector(empty=True))
    s = json.loads((jd / "outputs" / "summary.json").read_text())
    assert s["crossings"]["total"] == 0 and s["tracks"]["confirmed_track_ids"] == 0 and s["peak_visible_tracks"] == 0
    assert (jd / "outputs" / "comparison.mp4").exists()


def test_cancellation_stops_work_and_leaves_no_partial_outputs(tmp_path):
    jd, meta = _job(tmp_path)
    det = StubDetector()
    with pytest.raises(Cancelled):
        _run(jd, meta, det=det, cancel=lambda: det.calls >= 30)
    assert det.calls < 40  # stopped promptly (checked every 5 frames)
    assert not (jd / "work" / "tracks.jsonl").exists()
    assert not list((jd / "work").glob("*.partial*"))
    assert not (jd / "outputs").exists() or not any((jd / "outputs").iterdir())


def test_cancellation_during_render(tmp_path):
    jd, meta = _job(tmp_path)
    _run(jd, meta)  # complete once so detections are cached
    for f in (jd / "outputs").iterdir():
        f.unlink()
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 8  # passes the early checks, trips inside the render loop

    with pytest.raises(Cancelled):
        _run(jd, meta, cancel=cancel)
    assert not (jd / "outputs" / "annotated.mp4").exists()
    assert not list((jd / "outputs").glob("*.partial*"))


def test_stale_partial_files_from_a_hard_kill_are_removed(tmp_path):
    jd, meta = _job(tmp_path, seconds=2)
    (jd / "work").mkdir()
    (jd / "work" / "tracks.partial").write_text("garbage from a killed process")
    (jd / "outputs").mkdir()
    (jd / "outputs" / "annotated.partial.mp4").write_bytes(b"\x00" * 10)
    _run(jd, meta)
    assert not list(jd.rglob("*.partial*"))


def test_adding_an_exclusion_zone_re_measures_everything_but_reuses_detections(tmp_path):
    """Changing the scope must recompute every measure and regenerate every export from the cached tracks; nothing
    filtered under the old scope may survive. Car 2 drives up the right side (x = 0.7)."""
    jd, meta = _job(tmp_path)
    _run(jd, meta)
    before = json.loads((jd / "outputs" / "summary.json").read_text())
    zone = [(0.6, 0.0), (0.8, 0.0), (0.8, 1.0), (0.6, 1.0)]  # a full-height strip over car 2's path
    cfg2 = CFG.model_copy(update={"exclusions": [zone]})
    res, det2, _ = _run(jd, meta, cfg=cfg2, det=StubDetector())
    assert det2.calls == 0 and res["detections_reused"] is True
    out = jd / "outputs"
    summary = json.loads((out / "summary.json").read_text())
    assert before["crossings"]["total"] == 2 and summary["crossings"]["total"] == 1
    assert summary["exclusions_norm"] == [[list(p) for p in zone]]
    assert summary["tracks"]["confirmed_track_ids"] == 1 and summary["tracks"]["tracks_never_in_scope"] == 1
    assert summary["peak_visible_tracks"] == 1
    assert summary["heatmap"]["total_vehicle_seconds"] < before["heatmap"]["total_vehicle_seconds"]
    overlay = json.loads((jd / "work" / "overlay.json").read_text())
    assert all(r[6] == 0 for rows in overlay["frames"] for r in rows if r[2] > 0.6 * 640)  # car 2 rows out of scope
    manifest = json.loads((out / "run_manifest.json").read_text())
    assert manifest["settings"]["analysis"]["exclusions"] == [[list(p) for p in zone]]
    from traffic_orchestra.verify import verify_job

    failed = [c for c in verify_job(jd) if not c["passed"]]
    assert not failed, failed
    # and removing it again restores the original numbers (no stale filtered state)
    _run(jd, meta, cfg=CFG, det=StubDetector())
    again = json.loads((out / "summary.json").read_text())
    assert again["crossings"]["total"] == 2 and again["tracks"]["confirmed_track_ids"] == 2
