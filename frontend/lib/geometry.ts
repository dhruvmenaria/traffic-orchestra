/**
 * Coordinate mapping between a letterboxed container (CSS object-fit: contain) and the working frame.
 * Mirrors backend/traffic_orchestra/geometry.py (Letterbox, Segment.normal_unit); both are unit-tested.
 * Image space is y-DOWN. The normal of A->B is n = (-(By-Ay), Bx-Ax): for a left-to-right line it points down.
 */
export type Pt = [number, number];

export interface Letterbox {
  scale: number;
  offsetX: number;
  offsetY: number;
  contentW: number;
  contentH: number;
}

export function fitLetterbox(srcW: number, srcH: number, boxW: number, boxH: number): Letterbox {
  if (srcW <= 0 || srcH <= 0 || boxW <= 0 || boxH <= 0) throw new Error("dimensions must be positive");
  const scale = Math.min(boxW / srcW, boxH / srcH);
  const contentW = srcW * scale;
  const contentH = srcH * scale;
  return { scale, offsetX: (boxW - contentW) / 2, offsetY: (boxH - contentH) / 2, contentW, contentH };
}

/** Container pixels -> normalised [0,1] image coordinates. Returns null in the bars unless clamp=true. */
export function containerToNorm(lb: Letterbox, p: Pt, clamp = true): Pt | null {
  const u = (p[0] - lb.offsetX) / lb.contentW;
  const v = (p[1] - lb.offsetY) / lb.contentH;
  if (clamp) return [Math.min(1, Math.max(0, u)), Math.min(1, Math.max(0, v))];
  if (u < 0 || u > 1 || v < 0 || v > 1) return null;
  return [u, v];
}

export function normToContainer(lb: Letterbox, p: Pt): Pt {
  return [lb.offsetX + p[0] * lb.contentW, lb.offsetY + p[1] * lb.contentH];
}

/** Working-frame pixels -> container pixels. */
export function pxToContainer(lb: Letterbox, p: Pt, frameW: number, frameH: number): Pt {
  return normToContainer(lb, [p[0] / frameW, p[1] / frameH]);
}

export function normalUnit(a: Pt, b: Pt): Pt {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  return [-dy / len, dx / len];
}

export function segmentLength(a: Pt, b: Pt): number {
  return Math.hypot(b[0] - a[0], b[1] - a[1]);
}

export function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}
