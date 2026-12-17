"""Deterministic tests of the measurement logic using SYNTHETIC observations (see fixtures.py)."""

import math

import numpy as np
import pytest

from fixtures import obs, straight_path
from traffic_orchestra.analytics import (
    ClassVoter,
    FrameRecord,
    LineCrossingCounter,
    Observation,
    OccupancyHeatmap,
    StationaryEstimator,
    run_analytics,
)
from traffic_orchestra.geometry import Segment

FPS = 30.0
# Horizontal line y=300 from x=200 to x=600, drawn left->right: normal points down.
# Direction "a" = top -> bottom (negative -> positive), "b" = bottom -> top.
LINE = Segment((200, 300), (600, 300))


def counter(**kw):
    kw.setdefault("deadband_px", 8.0)
    kw.setdefault("confirm_s", 0.1)
    return LineCrossingCounter(LINE, **kw)


def feed(c, observations):
    return [e for o in observations if (e := c.update(o)) is not None]


# ---------------------------------------------------------------- crossing directions
def test_crossing_top_to_bottom_is_direction_a():
    c = counter()
    evs = feed(c, straight_path(1, FPS, (400, 200), (400, 400), 31))
    assert [e.direction for e in evs] == ["a"]
    assert evs[0].x == pytest.approx(400, abs=1e-6) and evs[0].y == pytest.approx(300, abs=1e-6)
    # crossing happens half-way: t = 0.5 s
    assert evs[0].t == pytest.approx(0.5, abs=1 / FPS)


def test_crossing_bottom_to_top_is_direction_b():
    c = counter()
    evs = feed(c, straight_path(1, FPS, (300, 420), (300, 180), 31))
    assert [e.direction for e in evs] == ["b"]


def test_line_drawn_right_to_left_flips_directions():
    c = LineCrossingCounter(Segment((600, 300), (200, 300)), deadband_px=8, confirm_s=0.1)
    evs = feed(c, straight_path(1, FPS, (400, 200), (400, 400), 31))
    assert [e.direction for e in evs] == ["b"]


# ---------------------------------------------------------------- jitter / hysteresis
def test_jitter_inside_deadband_never_counts():
    c = counter()
    pts = [obs(i, FPS, 1, 400, 300 + (5 if i % 2 else -5)) for i in range(120)]
    assert feed(c, pts) == []


def test_jitter_beyond_deadband_but_alternating_never_confirms():
    # Anchor oscillates +-15 px around the line every frame: each side lasts 1 frame < confirm time.
    c = counter()
    pts = [obs(0, FPS, 1, 400, 250)]  # establish the top side
    pts += [obs(i, FPS, 1, 400, 300 + (15 if i % 2 else -15)) for i in range(1, 121)]
    assert feed(c, pts) == []
    assert c.diag.pending_cancelled > 0


def test_slow_drift_through_deadband_counts_once():
    c = counter()
    # approach, dwell in the deadband for 2 s with small noise, then exit below
    pts = straight_path(1, FPS, (400, 250), (400, 296), 20)
    rng = np.random.default_rng(0)
    pts += [obs(20 + i, FPS, 1, 400, 300 + float(rng.uniform(-6, 6))) for i in range(60)]
    pts += straight_path(1, FPS, (400, 305), (400, 360), 20, frame0=80)
    evs = feed(c, pts)
    assert [e.direction for e in evs] == ["a"]


# ---------------------------------------------------------------- initial side
def test_first_appearance_beside_the_line_is_not_a_crossing():
    c = counter()
    evs = feed(c, straight_path(1, FPS, (400, 320), (400, 420), 30))  # starts just below and moves away
    assert evs == []
    assert c.track_side(1) == 1


def test_first_appearance_on_the_line_is_not_counted_either_way():
    for end_y in (420, 180):
        c = counter()
        evs = feed(c, straight_path(1, FPS, (400, 300), (400, end_y), 30))
        assert evs == [], end_y


