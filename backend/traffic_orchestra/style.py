"""Shared visual constants. Mirrored in frontend/lib/style.ts - keep them in sync."""

from __future__ import annotations

BG = "#0e1115"
PANEL = "#151a21"
PANEL_EDGE = "#232a35"
TEXT = "#e6edf3"
MUTED = "#8b96a5"
CYAN = "#22d3ee"  # counting line, direction A
VIOLET = "#a78bfa"  # region, direction B
AMBER = "#fbbf24"  # stationary estimate
EXCLUDE = "#f87171"  # exclusion zones (out of scope)

CLASS_COLOURS = {
    "car": "#e2e8f0",
    "motorcycle": "#5eead4",
    "bus": "#f0abfc",
    "truck": "#fdba74",
    "bicycle": "#93c5fd",
}

TRACK_PALETTE = [
    "#22d3ee", "#a78bfa", "#fbbf24", "#34d399", "#f472b6", "#60a5fa",
    "#fb923c", "#c084fc", "#2dd4bf", "#fb7185", "#818cf8", "#a3e635",
]


def track_colour(track_id: int) -> str:
    # multiply by a prime so consecutive ids get visibly different colours
    return TRACK_PALETTE[(track_id * 7) % len(TRACK_PALETTE)]


def hex_to_bgr(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b, g, r)
