"use client";

import { useCallback, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { clamp01, containerToNorm, fitLetterbox, normalUnit, normToContainer, segmentLength, type Pt } from "@/lib/geometry";
import { CYAN, EXCLUDE, VIOLET } from "@/lib/style";
import type { NormPoint } from "@/lib/types";
import { useElementSize } from "./useElementSize";

export interface RegionDraft {
  points: NormPoint[];
  closed: boolean;
}

export interface LineDraft {
  a: NormPoint | null;
  b: NormPoint | null;
}

type Handle = { kind: "a" | "b" } | { kind: "v"; i: number } | { kind: "z"; zi: number; i: number } | { kind: "d"; i: number };

const MIN_LINE = 0.02; // matches backend LineConfig validation (2% of the frame)

export function FrameEditor({
  imageUrl, frameW, frameH, mode, line, region, labelA, labelB, onLine, onRegion, disabled,
  exclusions = [], onExclusions = () => {}, exclusionDraft = [], onExclusionDraft = () => {},
}: {
  imageUrl: string; frameW: number; frameH: number; mode: "line" | "region" | "exclude";
  line: LineDraft; region: RegionDraft; labelA: string; labelB: string;
  onLine: (l: LineDraft) => void; onRegion: (r: RegionDraft) => void; disabled?: boolean;
  /** Closed exclusion zones, and the zone currently being drawn (open polygon). */
  exclusions?: NormPoint[][]; onExclusions?: (z: NormPoint[][]) => void;
  exclusionDraft?: NormPoint[]; onExclusionDraft?: (d: NormPoint[]) => void;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const { w, h } = useElementSize(boxRef);
  const lb = useMemo(() => (w > 0 && h > 0 ? fitLetterbox(frameW, frameH, w, h) : null), [frameW, frameH, w, h]);
  const [drag, setDrag] = useState<Handle | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [hover, setHover] = useState<NormPoint | null>(null);

  const toNorm = useCallback((e: PointerEvent): NormPoint | null => {
    if (!lb || !boxRef.current) return null;
    const r = boxRef.current.getBoundingClientRect();
    return containerToNorm(lb, [e.clientX - r.left, e.clientY - r.top], true) as NormPoint;
  }, [lb]);

  const toBox = useCallback((p: NormPoint): Pt => (lb ? normToContainer(lb, p) : [0, 0]), [lb]);

  const onPointerDown = (e: PointerEvent<SVGSVGElement>) => {
    if (disabled || e.button !== 0) return;
    const p = toNorm(e);
    if (!p) return;
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    if (mode === "line") {
      if (!line.a || (line.a && line.b)) {
        onLine({ a: p, b: p });
        setDrawing(true);
        setDrag({ kind: "b" });
      } else {
        onLine({ a: line.a, b: p });
      }
    } else if (mode === "exclude") {
      const first = exclusionDraft[0];
      if (first && exclusionDraft.length >= 3 && lb) {
        const [fx, fy] = toBox(first);
        const [px, py] = toBox(p);
        if (Math.hypot(fx - px, fy - py) < 14) {
          onExclusions([...exclusions, exclusionDraft]);
          onExclusionDraft([]);
          return;
        }
      }
      onExclusionDraft([...exclusionDraft, p]);
    } else {
      if (region.closed) return;
      const first = region.points[0];
      if (first && region.points.length >= 3 && lb) {
        const [fx, fy] = toBox(first);
        const [px, py] = toBox(p);
        if (Math.hypot(fx - px, fy - py) < 14) {
          onRegion({ points: region.points, closed: true });
          return;
        }
      }
      onRegion({ points: [...region.points, p], closed: false });
    }
  };

  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const p = toNorm(e);
    if (!p) return;
    setHover(p);
    if (!drag || disabled) return;
    if (drag.kind === "a" && line.b) onLine({ a: p, b: line.b });
    else if (drag.kind === "b" && line.a) onLine({ a: line.a, b: p });
    else if (drag.kind === "v") {
      const pts = region.points.slice();
      pts[drag.i] = p;
      onRegion({ ...region, points: pts });
    } else if (drag.kind === "z") {
      onExclusions(exclusions.map((z, zi) => (zi === drag.zi ? z.map((q, i) => (i === drag.i ? p : q)) : z)));
    } else if (drag.kind === "d") {
      onExclusionDraft(exclusionDraft.map((q, i) => (i === drag.i ? p : q)));
    }
  };

  const onPointerUp = () => {
    if (drawing && line.a && line.b && segmentLength(line.a, line.b) < MIN_LINE) {
      onLine({ a: line.a, b: null }); // treated as a click: wait for the second point
    }
    setDrawing(false);
    setDrag(null);
  };

  const startHandleDrag = (hnd: Handle) => (e: PointerEvent) => {
    if (disabled) return;
    e.stopPropagation();
    // Clicking the first corner of an open region (>= 3 corners) closes it instead of dragging.
    if (hnd.kind === "v" && hnd.i === 0 && mode === "region" && !region.closed && region.points.length >= 3) {
      onRegion({ points: region.points, closed: true });
      return;
    }
    // Same for the first corner of an exclusion zone being drawn.
    if (hnd.kind === "d" && hnd.i === 0 && exclusionDraft.length >= 3) {
      onExclusions([...exclusions, exclusionDraft]);
      onExclusionDraft([]);
      return;
    }
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    setDrag(hnd);
  };

  const nudge = (hnd: Handle) => (e: KeyboardEvent) => {
    const step = e.shiftKey ? 0.01 : 0.002;
    const d: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step],
    };
    if (hnd.kind === "v" && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      const pts = region.points.filter((_, i) => i !== hnd.i);
      onRegion({ points: pts, closed: region.closed && pts.length >= 3 });
      return;
    }
    if (hnd.kind === "z" && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault(); // a zone left with < 3 corners is removed
      onExclusions(exclusions.map((z, zi) => (zi === hnd.zi ? z.filter((_, i) => i !== hnd.i) : z)).filter((z) => z.length >= 3));
      return;
    }
    if (hnd.kind === "d" && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      onExclusionDraft(exclusionDraft.filter((_, i) => i !== hnd.i));
      return;
    }
    const mv = d[e.key];
    if (!mv || disabled) return;
    e.preventDefault();
    const move = (p: NormPoint): NormPoint => [clamp01(p[0] + mv[0]), clamp01(p[1] + mv[1])];
    if (hnd.kind === "a" && line.a) onLine({ a: move(line.a), b: line.b });
    else if (hnd.kind === "b" && line.b) onLine({ a: line.a, b: move(line.b) });
    else if (hnd.kind === "v") {
      const pts = region.points.slice();
      pts[hnd.i] = move(pts[hnd.i]);
      onRegion({ ...region, points: pts });
    } else if (hnd.kind === "z") {
      onExclusions(exclusions.map((z, zi) => (zi === hnd.zi ? z.map((q, i) => (i === hnd.i ? move(q) : q)) : z)));
    } else if (hnd.kind === "d") {
      onExclusionDraft(exclusionDraft.map((q, i) => (i === hnd.i ? move(q) : q)));
    }
  };

  const lineComplete = line.a && line.b && segmentLength(line.a, line.b) >= MIN_LINE;
  const A = line.a ? toBox(line.a) : null;
  const B = line.b ? toBox(line.b) : null;
  const regionPts = region.points.map(toBox);
  const zonePts = exclusions.map((z) => z.map(toBox));
  const draftPts = exclusionDraft.map(toBox);

  let arrows = null;
  if (lineComplete && A && B && lb) {
    // Normal computed in image space (aspect-correct), then drawn in container space.
    const [nx, ny] = normalUnit([line.a![0] * frameW, line.a![1] * frameH], [line.b![0] * frameW, line.b![1] * frameH]);
    const m: Pt = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2];
    const L = Math.max(26, Math.min(56, Math.hypot(B[0] - A[0], B[1] - A[1]) * 0.18));
    const t: Pt = [ny * 12, -nx * 12]; // small tangential offset so the two arrows don't overlap
    const arrow = (from: Pt, to: Pt, colour: string, label: string, key: string) => {
      const ang = Math.atan2(to[1] - from[1], to[0] - from[0]);
      const head = 9;
      const p1: Pt = [to[0] - head * Math.cos(ang - 0.45), to[1] - head * Math.sin(ang - 0.45)];
      const p2: Pt = [to[0] - head * Math.cos(ang + 0.45), to[1] - head * Math.sin(ang + 0.45)];
      const lx = to[0] + Math.cos(ang) * 10;
      const ly = to[1] + Math.sin(ang) * 10;
      const anchor = Math.cos(ang) < -0.3 ? "end" : Math.cos(ang) > 0.3 ? "start" : "middle";
      return (
        <g key={key}>
          <line x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]} stroke={colour} strokeWidth={3} strokeLinecap="round" />
          <polygon points={`${to[0]},${to[1]} ${p1[0]},${p1[1]} ${p2[0]},${p2[1]}`} fill={colour} />
          <text x={lx} y={ly + 4} fill={colour} fontSize={13} fontWeight={600} textAnchor={anchor}
            paintOrder="stroke" stroke="#0b0e12" strokeWidth={4} strokeLinejoin="round">{label}</text>
        </g>
      );
    };
    arrows = (
      <>
        {arrow([m[0] - nx * L * 0.3 + t[0], m[1] - ny * L * 0.3 + t[1]], [m[0] + nx * L + t[0], m[1] + ny * L + t[1]], CYAN, `A · ${labelA}`, "a")}
        {arrow([m[0] + nx * L * 0.3 - t[0], m[1] + ny * L * 0.3 - t[1]], [m[0] - nx * L - t[0], m[1] - ny * L - t[1]], VIOLET, `B · ${labelB}`, "b")}
      </>
    );
  }

  const handle = (p: Pt, hnd: Handle, label: string, colour: string, key: string) => (
    <circle key={key} cx={p[0]} cy={p[1]} r={8} fill="#0b0e12" stroke={colour} strokeWidth={3}
      tabIndex={disabled ? -1 : 0} role="button" aria-label={`${label}. Drag or use arrow keys to move${hnd.kind === "v" || hnd.kind === "z" || hnd.kind === "d" ? "; Delete removes it" : ""}.`}
      className="cursor-grab outline-none focus-visible:stroke-white"
      onPointerDown={startHandleDrag(hnd)} onKeyDown={nudge(hnd)} />
  );

  const cursor = disabled ? "default" : mode === "line" ? "crosshair" : mode === "exclude" ? "copy" : region.closed ? "default" : "copy";
  const lastRegion = regionPts[regionPts.length - 1];
  const hoverBox = hover ? toBox(hover) : null;

  return (
    <div ref={boxRef} className="relative h-full w-full select-none overflow-hidden rounded-xl bg-ink-950">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={imageUrl} alt="Representative frame of the uploaded video" draggable={false}
        className="absolute inset-0 h-full w-full object-contain" />
      {lb && (
        <svg width={w} height={h} className="absolute inset-0 touch-none" style={{ cursor }}
          onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
          onPointerLeave={() => setHover(null)} aria-label="Counting line and region editor" role="application">
          <defs>
            <mask id="region-mask">
              <rect x={0} y={0} width={w} height={h} fill="white" />
              {region.closed && <polygon points={regionPts.map((p) => p.join(",")).join(" ")} fill="black" />}
            </mask>
          </defs>
          {region.closed && regionPts.length >= 3 && (
            <rect x={lb.offsetX} y={lb.offsetY} width={lb.contentW} height={lb.contentH} fill="#0b0e12" opacity={0.45} mask="url(#region-mask)" />
          )}
          {regionPts.length > 0 && (
            region.closed ? (
              <polygon points={regionPts.map((p) => p.join(",")).join(" ")} fill={VIOLET} fillOpacity={0.08} stroke={VIOLET} strokeWidth={2} />
            ) : (
              <>
                <polyline points={regionPts.map((p) => p.join(",")).join(" ")} fill="none" stroke={VIOLET} strokeWidth={2} />
                {mode === "region" && hoverBox && lastRegion && (
                  <line x1={lastRegion[0]} y1={lastRegion[1]} x2={hoverBox[0]} y2={hoverBox[1]} stroke={VIOLET} strokeWidth={1.5} strokeDasharray="5 5" />
                )}
              </>
            )
          )}
          {zonePts.map((z, zi) => (
            <polygon key={`z${zi}`} points={z.map((q) => q.join(",")).join(" ")} fill="#0b0e12" fillOpacity={0.5}
              stroke={EXCLUDE} strokeWidth={2} strokeDasharray="6 4">
              <title>{`Exclusion zone ${zi + 1}: tracks with their anchor inside are ignored`}</title>
            </polygon>
          ))}
          {draftPts.length > 0 && (
            <>
              <polyline points={draftPts.map((q) => q.join(",")).join(" ")} fill="none" stroke={EXCLUDE} strokeWidth={2} />
              {mode === "exclude" && hoverBox && (
                <line x1={draftPts[draftPts.length - 1][0]} y1={draftPts[draftPts.length - 1][1]} x2={hoverBox[0]} y2={hoverBox[1]}
                  stroke={EXCLUDE} strokeWidth={1.5} strokeDasharray="5 5" />
              )}
            </>
          )}
          {A && B && (
            <>
              <line x1={A[0]} y1={A[1]} x2={B[0]} y2={B[1]} stroke={CYAN} strokeOpacity={0.3} strokeWidth={10} strokeLinecap="round" />
              <line x1={A[0]} y1={A[1]} x2={B[0]} y2={B[1]} stroke={CYAN} strokeWidth={3} strokeLinecap="round" />
            </>
          )}
          {A && !B && mode === "line" && hoverBox && (
            <line x1={A[0]} y1={A[1]} x2={hoverBox[0]} y2={hoverBox[1]} stroke={CYAN} strokeWidth={2} strokeDasharray="6 5" />
          )}
          {arrows}
          {regionPts.map((p, i) => handle(p, { kind: "v", i }, `Region point ${i + 1}`, VIOLET, `v${i}`))}
          {mode === "exclude" && zonePts.map((z, zi) => z.map((p, i) => handle(p, { kind: "z", zi, i }, `Exclusion zone ${zi + 1} point ${i + 1}`, EXCLUDE, `z${zi}-${i}`)))}
          {draftPts.map((p, i) => handle(p, { kind: "d", i }, `New exclusion zone point ${i + 1}`, EXCLUDE, `d${i}`))}
          {A && handle(A, { kind: "a" }, "Line start point A", CYAN, "ha")}
          {B && lineComplete && handle(B, { kind: "b" }, "Line end point B", CYAN, "hb")}
          {A && (
            <text x={A[0] + 12} y={A[1] - 12} fill={CYAN} fontSize={12} fontWeight={700} paintOrder="stroke" stroke="#0b0e12" strokeWidth={4}>A</text>
          )}
          {B && lineComplete && (
            <text x={B[0] + 12} y={B[1] - 12} fill={CYAN} fontSize={12} fontWeight={700} paintOrder="stroke" stroke="#0b0e12" strokeWidth={4}>B</text>
          )}
        </svg>
      )}
    </div>
  );
}