def test_first_appearance_on_line_then_genuine_crossing_counts():
    c = counter()
    pts = straight_path(1, FPS, (400, 300), (400, 250), 15)  # emerges upward from the line -> top side
    pts += straight_path(1, FPS, (400, 250), (400, 400), 30, frame0=15)  # then crosses downward
    evs = feed(c, pts)
    assert [e.direction for e in evs] == ["a"]


# ---------------------------------------------------------------- finite segment
def test_passing_the_infinite_extension_is_not_counted():
    c = counter()
    evs = feed(c, straight_path(1, FPS, (700, 200), (700, 400), 31))  # x=700 > B.x=600
    assert evs == []
    assert c.diag.side_changes_outside_segment == 1


def test_diagonal_path_around_the_endpoint_is_not_counted():
    c = counter()
    # Crosses y=300 at x=620 (outside), even though both ends have x within [200, 600+...].
    evs = feed(c, straight_path(1, FPS, (580, 200), (660, 400), 31))
    assert evs == []


# ---------------------------------------------------------------- reverse crossing / no double count
def test_reverse_crossing_is_a_new_event():
    c = counter()
    pts = straight_path(1, FPS, (400, 200), (400, 400), 31)
    pts += [obs(31 + i, FPS, 1, 400, 400) for i in range(30)]  # waits 1 s, then genuinely comes back
    pts += straight_path(1, FPS, (400, 400), (400, 200), 31, frame0=61)
    evs = feed(c, pts)
    assert [e.direction for e in evs] == ["a", "b"]
    assert len({(e.track_id, e.frame) for e in evs}) == 2


def test_lingering_on_new_side_does_not_recount():
    c = counter()
    pts = straight_path(1, FPS, (400, 200), (400, 400), 31)
    pts += [obs(31 + i, FPS, 1, 400, 400) for i in range(200)]
    assert len(feed(c, pts)) == 1


def test_two_tracks_counted_independently():
    c = counter()
    a = straight_path(1, FPS, (300, 200), (300, 400), 31)
    b = straight_path(2, FPS, (500, 400), (500, 200), 31)
    merged = sorted(a + b, key=lambda o: (o.frame, o.track_id))
    evs = feed(c, merged)
    assert sorted((e.track_id, e.direction) for e in evs) == [(1, "a"), (2, "b")]


# ---------------------------------------------------------------- missing detections / expiry
def test_missing_frames_across_the_line_still_counts_once():
    c = counter()
    full = straight_path(1, FPS, (400, 200), (400, 400), 61)
    with_gap = [o for o in full if not (20 <= o.frame <= 40)]  # vanishes for 0.7 s while crossing
    evs = feed(c, with_gap)
    assert [e.direction for e in evs] == ["a"]
    # interpolated crossing time is between last-before and first-after the gap
    assert 19 / FPS <= evs[0].t <= 41 / FPS


def test_expired_track_state_restarts_without_counting():
    c = counter(state_ttl_s=1.0)
    feed(c, straight_path(1, FPS, (400, 200), (400, 250), 10))  # top side
    c.expire(now_t=5.0)  # state dropped
    # same id reappears below the line much later: initial side re-established, no count
    evs = feed(c, straight_path(1, FPS, (400, 350), (400, 400), 10, frame0=150))
    assert evs == []


def test_new_track_id_after_fragmentation_is_not_counted():
    # Documented limitation: if the tracker assigns a new id mid-crossing, the crossing is missed.
    c = counter()
    evs = feed(c, straight_path(1, FPS, (400, 200), (400, 290), 15))
    evs += feed(c, straight_path(2, FPS, (400, 310), (400, 400), 15, frame0=15))
    assert evs == []


# ---------------------------------------------------------------- region
REGION = [(350, 250), (450, 250), (450, 350), (350, 350)]


def test_region_includes_crossing_inside():
    c = counter(region=REGION)
    assert len(feed(c, straight_path(1, FPS, (400, 200), (400, 400), 31))) == 1


