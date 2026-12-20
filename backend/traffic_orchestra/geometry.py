"""Pure geometry helpers shared by analytics and rendering.

Coordinate conventions
----------------------
* Image space: pixels of the *working frame* (the normalised video), x right, y DOWN.
* Normalised space: the same frame scaled to [0, 1] in both axes. Lines and regions are stored
  normalised so they survive a change of working resolution.
* A counting line runs from A to B. Its normal is n = (-(By-Ay), Bx-Ax), i.e. B-A rotated by +90 degrees
  in a y-down frame. For a line drawn left-to-right, n points DOWN the screen.
  signed_distance(P) > 0  means P is on the side n points to ("positive side").
  Direction "a" = crossing from the negative side to the positive side (travelling along n).
  Direction "b" = crossing from the positive side to the negative side.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

Point = tuple[float, float]


@dataclass(frozen=True)
class Segment:
    a: Point
    b: Point

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])

    def signed_distance(self, p: Point) -> float:
        """Perpendicular distance from p to the infinite line through a and b (pixels, signed)."""
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        length = math.hypot(dx, dy)
        if length == 0:
            raise ValueError("degenerate segment")
        # cross(B-A, P-A) / |B-A|. With n = (-dy, dx): dot(P-A, n) = -dy*(px-ax) + dx*(py-ay) = cross.
        return (dx * (p[1] - self.a[1]) - dy * (p[0] - self.a[0])) / length

    def projection_param(self, p: Point) -> float:
        """Position of p's projection along the segment: 0 at A, 1 at B (unbounded)."""
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        denom = dx * dx + dy * dy
        if denom == 0:
            raise ValueError("degenerate segment")
        return ((p[0] - self.a[0]) * dx + (p[1] - self.a[1]) * dy) / denom

    def normal_unit(self) -> Point:
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        length = math.hypot(dx, dy)
        return (-dy / length, dx / length)


def crossing_point(seg: Segment, p0: Point, p1: Point) -> tuple[Point, float] | None:
    """Where the path p0 -> p1 meets the infinite line of ``seg``.

    Returns (point, t) with t in [0, 1] the fraction along p0 -> p1, or None if p0 and p1 are not on
    strictly opposite sides of the line.
    """
    s0, s1 = seg.signed_distance(p0), seg.signed_distance(p1)
    if s0 == 0 or s1 == 0 or (s0 > 0) == (s1 > 0):
        return None
    t = s0 / (s0 - s1)
    return (p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])), t


def path_crosses_segment(seg: Segment, p0: Point, p1: Point) -> tuple[bool, Point | None, float | None]:
    """True if the straight path p0 -> p1 crosses the FINITE segment (not its infinite extension).

    Returns (crosses, crossing point on the infinite line or None, fraction t along the path or None).
    Endpoint touches (projection exactly 0 or 1) count as crossing the segment.
    """
    hit = crossing_point(seg, p0, p1)
    if hit is None:
        return False, None, None
    x, t = hit
    u = seg.projection_param(x)
    return 0.0 <= u <= 1.0, x, t


def snap_line_to_frame_edges(a: Point, b: Point, width: float, height: float, snap_frac: float = 0.015,
                             overshoot_px: float = 12.0) -> tuple[Point, Point, list[str]]:
    """Extend a line endpoint that was drawn within ``snap_frac`` of a frame border past that border.

    Boxes cut off by the frame have their anchor clamped to the border (e.g. y2 == height). If the user's line
    stops a few pixels short of the border, such anchors cross the line's extension, not the segment, and the
    crossing is missed. Extending the endpoint along the line direction until it is ``overshoot_px`` beyond the
    border fixes that without creating crossings anywhere inside the frame. Returns (a', b', notes).
    """
    notes: list[str] = []

    def near_edge(p: Point) -> bool:
        mx, my = snap_frac * width, snap_frac * height
        return p[0] <= mx or p[0] >= width - mx or p[1] <= my or p[1] >= height - my

    def extend(p: Point, q: Point) -> Point:
        # move p away from q (along q->p) until it lies overshoot_px outside the frame
        dx, dy = p[0] - q[0], p[1] - q[1]
        length = math.hypot(dx, dy)
        if length == 0:
            return p
        ux, uy = dx / length, dy / length
        ts = []
        if ux > 1e-9:
            ts.append((width + overshoot_px - p[0]) / ux)
        if ux < -1e-9:
            ts.append((-overshoot_px - p[0]) / ux)
        if uy > 1e-9:
            ts.append((height + overshoot_px - p[1]) / uy)
        if uy < -1e-9:
            ts.append((-overshoot_px - p[1]) / uy)
        t = min((v for v in ts if v >= 0), default=0.0)
        # cap the extension so a nearly-parallel line is not stretched across the frame
        t = min(t, 0.05 * math.hypot(width, height))
        return (p[0] + ux * t, p[1] + uy * t)

    a2, b2 = a, b
    if near_edge(a):
        a2 = extend(a, b)
        notes.append("endpoint A was within {:.1%} of the frame edge and was extended past it".format(snap_frac))
    if near_edge(b):
        b2 = extend(b, a)
        notes.append("endpoint B was within {:.1%} of the frame edge and was extended past it".format(snap_frac))
    return a2, b2, notes


