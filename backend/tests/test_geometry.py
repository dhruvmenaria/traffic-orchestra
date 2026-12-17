import math

import pytest

from traffic_orchestra.geometry import Letterbox, Segment, path_crosses_segment, point_in_polygon


def test_signed_distance_orientation_y_down():
    # Horizontal line drawn left -> right: the normal points DOWN the screen (positive y).
    seg = Segment((0, 100), (200, 100))
    assert seg.signed_distance((50, 150)) == pytest.approx(50)
    assert seg.signed_distance((50, 40)) == pytest.approx(-60)
    nx, ny = seg.normal_unit()
    assert (nx, ny) == pytest.approx((0.0, 1.0))


def test_finite_segment_vs_infinite_extension():
    seg = Segment((100, 100), (200, 100))
    ok, x, _ = path_crosses_segment(seg, (150, 80), (150, 120))
    assert ok and x == pytest.approx((150, 100))
    # Crosses the infinite line at x=300, beyond B.
    ok, x, _ = path_crosses_segment(seg, (300, 80), (300, 120))
    assert not ok and x == pytest.approx((300, 100))
    # Diagonal path whose crossing point is just past the end.
    ok, _, _ = path_crosses_segment(seg, (195, 80), (215, 120))
    assert not ok
    # Endpoint touch counts.
    ok, _, _ = path_crosses_segment(seg, (200, 90), (200, 110))
    assert ok


def test_same_side_is_not_a_crossing():
    seg = Segment((0, 0), (10, 0))
    assert path_crosses_segment(seg, (1, 1), (2, 5)) == (False, None, None)


def test_point_in_polygon_including_edges():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert point_in_polygon((5, 5), sq)
    assert not point_in_polygon((15, 5), sq)
    assert point_in_polygon((10, 5), sq)  # on edge
    assert point_in_polygon((0, 0), sq)  # vertex
    concave = [(0, 0), (10, 0), (10, 10), (5, 4), (0, 10)]
    assert not point_in_polygon((5, 8), concave)
    assert point_in_polygon((5, 2), concave)


@pytest.mark.parametrize(
    "src,box,expected_scale,expected_off",
    [
        ((1280, 720), (800, 800), 800 / 1280, (0, (800 - 450) / 2)),  # pillar... letterbox top/bottom
        ((720, 1280), (800, 600), 600 / 1280, ((800 - 337.5) / 2, 0)),  # portrait in landscape box
        ((1920, 1080), (960, 540), 0.5, (0, 0)),  # exact fit
    ],
)
def test_letterbox_fit(src, box, expected_scale, expected_off):
    lb = Letterbox.fit(*src, *box)
    assert lb.scale == pytest.approx(expected_scale)
    assert (lb.offset_x, lb.offset_y) == pytest.approx(expected_off)


def test_letterbox_round_trip_and_bars():
    lb = Letterbox.fit(1280, 720, 1000, 1000)
    for p in [(0, 0), (1, 1), (0.25, 0.75), (0.5, 0.5)]:
        c = lb.normalised_to_container(p)
        assert lb.container_to_normalised(c, clamp=False) == pytest.approx(p)
    # A click in the top bar maps to None (strict) or clamps to the top edge.
    assert lb.container_to_normalised((500, 10), clamp=False) is None
    assert lb.container_to_normalised((500, 10), clamp=True) == pytest.approx((0.5, 0.0))
    # Centre of the container is the centre of the image.
    assert lb.container_to_normalised((500, 500)) == pytest.approx((0.5, 0.5))


def test_letterbox_maps_to_working_pixels():
    # Editor shows a 1280x720 working frame inside a 640x480 canvas (letterboxed).
    lb = Letterbox.fit(1280, 720, 640, 480)
    u, v = lb.container_to_normalised((320, 240 + 90))  # 90 px below centre in the canvas
    # scale 0.5 -> 180 px below centre in working pixels
    assert u * 1280 == pytest.approx(640)
    assert v * 720 == pytest.approx(360 + 180)


def test_degenerate_segment_raises():
    with pytest.raises(ValueError):
        Segment((1, 1), (1, 1)).signed_distance((0, 0))
    assert math.isclose(Segment((0, 0), (3, 4)).length, 5)


def test_edge_snapping_extends_only_endpoints_near_the_border():
    from traffic_orchestra.geometry import snap_line_to_frame_edges

    # B drawn 7 px above the bottom of a 1280x720 frame (the real E18 case) is pushed past the border.
    a, b = (665.6, 324.0), (819.2, 712.8)
    a2, b2, notes = snap_line_to_frame_edges(a, b, 1280, 720)
    assert a2 == a and len(notes) == 1
    assert b2[1] > 720
    # direction is preserved (still on the same infinite line)
    assert Segment(a, b).signed_distance(b2) == pytest.approx(0.0, abs=1e-6)
    # a line well inside the frame is untouched
    a3, b3, notes3 = snap_line_to_frame_edges((300, 300), (600, 400), 1280, 720)
    assert (a3, b3, notes3) == ((300, 300), (600, 400), [])