def test_region_excludes_crossing_outside():
    c = counter(region=REGION)
    assert feed(c, straight_path(1, FPS, (250, 200), (250, 400), 31)) == []
    assert c.diag.side_changes_outside_region == 1


def test_region_boundary_counts_as_inside():
    c = counter(region=REGION)
    assert len(feed(c, straight_path(1, FPS, (450, 200), (450, 400), 31))) == 1


# ---------------------------------------------------------------- frame-rate independence of confirmation
@pytest.mark.parametrize("fps", [10.0, 25.0, 30.0, 60.0])
def test_crossing_time_is_frame_rate_independent(fps):
    c = LineCrossingCounter(LINE, deadband_px=8, confirm_s=0.1)
    n = int(2 * fps) + 1  # 2 s of travel from y=200 to y=400 -> crosses at 1.0 s
    evs = feed(c, straight_path(1, fps, (400, 200), (400, 400), n))
    assert len(evs) == 1
    assert evs[0].t == pytest.approx(1.0, abs=1.0 / fps)


# ---------------------------------------------------------------- stationary estimate
def _stop_and_go(fps, moving_s=2.0, stopped_s=10.0, tid=1):
    """Vehicle moves 200 px in moving_s, stops for stopped_s, then moves on."""
    out, f = [], 0
    for i in range(int(moving_s * fps)):
        out.append(obs(f, fps, tid, 100 + 200 * i / (moving_s * fps), 300)); f += 1
    for _ in range(int(stopped_s * fps)):
        out.append(obs(f, fps, tid, 300, 300)); f += 1
    for i in range(int(moving_s * fps)):
        out.append(obs(f, fps, tid, 300 + 200 * i / (moving_s * fps), 300)); f += 1
    return out


@pytest.mark.parametrize("fps", [10.0, 15.0, 25.0, 30.0, 60.0])
def test_stationary_duration_uses_video_time_at_any_frame_rate(fps):
    est = StationaryEstimator(fps, window_s=1.0, motion_ratio=0.08, threshold_s=3.0)
    for o in _stop_and_go(fps):
        est.update(o)
    est.finish()
    assert len(est.episodes) == 1
    ep = est.episodes[0]
    # stopped 10 s; the criterion needs a full 1 s window first -> ~9 s accumulated
    assert ep.stationary_s == pytest.approx(9.0, abs=0.3)
    assert ep.start_t == pytest.approx(2.0 + 1.0, abs=0.3)


def test_stationary_requires_history():
    est = StationaryEstimator(30, window_s=1.0, motion_ratio=0.08, threshold_s=0.5)
    runs = [est.update(obs(i, 30, 1, 300, 300)) for i in range(20)]  # only 0.63 s of history
    assert max(runs) == 0.0


def test_stationary_time_not_accumulated_while_missing():
    fps = 30.0
    est = StationaryEstimator(fps, window_s=1.0, motion_ratio=0.08, threshold_s=1.0, max_gap_s=0.5)
    seq = [obs(i, fps, 1, 300, 300) for i in range(0, 150)]  # 5 s stopped
    seq += [obs(i, fps, 1, 300, 300) for i in range(300, 450)]  # missing for 5 s, then 5 s more
    for o in seq:
        est.update(o)
    est.finish()
    # Two separate episodes (gap > max_gap breaks continuity), each ~4 s, never 15 s.
    assert len(est.episodes) == 2
    assert all(ep.stationary_s == pytest.approx(4.0, abs=0.2) for ep in est.episodes)
    assert sum(ep.stationary_s for ep in est.episodes) < 9.0


def test_short_gap_keeps_episode_but_adds_no_time():
    fps = 30.0
    est = StationaryEstimator(fps, window_s=1.0, motion_ratio=0.08, threshold_s=1.0, max_gap_s=0.5)
    frames = [i for i in range(0, 300) if not (150 <= i < 160)]  # 1/3 s dropout
    for i in frames:
        est.update(obs(i, fps, 1, 300, 300))
    est.finish()
    assert len(est.episodes) == 1
    # At most: 10 s observed minus the 1 s window minus the 10 missing frames. Frames right after the
    # dropout whose window cannot be judged add nothing either (conservative), so allow a small shortfall.
    assert 9.0 - 10 / fps - 0.5 <= est.episodes[0].stationary_s <= 9.0 - 10 / fps + 1e-6


