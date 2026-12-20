"""Renders annotated.mp4 and comparison.mp4 from saved analytics (no detector involved).

Everything drawn at frame f uses only data up to frame f: counters, the event score and the heatmap
are cumulative to the current playback time, never final totals.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import APP_NAME
from .analytics import OccupancyHeatmap
from .geometry import Letterbox, Segment
from .media import FrameReader, FrameWriter, human_duration
from .schemas import RenderConfig
from .style import AMBER, BG, CLASS_COLOURS, CYAN, EXCLUDE, MUTED, PANEL, PANEL_EDGE, TEXT, VIOLET, hex_to_bgr, track_colour

FONT_DIR = Path(__file__).parent / "assets" / "fonts"


def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    name = {"medium": "Inter-Medium.ttf", "semibold": "Inter-SemiBold.ttf", "display": "InterDisplay-Bold.ttf"}[weight]
    return ImageFont.truetype(str(FONT_DIR / name), size)


def _rgb_for_bgr_canvas(hex_colour: str) -> tuple[int, int, int]:
    """PIL draws on our BGR buffer as if it were RGB, so pass colours channel-swapped."""
    return hex_to_bgr(hex_colour)


@dataclass
class RenderInputs:
    working: Path
    width: int
    height: int
    fps: float
    fps_rational: str
    n_frames: int
    overlay_frames: list[list[list]]  # per frame: [tid, cls, x1, y1, x2, y2, in_region(0/1), stationary_s]
    events: list[dict]  # {frame, t, direction, cls, track_id, x, y}
    timeline: dict
    line_px: tuple[tuple[float, float], tuple[float, float]]
    label_a: str
    label_b: str
    region_px: list[tuple[float, float]] | None
    stationary_threshold_s: float
    classes: list[str]
    camera_note: str | None = None  # shown when camera motion was detected (counting line is image-fixed)
    exclusions_px: list[list[tuple[float, float]]] = field(default_factory=list)  # exclusion zones: out of scope, outlined and dimmed


@lru_cache(maxsize=4096)
def _rounded_mask(w: int, h: int, r: int) -> np.ndarray:
    mask = np.zeros((h, w), np.uint8)
    cv2.rectangle(mask, (r, 0), (w - 1 - r, h - 1), 255, -1)
    cv2.rectangle(mask, (0, r), (w - 1, h - 1 - r), 255, -1)
    for cx, cy in ((r, r), (w - 1 - r, r), (r, h - 1 - r), (w - 1 - r, h - 1 - r)):
        cv2.circle(mask, (cx, cy), r, 255, -1, cv2.LINE_AA)
    return (mask.astype(np.float32) / 255.0)[..., None]


def _rounded_rect(img: np.ndarray, x1: int, y1: int, x2: int, y2: int, r: int, colour, alpha: float = 1.0) -> None:
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(img.shape[1] - 1, x2), min(img.shape[0] - 1, y2)
    if x2 <= x1 or y2 <= y1:
        return
    r = max(0, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    roi = img[y1:y2 + 1, x1:x2 + 1]
    a = _rounded_mask(roi.shape[1], roi.shape[0], r) * alpha
    roi[:] = (roi * (1 - a) + np.array(colour, np.float32) * a).astype(np.uint8)


def _arrow(img, p0, p1, colour, thickness=3):
    cv2.arrowedLine(img, (int(p0[0]), int(p0[1])), (int(p1[0]), int(p1[1])), colour, thickness, cv2.LINE_AA, tipLength=0.35)


@lru_cache(maxsize=8192)
def _bbox(text: str, font: ImageFont.FreeTypeFont) -> tuple[int, int, int, int]:
    return font.getbbox(text)


@lru_cache(maxsize=8192)
def _text_mask(text: str, font: ImageFont.FreeTypeFont, anchor: str) -> tuple[np.ndarray, int, int]:
    """Anti-aliased coverage mask of a string, rendered once and reused (labels repeat every frame)."""
    l, t, r, b = font.getbbox(text, anchor=anchor)
    w, h = int(np.ceil(r - l)) + 2, int(np.ceil(b - t)) + 2
    im = Image.new("L", (max(1, w), max(1, h)), 0)
    ImageDraw.Draw(im).text((1 - l, 1 - t), text, font=font, fill=255, anchor=anchor)
    return (np.asarray(im, np.float32) / 255.0)[..., None], int(np.floor(l)) - 1, int(np.floor(t)) - 1


def text_roi(img: np.ndarray, xy: tuple[float, float], text: str, font: ImageFont.FreeTypeFont, colour_hex: str,
             anchor: str = "la") -> None:
    """Alpha-blend cached anti-aliased text into the BGR frame at xy (PIL anchor semantics)."""
    if not text:
        return
    mask, ox, oy = _text_mask(text, font, anchor)
    x1, y1 = int(round(xy[0])) + ox, int(round(xy[1])) + oy
    h, w = mask.shape[:2]
    H, W = img.shape[:2]
    cx1, cy1, cx2, cy2 = max(0, x1), max(0, y1), min(W, x1 + w), min(H, y1 + h)
    if cx2 <= cx1 or cy2 <= cy1:
        return
    m = mask[cy1 - y1:cy2 - y1, cx1 - x1:cx2 - x1]
    roi = img[cy1:cy2, cx1:cx2]
    roi[:] = (roi * (1 - m) + np.array(hex_to_bgr(colour_hex), np.float32) * m).astype(np.uint8)


def _glow_line(img: np.ndarray, p0, p1, colour, width: int, alpha: float) -> None:
    """Translucent thick line blended only inside its bounding box."""
    H, W = img.shape[:2]
    pad = width + 2
    x1, y1 = max(0, int(min(p0[0], p1[0])) - pad), max(0, int(min(p0[1], p1[1])) - pad)
    x2, y2 = min(W, int(max(p0[0], p1[0])) + pad), min(H, int(max(p0[1], p1[1])) + pad)
    if x2 <= x1 or y2 <= y1:
        return
    roi = img[y1:y2, x1:x2]
    layer = roi.copy()
    cv2.line(layer, (int(p0[0]) - x1, int(p0[1]) - y1), (int(p1[0]) - x1, int(p1[1]) - y1), colour, width, cv2.LINE_AA)
    cv2.addWeighted(layer, alpha, roi, 1 - alpha, 0, roi)


def _ring(img: np.ndarray, centre, radius: int, colour, thickness: int, alpha: float) -> None:
    H, W = img.shape[:2]
    pad = radius + thickness + 2
    x1, y1 = max(0, int(centre[0]) - pad), max(0, int(centre[1]) - pad)
    x2, y2 = min(W, int(centre[0]) + pad), min(H, int(centre[1]) + pad)
    if x2 <= x1 or y2 <= y1:
        return
    roi = img[y1:y2, x1:x2]
    layer = roi.copy()
    cv2.circle(layer, (int(centre[0]) - x1, int(centre[1]) - y1), radius, colour, thickness, cv2.LINE_AA)
    cv2.addWeighted(layer, alpha, roi, 1 - alpha, 0, roi)


def smooth_polyline(pts: list[tuple[float, float]], k: int = 2) -> list[tuple[float, float]]:
    """Centred moving average (display only - analytics use raw anchors)."""
    if len(pts) < 3:
        return pts
    arr = np.asarray(pts, np.float32)
    kernel = np.ones(2 * k + 1, np.float32)
    counts = np.convolve(np.ones(len(arr), np.float32), kernel, mode="same")
    out = np.stack([np.convolve(arr[:, j], kernel, mode="same") / counts for j in range(2)], axis=1)
    out[-1] = arr[-1]  # keep the trail attached to the current anchor
    return [(float(x), float(y)) for x, y in out]


MIN_LABEL_BOX_H = 22  # working-frame px at 1280 scale; smaller (distant) boxes keep their box but no label
ARROW_LEN = 34  # direction arrow length (px at 1280 scale)
ARROW_GAP = 10  # tangential offset between the two direction arrows


class OverlayPainter:
    """Draws the per-frame overlay on a working-resolution BGR frame."""

    def __init__(self, ri: RenderInputs, rc: RenderConfig):
        self.ri, self.rc = ri, rc
        self.scale = max(ri.width, ri.height) / 1280.0
        s = self.scale
        self.f_label = _font("semibold", max(12, int(17 * s)))
        self.f_hud_big = _font("display", max(16, int(30 * s)))
        self.f_hud = _font("medium", max(11, int(16 * s)))
        self.f_dir = _font("semibold", max(12, int(18 * s)))
        self.trails: dict[int, deque] = defaultdict(lambda: deque(maxlen=max(2, int(rc.trail_seconds * ri.fps))))
        self.last_seen: dict[int, int] = {}
        self.heat = OccupancyHeatmap(ri.width, ri.height)
        self._heat_rgb: np.ndarray | None = None
        self._heat_alpha: np.ndarray | None = None
        self.events_by_frame: dict[int, list[dict]] = defaultdict(list)
        for ev in ri.events:
            self.events_by_frame[int(ev["frame"])].append(ev)
        self.flashes: list[tuple[int, dict]] = []
        self.seg = Segment(*ri.line_px)
        # Out-of-scope area (outside the region, or inside an exclusion zone) is dimmed when the region overlay is on.
        self.region_poly = np.array(ri.region_px, np.int32) if ri.region_px else None
        self.exclusion_polys = [np.array(z, np.int32) for z in ri.exclusions_px if len(z) >= 3]
        if self.region_poly is not None or self.exclusion_polys:
            m = np.zeros((ri.height, ri.width), np.uint8)
            if self.region_poly is not None:
                cv2.fillPoly(m, [self.region_poly], 255, cv2.LINE_AA)
            else:
                m[:] = 255
            for z in self.exclusion_polys:
                cv2.fillPoly(m, [z], 0, cv2.LINE_AA)
            self.outside = (m == 0)
        else:
            self.outside = None

    # ------------------------------------------------------------------ state update
    def advance(self, f: int) -> None:
        dt = 1.0 / self.ri.fps
        for row in self.ri.overlay_frames[f] if f < len(self.ri.overlay_frames) else []:
            tid, _cls, x1, y1, x2, y2, inr, _st = row
            if not inr:  # out of scope: no trail point, no heat (and nothing is drawn for it in paint())
                continue
            ax, ay = (x1 + x2) / 2, y2
            self.trails[tid].append((ax, ay))
            self.last_seen[tid] = f
            self.heat.add((ax, ay), dt)
        # bound memory: drop trails of tracks not seen for > 2 s
        stale = [t for t, lf in self.last_seen.items() if f - lf > 2 * self.ri.fps]
        for t in stale:
            self.trails.pop(t, None)
            self.last_seen.pop(t, None)
        for ev in self.events_by_frame.get(f, []):
            self.flashes.append((f, ev))
        self.flashes = [(f0, ev) for f0, ev in self.flashes if f - f0 < int(0.6 * self.ri.fps)]
        if self.rc.heatmap and (f % 5 == 0 or self._heat_rgb is None):
            norm = self.heat.normalised()
            up = cv2.resize(norm, (self.ri.width, self.ri.height), interpolation=cv2.INTER_LINEAR)
            self._heat_rgb = cv2.applyColorMap((up * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
            self._heat_alpha = np.clip((up - 0.04) / 0.5, 0, 1)[..., None] * 0.6

    # ------------------------------------------------------------------ drawing
    def paint(self, frame: np.ndarray, f: int) -> np.ndarray:
        ri, rc, s = self.ri, self.rc, self.scale
        img = frame.copy()
        if rc.heatmap and self._heat_rgb is not None:
            img = (img * (1 - self._heat_alpha) + self._heat_rgb * self._heat_alpha).astype(np.uint8)
        if rc.region and self.outside is not None:
            img[self.outside] = (img[self.outside] * 0.55).astype(np.uint8)
            if self.region_poly is not None:
                cv2.polylines(img, [self.region_poly], True, hex_to_bgr(VIOLET), max(1, int(2 * s)), cv2.LINE_AA)
            for z in self.exclusion_polys:
                cv2.polylines(img, [z], True, hex_to_bgr(EXCLUDE), max(1, int(2 * s)), cv2.LINE_AA)
        # Only in-scope observations are drawn; excluded objects get no box, label or trail.
        rows = [r for r in (ri.overlay_frames[f] if f < len(ri.overlay_frames) else []) if r[6]]
        if rc.trails:
            for row in rows:
                tid = row[0]
                pts = smooth_polyline(list(self.trails.get(tid, [])))
                if len(pts) < 2:
                    continue
                col = hex_to_bgr(track_colour(tid))
                n = len(pts)
                for i in range(1, n):
                    th = max(1, int(round((1 + 3 * i / n) * s)))
                    fade = 0.25 + 0.75 * i / n
                    c = tuple(int(v * fade) for v in col)
                    cv2.line(img, (int(pts[i - 1][0]), int(pts[i - 1][1])), (int(pts[i][0]), int(pts[i][1])), c, th, cv2.LINE_AA)
        if rc.line:
            self._draw_line(img, f)
        if rc.boxes:
            for tid, _cls, x1, y1, x2, y2, inr, st in rows:
                col = hex_to_bgr(track_colour(tid))
                if st >= ri.stationary_threshold_s:
                    col = hex_to_bgr(AMBER)
                self._box(img, int(x1), int(y1), int(x2), int(y2), col, s)
        if rc.labels:
            img = self._labels(img, rows)
        return img

    def _box(self, img, x1, y1, x2, y2, col, s):
        th = max(1, int(round(2 * s)))
        cv2.rectangle(img, (x1, y1), (x2, y2), col, th, cv2.LINE_AA)
        # corner accents
        L = max(4, int(min(x2 - x1, y2 - y1) * 0.22))
        th2 = th + 1
        for (cx, cy, dx, dy) in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
            cv2.line(img, (cx, cy), (cx + dx * L, cy), col, th2, cv2.LINE_AA)
            cv2.line(img, (cx, cy), (cx, cy + dy * L), col, th2, cv2.LINE_AA)

    def _draw_line(self, img, f):
        s = self.scale
        (ax, ay), (bx, by) = self.ri.line_px
        cyan = hex_to_bgr(CYAN)
        _glow_line(img, (ax, ay), (bx, by), cyan, max(4, int(10 * s)), 0.25)
        cv2.line(img, (int(ax), int(ay)), (int(bx), int(by)), cyan, max(2, int(3 * s)), cv2.LINE_AA)
        for p in ((ax, ay), (bx, by)):
            cv2.circle(img, (int(p[0]), int(p[1])), max(3, int(6 * s)), cyan, -1, cv2.LINE_AA)
        # direction arrows at the midpoint along +/- normal
        mx, my = (ax + bx) / 2, (ay + by) / 2
        nx, ny = self.seg.normal_unit()
        L = ARROW_LEN * s
        tx, ty = ny * ARROW_GAP * s, -nx * ARROW_GAP * s  # tangential offset so the two arrows sit side by side
        th = max(2, int(3 * s))
        _arrow(img, (mx - nx * L * 0.3 + tx, my - ny * L * 0.3 + ty), (mx + nx * L + tx, my + ny * L + ty), cyan, th)
        _arrow(img, (mx + nx * L * 0.3 - tx, my + ny * L * 0.3 - ty), (mx - nx * L - tx, my - ny * L - ty), hex_to_bgr(VIOLET), th)
        for f0, ev in self.flashes:
            k = (f - f0) / (0.6 * self.ri.fps)
            r = int((8 + 28 * k) * s)
            col = hex_to_bgr(CYAN if ev["direction"] == "a" else VIOLET)
            _ring(img, (ev["x"], ev["y"]), r, col, max(2, int(3 * s)), 1 - k)

    def _labels(self, img: np.ndarray, rows) -> np.ndarray:
        ri, s = self.ri, self.scale
        chips = []
        placed: list[tuple[int, int, int, int]] = []
        # Stationary vehicles first, then larger (nearer) boxes; a chip that would overlap one already placed is
        # skipped (its box is still drawn), so dense distant traffic does not produce unreadable stacked labels.
        order = sorted(rows, key=lambda r: (r[7] < ri.stationary_threshold_s, -(r[5] - r[3])))
        for tid, cls, x1, y1, x2, y2, inr, st in order:
            if (y2 - y1) < MIN_LABEL_BOX_H * s:
                continue
            text = f"#{tid} {cls}"
            stationary = st >= ri.stationary_threshold_s
            if stationary:
                text += f"  stationary {st:.0f}s"
            bb = _bbox(text, self.f_label)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            pad = int(5 * s)
            cx1 = int(x1)
            cy2 = int(y1) - int(3 * s)
            cy1 = cy2 - th - 2 * pad
            if cy1 < 0:
                cy1, cy2 = int(y1) + int(3 * s), int(y1) + int(3 * s) + th + 2 * pad
            cx2 = cx1 + tw + 2 * pad
            if cx2 >= ri.width:
                cx1, cx2 = ri.width - 1 - (tw + 2 * pad), ri.width - 1
            if any(cx1 < px2 and px1 < cx2 and cy1 < py2 and py1 < cy2 for px1, py1, px2, py2 in placed):
                continue
            placed.append((cx1, cy1, cx2, cy2))
            col = AMBER if stationary else track_colour(tid)
            _rounded_rect(img, cx1, cy1, cx2, cy2, int(5 * s), hex_to_bgr(col), 0.92)
            chips.append((cx1 + pad - bb[0], cy1 + pad - bb[1], text))
        # direction labels near the line
        (ax, ay), (bx, by) = ri.line_px
        mx, my = (ax + bx) / 2, (ay + by) / 2
        nx, ny = self.seg.normal_unit()
        dir_chips = []
        for label, sign, colour in ((ri.label_a, 1, CYAN), (ri.label_b, -1, VIOLET)):
            dx, dy = sign * nx, sign * ny  # the side this direction's arrow points to
            # just beyond the arrow tip (see _draw_line); the chip then grows away from the line
            reach = (ARROW_LEN + 8) * s
            px = mx + dx * reach + sign * ny * ARROW_GAP * s
            py = my + dy * reach - sign * nx * ARROW_GAP * s
            bb = _bbox(label, self.f_dir)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            pad = int(6 * s)
            cw, chh = tw + 2 * pad, th + 2 * pad
            x0 = px - cw / 2 + dx * cw / 2
            y0 = py - chh / 2 + dy * chh / 2
            x0 = int(min(max(4, x0), ri.width - cw - 4))
            y0 = int(min(max(4, y0), ri.height - chh - 4))
            if self.rc.line:
                _rounded_rect(img, x0, y0, x0 + cw, y0 + chh, int(6 * s), hex_to_bgr(PANEL), 0.85)
                dir_chips.append((x0 + pad - bb[0], y0 + pad - bb[1], label, colour))
        for x, y, text in chips:
            text_roi(img, (x, y), text, self.f_label, "#0b0e12")
        for x, y, text, colour in dir_chips:
            text_roi(img, (x, y), text, self.f_dir, colour)
        return img


def _counts_at(tl: dict, direction: str, f: int) -> tuple[int, dict]:
    key = "crossings_a" if direction == "a" else "crossings_b"
    by = {c: tl[key][c][f] for c in tl["classes"]}
    return sum(by.values()), by


def _visible_at(tl: dict, f: int) -> tuple[int, dict]:
    by = {c: tl["visible"][c][f] for c in tl["classes"]}
    return sum(by.values()), by


class HudPainter:
    """Compact counters for annotated.mp4 (top-left)."""

    def __init__(self, ri: RenderInputs):
        self.ri = ri
        s = max(ri.width, ri.height) / 1280.0
        self.s = s
        self.f_brand = _font("semibold", max(10, int(13 * s)))
        self.f_num = _font("display", max(14, int(30 * s)))
        self.f_lbl = _font("medium", max(10, int(15 * s)))

        label_w = max(self.f_lbl.getlength(ri.label_a), self.f_lbl.getlength(ri.label_b), 90 * s)
        self.col_w = min(label_w + 18 * s, 230 * s)
        self.w = int(max(2 * self.col_w + 28 * s, 300 * s))
        self.h = int(122 * s)
        # short form of the comparison footer note: this export can be shared on its own
        self.cam_text = "camera moved · counting line is fixed to the image" if ri.camera_note else None
        if self.cam_text:
            self.w = int(max(self.w, self.f_lbl.getlength(self.cam_text) + 28 * s))
            self.h = int(146 * s)

    def paint(self, img: np.ndarray, f: int) -> np.ndarray:
        ri, s, tl = self.ri, self.s, self.ri.timeline
        a, _ = _counts_at(tl, "a", f)
        b, _ = _counts_at(tl, "b", f)
        vis, _ = _visible_at(tl, f)
        stat = tl["stationary_now"][f]
        w, h = self.w, self.h
        x0, y0 = int(14 * s), int(14 * s)
        _rounded_rect(img, x0, y0, x0 + w, y0 + h, int(10 * s), hex_to_bgr(BG), 0.78)
        text_roi(img, (x0 + 14 * s, y0 + 10 * s), APP_NAME.upper(), self.f_brand, MUTED)
        text_roi(img, (x0 + w - 14 * s, y0 + 10 * s), human_duration(f / ri.fps), self.f_brand, MUTED, anchor="ra")
        for i, (label, val, colour) in enumerate(((ri.label_a, a, CYAN), (ri.label_b, b, VIOLET))):
            x = x0 + 14 * s + i * self.col_w
            text_roi(img, (x, y0 + 32 * s), str(val), self.f_num, colour)
            text_roi(img, (x, y0 + 70 * s), _ellipsize(label, self.f_lbl, self.col_w - 8 * s), self.f_lbl, TEXT)
        text_roi(img, (x0 + 14 * s, y0 + 96 * s), f"tracks in view {vis}   ·   stationary episodes {stat}", self.f_lbl, MUTED)
        if self.cam_text:
            text_roi(img, (x0 + 14 * s, y0 + 120 * s), self.cam_text, self.f_lbl, AMBER)
        return img


def _ellipsize(text: str, font, max_w: float) -> str:
    if font.getlength(text) <= max_w:
        return text
    while text and font.getlength(text + "…") > max_w:
        text = text[:-1]
    return text + "…"


class ComparisonComposer:
    """1920x1080 side-by-side social layout: original | annotated, live counters and the event score."""

    W, H = 1920, 1080

    def __init__(self, ri: RenderInputs):
        self.ri = ri
        m, gap = 48, 32
        self.pane_w = (self.W - 2 * m - gap) // 2
        self.pane_h = 540
        self.pane_y = 118
        self.pane_x = (m, m + self.pane_w + gap)
        self.lb = Letterbox.fit(ri.width, ri.height, self.pane_w, self.pane_h)
        self.f_brand = _font("semibold", 22)
        self.f_title = _font("medium", 22)
        self.f_pane = _font("semibold", 17)
        self.f_big = _font("display", 76)
        self.f_lbl = _font("semibold", 26)
        self.f_small = _font("medium", 20)
        self.f_tiny = _font("medium", 17)
        self.cards_y = self.pane_y + self.pane_h + 24  # 682
        self.cards_h = 164
        self.score_box = (m, self.cards_y + self.cards_h + 50, self.W - m, self.cards_y + self.cards_h + 50 + 104)
        self.duration = ri.n_frames / ri.fps
        self.base = self._static_base()

    def _static_base(self) -> np.ndarray:
        ri = self.ri
        img = np.full((self.H, self.W, 3), hex_to_bgr(BG), np.uint8)
        for px in self.pane_x:
            _rounded_rect(img, px - 2, self.pane_y - 2, px + self.pane_w + 2, self.pane_y + self.pane_h + 2, 12, hex_to_bgr(PANEL_EDGE))
        sx1, sy1, sx2, sy2 = self.score_box
        _rounded_rect(img, sx1, sy1, sx2, sy2, 12, hex_to_bgr(PANEL))
        lane_h = (sy2 - sy1) // 2
        for i, colour in enumerate((CYAN, VIOLET)):
            y = sy1 + lane_h * i + lane_h // 2
            cv2.line(img, (sx1 + 16, y), (sx2 - 16, y), hex_to_bgr(PANEL_EDGE), 1, cv2.LINE_AA)
            cv2.circle(img, (sx1 + 16, y), 5, hex_to_bgr(colour), -1, cv2.LINE_AA)
        y0, ch = self.cards_y, self.cards_h
        card_w = (self.W - 96 - 3 * 24) // 4
        self.card_x = [48 + i * (card_w + 24) for i in range(4)]
        for x in self.card_x:
            _rounded_rect(img, x, y0, x + card_w, y0 + ch, 16, hex_to_bgr(PANEL))
        pil = Image.fromarray(img)
        d = ImageDraw.Draw(pil)
        c = _rgb_for_bgr_canvas
        d.text((48, 34), APP_NAME.upper(), font=self.f_brand, fill=c(CYAN))
        d.text((48 + self.f_brand.getlength(APP_NAME.upper()) + 18, 34),
               "uploaded-video analysis  ·  RF-DETR Nano + ByteTrack", font=self.f_title, fill=c(MUTED))
        d.text((self.pane_x[0], 84), "ORIGINAL", font=self.f_pane, fill=c(MUTED))
        d.text((self.pane_x[1], 84), "ANNOTATED", font=self.f_pane, fill=c(MUTED))
        cy = y0 + 20
        titles = (("CROSSINGS  " + _ellipsize(ri.label_a.upper(), self.f_pane, card_w - 150), CYAN),
                  ("CROSSINGS  " + _ellipsize(ri.label_b.upper(), self.f_pane, card_w - 150), VIOLET),
                  ("TRACKS IN VIEW NOW", MUTED), ("STATIONARY EPISODES NOW", AMBER))
        for x, (title, colour) in zip(self.card_x, titles):
            d.text((x + 24, cy), title, font=self.f_pane, fill=c(colour))
        # score legend (static)
        sx1, sy1, sx2, _ = self.score_box
        lx = sx1
        for k in ri.classes:
            if k not in CLASS_COLOURS:
                continue
            d.ellipse((lx, sy1 - 27, lx + 12, sy1 - 15), fill=c(CLASS_COLOURS[k]))
            d.text((lx + 18, sy1 - 31), k, font=self.f_tiny, fill=c(MUTED))
            lx += 26 + int(self.f_tiny.getlength(k)) + 18
        d.text((sx2, sy1 - 31), f"crossing score  ·  {human_duration(self.duration)} clip", font=self.f_tiny, fill=c(MUTED), anchor="ra")
        footer = ("Counts are crossing events at the drawn line up to the current time, not unique vehicles. Track IDs are "
                  "temporary and can switch after occlusion. Image-space measurements only; no speeds.")
        if ri.camera_note:
            d.text((48, 1008), footer, font=self.f_tiny, fill=c(MUTED))
            d.text((48, 1036), ri.camera_note, font=self.f_tiny, fill=c(AMBER))
        else:
            d.text((48, 1034), footer, font=self.f_tiny, fill=c(MUTED))
        return np.asarray(pil).copy()

    def compose(self, original: np.ndarray, annotated: np.ndarray, f: int) -> np.ndarray:
        ri, tl = self.ri, self.ri.timeline
        img = self.base.copy()
        cw, ch = int(round(self.lb.content_w)), int(round(self.lb.content_h))
        ox, oy = int(round(self.lb.offset_x)), int(round(self.lb.offset_y))
        for px, src in zip(self.pane_x, (original, annotated)):
            img[self.pane_y + oy:self.pane_y + oy + ch, px + ox:px + ox + cw] = cv2.resize(src, (cw, ch), interpolation=cv2.INTER_AREA)
        self._score(img, f)
        a, a_by = _counts_at(tl, "a", f)
        b, b_by = _counts_at(tl, "b", f)
        vis, vis_by = _visible_at(tl, f)
        stat = tl["stationary_now"][f]
        text_roi(img, (self.W - 48, 34), f"{human_duration(f / ri.fps)} / {human_duration(self.duration)}", self.f_title,
                 TEXT, anchor="ra")
        y0 = self.cards_y
        for x, (val, by) in zip(self.card_x, ((a, a_by), (b, b_by), (vis, vis_by))):
            text_roi(img, (x + 24, y0 + 46), str(val), self.f_big, TEXT)
            parts = [f"{by[k]} {k}" for k in ri.classes if by.get(k)]
            text_roi(img, (x + 24, y0 + 130), _ellipsize("  ·  ".join(parts) if parts else "—", self.f_small, 400),
                     self.f_small, MUTED)
        x = self.card_x[3]
        text_roi(img, (x + 24, y0 + 46), str(stat), self.f_big, TEXT)
        text_roi(img, (x + 24, y0 + 130), f"still >= {ri.stationary_threshold_s:g}s · episodes, not vehicles", self.f_small, MUTED)
        return img

    def _score(self, img: np.ndarray, f: int) -> None:
        """Two lanes (direction A / B); each crossing becomes a note once the playhead passes it."""
        sx1, sy1, sx2, sy2 = self.score_box
        lane_h = (sy2 - sy1) // 2
        span = max(1e-6, self.duration)
        usable = (sx2 - 16) - (sx1 + 36)
        t_now = f / self.ri.fps
        for ev in self.ri.events:
            if ev["frame"] > f:
                continue
            x = int(sx1 + 36 + usable * min(1.0, ev["t"] / span))
            lane = 0 if ev["direction"] == "a" else 1
            y = sy1 + lane_h * lane + lane_h // 2
            age = t_now - ev["t"]
            r = 7 if age > 0.5 else int(7 + 6 * (1 - age / 0.5))
            cv2.circle(img, (x, y), r, hex_to_bgr(CLASS_COLOURS.get(ev["cls"], TEXT)), -1, cv2.LINE_AA)
        px = int(sx1 + 36 + usable * min(1.0, t_now / span))
        cv2.line(img, (px, sy1 + 6), (px, sy2 - 6), hex_to_bgr(TEXT), 2, cv2.LINE_AA)


def render_videos(
    ri: RenderInputs,
    rc: RenderConfig,
    out_annotated: Path,
    out_comparison: Path,
    encoder: str,
    progress: Callable[[float], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> int:
    from .media import Cancelled

    painter = OverlayPainter(ri, rc)
    hud = HudPainter(ri)
    comp = ComparisonComposer(ri)
    w_ann = FrameWriter(out_annotated, ri.width, ri.height, ri.fps_rational, encoder)
    w_cmp = FrameWriter(out_comparison, ComparisonComposer.W, ComparisonComposer.H, ri.fps_rational, encoder)
    n = 0
    try:
        with FrameReader(ri.working, ri.width, ri.height) as reader:
            for f, frame in enumerate(reader):
                if f >= ri.n_frames:
                    break
                if cancel_check and f % 10 == 0 and cancel_check():
                    raise Cancelled()
                painter.advance(f)
                ann = painter.paint(frame, f)
                ann = hud.paint(ann, f)
                w_ann.write(ann)
                w_cmp.write(comp.compose(frame, ann, f))
                n += 1
                if progress and f % 15 == 0:
                    progress(f / max(1, ri.n_frames))
        w_ann.finish()
        w_cmp.finish()
    except BaseException:
        w_ann.abort()
        w_cmp.abort()
        raise
    return n


def render_heatmap_png(ri: RenderInputs, background: np.ndarray, out: Path) -> dict:
    """Final cumulative occupancy over the representative frame, with a legend."""
    heat = OccupancyHeatmap(ri.width, ri.height)
    dt = 1.0 / ri.fps
    for rows in ri.overlay_frames:
        for tid, _c, x1, y1, x2, y2, inr, _s in rows:
            if inr:
                heat.add(((x1 + x2) / 2, y2), dt)
    norm = heat.normalised()
    up = cv2.resize(norm, (ri.width, ri.height), interpolation=cv2.INTER_LINEAR)
    col = cv2.applyColorMap((up * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    alpha = np.clip((up - 0.04) / 0.5, 0, 1)[..., None] * 0.7
    base = (background * 0.6).astype(np.uint8)
    img = (base * (1 - alpha) + col * alpha).astype(np.uint8)
    pad = 64
    canvas = np.full((ri.height + pad, ri.width, 3), hex_to_bgr(BG), np.uint8)
    canvas[:ri.height] = img
    bar_w = min(300, ri.width // 3)
    grad = cv2.applyColorMap(np.tile(np.linspace(0, 255, bar_w).astype(np.uint8), (12, 1)), cv2.COLORMAP_INFERNO)
    x0 = ri.width - bar_w - 20
    canvas[ri.height + 26:ri.height + 38, x0:x0 + bar_w] = grad
    pil = Image.fromarray(canvas)
    d = ImageDraw.Draw(pil)
    c = _rgb_for_bgr_canvas
    f1, f2 = _font("semibold", 18), _font("medium", 14)
    d.text((20, ri.height + 12), "Image-space occupancy (cumulative)", font=f1, fill=c(TEXT))
    d.text((20, ri.height + 38), f"{heat.total_seconds:.1f} vehicle-seconds of tracked anchors · not density, speed or risk",
           font=f2, fill=c(MUTED))
    d.text((x0, ri.height + 8), "low", font=f2, fill=c(MUTED))
    d.text((x0 + bar_w, ri.height + 8), "high (99th pct)", font=f2, fill=c(MUTED), anchor="ra")
    cv2.imwrite(str(out), np.asarray(pil))
    return {
        "definition": "Sum over frames of one frame-duration (s) at each in-region track anchor (bottom-centre of box), "
                      "on a grid 4x coarser than the working frame; Gaussian smoothed (sigma 3 cells); "
                      "colour scaled to the 99th percentile of non-zero smoothed values and clipped.",
        "mode": "cumulative over the whole clip (the video overlay shows cumulative-to-current-time)",
        "total_vehicle_seconds": round(heat.total_seconds, 2),
    }