def point_in_polygon(p: Point, poly: Sequence[Point]) -> bool:
    """Even-odd ray casting. Points exactly on an edge are treated as inside."""
    n = len(poly)
    if n < 3:
        return True
    x, y = p
    inside = False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        # on-edge check (collinear and within bounding box)
        cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
        if abs(cross) < 1e-9 and min(x1, x2) - 1e-9 <= x <= max(x1, x2) + 1e-9 and min(y1, y2) - 1e-9 <= y <= max(y1, y2) + 1e-9:
            return True
        if (y1 > y) != (y2 > y):
            x_int = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_int:
                inside = not inside
    return inside


def polygon_is_simple_enough(poly: Sequence[Point]) -> bool:
    """Cheap validity check: >=3 points and non-zero area."""
    if len(poly) < 3:
        return False
    area2 = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) > 1e-9


@dataclass(frozen=True)
class Scope:
    """The part of the image that is analysed: inside ``region`` (if one is set) and outside every ``exclusions``
    polygon. One rule, used for every measurement and every overlay:

    * a track observation is in scope when its **anchor** (bottom-centre of the box) is in scope in that frame;
    * a crossing is in scope when its **interpolated crossing point** on the counting line is in scope.
    """

    region: tuple[Point, ...] | None = None
    exclusions: tuple[tuple[Point, ...], ...] = ()

    @staticmethod
    def make(region: Sequence[Point] | None = None, exclusions: Sequence[Sequence[Point]] = ()) -> "Scope":
        reg = tuple(tuple(map(float, p)) for p in region) if region and len(region) >= 3 else None
        exc = tuple(tuple(tuple(map(float, p)) for p in z) for z in exclusions or () if len(z) >= 3)
        return Scope(reg, exc)

    @property
    def active(self) -> bool:
        return self.region is not None or bool(self.exclusions)

    def why_outside(self, p: Point) -> str | None:
        """None when ``p`` is in scope, else a short reason."""
        if self.region is not None and not point_in_polygon(p, self.region):
            return "outside the region"
        for z in self.exclusions:
            if point_in_polygon(p, z):
                return "inside an excluded area"
        return None

    def contains(self, p: Point) -> bool:
        return self.why_outside(p) is None


def denormalise(p: Point, width: int, height: int) -> Point:
    return (p[0] * width, p[1] * height)


def normalise(p: Point, width: int, height: int) -> Point:
    return (p[0] / width, p[1] / height)


@dataclass(frozen=True)
class Letterbox:
    """Placement of a (src_w x src_h) image inside a (box_w x box_h) container with uniform scale
    and centring (CSS ``object-fit: contain``)."""

    scale: float
    offset_x: float
    offset_y: float
    content_w: float
    content_h: float

    @classmethod
    def fit(cls, src_w: float, src_h: float, box_w: float, box_h: float) -> "Letterbox":
        if min(src_w, src_h, box_w, box_h) <= 0:
            raise ValueError("dimensions must be positive")
        scale = min(box_w / src_w, box_h / src_h)
        cw, ch = src_w * scale, src_h * scale
        return cls(scale, (box_w - cw) / 2.0, (box_h - ch) / 2.0, cw, ch)

    def container_to_normalised(self, p: Point, clamp: bool = True) -> Point | None:
        """Map a point in container pixels to normalised image coordinates.

        Returns None if the point falls in the letterbox bars and ``clamp`` is False.
        """
        u = (p[0] - self.offset_x) / self.content_w
        v = (p[1] - self.offset_y) / self.content_h
        if clamp:
            return (min(1.0, max(0.0, u)), min(1.0, max(0.0, v)))
        if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
            return None
        return (u, v)

    def normalised_to_container(self, p: Point) -> Point:
        return (self.offset_x + p[0] * self.content_w, self.offset_y + p[1] * self.content_h)