def test_jittery_but_parked_vehicle_is_stationary():
    rng = np.random.default_rng(1)
    est = StationaryEstimator(30, window_s=1.0, motion_ratio=0.08, threshold_s=2.0)
    for i in range(300):
        est.update(obs(i, 30, 1, 300 + rng.normal(0, 1.5), 300 + rng.normal(0, 1.5), h=60))
    est.finish()
    assert len(est.episodes) == 1 and est.episodes[0].stationary_s > 7.0


def test_slow_crawl_is_not_stationary():
    est = StationaryEstimator(30, window_s=1.0, motion_ratio=0.08, threshold_s=1.0)
    # 30 px/s with 30 px tall box -> 0.75 box heights per window >> 0.08
    for i in range(300):
        est.update(obs(i, 30, 1, 100 + i, 300))
    est.finish()
    assert est.episodes == []


def test_motion_normalised_by_object_size():
    # Same pixel drift (6 px over the window) is "moving" for a small far vehicle, "stationary" for a large near one.
    def run(h):
        est = StationaryEstimator(30, window_s=1.0, motion_ratio=0.08, threshold_s=1.0)
        for i in range(300):
            est.update(obs(i, 30, 1, 300 + 8 * i / 30, 300, h=h))
        est.finish()
        return len(est.episodes)

    assert run(h=20) == 0
    assert run(h=200) == 1


# ---------------------------------------------------------------- heatmap
def test_heatmap_weights_by_video_time():
    hm30 = OccupancyHeatmap(640, 360)
    hm10 = OccupancyHeatmap(640, 360)
    for _ in range(30):
        hm30.add((100, 100), 1 / 30)
    for _ in range(10):
        hm10.add((100, 100), 1 / 10)
    assert hm30.total_seconds == pytest.approx(1.0)
    assert hm10.total_seconds == pytest.approx(1.0)
    assert np.allclose(hm30.acc, hm10.acc, atol=1e-5)


def test_heatmap_empty_and_out_of_bounds():
    hm = OccupancyHeatmap(100, 100)
    hm.add((-5, 50), 1.0)
    hm.add((500, 50), 1.0)
    assert hm.total_seconds == 0
    assert hm.normalised().max() == 0


def test_heatmap_normalisation_range():
    hm = OccupancyHeatmap(200, 200)
    hm.add((50, 50), 10.0)
    hm.add((150, 150), 1.0)
    n = hm.normalised()
    assert 0.0 <= n.min() and n.max() == pytest.approx(1.0)


# ---------------------------------------------------------------- class stabilisation
def test_class_vote_is_confidence_weighted():
    v = ClassVoter(["car", "motorcycle", "bus", "truck", "bicycle"])
    for _ in range(6):
        v.add(1, "car", 0.6)
    for _ in range(4):
        v.add(1, "truck", 0.5)
    assert v.stable(1) == "car"
    for _ in range(3):
        v.add(1, "truck", 0.9)
    assert v.stable(1) == "truck"  # 2.0+2.7 > 3.6
    assert v.flicker_tracks() == 1


# ---------------------------------------------------------------- whole-clip
def _frames_from(observations, n_frames, fps):
    by_f = {}
    for o in observations:
        by_f.setdefault(o.frame, []).append(o)
    return [FrameRecord(f, f / fps, len(by_f.get(f, [])), by_f.get(f, [])) for f in range(n_frames)]


def _run(frames, fps=30.0, region=None, **kw):
    return run_analytics(
        frames, fps=fps, width=800, height=600, line_px=((200, 300), (600, 300)), region_px=region,
        deadband_frac=0.008, confirm_s=0.1, stationary_window_s=1.0, stationary_motion_ratio=0.08,
        stationary_threshold_s=kw.get("threshold", 3.0), class_order=["car", "motorcycle", "bus", "truck", "bicycle"],
    )


