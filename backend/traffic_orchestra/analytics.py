"""Measurement logic. Operates on tracked observations only; never touches the detector.

All times are VIDEO times in seconds (frame_index / fps of the constant-rate working copy), never
wall-clock processing time. All positions are working-frame pixels.

Anchor: bottom-centre of the bounding box ((x1 + x2) / 2, y2) - the point closest to the road surface.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

from .geometry import Point, Scope, Segment, path_crosses_segment


# --------------------------------------------------------------------------------------------------
# Observations
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Observation:
    frame: int
    t: float
    track_id: int
    cls: str  # per-frame detector class name (not yet stabilised)
    conf: float
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def anchor(self) -> Point:
        return ((self.x1 + self.x2) / 2.0, self.y2)

    @property
    def height(self) -> float:
        return max(1.0, self.y2 - self.y1)


# --------------------------------------------------------------------------------------------------
# Class stabilisation
# --------------------------------------------------------------------------------------------------
class ClassVoter:
    """Confidence-weighted majority vote of the per-frame class over a track's whole lifetime.

    The detector may flicker between e.g. car/truck for vans. The stable class of a track is the class
    with the highest summed confidence. Ties break by CLASS_ORDER position for determinism.
    """

    def __init__(self, class_order: Sequence[str]):
        self._order = {c: i for i, c in enumerate(class_order)}
        self._votes: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def add(self, track_id: int, cls: str, conf: float) -> None:
        self._votes[track_id][cls] += max(conf, 1e-6)

    def stable(self, track_id: int) -> str:
        votes = self._votes.get(track_id)
        if not votes:
            raise KeyError(track_id)
        return max(votes.items(), key=lambda kv: (kv[1], -self._order.get(kv[0], 99)))[0]

    def all_stable(self) -> dict[int, str]:
        return {tid: self.stable(tid) for tid in self._votes}

    def flicker_tracks(self, only: set[int] | None = None) -> int:
        """Number of tracks whose per-frame class was not constant (optionally only among ``only``)."""
        return sum(1 for tid, v in self._votes.items() if len(v) > 1 and (only is None or tid in only))


# --------------------------------------------------------------------------------------------------
# Line crossing
# --------------------------------------------------------------------------------------------------
@dataclass
class CrossingEvent:
    track_id: int
    frame: int  # first frame observed beyond the deadband on the new side
    t: float  # estimated crossing time (interpolated between last old-side and first new-side observation)
    direction: str  # "a" (negative -> positive side) or "b" (positive -> negative)
    x: float  # interpolated crossing point on the line (pixels)
    y: float
    cls: str = ""  # stable class, filled in after the track's vote is complete
    entry_rate: float = 0.0  # box heights per second while entering the new side
    jump: bool = False  # entered through an anomalous one-step jump (see LineCrossingCounter)


@dataclass
class CandidateCrossing:
    """Every confirmed side change, counted or not, with the reason it was excluded."""

    track_id: int
    frame: int
    t: float
    direction: str
    x: float | None
    y: float | None
    status: str  # counted | suppressed | rejected
    reason: str = ""
    entry_rate: float = 0.0
    related_track: int | None = None
    cls: str = ""


@dataclass
class _Pending:
    side: int
    first_point: Point
    first_frame: int
    first_t: float
    count: int
    prev_point: Point
    prev_t: float
    first_h: float = 1.0


@dataclass
class _LineState:
    side: int = 0  # 0 = not yet established, +1 / -1 = confirmed side
    last_point: Point | None = None  # last observation confirmed on `side`
    last_t: float = 0.0
    last_seen_t: float = 0.0
    pending: _Pending | None = None
    recent: deque = field(default_factory=lambda: deque(maxlen=90))  # (t, ax, ay, h) for step-rate statistics


@dataclass
class CrossingDiagnostics:
    side_changes_outside_segment: int = 0
    side_changes_outside_region: int = 0
    side_changes_in_excluded_area: int = 0
    initial_side_established: int = 0
    started_in_deadband: int = 0
    pending_cancelled: int = 0
    box_jump_pairs_dropped: int = 0  # pairs of events removed (each pair = 2 candidates)
    duplicate_tracks_dropped: int = 0  # events removed as a second box/track on the same vehicle


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class LineCrossingCounter:
    """Counts crossings of a FINITE segment with spatial hysteresis and temporal confirmation.

    Rules (each covered by a unit test):
    * A track's first observation beyond the deadband establishes its initial side; it is never counted.
    * Observations within ``deadband_px`` of the infinite line carry no side information (jitter guard).
    * A side change must persist for ``confirm_s`` of video time (and >= 2 observations, unless
      confirm_s == 0) beyond the deadband; returning to the old side cancels it.
    * The path between the last old-side observation and the first new-side observation must cross
      the finite segment A-B (projection parameter u in [0, 1]); passing around the end is not counted.
    * The interpolated crossing point must be in scope: inside the region (if one is set) and outside every
      exclusion zone (see ``geometry.Scope``).
    * Every confirmed side change consumes the state, so the same event is never counted twice; a later
      genuine crossing in the opposite direction is counted as a new event.

    Two tracker artefacts are removed, conservatively (only with positive evidence, never on timing alone):
    * **Box-jump pair:** the same track crosses and crosses back within ``min_reverse_s`` AND both crossings entered
      through an anomalous jump: an entry rate >= ``jump_abs_rate`` box heights/s and >= ``jump_factor`` x the
      track's own median rate over the previous second (15 box-h/s if it has too little history). On real footage
      the box moved onto a neighbouring vehicle and back in single frames. A genuine, smooth reversal is kept.
    * **Duplicate track:** a second track crosses in the same direction within ``duplicate_window_s`` while its box
      overlaps a counted track's box in the SAME frame with IoU >= ``duplicate_iou``. On real footage these were two
      boxes on one vehicle (classes car + truck, IoU 0.96-1.00). Following vehicles, adjacent lanes and a motorcycle
      beside a car do not overlap like that and are kept.

    Every confirmed side change is kept in ``candidates`` with status counted / suppressed / rejected and a reason.
    """

    def __init__(
        self,
        segment: Segment,
        deadband_px: float,
        confirm_s: float,
        region: Sequence[Point] | None = None,
        state_ttl_s: float = 10.0,
        exclusions: Sequence[Sequence[Point]] = (),
        min_reverse_s: float = 1.0,
        jump_abs_rate: float = 8.0,
        jump_factor: float = 5.0,
        duplicate_window_s: float = 0.25,
        duplicate_iou: float = 0.7,
    ):
        if segment.length == 0:
            raise ValueError("degenerate counting line")
        self.seg = segment
        self.deadband = max(0.0, deadband_px)
        self.confirm_s = max(0.0, confirm_s)
        self.scope = Scope.make(region, exclusions)
        self.state_ttl_s = state_ttl_s
        self._states: dict[int, _LineState] = {}
        self.events: list[CrossingEvent] = []
        self.candidates: list[CandidateCrossing] = []
        self.diag = CrossingDiagnostics()
        self._seen_keys: set[tuple[int, int]] = set()
        self.min_reverse_s = min_reverse_s
        self.jump_abs_rate = jump_abs_rate
        self.jump_factor = jump_factor
        self.duplicate_window_s = duplicate_window_s
        self.duplicate_iou = duplicate_iou
        self._last_event: dict[int, CrossingEvent] = {}
        self._cand_of: dict[int, CandidateCrossing] = {}  # id(event) -> its candidate record
        self._last_box: dict[int, tuple[int, tuple[float, float, float, float]]] = {}

    # ----------------------------------------------------------------------------------------------- helpers
    def _median_rate_before(self, st: _LineState, before_t: float) -> float | None:
        pts = [r for r in st.recent if before_t - 1.0 - 1e-9 <= r[0] <= before_t + 1e-9]
        rates = []
        for (t0, x0, y0, h0), (t1, x1, y1, h1) in zip(pts, pts[1:]):
            if t1 > t0:
                rates.append(math.hypot(x1 - x0, y1 - y0) / max(1.0, min(h0, h1)) / (t1 - t0))
        return float(np.median(rates)) if len(rates) >= 5 else None

    def _candidate(self, obs: Observation, pend: _Pending, direction: str, x: Point | None, t: float, status: str,
                   reason: str = "", rate: float = 0.0) -> CandidateCrossing:
        c = CandidateCrossing(track_id=obs.track_id, frame=pend.first_frame, t=t, direction=direction,
                              x=None if x is None else x[0], y=None if x is None else x[1], status=status,
                              reason=reason, entry_rate=rate)
        self.candidates.append(c)
        return c

    # ----------------------------------------------------------------------------------------------- update
    def update(self, obs: Observation) -> CrossingEvent | None:
        p = obs.anchor
        box = (obs.x1, obs.y1, obs.x2, obs.y2)
        self._last_box[obs.track_id] = (obs.frame, box)
        st = self._states.get(obs.track_id)
        if st is None:
            st = self._states[obs.track_id] = _LineState()
        st.last_seen_t = obs.t
        st.recent.append((obs.t, p[0], p[1], obs.height))
        s = self.seg.signed_distance(p)

        if abs(s) <= self.deadband:
            if st.side == 0 and st.last_point is None:
                st.last_point = None  # still unknown; remember we started in the band
            return None
        side_now = 1 if s > 0 else -1

        if st.side == 0:
            if st.last_point is None and st.pending is None:
                self.diag.initial_side_established += 1
            st.side, st.last_point, st.last_t = side_now, p, obs.t
            return None

        if side_now == st.side:
            if st.pending is not None:
                self.diag.pending_cancelled += 1
            st.pending = None
            st.last_point, st.last_t = p, obs.t
            return None

        # Observation on the opposite side.
        if st.pending is None:
            assert st.last_point is not None
            st.pending = _Pending(side_now, p, obs.frame, obs.t, 1, st.last_point, st.last_t, obs.height)
        else:
            st.pending.count += 1
        pend = st.pending
        min_count = 1 if self.confirm_s == 0 else 2
        if pend.count < min_count or (obs.t - pend.first_t) < self.confirm_s - 1e-9:
            return None

        # Confirmed side change: decide whether it is a countable crossing of the finite segment.
        st.side, st.last_point, st.last_t, st.pending = side_now, p, obs.t, None
        direction = "a" if side_now > 0 else "b"
        crosses, x, frac = path_crosses_segment(self.seg, pend.prev_point, pend.first_point)
        t_cross = pend.prev_t + (frac if frac is not None else 1.0) * (pend.first_t - pend.prev_t)
        if not crosses or x is None or frac is None:
            self.diag.side_changes_outside_segment += 1
            self._candidate(obs, pend, direction, x, t_cross, "rejected", "crossed the line's extension, not the segment")
            return None
        outside = self.scope.why_outside(x)
        if outside is not None:
            if outside == "outside the region":
                self.diag.side_changes_outside_region += 1
            else:
                self.diag.side_changes_in_excluded_area += 1
            self._candidate(obs, pend, direction, x, t_cross, "rejected", f"crossing point {outside}")
            return None
        key = (obs.track_id, pend.first_frame)
        if key in self._seen_keys:  # defensive: never count the same event twice
            return None
        self._seen_keys.add(key)

        dt_entry = max(1e-6, pend.first_t - pend.prev_t)
        entry_rate = math.hypot(pend.first_point[0] - pend.prev_point[0], pend.first_point[1] - pend.prev_point[1]) \
            / max(1.0, pend.first_h) / dt_entry
        median = self._median_rate_before(st, pend.prev_t)
        jump_threshold = max(self.jump_abs_rate, self.jump_factor * median) if median is not None else 15.0
        ev = CrossingEvent(track_id=obs.track_id, frame=pend.first_frame, t=t_cross, direction=direction, x=x[0],
                           y=x[1], entry_rate=entry_rate, jump=entry_rate >= jump_threshold)

        # (1) Box-jump pair: same track crosses back quickly AND both crossings were anomalous jumps.
        last = self._last_event.get(obs.track_id)
        if (last is not None and last.direction != ev.direction and ev.t - last.t < self.min_reverse_s
                and last.jump and ev.jump):
            reason = (f"box-jump pair: crossed back after {ev.t - last.t:.2f} s and both crossings entered by a jump "
                      f"({last.entry_rate:.0f} and {ev.entry_rate:.0f} box-heights/s)")
            if last in self.events:
                self.events.remove(last)
            prev_c = self._cand_of.get(id(last))
            if prev_c is not None:
                prev_c.status, prev_c.reason = "suppressed", reason
            self._candidate(obs, pend, direction, x, t_cross, "suppressed", reason, entry_rate)
            del self._last_event[obs.track_id]
            self.diag.box_jump_pairs_dropped += 1
            return None

        # (2) Duplicate track: another track counted the same way moments ago and its box overlaps this one NOW.
        for other in reversed(self.events):
            if ev.t - other.t > self.duplicate_window_s:
                break
            if other.track_id == ev.track_id or other.direction != ev.direction:
                continue
            ob = self._last_box.get(other.track_id)
            if ob is None or abs(ob[0] - obs.frame) > 2:
                continue
            overlap = _iou(box, ob[1])
            if overlap >= self.duplicate_iou:
                c = self._candidate(obs, pend, direction, x, t_cross, "suppressed",
                                    f"duplicate of track {other.track_id}: same direction {abs(ev.t - other.t):.2f} s "
                                    f"apart, boxes overlap IoU {overlap:.2f} in the same frame", entry_rate)
                c.related_track = other.track_id
                self.diag.duplicate_tracks_dropped += 1
                return None

        self.events.append(ev)
        self._last_event[obs.track_id] = ev
        self._cand_of[id(ev)] = self._candidate(obs, pend, direction, x, t_cross, "counted", "", entry_rate)
        return ev

    def expire(self, now_t: float) -> None:
        """Drop state of tracks not seen for state_ttl_s (bounds memory on long videos)."""
        stale = [tid for tid, st in self._states.items() if now_t - st.last_seen_t > self.state_ttl_s]
        for tid in stale:
            del self._states[tid]
            self._last_box.pop(tid, None)

    def track_side(self, track_id: int) -> int:
        st = self._states.get(track_id)
        return st.side if st else 0


# --------------------------------------------------------------------------------------------------
# Stationary estimate
# --------------------------------------------------------------------------------------------------
@dataclass
class StationaryEpisode:
    track_id: int
    start_t: float
    end_t: float
    stationary_s: float  # accumulated observed stationary time (excludes frames where the track was missing)
    start_frame: int
    end_frame: int
    x: float
    y: float
    cls: str = ""
    merged_runs: int = 0  # occlusion-split runs of the same track joined into this stop


@dataclass
class _StatState:
    hist: deque = field(default_factory=deque)  # (t, x1, y1, x2, y2, h, clipL, clipR, clipT, clipB)
    last_t: float | None = None
    cont_start_t: float = 0.0  # start of the current continuously-observed stretch
    run_s: float = 0.0
    run_start_t: float = 0.0
    run_start_frame: int = 0
    run_last_frame: int = 0
    run_last_t: float = 0.0
    run_pos: Point = (0.0, 0.0)
    run_h: float = 1.0
    run_end_pos: Point = (0.0, 0.0)
    prev: dict | None = None  # last closed run of this track (for merging occlusion-split stops)
    run_ep: object = None  # the reported episode this run belongs to (if already reported)
    run_merged: int = 0
    in_run: bool = False


class StationaryEstimator:
    """Estimates when a tracked vehicle is (nearly) motionless in IMAGE SPACE.

    At each observation the anchor positions in the trailing ``window_s`` are split into an early and
    a late quarter; each quarter is averaged (smoothing detector jitter) and the displacement between
    the two averages is divided by the median box height (normalising for perspective / object size)
    and scaled to a full window length (so a span shortened by a dropout is judged at the same rate).
    The track is "stationary" at that frame if this rate <= ``motion_ratio`` box heights per window.

    * Hysteresis: entering a run needs rate <= ``motion_ratio``; leaving it needs rate > ``exit_factor`` x that
      (default 2x). Detector jitter on small boxes reached ~1.7x the entry threshold on real footage. A vehicle
      crawling below 2x after a stop therefore still counts as stationary.
    * A stop of the SAME track that resumes within ``merge_gap_s``, back where its previous run ended (within the
      stationary tolerance) and within ``merge_dist_ratio`` box heights of where the stop began, continues the earlier
      episode: passing traffic briefly occluding a stopped vehicle would otherwise split it. Stop-and-go creeping moves
      further than the tolerance between pauses and is not merged.
    * Requires >= ``window_s`` of continuous history, >= ``min_coverage`` of the expected frames in the
      window, and at least half a window between the early and late averages.
    * Each stationary observation adds exactly one frame duration (1/fps). Missing frames add nothing.
    * A gap longer than ``max_gap_s`` breaks continuity: history is cleared and any run ends.
    * Stationary time starts when the window criterion is first met, so it UNDER-estimates the true
      stopped time by up to ``window_s``. It says nothing about whether an engine is running.
    """

    def __init__(
        self,
        fps: float,
        window_s: float,
        motion_ratio: float,
        threshold_s: float,
        max_gap_s: float = 0.5,
        min_coverage: float = 0.6,
        exit_factor: float = 2.0,
        merge_gap_s: float = 3.0,
        merge_dist_ratio: float = 0.5,
    ):
        self.fps = fps
        self.dt = 1.0 / fps
        self.window_s = window_s
        self.motion_ratio = motion_ratio
        self.threshold_s = threshold_s
        self.max_gap_s = max(max_gap_s, 1.5 * self.dt)
        self.min_coverage = min_coverage
        self.exit_factor = max(1.0, exit_factor)
        self.merge_gap_s = merge_gap_s
        self.merge_dist_ratio = merge_dist_ratio
        self._st: dict[int, _StatState] = {}
        self.episodes: list[StationaryEpisode] = []

    def _close_run(self, tid: int, st: _StatState) -> None:
        if not st.in_run:
            return
        if st.run_s >= self.threshold_s - 1e-9:
            if st.run_ep is not None:  # a resumed stop: extend the episode already reported
                ep = st.run_ep
                ep.end_t, ep.end_frame, ep.stationary_s, ep.merged_runs = (st.run_last_t, st.run_last_frame, st.run_s,
                                                                           st.run_merged)
            else:
                st.run_ep = StationaryEpisode(track_id=tid, start_t=st.run_start_t, end_t=st.run_last_t,
                                              stationary_s=st.run_s, start_frame=st.run_start_frame,
                                              end_frame=st.run_last_frame, x=st.run_pos[0], y=st.run_pos[1],
                                              merged_runs=st.run_merged)
                self.episodes.append(st.run_ep)
        st.prev = {"start_t": st.run_start_t, "end_t": st.run_last_t, "s": st.run_s, "start_frame": st.run_start_frame,
                   "pos": st.run_pos, "end_pos": st.run_end_pos, "h": st.run_h, "ep": st.run_ep,
                   "merged": st.run_merged}
        st.in_run = False
        st.run_s = 0.0
        st.run_ep = None

    def update(self, obs: Observation, anchor: Point | None = None, *,
               edges: tuple[float, float, float, float] | None = None,
               clipped: tuple[bool, bool, bool, bool] = (False, False, False, False)) -> float:
        """Feed one observation; returns the current stationary run length (s) for this track (0 if moving).

        ``anchor`` overrides the box anchor (e.g. camera-compensated scene coordinates).
        ``edges`` = (x1, y1, x2, y2) of the box, optionally camera-compensated, with ``clipped`` = which of the
        left/right/top/bottom edges lie on the frame border. Motion is then measured from edges that are NOT clipped,
        because a clipped box's centre does not follow the vehicle but its free edges do.
        """
        st = self._st.get(obs.track_id)
        if st is None:
            st = self._st[obs.track_id] = _StatState()
        if st.last_t is not None and obs.t - st.last_t > self.max_gap_s:
            self._close_run(obs.track_id, st)
            st.hist.clear()
        if st.last_t is None or not st.hist:
            st.cont_start_t = obs.t
        if edges is None:
            ax, ay = anchor if anchor is not None else obs.anchor
            entry = (obs.t, ax, ay, ax, ay, obs.height, False, False, False, False)
        else:
            x1, y1, x2, y2 = edges
            ax, ay = (x1 + x2) / 2, y2
            entry = (obs.t, x1, y1, x2, y2, obs.height, *clipped)
        st.hist.append(entry)
        horizon = obs.t - self.window_s - 0.5 * self.dt
        while st.hist and st.hist[0][0] < horizon:
            st.hist.popleft()
        st.last_t = obs.t

        stationary: bool | None = None  # None = not enough data to judge (neither extends nor ends a run)
        expected = self.window_s * self.fps + 1
        history_ok = obs.t - st.cont_start_t >= self.window_s - 0.5 * self.dt
        if history_ok and len(st.hist) >= self.min_coverage * expected:
            # Choose ONE reference per window: the edges that stay free of the frame border throughout it.
            cl = any(e[6] for e in st.hist)
            cr = any(e[7] for e in st.hist)
            ct = any(e[8] for e in st.hist)
            cb = any(e[9] for e in st.hist)

            def ref(e):
                x = e[1] if (cr and not cl) else e[3] if (cl and not cr) else None if (cl and cr) else (e[1] + e[3]) / 2
                y = e[2] if (cb and not ct) else None if (cb and ct) else e[4]
                return x, y

            q = self.window_s * 0.25
            t0, t1 = st.hist[0][0], st.hist[-1][0]
            early = [(e[0], *ref(e)) for e in st.hist if e[0] <= t0 + q + 1e-9]
            late = [(e[0], *ref(e)) for e in st.hist if e[0] >= t1 - q - 1e-9]
            et = float(np.mean([p[0] for p in early]))
            lt = float(np.mean([p[0] for p in late]))
            span = lt - et
            dx = 0.0 if early[0][1] is None else float(np.mean([p[1] for p in late]) - np.mean([p[1] for p in early]))
            dy = 0.0 if early[0][2] is None else float(np.mean([p[2] for p in late]) - np.mean([p[2] for p in early]))
            # Both axes must be observable: a box clipped on both sides could be driving across the frame.
            usable = early[0][1] is not None and early[0][2] is not None
            if usable and span >= 0.5 * self.window_s:  # dropouts may shorten the usable span; demand at least half
                size = float(np.median([e[5] for e in st.hist]))
                # displacement in box heights, expressed per window length (a rate, so short spans are fair)
                rate = math.hypot(dx, dy) / max(size, 1.0) * (self.window_s / span)
                # Hysteresis: a run starts at <= motion_ratio but only ends above exit_factor * motion_ratio,
                # so detector jitter around the threshold does not split one stop into several episodes.
                limit = self.motion_ratio * (self.exit_factor if st.in_run else 1.0)
                stationary = rate <= limit

        if stationary is None:
            return st.run_s if st.in_run else 0.0
        # Smoothed position (window mean of the anchor), robust to a few distorted samples during an occlusion.
        ax = float(np.mean([(e[1] + e[3]) / 2 for e in st.hist]))
        ay = float(np.mean([e[4] for e in st.hist]))
        if stationary:
            if not st.in_run:
                st.in_run = True
                h = float(np.median([e[5] for e in st.hist]))
                prev = st.prev
                hm = max(1.0, min(h, prev["h"])) if prev is not None else 1.0
                if (prev is not None and obs.t - prev["end_t"] <= self.merge_gap_s
                        # back where it was when the previous run ended (within the stationary tolerance): an
                        # occlusion distorts the box but the vehicle has not moved. Stop-and-go creeping fails this.
                        and math.hypot(ax - prev["end_pos"][0], ay - prev["end_pos"][1])
                        <= self.motion_ratio * self.exit_factor * hm
                        # and never drifted far from where the stop began
                        and math.hypot(ax - prev["pos"][0], ay - prev["pos"][1]) <= self.merge_dist_ratio * hm):
                    # The same track stops again where it was: an occlusion split the stop. Continue it (the gap
                    # itself adds no time). Different tracks are never merged - successive cars reuse a stop line.
                    st.run_s, st.run_start_t, st.run_start_frame = prev["s"], prev["start_t"], prev["start_frame"]
                    st.run_pos, st.run_h, st.run_ep, st.run_merged = prev["pos"], prev["h"], prev["ep"], prev["merged"] + 1
                else:
                    st.run_s = 0.0
                    st.run_start_t = obs.t
                    st.run_start_frame = obs.frame
                    st.run_pos = (ax, ay)
                    st.run_h = h
                    st.run_ep, st.run_merged = None, 0
            st.run_s += self.dt
            st.run_end_pos = (ax, ay)
            st.run_last_t = obs.t
            st.run_last_frame = obs.frame
            return st.run_s
        if st.in_run:
            self._close_run(obs.track_id, st)
        return 0.0

    def finish(self) -> None:
        for tid, st in self._st.items():
            self._close_run(tid, st)
        self.episodes.sort(key=lambda e: (e.start_t, e.track_id))


# --------------------------------------------------------------------------------------------------
# Occupancy heatmap
# --------------------------------------------------------------------------------------------------
class OccupancyHeatmap:
    """Cumulative image-space occupancy of tracked anchors, weighted by elapsed video time.

    Each observation adds one frame duration (seconds) to the grid cell under its anchor, so a cell's
    value is "vehicle-seconds of anchor presence". The grid is ``downscale`` times coarser than the
    working frame. For display it is Gaussian-smoothed (sigma = ``sigma_cells``) and divided by its
    99th-percentile non-zero value, then clipped to [0, 1]. This is NOT traffic density per lane-km,
    speed, or risk; perspective makes distant areas appear denser.
    """

    def __init__(self, width: int, height: int, downscale: int = 4, sigma_cells: float = 3.0):
        self.w, self.h, self.ds = width, height, downscale
        self.gw, self.gh = max(1, math.ceil(width / downscale)), max(1, math.ceil(height / downscale))
        self.acc = np.zeros((self.gh, self.gw), dtype=np.float32)
        self.sigma = sigma_cells
        self.total_seconds = 0.0

    def add(self, p: Point, seconds: float) -> None:
        gx, gy = int(p[0] // self.ds), int(p[1] // self.ds)
        if 0 <= gx < self.gw and 0 <= gy < self.gh:
            self.acc[gy, gx] += seconds
            self.total_seconds += seconds

    def normalised(self) -> np.ndarray:
        """Smoothed grid scaled to [0, 1] (float32, grid resolution)."""
        import cv2

        if not self.acc.any():
            return np.zeros_like(self.acc)
        k = int(2 * math.ceil(3 * self.sigma) + 1)
        sm = cv2.GaussianBlur(self.acc, (k, k), self.sigma)
        pos = sm[sm > 0]
        ref = float(np.percentile(pos, 99)) if pos.size else 1.0
        return np.clip(sm / max(ref, 1e-9), 0.0, 1.0).astype(np.float32)


# --------------------------------------------------------------------------------------------------
# Whole-clip analysis
# --------------------------------------------------------------------------------------------------
@dataclass
class FrameRecord:
    frame: int
    t: float
    raw_detections: int
    observations: list[Observation]


@dataclass
class AnalyticsResult:
    fps: float
    n_frames: int
    width: int
    height: int
    stable_class: dict[int, str]
    events: list[CrossingEvent]
    episodes: list[StationaryEpisode]
    heatmap: OccupancyHeatmap
    # per-frame series for time-aligned display
    timeline: dict
    # per (frame, track) stationary run seconds for overlay timers: {frame: {tid: seconds}}
    stationary_runs: dict[int, dict[int, float]]
    in_region: dict[tuple[int, int], bool]
    track_stats: dict
    crossing_diag: CrossingDiagnostics
    class_flicker_tracks: int
    candidates: list = field(default_factory=list)  # every confirmed side change (CandidateCrossing)


def run_analytics(
    frames: Iterable[FrameRecord],
    *,
    fps: float,
    width: int,
    height: int,
    line_px: tuple[Point, Point],
    region_px: Sequence[Point] | None,
    deadband_frac: float,
    confirm_s: float,
    stationary_window_s: float,
    stationary_motion_ratio: float,
    stationary_threshold_s: float,
    class_order: Sequence[str],
    camera_transforms: Sequence[np.ndarray] | None = None,
    exclusions_px: Sequence[Sequence[Point]] = (),
) -> AnalyticsResult:
    """``camera_transforms[i]`` (2x3, frame -> reference) compensates camera motion for the stationary estimate only.
    Crossings, visible counts and the heatmap stay in image coordinates (what the user drew and sees).

    Scope (region minus exclusion zones) is decided per observation by the track's ANCHOR and applies to everything
    derived here: tracks in view, stationary episodes, the heatmap, track/class statistics and the overlay flag that
    hides out-of-scope boxes, labels and trails. Crossings use the interpolated crossing point instead."""
    seg = Segment(line_px[0], line_px[1])
    diag = math.hypot(width, height)
    scope = Scope.make(region_px, exclusions_px)
    counter = LineCrossingCounter(seg, deadband_px=deadband_frac * diag, confirm_s=confirm_s, region=region_px,
                                  exclusions=exclusions_px)
    stat = StationaryEstimator(fps, stationary_window_s, stationary_motion_ratio, stationary_threshold_s)
    heat = OccupancyHeatmap(width, height)
    voter = ClassVoter(class_order)
    dt = 1.0 / fps
    edge_mx, edge_my = max(1.0, 0.01 * width), max(1.0, 0.01 * height)

    per_frame_tracks: list[tuple[int, float, list[int]]] = []  # (frame, t, track ids in region)
    stationary_runs: dict[int, dict[int, float]] = {}
    in_region: dict[tuple[int, int], bool] = {}
    first_seen: dict[int, float] = {}
    last_seen: dict[int, float] = {}
    seen_frames: dict[int, int] = defaultdict(int)
    gaps: dict[int, int] = defaultdict(int)
    last_frame_of: dict[int, int] = {}
    in_scope_tracks: set[int] = set()
    n_frames = 0

    for fr in frames:
        n_frames = max(n_frames, fr.frame + 1)
        ids_in_region: list[int] = []
        runs: dict[int, float] = {}
        for ob in fr.observations:
            voter.add(ob.track_id, ob.cls, ob.conf)
            inside = scope.contains(ob.anchor)
            in_region[(fr.frame, ob.track_id)] = inside
            counter.update(ob)
            if ob.track_id in last_frame_of and fr.frame - last_frame_of[ob.track_id] > 1:
                gaps[ob.track_id] += 1
            last_frame_of[ob.track_id] = fr.frame
            first_seen.setdefault(ob.track_id, ob.t)
            last_seen[ob.track_id] = ob.t
            seen_frames[ob.track_id] += 1
            if inside:
                in_scope_tracks.add(ob.track_id)
                ids_in_region.append(ob.track_id)
                # A box cut off by the frame edge has a centre that does not follow the vehicle; its free edges do.
                # The detector's box for a clipped vehicle often stops short of the border, hence a 1% margin.
                clipped = (ob.x1 <= edge_mx, ob.x2 >= width - edge_mx, ob.y1 <= edge_my, ob.y2 >= height - edge_my)
                x1, y1, x2, y2 = ob.x1, ob.y1, ob.x2, ob.y2
                if camera_transforms is not None and fr.frame < len(camera_transforms):
                    m = camera_transforms[fr.frame]
                    x1, y1 = (m[0, 0] * x1 + m[0, 1] * y1 + m[0, 2], m[1, 0] * x1 + m[1, 1] * y1 + m[1, 2])
                    x2, y2 = (m[0, 0] * ob.x2 + m[0, 1] * ob.y2 + m[0, 2], m[1, 0] * ob.x2 + m[1, 1] * ob.y2 + m[1, 2])
                run = stat.update(ob, edges=(x1, y1, x2, y2), clipped=clipped)
                if run > 0:
                    runs[ob.track_id] = run
                heat.add(ob.anchor, dt)
        if runs:
            stationary_runs[fr.frame] = runs
        per_frame_tracks.append((fr.frame, fr.t, ids_in_region))
        if fr.frame % 30 == 0:
            counter.expire(fr.t)
    stat.finish()

    stable = voter.all_stable()
    for ev in counter.events:
        ev.cls = stable.get(ev.track_id, "unknown")
    for cand in counter.candidates:
        cand.cls = stable.get(cand.track_id, "unknown")
    for ep in stat.episodes:
        ep.cls = stable.get(ep.track_id, "unknown")

    # Time-aligned series: one entry per frame.
    timeline = _build_timeline(per_frame_tracks, counter.events, stationary_runs, stable, stationary_threshold_s,
                               class_order, n_frames, fps)
    # Track statistics describe tracks that were in scope at least once (their whole lifetime); tracks that never
    # entered the scope are only counted, so excluded objects cannot inflate track or class totals.
    durations = [last_seen[t] - first_seen[t] + dt for t in first_seen if t in in_scope_tracks]
    track_stats = {
        "confirmed_track_ids": len(in_scope_tracks),
        "tracks_with_gaps": sum(1 for t, v in gaps.items() if v > 0 and t in in_scope_tracks),
        "reappearances_after_gap": int(sum(v for t, v in gaps.items() if t in in_scope_tracks)),
        "median_track_duration_s": round(float(np.median(durations)), 2) if durations else 0.0,
        "short_tracks_under_0_5s": sum(1 for d in durations if d < 0.5),
        "by_stable_class": {c: sum(1 for t, v in stable.items() if v == c and t in in_scope_tracks) for c in class_order},
        "tracks_never_in_scope": len(first_seen) - len(in_scope_tracks),
    }
    return AnalyticsResult(
        fps=fps, n_frames=n_frames, width=width, height=height, stable_class=stable, events=counter.events,
        episodes=stat.episodes, heatmap=heat, timeline=timeline, stationary_runs=stationary_runs,
        in_region=in_region, track_stats=track_stats, crossing_diag=counter.diag,
        class_flicker_tracks=voter.flicker_tracks(in_scope_tracks),
        candidates=counter.candidates,
    )


def _build_timeline(per_frame_tracks, events, stationary_runs, stable, threshold_s, class_order, n_frames, fps):
    ev_by_frame: dict[int, list[CrossingEvent]] = defaultdict(list)
    for ev in events:
        ev_by_frame[ev.frame].append(ev)
    cum = {"a": {c: 0 for c in class_order}, "b": {c: 0 for c in class_order}}
    visible = {c: [0] * n_frames for c in class_order}
    cross_a = {c: [0] * n_frames for c in class_order}
    cross_b = {c: [0] * n_frames for c in class_order}
    stationary_now = [0] * n_frames
    index = {f: (t, ids) for f, t, ids in per_frame_tracks}
    for f in range(n_frames):
        for ev in ev_by_frame.get(f, []):
            if ev.cls in cum[ev.direction]:
                cum[ev.direction][ev.cls] += 1
        _, ids = index.get(f, (f / fps, []))
        for tid in ids:
            c = stable.get(tid)
            if c in visible:
                visible[c][f] += 1
        for c in class_order:
            cross_a[c][f] = cum["a"][c]
            cross_b[c][f] = cum["b"][c]
        runs = stationary_runs.get(f, {})
        stationary_now[f] = sum(1 for s in runs.values() if s >= threshold_s - 1e-9)
    return {
        "fps": fps,
        "n_frames": n_frames,
        "classes": list(class_order),
        "visible": visible,
        "crossings_a": cross_a,
        "crossings_b": cross_b,
        "stationary_now": stationary_now,
    }
