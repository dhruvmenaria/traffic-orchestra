"""SYNTHETIC TEST FIXTURES.

These generate hand-constructed observations to exercise the measurement logic deterministically.
They are NOT model output and must never be used as evidence that the detector or tracker works.
"""

from __future__ import annotations

from traffic_orchestra.analytics import Observation


def box_at(anchor_x: float, anchor_y: float, w: float = 40.0, h: float = 30.0) -> tuple[float, float, float, float]:
    """Box whose bottom-centre anchor is (anchor_x, anchor_y)."""
    return (anchor_x - w / 2, anchor_y - h, anchor_x + w / 2, anchor_y)


def obs(frame: int, fps: float, tid: int, ax: float, ay: float, cls: str = "car", conf: float = 0.8,
        w: float = 40.0, h: float = 30.0) -> Observation:
    x1, y1, x2, y2 = box_at(ax, ay, w, h)
    return Observation(frame=frame, t=frame / fps, track_id=tid, cls=cls, conf=conf, x1=x1, y1=y1, x2=x2, y2=y2)


def straight_path(tid: int, fps: float, start: tuple[float, float], end: tuple[float, float], n: int,
                  frame0: int = 0, **kw) -> list[Observation]:
    out = []
    for i in range(n):
        f = i / (n - 1) if n > 1 else 0.0
        out.append(obs(frame0 + i, fps, tid, start[0] + f * (end[0] - start[0]), start[1] + f * (end[1] - start[1]), **kw))
    return out