def test_empty_video_has_no_events_and_zero_series():
    res = _run(_frames_from([], 90, 30.0))
    assert res.events == [] and res.episodes == []
    assert res.n_frames == 90
    assert all(v == 0 for v in res.timeline["stationary_now"])
    assert all(sum(res.timeline["visible"][c]) == 0 for c in res.timeline["classes"])
    assert res.track_stats["confirmed_track_ids"] == 0


def test_whole_clip_events_use_stable_class_and_timeline_is_time_aligned():
    o = straight_path(1, 30, (400, 200), (400, 400), 31, cls="truck", conf=0.9)
    o[3] = obs(3, 30, 1, o[3].anchor[0], o[3].anchor[1], cls="car", conf=0.4)  # one flicker frame
    o += straight_path(2, 30, (300, 420), (300, 180), 31, frame0=40, cls="car")
    res = _run(_frames_from(o, 90, 30.0))
    assert [(e.track_id, e.direction, e.cls) for e in res.events] == [(1, "a", "truck"), (2, "b", "car")]
    tl = res.timeline
    first = res.events[0].frame
    assert tl["crossings_a"]["truck"][first - 1] == 0 and tl["crossings_a"]["truck"][first] == 1
    assert tl["crossings_a"]["truck"][-1] == 1 and tl["crossings_b"]["car"][-1] == 1
    assert tl["crossings_b"]["car"][0] == 0  # totals are NOT shown from the first frame
    assert res.class_flicker_tracks == 1


def test_whole_clip_region_filters_visible_counts():
    region = [(0, 0), (800, 0), (800, 250), (0, 250)]  # top band only
    o = straight_path(1, 30, (400, 100), (400, 500), 61)
    res = _run(_frames_from(o, 61, 30.0), region=region)
    vis = res.timeline["visible"]["car"]
    assert vis[0] == 1 and vis[-1] == 0
    assert res.events == []  # the crossing point (400,300) is outside the region


def test_stationary_now_series_respects_threshold():
    o = [obs(i, 30, 1, 300, 300) for i in range(300)]  # 10 s parked
    res = _run(_frames_from(o, 300, 30.0), threshold=3.0)
    s = res.timeline["stationary_now"]
    first_on = s.index(1)
    # window 1 s + threshold 3 s -> ~4 s
    assert first_on / 30 == pytest.approx(4.0, abs=0.1)
    assert len(res.episodes) == 1 and math.isclose(res.episodes[0].stationary_s, 9.0, abs_tol=0.1)


def test_box_clamped_at_frame_edge_counts_after_edge_snapping():
    """Regression for a real miss on the E18 clip: a vehicle whose box is cut off by the bottom of the frame has
    its anchor clamped to y = 720, just beyond a line drawn to y = 712.8, so it crossed the extension only."""
    from traffic_orchestra.geometry import snap_line_to_frame_edges

    a, b = (665.6, 324.0), (819.2, 712.8)
    path = [obs(i, FPS, 1, 790 + 6 * i, 720.0) for i in range(12)]  # moves right along the bottom edge
    plain = LineCrossingCounter(Segment(a, b), deadband_px=8, confirm_s=0.1)
    assert feed(plain, path) == [] and plain.diag.side_changes_outside_segment == 1
    a2, b2, _ = snap_line_to_frame_edges(a, b, 1280, 720)
    snapped = LineCrossingCounter(Segment(a2, b2), deadband_px=8, confirm_s=0.1)
    evs = feed(snapped, path)
    assert len(evs) == 1 and evs[0].direction == "b"


