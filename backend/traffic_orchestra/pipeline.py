"""Job pipeline: normalise -> detect+track (cached) -> analytics -> render -> exports + manifest.

Job directory layout (all paths server-generated):
  source.mp4|source.mov        upload, stored under a fixed name
  preview_*.jpg                representative frames for the editor
  work/working.mp4             constant-frame-rate working copy (no audio)
  work/tracks.jsonl            per-frame tracked boxes (the only detector output we keep)
  work/detection.json          cache key + detection stats
  work/overlay.json            compact per-frame boxes for the browser overlay
  work/timeline.json           per-frame time-aligned counters
  outputs/annotated.mp4, comparison.mp4, events.csv, summary.json, heatmap.png, run_manifest.json
  job.log
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import platform
import shutil
import sys
import time
from dataclasses import asdict
from fractions import Fraction
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import APP_NAME, __version__
from .analytics import FrameRecord, Observation, run_analytics
from .detector import Detector
from .geometry import denormalise, snap_line_to_frame_edges
from .media import (
    Cancelled,
    FrameReader,
    GrayFrameReader,
    MediaError,
    count_frames,
    ffmpeg_version,
    fraction_str,
    free_disk_bytes,
    normalise,
    target_fps,
    verify_output,
    working_size,
)
from .motion import IDENTITY, MotionResult, estimate_motion
from .render import RenderInputs, render_heatmap_png, render_videos
from .schemas import CLASS_ORDER, COCO_BICYCLE, COCO_VEHICLE_CLASSES, AnalysisConfig, RenderConfig, TrackerParams
from .tracking import JobTracker

log = logging.getLogger(__name__)

OUTPUT_FILES = ("annotated.mp4", "comparison.mp4", "events.csv", "candidates.csv", "summary.json", "heatmap.png",
                "run_manifest.json")
STAGE_WEIGHTS = {"normalising": 0.08, "detecting": 0.62, "analysing": 0.04, "rendering": 0.24, "exporting": 0.02}

MEASUREMENT_DEFINITIONS = {
    "crossing": (
        "A crossing is counted when a tracked box's anchor (bottom-centre) moves from one side of the finite counting "
        "segment to the other. The first side a track is seen on is never counted. Positions within a deadband of "
        "{deadband_px:.1f} px of the line carry no side information, and the new side must persist for {confirm_s:g} s "
        "of video time. The path between the last old-side and first new-side observation must intersect the segment "
        "itself (not its extension). An endpoint drawn within 1.5% of the frame edge is extended just past the edge, so boxes "
        "cut off by the frame (anchor clamped to the border) still count. The interpolated crossing point must be in scope "
        "(inside the region if one is set, outside every exclusion zone). "
        "Two tracker artefacts are removed, only with positive evidence: a track that crosses and crosses back within 1 s "
        "where both crossings entered at box-jump speed (its box jumped to a neighbouring vehicle and back) loses both events, "
        "and a second track crossing the same way within 0.25 s whose box overlaps the first in the same frame (IoU >= 0.7, "
        "two boxes on one vehicle) is not counted again. Both are reported under crossing_diagnostics, and every side change "
        "is listed in candidates.csv. Totals are crossing EVENTS: a vehicle that crosses the line twice (for example a line "
        "cutting two parts of a roundabout) is two events."
    ),
    "direction_a": "Crossing from the negative to the positive side of A->B (arrow shown in the editor) - label: {label_a}",
    "direction_b": "Crossing from the positive to the negative side of A->B - label: {label_b}",
    "scope": "Region of interest minus exclusion zones. A track observation is in scope when its anchor (bottom-centre "
             "of the box) is inside the region (anywhere if no region is set) and outside every exclusion zone in that "
             "frame. Out-of-scope observations are not drawn (no box, label or trail) and add nothing to tracks in view, "
             "stationary episodes, the heatmap or track/class statistics. Crossings use the interpolated crossing point.",
    "visible_tracks": "Confirmed tracks (tracker id assigned) whose anchor is in scope in that frame. Not unique "
                      "real-world vehicles.",
    "stable_class": "Confidence-weighted majority of the per-frame detector class over the track's lifetime.",
    "stationary_episodes": (
        "A stationary episode is a stretch in which a track is stationary: its its smoothed anchor moves <= {ratio:g} box-heights per {window:g} s window. Time "
        "accumulates one frame duration per observed stationary frame (none while the track is missing) and starts once "
        "the window criterion is met, so it under-estimates stopped time by up to {window:g} s. Episodes >= {thr:g} s are "
        "reported. When camera-motion compensation is on (default), anchors are first mapped into the reference frame's "
        "coordinates with a per-frame similarity transform estimated from background features, so camera drift or shake "
        "is not mistaken for vehicle motion. A stop ends only when motion exceeds twice the limit (hysteresis). For boxes "
        "cut off by the frame edge, motion is measured from the free edges. A stop of the same track that resumes within "
        "3 s at the same place (within half a box height) continues the earlier episode, because passing traffic briefly "
        "occludes it; different tracks are never merged, so one vehicle can produce several episodes after an ID switch. "
        "Episodes are therefore not unique stopped vehicles. This does not indicate engine idling or parking."
    ),
    "time": "Video time t = frame_index / fps of the constant-frame-rate working copy, not processing wall-clock time.",
    "ids": "Track IDs are temporary. Occlusion or missed detections can split one vehicle into several IDs (possibly "
           "missing or double-counting a crossing) or, rarely, swap IDs between vehicles.",
}


class Progress:
    """Throttled progress reporting into the job store."""

    def __init__(self, report: Callable[[str, float, float, str], None]):
        self._report = report
        self._last = 0.0
        self.stage = ""
        self._done_weight = 0.0

    def start(self, stage: str, message: str) -> None:
        if self.stage:
            self._done_weight += STAGE_WEIGHTS.get(self.stage, 0)
        self.stage = stage
        self._report(stage, self._done_weight, 0.0, message)
        self._last = time.monotonic()

    def update(self, frac: float, message: str | None = None, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last < 0.4:
            return
        self._last = now
        overall = self._done_weight + STAGE_WEIGHTS.get(self.stage, 0) * min(1.0, max(0.0, frac))
        self._report(self.stage, overall, frac, message or "")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pkg_versions() -> dict:
    out = {"python": sys.version.split()[0], "platform": platform.platform()}
    for p in ("rfdetr", "trackers", "supervision", "torch", "torchvision", "opencv-python", "numpy", "fastapi", "pydantic"):
        try:
            out[p] = version(p)
        except PackageNotFoundError:
            out[p] = None
    return out


def _class_ids(cfg: AnalysisConfig) -> dict[int, str]:
    ids = dict(COCO_VEHICLE_CLASSES)
    if cfg.include_bicycle:
        ids.update(COCO_BICYCLE)
    return ids


def detection_key(source_sha: str, cfg: AnalysisConfig, tp: TrackerParams) -> str:
    payload = {
        "source": source_sha, "res": cfg.detector_resolution, "max_side": cfg.working_max_side, "max_fps": cfg.max_fps,
        "conf": cfg.confidence, "bicycle": cfg.include_bicycle, "tracker": tp.model_dump(), "model": "rf-detr-nano",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:20]


def check_disk(job_dir: Path, source_size: int, min_free_mb: int) -> None:
    need = 4 * source_size + min_free_mb * 1024 * 1024
    free = free_disk_bytes(job_dir)
    if free < need:
        raise MediaError(f"Not enough free disk space: {free / 1e9:.1f} GB free, about {need / 1e9:.1f} GB needed.")


# ------------------------------------------------------------------------------------------------ stages
def stage_normalise(job_dir: Path, source: Path, meta: dict, cfg: AnalysisConfig, encoder: str, max_frames: int,
                    prog: Progress, cancel: Callable[[], bool]) -> dict:
    from .media import ProbeResult

    pr = ProbeResult.from_dict(meta["probe"])
    fps = target_fps(pr, cfg.max_fps)
    w, h = working_size(pr.display_width, pr.display_height, cfg.working_max_side)
    expected_frames = int(pr.container_duration_s * float(fps)) + 1
    if expected_frames > max_frames:
        raise MediaError(f"The clip would decode to ~{expected_frames} frames at {float(fps):.2f} fps; the limit is "
                         f"{max_frames}. Trim the clip or lower the frame-rate cap.")
    work = job_dir / "work"
    work.mkdir(exist_ok=True)
    working = work / "working.mp4"
    spec_path = work / "working.json"
    spec = {"width": w, "height": h, "fps": fraction_str(fps), "source_sha256": meta["sha256"]}
    if working.exists() and spec_path.exists() and json.loads(spec_path.read_text()).get("spec") == spec:
        prog.update(1.0, "Reusing normalised working copy", force=True)
        return json.loads(spec_path.read_text())
    prog.update(0.05, f"Normalising to {w}x{h} @ {float(fps):.3f} fps (constant)", force=True)
    t0 = time.perf_counter()
    normalise(source, working, w, h, fps, encoder, cancel_check=cancel)
    n = count_frames(working)
    if n == 0:
        raise MediaError("The video decoded to zero frames.")
    if n > max_frames:
        working.unlink(missing_ok=True)
        raise MediaError(f"The working copy has {n} frames; the limit is {max_frames}.")
    info = {"spec": spec, "width": w, "height": h, "fps": float(fps), "fps_rational": fraction_str(fps), "n_frames": n,
            "duration_s": n / float(fps), "normalise_seconds": round(time.perf_counter() - t0, 2)}
    spec_path.write_text(json.dumps(info, indent=2))
    return info


def stage_detect(job_dir: Path, working_info: dict, cfg: AnalysisConfig, tp: TrackerParams, key: str,
                 get_detector: Callable[[], Detector], prog: Progress, cancel: Callable[[], bool]) -> dict:
    work = job_dir / "work"
    tracks_path, det_path = work / "tracks.jsonl", work / "detection.json"
    if tracks_path.exists() and det_path.exists():
        prev = json.loads(det_path.read_text())
        if prev.get("key") == key and prev.get("complete"):
            prog.update(1.0, "Reusing cached detections (settings unchanged)", force=True)
            prev["reused"] = True
            return prev
    prog.update(0.0, "Loading detector...", force=True)
    detector = get_detector()
    class_map = _class_ids(cfg)
    ids = list(class_map)
    w, h, fps, n = working_info["width"], working_info["height"], working_info["fps"], working_info["n_frames"]
    tracker = JobTracker(fps, tp)
    tmp = tracks_path.with_suffix(".partial")
    t_start = time.perf_counter()
    infer_s = track_s = 0.0
    raw_total = tracked_total = frames_done = 0
    empty_frames = 0
    try:
        with FrameReader(work / "working.mp4", w, h) as reader, open(tmp, "w", encoding="utf-8") as out:
            for i, frame in enumerate(reader):
                if i % 5 == 0 and cancel():
                    raise Cancelled()
                t = i / fps
                ta = time.perf_counter()
                det = detector.detect(frame, cfg.confidence, ids, cfg.detector_resolution)
                tb = time.perf_counter()
                tracked = tracker.update(det, t)
                tc = time.perf_counter()
                infer_s += tb - ta
                track_s += tc - tb
                raw_total += len(det)
                tracked_total += len(tracked)
                if len(det) == 0:
                    empty_frames += 1
                rows = []
                for tid, cid, conf, box in zip(tracked.tracker_id, tracked.class_id, tracked.confidence, tracked.xyxy):
                    rows.append([int(tid), class_map[int(cid)], round(float(conf), 3), *[round(float(v), 1) for v in box]])
                out.write(json.dumps({"f": i, "t": round(t, 6), "raw": len(det), "o": rows}, separators=(",", ":")) + "\n")
                frames_done = i + 1
                elapsed = time.perf_counter() - t_start
                prog.update(frames_done / n, f"Detecting & tracking frame {frames_done}/{n} · {frames_done / max(elapsed, 1e-6):.1f} fps")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if frames_done == 0:
        raise MediaError("No frames could be decoded from the working copy.")
    os.replace(tmp, tracks_path)
    wall = time.perf_counter() - t_start
    info = {
        "key": key, "complete": True, "frames": frames_done, "expected_frames": n,
        "wall_seconds": round(wall, 2), "processing_fps": round(frames_done / wall, 2),
        "detector_ms_per_frame": round(1000 * infer_s / frames_done, 1),
        "tracker_ms_per_frame": round(1000 * track_s / frames_done, 2),
        "raw_vehicle_detections": raw_total, "tracked_rows": tracked_total, "frames_without_detections": empty_frames,
        "detector": detector.describe(), "tracker": {"implementation": "trackers.ByteTrackTracker", **tp.model_dump()},
        "classes": {str(k): v for k, v in class_map.items()}, "reused": False,
    }
    det_path.write_text(json.dumps(info, indent=2))
    return info


def load_frames(tracks_path: Path) -> list[FrameRecord]:
    frames = []
    with open(tracks_path, encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            obs = [Observation(d["f"], d["t"], r[0], r[1], r[2], r[3], r[4], r[5], r[6]) for r in d["o"]]
            frames.append(FrameRecord(d["f"], d["t"], d["raw"], obs))
    return frames


MOTION_VERSION = 1


def stage_camera_motion(job_dir: Path, working_info: dict, frames: list[FrameRecord], det_key: str, prog: Progress,
                        cancel: Callable[[], bool] = lambda: False) -> tuple[list[np.ndarray], dict]:
    """Global camera motion per frame (cached; depends only on the working copy and the tracked boxes)."""
    work = job_dir / "work"
    path = work / "camera_motion.json"
    key = f"{det_key}:v{MOTION_VERSION}"
    if path.exists():
        cached = json.loads(path.read_text())
        if cached.get("key") == key:
            return [np.array(m, np.float64).reshape(2, 3) for m in cached["transforms"]], cached["summary"]
    w, h, n = working_info["width"], working_info["height"], working_info["n_frames"]
    scale = min(1.0, 640.0 / max(w, h))
    sw, sh = max(2, int(round(w * scale))), max(2, int(round(h * scale)))
    scale_x = sw / w  # exact horizontal scale actually used
    boxes = {fr.frame: [(o.x1, o.y1, o.x2, o.y2) for o in fr.observations] for fr in frames}
    t0 = time.perf_counter()

    def frames_with_progress():
        with GrayFrameReader(work / "working.mp4", sw, sh) as reader:
            for i, img in enumerate(reader):
                if i % 30 == 0:
                    prog.update(0.1 + 0.6 * i / max(1, n), f"Estimating camera motion {i}/{n}")
                yield img

    res: MotionResult = estimate_motion(frames_with_progress(), scale_x, lambda i: boxes.get(i, ()), cancel=cancel)
    while len(res.transforms) < n:  # defensive: decoder delivered fewer frames
        res.transforms.append(res.transforms[-1] if res.transforms else IDENTITY.copy())
        res.reliable.append(False)
    summary = res.summary(w, h) | {"seconds": round(time.perf_counter() - t0, 2), "analysis_scale": round(scale_x, 4)}
    path.write_text(json.dumps({"key": key, "summary": summary,
                                "transforms": [[round(float(v), 6) for v in m.ravel()] for m in res.transforms]}))
    return res.transforms, summary


def stage_analyse(job_dir: Path, working_info: dict, cfg: AnalysisConfig, prog: Progress, det_key: str = "",
                  cancel: Callable[[], bool] = lambda: False):
    work = job_dir / "work"
    w, h, fps = working_info["width"], working_info["height"], working_info["fps"]
    frames = load_frames(work / "tracks.jsonl")
    drawn_px = (denormalise(cfg.line.a, w, h), denormalise(cfg.line.b, w, h))
    ea, eb, notes = snap_line_to_frame_edges(drawn_px[0], drawn_px[1], w, h)
    line_px = (ea, eb)
    (work / "line_effective.json").write_text(json.dumps({"drawn_px": drawn_px, "effective_px": line_px, "notes": notes}))
    region_px = [denormalise(p, w, h) for p in cfg.region] if cfg.region else None
    exclusions_px = [[denormalise(p, w, h) for p in z] for z in cfg.exclusions]
    classes = CLASS_ORDER if cfg.include_bicycle else CLASS_ORDER[:4]
    transforms, motion = stage_camera_motion(job_dir, working_info, frames, det_key, prog, cancel)
    motion = motion | {"compensated": ["stationary_estimate"] if cfg.compensate_camera_motion else []}
    (work / "camera_motion_summary.json").write_text(json.dumps(motion))
    res = run_analytics(
        frames, fps=fps, width=w, height=h, line_px=line_px, region_px=region_px,
        deadband_frac=cfg.crossing_deadband_frac, confirm_s=cfg.crossing_confirm_s,
        stationary_window_s=cfg.stationary_window_s, stationary_motion_ratio=cfg.stationary_motion_ratio,
        stationary_threshold_s=cfg.stationary_threshold_s, class_order=classes,
        camera_transforms=transforms if cfg.compensate_camera_motion else None,
        exclusions_px=exclusions_px,
    )
    # The timeline must cover every frame of the working copy, even trailing frames with no observations.
    n_frames = working_info["n_frames"]
    if res.n_frames < n_frames:
        _pad_timeline(res.timeline, n_frames)
        res.n_frames = n_frames
    overlay = []
    by_frame = {fr.frame: fr for fr in frames}
    for f in range(n_frames):
        fr = by_frame.get(f)
        rows = []
        runs = res.stationary_runs.get(f, {})
        for ob in (fr.observations if fr else []):
            rows.append([ob.track_id, res.stable_class.get(ob.track_id, ob.cls), round(ob.x1), round(ob.y1), round(ob.x2),
                         round(ob.y2), 1 if res.in_region.get((f, ob.track_id), True) else 0, round(runs.get(ob.track_id, 0.0), 2)])
        overlay.append(rows)
    (work / "overlay.json").write_text(json.dumps({
        "fps": fps, "width": w, "height": h, "n_frames": n_frames, "classes": classes,
        "row": ["track_id", "stable_class", "x1", "y1", "x2", "y2", "in_region", "stationary_s"], "frames": overlay,
    }, separators=(",", ":")))
    (work / "timeline.json").write_text(json.dumps(res.timeline, separators=(",", ":")))
    prog.update(1.0, "Analytics computed", force=True)
    return res, overlay, line_px, region_px, exclusions_px, classes


def _pad_timeline(tl: dict, n: int) -> None:
    for key in ("visible", "crossings_a", "crossings_b"):
        for c, arr in tl[key].items():
            fill = 0 if key == "visible" else (arr[-1] if arr else 0)
            arr.extend([fill] * (n - len(arr)))
    tl["stationary_now"].extend([0] * (n - len(tl["stationary_now"])))
    tl["n_frames"] = n


def camera_note_for_video(job_dir: Path) -> str | None:
    """One-line notice burned into the comparison video when camera motion was detected."""
    path = job_dir / "work" / "camera_motion_summary.json"
    if not path.exists():
        return None
    cm = grade_camera_motion(json.loads(path.read_text()))
    if cm["level"] == "none":
        return None
    px = cm.get("max_displacement_px", 0)
    if cm["level"] == "strong":
        return (f"Moving or handheld camera (up to {px:.0f} px): the counting line is fixed to the image, not the road; "
                "treat all measures as approximate.")
    return (f"Camera drifted up to {px:.0f} px: the counting line is fixed to the image, not the road. "
            "Only stationary episodes are motion-compensated.")


def grade_camera_motion(camera_motion: dict | None) -> dict:
    """Classify estimated camera motion as none / moderate / strong and add a user-facing warning.

    moderate: moved more than 0.5% of the frame diagonal (e.g. the E18 clip: 5.7%, slow drift)
    strong: more than 8% of the diagonal or a scale change beyond 2% (e.g. handheld night footage: 11%, 4.5%)
    """
    camera_motion = dict(camera_motion or {})
    frac = camera_motion.get("max_displacement_frac_of_diagonal", 0.0) or 0.0
    lo, hi = camera_motion.get("scale_range", [1.0, 1.0])
    if frac > 0.08 or lo < 0.98 or hi > 1.02:
        camera_motion["level"] = "strong"
    elif camera_motion.get("camera_moved"):
        camera_motion["level"] = "moderate"
    else:
        camera_motion["level"] = "none"
    if camera_motion["level"] != "none":
        compensated = bool(camera_motion.get("compensated"))
        text = (f"The camera moved by up to {camera_motion.get('max_displacement_px', 0):.0f} px "
                f"({100 * frac:.1f}% of the frame diagonal) during the clip. ")
        if camera_motion["level"] == "strong":
            text += ("This looks like a panning, zooming or handheld camera. Traffic Orchestra is designed for fixed "
                     "cameras, so treat every measure as approximate. ")
        text += ("The stationary estimate compensates for global camera motion. " if compensated else
                 "Camera-motion compensation was switched off for the stationary estimate. ")
        text += ("Crossings, tracks in view and the heatmap use image coordinates, so the counting line is fixed to the "
                 "image, not to the road.")
        camera_motion["warning"] = text
    return camera_motion


def write_tabular_outputs(out_dir: Path, res, cfg: AnalysisConfig, working_info: dict, det_info: dict, classes: list[str],
                          heat_info: dict, line_px, deadband_px: float, line_notes: list[str] | None = None,
                          camera_motion: dict | None = None) -> dict:
    line_notes = line_notes or []
    camera_motion = grade_camera_motion(camera_motion)
    labels = {"a": cfg.line.label_a, "b": cfg.line.label_b}
    events = sorted(res.events, key=lambda e: (e.t, e.track_id))
    with open(out_dir / "events.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        # time_s: estimated instant the anchor crossed the line (crossings) or the episode started.
        # counted_at_s / frame: when the counters update - the first frame beyond the deadband on the new side.
        wr.writerow(["event_type", "time_s", "counted_at_s", "frame", "track_id", "class", "direction",
                     "direction_label", "x_px", "y_px", "end_time_s", "duration_s"])
        fps = working_info["fps"]
        rows = [("crossing", e.t, e.frame / fps, e.frame, e.track_id, e.cls, e.direction, labels[e.direction], e.x, e.y,
                 "", "") for e in events]
        rows += [("stationary_episode", ep.start_t, ep.start_frame / fps, ep.start_frame, ep.track_id, ep.cls, "", "",
                  ep.x, ep.y, ep.end_t, ep.stationary_s) for ep in res.episodes]
        rows.sort(key=lambda r: (r[1], r[4]))
        for r in rows:
            wr.writerow([r[0], f"{r[1]:.3f}", f"{r[2]:.3f}", r[3], r[4], r[5], r[6], r[7], f"{r[8]:.1f}", f"{r[9]:.1f}",
                         f"{r[10]:.3f}" if r[10] != "" else "", f"{r[11]:.2f}" if r[11] != "" else ""])
    # Audit trail: every confirmed side change, including those not counted, with the reason.
    with open(out_dir / "candidates.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["time_s", "frame", "track_id", "class", "direction", "direction_label", "status", "reason",
                     "related_track", "entry_rate_box_heights_per_s", "x_px", "y_px"])
        for c in sorted(res.candidates, key=lambda c: (c.t, c.track_id)):
            wr.writerow([f"{c.t:.3f}", c.frame, c.track_id, c.cls, c.direction, labels[c.direction], c.status, c.reason,
                         "" if c.related_track is None else c.related_track, f"{c.entry_rate:.1f}",
                         "" if c.x is None else f"{c.x:.1f}", "" if c.y is None else f"{c.y:.1f}"])
    cand_summary = {"total": len(res.candidates)}
    for c in res.candidates:
        cand_summary[c.status] = cand_summary.get(c.status, 0) + 1
    counts = {d: {c: 0 for c in classes} for d in ("a", "b")}
    for e in events:
        if e.cls in counts[e.direction]:
            counts[e.direction][e.cls] += 1
    defs = {k: v.format(deadband_px=deadband_px, confirm_s=cfg.crossing_confirm_s, label_a=cfg.line.label_a,
                        label_b=cfg.line.label_b, ratio=cfg.stationary_motion_ratio, window=cfg.stationary_window_s,
                        thr=cfg.stationary_threshold_s) for k, v in MEASUREMENT_DEFINITIONS.items()}
    defs["heatmap"] = heat_info["definition"] + " Mode: " + heat_info["mode"] + "."
    summary = {
        "app": APP_NAME, "version": __version__,
        "clip": {"duration_s": round(working_info["n_frames"] / working_info["fps"], 3), "frames": working_info["n_frames"],
                 "fps": working_info["fps"], "fps_rational": working_info["fps_rational"],
                 "width": working_info["width"], "height": working_info["height"]},
        "line": {"a_px": [round(v, 1) for v in denormalise(cfg.line.a, working_info["width"], working_info["height"])],
                 "b_px": [round(v, 1) for v in denormalise(cfg.line.b, working_info["width"], working_info["height"])],
                 "effective_a_px": [round(v, 1) for v in line_px[0]], "effective_b_px": [round(v, 1) for v in line_px[1]],
                 "edge_snapping": line_notes,
                 "a_norm": list(cfg.line.a), "b_norm": list(cfg.line.b), "labels": labels},
        "region_norm": cfg.region,
        "exclusions_norm": cfg.exclusions,
        "crossings": {
            "note": "Crossing EVENTS at the drawn line, not unique vehicles: one vehicle crossing twice is two events, and "
                    "track IDs are temporary.",
            "total": len(events),
            "by_direction": {labels[d]: sum(counts[d].values()) for d in ("a", "b")},
            "by_direction_and_class": {labels[d]: counts[d] for d in ("a", "b")},
            "direction_keys": {"a": labels["a"], "b": labels["b"]},
            "events": [{"time_s": round(e.t, 3), "counted_at_s": round(e.frame / working_info["fps"], 3),
                        "frame": e.frame, "track_id": e.track_id, "class": e.cls,
                        "direction": e.direction, "direction_label": labels[e.direction]} for e in events],
        },
        "stationary": {
            "note": "Stationary EPISODES, not unique stopped vehicles: occlusion can re-assign a track ID, so one vehicle's "
                    "stop can appear as several episodes under different IDs.",
            "threshold_s": cfg.stationary_threshold_s, "episodes": len(res.episodes),
            "total_stationary_s": round(sum(ep.stationary_s for ep in res.episodes), 2),
            "items": [{"track_id": ep.track_id, "class": ep.cls, "start_s": round(ep.start_t, 3), "end_s": round(ep.end_t, 3),
                       "stationary_s": round(ep.stationary_s, 2), "merged_runs": ep.merged_runs} for ep in res.episodes],
        },
        "tracks": res.track_stats | {"class_flicker_tracks": res.class_flicker_tracks,
                                     "note": "Temporary track IDs that were in scope at least once. Not unique vehicles: "
                                             "occlusion can split one vehicle into several IDs."},
        "peak_visible_tracks": int(max((sum(res.timeline["visible"][c][f] for c in classes)
                                        for f in range(res.n_frames)), default=0)),
        "crossing_diagnostics": asdict(res.crossing_diag),
        "crossing_candidates": cand_summary | {
            "note": "candidates.csv lists every confirmed side change. Only status=counted rows are crossings; suppressed "
                    "and rejected rows give the reason they were excluded."},
        "camera_motion": camera_motion,
        "heatmap": heat_info,
        "processing": {"detector_frames": det_info["frames"], "processing_fps": det_info.get("processing_fps"),
                       "detections_reused": det_info.get("reused", False)},
        "definitions": defs,
        "limitations": [
            "Counts are line crossings by tracked boxes, not verified unique vehicles.",
            "ID switches and fragmented tracks after occlusion can miss or double-count crossings.",
            "Class labels come from a COCO-pretrained detector; vans/pickups are often labelled 'truck' or 'car'.",
            "Small or distant vehicles may be missed at the chosen detector resolution.",
            "No speed, distance or calibrated measurement is produced.",
        ],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def build_manifest(meta: dict, cfg: AnalysisConfig, rc: RenderConfig, tp: TrackerParams, working_info: dict, det_info: dict,
                   encoder: str, timings: dict, outputs: dict) -> dict:
    return {
        "app": APP_NAME, "version": __version__,
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": {"sha256": meta["sha256"], "display_name": meta.get("display_name"), "probe": meta["probe"]},
        "working_copy": {k: working_info[k] for k in ("width", "height", "fps", "fps_rational", "n_frames", "duration_s")}
        | {"note": "First video stream only; rotation applied; constant frame rate; audio omitted."},
        "model": det_info.get("detector"),
        "tracker": det_info.get("tracker"),
        "settings": {"analysis": cfg.model_dump(), "render": rc.model_dump(), "tracker": tp.model_dump()},
        "processing_resolution": {"working": [working_info["width"], working_info["height"]],
                                  "detector_input": [cfg.detector_resolution, cfg.detector_resolution]},
        "dependencies": pkg_versions() | {"ffmpeg": ffmpeg_version(), "h264_encoder": encoder},
        "timings_s": timings,
        "fps": {"source_avg": meta["probe"]["avg_fps"], "working": working_info["fps"],
                "processing_detect_track": det_info.get("processing_fps"),
                "note": "source = file's average rate; working = normalised analysis rate; processing = frames analysed per "
                        "wall-clock second (detector + tracker only); playback speed of exports = real time (1x)."},
        "audio": "omitted from all exports",
        "outputs": outputs,
    }


def run_full(job_dir: Path, meta: dict, cfg: AnalysisConfig, rc: RenderConfig, *, encoder: str, max_frames: int,
             min_free_mb: int, get_detector: Callable[[], Detector], prog: Progress, cancel: Callable[[], bool],
             task: str = "full") -> dict:
    """Runs (or re-runs) the job. task: full | reanalyse | rerender. Detection is reused whenever its inputs are unchanged."""
    t_all = time.perf_counter()
    timings: dict[str, float] = {}
    tp = TrackerParams()
    source = job_dir / meta["stored_name"]
    # A hard kill (power loss, killed process) can leave partial files behind; they are never valid outputs.
    for sub in ("work", "outputs"):
        for p in (job_dir / sub).glob("*.partial*") if (job_dir / sub).exists() else []:
            p.unlink(missing_ok=True)
    check_disk(job_dir, meta["probe"]["size_bytes"], min_free_mb)

    prog.start("normalising", "Preparing working copy")
    t = time.perf_counter()
    working_info = stage_normalise(job_dir, source, meta, cfg, encoder, max_frames, prog, cancel)
    timings["normalise"] = round(time.perf_counter() - t, 2)

    prog.start("detecting", "Detecting and tracking vehicles")
    t = time.perf_counter()
    key = detection_key(meta["sha256"], cfg, tp)
    det_info = stage_detect(job_dir, working_info, cfg, tp, key, get_detector, prog, cancel)
    timings["detect_track"] = round(time.perf_counter() - t, 2)
    if cancel():
        raise Cancelled()

    prog.start("analysing", "Computing crossings, stationary estimates and occupancy")
    t = time.perf_counter()
    res, overlay, line_px, region_px, exclusions_px, classes = stage_analyse(job_dir, working_info, cfg, prog, key, cancel)
    timings["analytics"] = round(time.perf_counter() - t, 2)

    out_dir = job_dir / "outputs"
    out_dir.mkdir(exist_ok=True)
    ri = RenderInputs(
        working=job_dir / "work" / "working.mp4", width=working_info["width"], height=working_info["height"],
        fps=working_info["fps"], fps_rational=working_info["fps_rational"], n_frames=working_info["n_frames"],
        overlay_frames=overlay,
        events=[{"frame": e.frame, "t": e.t, "direction": e.direction, "cls": e.cls, "track_id": e.track_id, "x": e.x, "y": e.y}
                for e in res.events],
        timeline=res.timeline, line_px=line_px, label_a=cfg.line.label_a, label_b=cfg.line.label_b,
        region_px=region_px, exclusions_px=exclusions_px, stationary_threshold_s=cfg.stationary_threshold_s, classes=classes,
        camera_note=camera_note_for_video(job_dir),
    )

    prog.start("rendering", "Rendering annotated and comparison videos")
    t = time.perf_counter()
    bg = _representative_frame(ri.working, working_info)
    heat_info = render_heatmap_png(ri, bg, out_dir / "heatmap.png")
    render_videos(ri, rc, out_dir / "annotated.mp4", out_dir / "comparison.mp4", encoder,
                  progress=lambda fr: prog.update(fr, f"Rendering frame {int(fr * ri.n_frames)}/{ri.n_frames}"),
                  cancel_check=cancel)
    timings["render"] = round(time.perf_counter() - t, 2)

    prog.start("exporting", "Writing CSV, JSON and manifest; verifying videos")
    t = time.perf_counter()
    deadband_px = cfg.crossing_deadband_frac * float(np.hypot(ri.width, ri.height))
    line_notes = json.loads((job_dir / "work" / "line_effective.json").read_text()).get("notes", [])
    camera_motion = json.loads((job_dir / "work" / "camera_motion_summary.json").read_text())
    summary = write_tabular_outputs(out_dir, res, cfg, working_info, det_info, classes, heat_info, line_px, deadband_px,
                                    line_notes, camera_motion)
    outputs = {"annotated.mp4": verify_output(out_dir / "annotated.mp4"), "comparison.mp4": verify_output(out_dir / "comparison.mp4")}
    for name in ("events.csv", "candidates.csv", "summary.json", "heatmap.png"):
        outputs[name] = {"size_bytes": (out_dir / name).stat().st_size}
    timings["export_verify"] = round(time.perf_counter() - t, 2)
    timings["total"] = round(time.perf_counter() - t_all, 2)
    manifest = build_manifest(meta, cfg, rc, tp, working_info, det_info, encoder, timings, outputs)
    manifest["task"] = task
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    prog.update(1.0, "Done", force=True)
    return {
        "headline": {
            "crossings_total": summary["crossings"]["total"],
            "by_direction": summary["crossings"]["by_direction"],
            "stationary_episodes": summary["stationary"]["episodes"],
            "confirmed_track_ids": summary["tracks"]["confirmed_track_ids"],
        },
        "processing_fps": det_info.get("processing_fps"),
        "detections_reused": det_info.get("reused", False),
        "timings_s": timings,
        "working": {k: working_info[k] for k in ("width", "height", "fps", "n_frames", "duration_s")},
    }


def _representative_frame(working: Path, info: dict) -> np.ndarray:
    cap = cv2.VideoCapture(str(working))
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(info["n_frames"] * 0.3))
    ok, frame = cap.read()
    cap.release()
    if not ok or frame is None or frame.shape[:2] != (info["height"], info["width"]):
        return np.zeros((info["height"], info["width"], 3), np.uint8)
    return frame


def remove_job_dir(job_dir: Path, jobs_root: Path) -> None:
    job_dir = job_dir.resolve()
    if job_dir.parent != jobs_root.resolve():
        raise ValueError("refusing to delete outside the jobs directory")
    shutil.rmtree(job_dir, ignore_errors=False)


def fps_fraction(s: str) -> Fraction:
    return Fraction(s)
