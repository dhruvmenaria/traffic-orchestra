"""Tracker wrapper: one ByteTrackTracker instance per job (no shared mutable state between jobs).

Verified against trackers 2.7.1 source:
* ``update(detections, timestamp=...)`` returns detections in a possibly different order, with
  ``tracker_id`` = -1 for unmatched low-confidence boxes and for tracks younger than
  ``minimum_consecutive_frames``. We keep only ids >= 0.
* ``lost_track_buffer`` is expressed in 30-FPS frames and scaled by ``frame_rate``:
  max_frames_without_update = ceil(frame_rate / 30 * lost_track_buffer) -> 30 means ~1 s at any fps.
* Passing ``timestamp`` (video seconds) lets the Kalman step use real elapsed time.
"""

from __future__ import annotations

import supervision as sv

from .schemas import TrackerParams


class JobTracker:
    def __init__(self, fps: float, params: TrackerParams):
        from trackers import ByteTrackTracker

        self.params = params
        self._t = ByteTrackTracker(
            lost_track_buffer=params.lost_track_buffer,
            frame_rate=fps,
            track_activation_threshold=params.track_activation_threshold,
            minimum_consecutive_frames=params.minimum_consecutive_frames,
            minimum_iou_threshold=params.minimum_iou_threshold,
            high_conf_det_threshold=params.high_conf_det_threshold,
        )

    def update(self, det: sv.Detections, t: float) -> sv.Detections:
        out = self._t.update(det, timestamp=t)
        if out.tracker_id is None or len(out) == 0:
            return out[[]] if len(out) else out
        return out[out.tracker_id >= 0]