def _jittery_parked(fps=30.0, seconds=20.0, amp=0.7, bump=2.0, h=32.0):
    """Parked car with realistic detector jitter on a small box: a slow wobble plus a brief box flicker every 4 s
    (as when a pole partly occludes the car). Calibrated to the E18 parked car: the estimator's normalised rate
    peaks at ~0.14 box-heights per window, above the 0.08 entry threshold but below 2 x 0.08."""
    out = []
    for i in range(int(seconds * fps)):
        t = i / fps
        flicker = bump if 2.0 <= (t % 4.0) < 2.5 else 0.0
        out.append(obs(i, fps, 1, 300 + amp * math.sin(2 * math.pi * t / 1.7) + flicker,
                       300 + 0.5 * amp * math.cos(2 * math.pi * t / 2.3), h=h))
    return out


def test_hysteresis_keeps_one_episode_through_jitter():
    seq = _jittery_parked()
    # merging off: isolate the effect of hysteresis
    no_hyst = StationaryEstimator(30, 1.0, 0.08, 3.0, exit_factor=1.0, merge_gap_s=0.0)
    hyst = StationaryEstimator(30, 1.0, 0.08, 3.0, exit_factor=2.0, merge_gap_s=0.0)
    for o in seq:
        no_hyst.update(o)
        hyst.update(o)
    no_hyst.finish()
    hyst.finish()
    assert len(no_hyst.episodes) != 1  # jitter crosses 0.08 and splits (or prevents) the stop
    assert len(hyst.episodes) == 1 and hyst.episodes[0].stationary_s > 17.0


def test_departure_still_ends_the_episode_promptly():
    fps = 30.0
    est = StationaryEstimator(fps, 1.0, 0.08, 3.0, exit_factor=2.0)
    seq = [obs(i, fps, 1, 300, 300, h=30) for i in range(int(10 * fps))]
    # then pulls away slowly: 0.5 box-heights per second (15 px/s)
    seq += [obs(int(10 * fps) + i, fps, 1, 300 + 15 * i / fps, 300, h=30) for i in range(int(5 * fps))]
    for o in seq:
        est.update(o)
    est.finish()
    assert len(est.episodes) == 1
    assert 10.0 <= est.episodes[0].end_t <= 11.0


def test_parked_vehicle_cut_off_by_the_frame_edge_is_still_detected():
    """Regression (Madison clip): a parked car whose box touches the right border was excluded entirely by the
    earlier edge rule. Its free (left) edge is perfectly still, so it must be reported."""
    edge = [Observation(i, i / 30, 1, "car", 0.9, 760, 260, 800, 300) for i in range(300)]
    inside = [Observation(i, i / 30, 1, "car", 0.9, 700, 260, 740, 300) for i in range(300)]
    assert len(_run(_frames_from(edge, 300, 30.0)).episodes) == 1
    assert len(_run(_frames_from(inside, 300, 30.0)).episodes) == 1


def test_vehicle_driving_out_of_frame_is_not_stationary():
    """Regression (E18 truck): the clipped box's centre moves at half the vehicle's speed (x2 is pinned to the
    border), but the free left edge moves at full speed and is what gets measured."""
    # 40 px tall box, left edge moving right at 3.5 px/s -> 0.0875 box-h/s: above 0.08 for the free edge, but the
    # pinned centre would only move 1.75 px/s (0.044 box-h/s) and wrongly look stationary.
    seq = [Observation(i, i / 30, 1, "truck", 0.9, 700 + 3.5 * i / 30, 260, 800, 300) for i in range(300)]
    assert _run(_frames_from(seq, 300, 30.0)).episodes == []


def test_box_clipped_on_both_sides_gives_no_verdict():
    wide = [Observation(i, i / 30, 1, "bus", 0.9, 0, 260, 800, 300) for i in range(300)]  # spans the whole width
    res = _run(_frames_from(wide, 300, 30.0))
    # x is unobservable (both side edges pinned), so no verdict is possible: never call it stationary
    assert res.episodes == []



def _stop_with_occlusion(tid_after=1, shift_after=0.0, fps=30.0):
    """A car stopped at (300, 300) for 20 s; at 9-10 s a passing vehicle distorts its box (anchor jumps 25 px)."""
    out = []
    for i in range(int(20 * fps)):
        t = i / fps
        jump = 25.0 if 9.0 <= t < 10.0 else 0.0
        tid = 1 if t < 10.0 else tid_after
        x = 300 + jump + (shift_after if t >= 10.0 else 0.0)
        out.append(obs(i, fps, tid, x, 300, h=40))
    return out


