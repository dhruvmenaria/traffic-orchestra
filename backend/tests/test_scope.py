"""Scope = region of interest minus exclusion zones. One rule (the track's anchor, per frame) must govern every
measurement and every overlay. Synthetic fixtures (see fixtures.py), not model output."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from fixtures import obs, straight_path
from traffic_orchestra.analytics import FrameRecord, LineCrossingCounter, run_analytics
from traffic_orchestra.geometry import Scope, Segment
from traffic_orchestra.render import OverlayPainter, RenderInputs
from traffic_orchestra.schemas import AnalysisConfig, LineConfig, RenderConfig

FPS = 30.0
CLASSES = ["car", "motorcycle", "bus", "truck", "bicycle"]
LINE = ((200, 300), (600, 300))
SIGN_ZONE = [(20, 60), (120, 60), (120, 160), (20, 160)]  # an off-road "sign" area, top-left


def _frames(observations, n):
    by_f = {}
    for o in observations:
        by_f.setdefault(o.frame, []).append(o)
    return [FrameRecord(f, f / FPS, len(by_f.get(f, [])), by_f.get(f, [])) for f in range(n)]


def _run(observations, n, region=None, exclusions=()):
    return run_analytics(
        _frames(observations, n), fps=FPS, width=800, height=600, line_px=LINE, region_px=region,
        deadband_frac=0.008, confirm_s=0.1, stationary_window_s=1.0, stationary_motion_ratio=0.08,
        stationary_threshold_s=3.0, class_order=CLASSES, exclusions_px=exclusions)


def _scene(n=180):
    """6 s: a static false detection on a sign (#1), a genuinely parked car on the road (#2) and a car crossing the
    line (#3). Mirrors the confirmed fault pattern: a static, low-confidence 'car' off the road."""
    sign = [obs(i, FPS, 1, 70, 140, conf=0.45, w=60, h=55) for i in range(n)]
    parked = [obs(i, FPS, 2, 700, 450) for i in range(n)]
    moving = straight_path(3, FPS, (400, 200), (400, 400), 31, frame0=60)
    return sign + parked + moving


def test_scope_combines_region_and_exclusions():
    sc = Scope.make([(0, 0), (500, 0), (500, 500), (0, 500)], [[(100, 100), (200, 100), (200, 200), (100, 200)]])
    assert sc.contains((50, 50))
    assert sc.why_outside((150, 150)) == "inside an excluded area"
    assert sc.why_outside((600, 50)) == "outside the region"
    assert Scope.make().active is False and Scope.make().contains((1e6, -1e6))
    assert Scope.make(None, [[(0, 0), (1, 1)]]).active is False  # degenerate zones are ignored


def test_without_exclusion_the_static_false_track_pollutes_measures():
    """Documents the confirmed behaviour before the fix: nothing filters a static off-road false detection."""
    res = _run(_scene(), 180)
    assert {ep.track_id for ep in res.episodes} == {1, 2}  # the sign becomes a 'stationary episode'
    assert res.track_stats["confirmed_track_ids"] == 3
    assert max(sum(res.timeline["visible"][c][f] for c in CLASSES) for f in range(180)) == 3


def test_exclusion_removes_the_false_track_from_every_measure_and_keeps_the_parked_car():
    res = _run(_scene(), 180, exclusions=[SIGN_ZONE])
    # stationary: the parked car is preserved (no movement is required to be accepted); the sign is gone
    assert [ep.track_id for ep in res.episodes] == [2]
    # tracks in view never include the excluded track
    assert max(sum(res.timeline["visible"][c][f] for c in CLASSES) for f in range(180)) == 2
    # heatmap: nothing accumulates inside the zone
    gx0, gy0, gx1, gy1 = (int(v / res.heatmap.ds) for v in (20, 60, 120, 160))
    assert res.heatmap.acc[gy0:gy1 + 1, gx0:gx1 + 1].sum() == 0
    assert res.heatmap.total_seconds == pytest.approx((180 + 31) / FPS, abs=1e-6)  # parked 6 s + passing car only
    # overlay flag drives drawing: the sign is out of scope in every frame
    assert not any(v for (f, tid), v in res.in_region.items() if tid == 1)
    # track/class statistics only describe tracks that were ever in scope
    assert res.track_stats["confirmed_track_ids"] == 2
    assert res.track_stats["tracks_never_in_scope"] == 1
    assert res.track_stats["by_stable_class"]["car"] == 2
    # the real crossing is unaffected
    assert [(e.track_id, e.direction) for e in res.events] == [(3, "a")]


def test_track_statistics_ignore_tracks_that_never_enter_the_region():
    """Confirmed fault: summary track/class totals counted every track, including ones always outside the region."""
    region = [(300, 0), (800, 0), (800, 600), (300, 600)]  # right part of the frame only
    res = _run(_scene(), 180, region=region)
    assert res.track_stats["confirmed_track_ids"] == 2  # #2 parked and #3 crossing; #1 is outside
    assert res.track_stats["tracks_never_in_scope"] == 1


def test_crossing_point_inside_an_exclusion_zone_is_rejected_with_a_reason():
    c = LineCrossingCounter(Segment(*LINE), deadband_px=4, confirm_s=0.1,
                            exclusions=[[(350, 250), (450, 250), (450, 350), (350, 350)]])
    for o in straight_path(1, FPS, (400, 200), (400, 400), 31):
        c.update(o)
    for o in straight_path(2, FPS, (250, 200), (250, 400), 31):
        c.update(o)
    assert [e.track_id for e in c.events] == [2]
    rej = [x for x in c.candidates if x.status == "rejected"]
    assert len(rej) == 1 and rej[0].track_id == 1 and rej[0].reason == "crossing point inside an excluded area"
    assert c.diag.side_changes_in_excluded_area == 1


def test_a_track_leaving_the_scope_is_only_measured_while_inside():
    """A real vehicle that drives INTO an excluded area is measured up to the zone edge, then disappears from overlays."""
    path = straight_path(1, FPS, (60, 300), (60, 100), 61)  # drives up into the sign zone (y < 160)
    res = _run(path, 61, exclusions=[SIGN_ZONE])
    flags = [res.in_region[(f, 1)] for f in range(61)]
    assert flags[0] and not flags[-1]
    assert flags == sorted(flags, reverse=True)  # in scope, then out; never back
    assert res.track_stats["confirmed_track_ids"] == 1


def test_config_validates_exclusions_and_accepts_old_configs():
    line = LineConfig(a=(0.1, 0.5), b=(0.9, 0.5))
    assert AnalysisConfig(line=line).exclusions == []  # configs saved before this field still load
    ok = AnalysisConfig(line=line, exclusions=[[(0.1, 0.1), (0.2, 0.1), (0.2, 0.2)]])
    assert len(ok.exclusions) == 1
    with pytest.raises(ValidationError):
        AnalysisConfig(line=line, exclusions=[[(0.1, 0.1), (0.2, 0.2)]])  # < 3 points
    with pytest.raises(ValidationError):
        AnalysisConfig(line=line, exclusions=[[(0.1, 0.1), (0.2, 0.2), (0.3, 0.3)]])  # zero area
    with pytest.raises(ValidationError):
        AnalysisConfig(line=line, exclusions=[[(0.1, 0.1), (1.5, 0.1), (0.2, 0.2)]])  # outside the frame
    with pytest.raises(ValidationError):
        AnalysisConfig(line=line, exclusions=[[(0.1, 0.1), (0.2, 0.1), (0.2, 0.2)]] * 17)


def _ri(rows, exclusions=()):
    tl = {"classes": ["car"], "crossings_a": {"car": [0]}, "crossings_b": {"car": [0]}, "visible": {"car": [0]},
          "stationary_now": [0], "n_frames": 1}
    return RenderInputs(working=Path("unused.mp4"), width=320, height=240, fps=30.0, fps_rational="30/1", n_frames=1,
                        overlay_frames=[rows], events=[], timeline=tl, line_px=((0, 230), (10, 230)), label_a="A",
                        label_b="B", region_px=None, stationary_threshold_s=3.0, classes=["car"],
                        exclusions_px=[list(z) for z in exclusions])


def test_exported_overlay_draws_nothing_for_out_of_scope_tracks():
    """Confirmed fault: out-of-scope tracks were still drawn (grey box, coloured trail) in the exported videos."""
    rc = RenderConfig(boxes=True, labels=True, trails=True, line=False, region=False, heatmap=False)
    row_out = [7, "car", 100, 60, 180, 120, 0, 0.0]  # in_region flag 0
    p = OverlayPainter(_ri([row_out]), rc)
    p.advance(0)
    blank = np.zeros((240, 320, 3), np.uint8)
    assert not p.paint(blank, 0).any()
    row_in = [7, "car", 100, 60, 180, 120, 1, 0.0]
    p2 = OverlayPainter(_ri([row_in]), rc)
    p2.advance(0)
    assert p2.paint(blank, 0).any()  # the same box in scope is drawn


def test_exclusion_zones_are_outlined_when_the_region_overlay_is_on():
    rc = RenderConfig(boxes=False, labels=False, trails=False, line=False, region=True, heatmap=False)
    zone = [(40, 40), (120, 40), (120, 120), (40, 120)]
    img = OverlayPainter(_ri([], [zone]), rc).paint(np.full((240, 320, 3), 200, np.uint8), 0)
    assert (img[80, 80] < 200).all()  # inside the zone is dimmed
    assert (img[200, 300] == 200).all()  # in-scope area untouched