def test_occlusion_split_stop_of_same_track_is_one_episode():
    est = StationaryEstimator(30, 1.0, 0.08, 3.0)
    for o in _stop_with_occlusion():
        est.update(o)
    est.finish()
    assert len(est.episodes) == 1
    ep = est.episodes[0]
    assert ep.merged_runs >= 1 and ep.start_t == pytest.approx(1.0, abs=0.1) and ep.end_t > 19.5
    assert ep.stationary_s < ep.end_t - ep.start_t  # the disturbed stretch adds no time


def test_merge_disabled_shows_the_split():
    est = StationaryEstimator(30, 1.0, 0.08, 3.0, merge_gap_s=0.0)
    for o in _stop_with_occlusion():
        est.update(o)
    est.finish()
    assert len(est.episodes) == 2


def test_different_tracks_at_the_same_spot_are_never_merged():
    est = StationaryEstimator(30, 1.0, 0.08, 3.0)
    for o in _stop_with_occlusion(tid_after=2):  # e.g. the next car in the queue takes the same place
        est.update(o)
    est.finish()
    assert sorted(e.track_id for e in est.episodes) == [1, 2]


def test_same_track_that_crept_forward_is_a_new_stop():
    est = StationaryEstimator(30, 1.0, 0.08, 3.0)
    for o in _stop_with_occlusion(shift_after=40.0):  # moved one box height between the stops
        est.update(o)
    est.finish()
    assert len(est.episodes) == 2


def test_stop_and_go_creeping_is_not_merged_into_a_stop():
    """Regression (E18 car #5): a car in congestion pauses ~1.8 s, creeps 8 px (0.27 box heights), pauses again...
    No single pause reaches the 3 s threshold, so merging must not add them up into a 'stop'."""
    fps, h = 30.0, 30.0
    out, x, i = [], 300.0, 0
    for _cycle in range(8):
        for _ in range(int(1.8 * fps)):      # pause
            out.append(obs(i, fps, 1, x, 300, h=h)); i += 1
        for k in range(int(0.6 * fps)):      # creep 8 px
            x += 8.0 / (0.6 * fps)
            out.append(obs(i, fps, 1, x, 300, h=h)); i += 1
    est = StationaryEstimator(fps, 1.0, 0.08, 3.0)
    for o in out:
        est.update(o)
    est.finish()
    assert est.episodes == []



def test_box_jump_to_a_neighbour_and_back_is_dropped():
    """Regression (Madison A, track #3 at 27.4/27.6 s): the box jumped across the line onto another car and back,
    each time in a single frame (the real jumps were 11-17x the track's median speed)."""
    c = counter()
    pts = [obs(i, FPS, 1, 400, 260) for i in range(30)]                 # parked above the line
    pts += [obs(30 + i, FPS, 1, 400, 340) for i in range(9)]            # box on the neighbour below the line
    pts += [obs(39 + i, FPS, 1, 400, 260) for i in range(30)]           # back on the original car
    feed(c, pts)
    assert c.events == []  # the first crossing is withdrawn when the jump back arrives
    assert c.diag.box_jump_pairs_dropped == 1
    assert [x.status for x in c.candidates] == ["suppressed", "suppressed"]
    assert all("box-jump pair" in x.reason for x in c.candidates)


def test_two_tracks_on_one_vehicle_count_once():
    """Regression (Madison B, #39/#45 and #62/#65): one vehicle, two boxes (car + truck), IoU 0.96-1.00."""
    c = counter()
    a = straight_path(1, FPS, (400, 200), (400, 400), 31)
    b = straight_path(2, FPS, (401, 200), (401, 400), 31)
    evs = feed(c, sorted(a + b, key=lambda o: (o.frame, o.track_id)))
    assert len(evs) == 1 and c.diag.duplicate_tracks_dropped == 1
    dup = [x for x in c.candidates if x.status == "suppressed"]
    assert len(dup) == 1 and dup[0].related_track == 1 and "IoU" in dup[0].reason


def test_close_following_vehicles_in_the_same_lane_both_count():
    """Two separate vehicles reach the same point 0.2 s apart. The old rule (time + distance only) suppressed the
    second one; their boxes are a car length apart in any one frame, so both must count."""
    c = counter()
    a = straight_path(1, FPS, (400, 200), (400, 400), 31)
    b = straight_path(2, FPS, (400, 200), (400, 400), 31, frame0=6)  # 0.2 s behind, same lane
    evs = feed(c, sorted(a + b, key=lambda o: (o.frame, o.track_id)))
    assert len(evs) == 2 and c.diag.duplicate_tracks_dropped == 0


def test_far_adjacent_lane_vehicles_crossing_together_both_count():
    """Small, distant vehicles in adjacent lanes are only ~6 px apart along the line (old rule: suppressed)."""
    c = counter()
    a = straight_path(1, FPS, (400, 200), (400, 400), 31, w=8, h=6)
    b = straight_path(2, FPS, (406, 200), (406, 400), 31, w=8, h=6)
    evs = feed(c, sorted(a + b, key=lambda o: (o.frame, o.track_id)))
    assert len(evs) == 2


def test_motorcycle_filtering_beside_a_car_both_count():
    """A motorcycle alongside a car: anchors 7 px apart, boxes partly overlapping, very different sizes."""
    c = counter()
    car = straight_path(1, FPS, (400, 200), (400, 400), 31, cls="car", w=32, h=24)
    moto = straight_path(2, FPS, (407, 200), (407, 400), 31, cls="motorcycle", w=10, h=14)
    evs = feed(c, sorted(car + moto, key=lambda o: (o.frame, o.track_id)))
    assert len(evs) == 2


def test_genuine_reversal_within_one_second_is_kept():
    """A vehicle rolls over the line and backs up 0.4 s later, with smooth motion (no jump). The old rule dropped
    both events purely on timing."""
    c = counter()
    pts = [obs(i, FPS, 1, 400, 250 + 2 * i) for i in range(10)]                  # approaching at 60 px/s
    down = [obs(10 + i, FPS, 1, 400, 270 + 5 * i) for i in range(13)]            # 150 px/s down to y=330
    up = [obs(23 + i, FPS, 1, 400, 330 - 5 * i) for i in range(13)]              # straight back up to y=270
    feed(c, pts + down + up)
    assert [e.direction for e in c.events] == ["a", "b"]
    assert c.events[1].t - c.events[0].t < 1.0
    assert c.diag.box_jump_pairs_dropped == 0 and not any(e.jump for e in c.events)


def test_candidates_record_why_side_changes_were_not_counted():
    c = counter(region=[(350, 250), (450, 250), (450, 350), (350, 350)])
    feed(c, straight_path(1, FPS, (700, 200), (700, 400), 31))   # past the end of the segment
    feed(c, straight_path(2, FPS, (250, 200), (250, 400), 31))   # crosses the segment outside the region
    feed(c, straight_path(3, FPS, (400, 200), (400, 400), 31))   # counted
    by_track = {x.track_id: x for x in c.candidates}
    assert by_track[1].status == "rejected" and "extension" in by_track[1].reason
    assert by_track[2].status == "rejected" and "region" in by_track[2].reason
    assert by_track[3].status == "counted" and by_track[3].reason == ""


def test_side_by_side_vehicles_in_adjacent_lanes_both_count():
    c = counter()
    a = straight_path(1, FPS, (300, 200), (300, 400), 31)
    b = straight_path(2, FPS, (340, 200), (340, 400), 31)  # 40 px apart along the line, same moment
    evs = feed(c, sorted(a + b, key=lambda o: (o.frame, o.track_id)))
    assert len(evs) == 2 and c.diag.duplicate_tracks_dropped == 0
