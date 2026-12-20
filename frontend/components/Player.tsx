"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CLASS_COLOURS, CYAN, VIOLET, fmtTime } from "@/lib/style";
import type { AnalysisConfig, OverlayData, RenderConfig, SummaryEvent } from "@/lib/types";
import { buildHeatSnapshots, drawOverlay, type HeatSnapshots } from "./overlayDraw";
import { cx } from "./ui";
import { useElementSize } from "./useElementSize";

type View = "split" | "annotated" | "original";

export function Player({
  src, overlay, analysis, render, events, onFrame, view,
}: {
  src: string; overlay: OverlayData; analysis: AnalysisConfig; render: RenderConfig; events: SummaryEvent[];
  onFrame: (f: number) => void; view: View;
}) {
  const fps = overlay.fps;
  const n = overlay.n_frames;
  const duration = n / fps;
  const mainRef = useRef<HTMLVideoElement>(null);
  const sideRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const heatCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const size = useElementSize(boxRef);
  const [frame, setFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [rate, setRate] = useState(1);
  const [ready, setReady] = useState(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const frameRef = useRef(0);

  const heat: HeatSnapshots | null = useMemo(() => (render.heatmap ? buildHeatSnapshots(overlay) : null), [render.heatmap, overlay]);

  const eventsByFrame = useMemo(() => {
    const m = new Map<number, SummaryEvent[]>();
    for (const e of events) m.set(e.frame, [...(m.get(e.frame) ?? []), e]);
    return m;
  }, [events]);

  // positions of crossing points for the flash animation (interpolated from the overlay row of the track)
  const flashesAt = useCallback((f: number) => {
    const out: { x: number; y: number; dir: "a" | "b"; age: number }[] = [];
    const span = Math.round(0.6 * fps);
    for (let k = Math.max(0, f - span); k <= f; k++) {
      for (const e of eventsByFrame.get(k) ?? []) {
        const row = overlay.frames[k]?.find((r) => r[0] === e.track_id);
        if (row) out.push({ x: (row[2] + row[4]) / 2, y: row[5], dir: e.direction, age: (f - k) / span });
      }
    }
    return out;
  }, [eventsByFrame, overlay, fps]);

  const draw = useCallback((f: number) => {
    const c = canvasRef.current;
    if (!c || size.w === 0 || size.h === 0) return;
    const dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(size.w * dpr) || c.height !== Math.round(size.h * dpr)) {
      c.width = Math.round(size.w * dpr);
      c.height = Math.round(size.h * dpr);
    }
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (!heatCanvasRef.current) heatCanvasRef.current = document.createElement("canvas");
    drawOverlay({
      ctx, cssW: size.w, cssH: size.h, frame: f, ov: overlay, rc: render,
      line: analysis.line, region: analysis.region, exclusions: analysis.exclusions ?? [], stationaryThreshold: analysis.stationary_threshold_s,
      heat, heatCanvas: heatCanvasRef.current, flashes: flashesAt(f),
    });
  }, [size.w, size.h, overlay, render, analysis, heat, flashesAt]);

  const frameOf = useCallback((t: number) => Math.min(n - 1, Math.max(0, Math.floor(t * fps + 1e-3))), [n, fps]);

  const publish = useCallback((f: number) => {
    if (f !== frameRef.current) {
      frameRef.current = f;
      setFrame(f);
      onFrame(f);
    }
    draw(f);
  }, [draw, onFrame]);

  // Frame-accurate redraw loop: requestVideoFrameCallback where available, rAF otherwise.
  useEffect(() => {
    const v = mainRef.current;
    if (!v) return;
    let handle = 0;
    let stopped = false;
    type RVFC = (cb: (now: number, meta: { mediaTime: number }) => void) => number;
    const rvfc = (v as HTMLVideoElement & { requestVideoFrameCallback?: RVFC }).requestVideoFrameCallback?.bind(v);
    const tick = (_now: number, meta?: { mediaTime: number }) => {
      if (stopped) return;
      const t = meta?.mediaTime ?? v.currentTime;
      publish(frameOf(t));
      const side = sideRef.current;
      if (side && !v.paused && Math.abs(side.currentTime - v.currentTime) > 1.5 / fps) side.currentTime = v.currentTime;
      handle = rvfc ? rvfc(tick) : requestAnimationFrame((n2) => tick(n2));
    };
    handle = rvfc ? rvfc(tick) : requestAnimationFrame((n2) => tick(n2));
    return () => {
      stopped = true;
      if (!rvfc) cancelAnimationFrame(handle);
      else (v as HTMLVideoElement & { cancelVideoFrameCallback?: (h: number) => void }).cancelVideoFrameCallback?.(handle);
    };
  }, [publish, frameOf, fps]);

  // Redraw when paused and settings/size change.
  useEffect(() => { draw(frameRef.current); }, [draw]);

  const syncSide = useCallback(() => {
    const v = mainRef.current, s = sideRef.current;
    if (!v || !s) return;
    s.playbackRate = v.playbackRate;
    if (Math.abs(s.currentTime - v.currentTime) > 0.5 / fps) s.currentTime = v.currentTime;
    if (v.paused && !s.paused) s.pause();
    if (!v.paused && s.paused) void s.play().catch(() => {});
  }, [fps]);

  const seekFrame = useCallback((f: number) => {
    const v = mainRef.current;
    if (!v) return;
    const ff = Math.min(n - 1, Math.max(0, f));
    v.currentTime = (ff + 0.5) / fps; // middle of the frame interval avoids landing on the previous frame
    if (sideRef.current) sideRef.current.currentTime = v.currentTime;
    publish(ff);
  }, [n, fps, publish]);

  const toggle = useCallback(() => {
    const v = mainRef.current;
    if (!v) return;
    if (v.paused) {
      if (v.ended || v.currentTime >= duration - 0.05) v.currentTime = 0;
      void v.play().catch(() => {});
    } else v.pause();
  }, [duration]);

  // Keyboard: Space/K play-pause, arrows frame step, Shift+arrows 1 s, Home/End.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      // The seek slider keeps focus after use; route its arrow keys through the player shortcuts (frame / 1 s steps)
      // instead of the browser's 1-step range behaviour. Other form fields keep their own keys.
      const isSeek = t?.tagName === "INPUT" && (t as HTMLInputElement).type === "range" && t.getAttribute("aria-label") === "Seek";
      if (t && !isSeek && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (t && t.closest?.("[role=application]")) return; // the line editor uses arrows itself
      const v = mainRef.current;
      if (!v) return;
      if (e.key === " " || e.key === "k" || e.key === "K") { e.preventDefault(); toggle(); }
      else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        v.pause();
        const step = e.shiftKey ? Math.round(fps) : 1;
        seekFrame(frameRef.current + (e.key === "ArrowRight" ? step : -step));
      } else if (e.key === "Home") { e.preventDefault(); seekFrame(0); }
      else if (e.key === "End") { e.preventDefault(); seekFrame(n - 1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle, seekFrame, fps, n]);

  useEffect(() => {
    if (mainRef.current) mainRef.current.playbackRate = rate;
    if (sideRef.current) sideRef.current.playbackRate = rate;
  }, [rate]);

  const videoProps = {
    src, muted: true, playsInline: true, preload: "auto" as const, disablePictureInPicture: true,
    className: "absolute inset-0 h-full w-full object-contain",
  };

  const showSide = view === "split";
  const overlayOn = view !== "original";

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className={cx("grid min-h-0 flex-1 gap-3", showSide ? "flex-none grid-cols-1 content-start lg:grid-cols-2" : "grid-cols-1")}>
        {showSide && (
          <figure className="relative aspect-video w-full overflow-hidden rounded-xl bg-ink-950 ring-1 ring-ink-600">
            <video ref={sideRef} {...videoProps} aria-label="Original video (normalised working copy)" tabIndex={-1} />
            <figcaption className="pointer-events-none absolute left-3 top-3 rounded-md bg-ink-950/70 px-2 py-1 text-[11px] font-semibold uppercase tracking-wider text-ink-300">
              Original
            </figcaption>
          </figure>
        )}
        <figure ref={boxRef} className={cx("relative aspect-video w-full overflow-hidden rounded-xl bg-ink-950 ring-1 ring-ink-600", !showSide && "xl:aspect-auto xl:h-full")}>
          <video ref={mainRef} {...videoProps} aria-label="Annotated playback"
            onPlay={() => { setPlaying(true); syncSide(); }} onPause={() => { setPlaying(false); syncSide(); }}
            onSeeked={syncSide} onRateChange={syncSide} onEnded={() => setPlaying(false)}
            onLoadedData={() => { setReady(true); draw(frameRef.current); }}
            onError={() => setVideoError("The video could not be loaded in this browser.")} />
          <canvas ref={canvasRef} className={cx("pointer-events-none absolute inset-0 h-full w-full", !overlayOn && "hidden")} aria-hidden />
          <figcaption className="pointer-events-none absolute left-3 top-3 rounded-md bg-ink-950/70 px-2 py-1 text-[11px] font-semibold uppercase tracking-wider text-ink-300">
            {overlayOn ? "Annotated · playback" : "Original"}
          </figcaption>
          {!ready && !videoError && (
            <div className="absolute inset-0 grid place-items-center text-sm text-ink-300">Loading video…</div>
          )}
          {videoError && <div className="absolute inset-0 grid place-items-center p-6 text-center text-sm text-danger">{videoError}</div>}
        </figure>
      </div>

      <Transport frame={frame} n={n} fps={fps} playing={playing} rate={rate} onRate={setRate}
        onToggle={toggle} onSeek={seekFrame} events={events} labels={[analysis.line.label_a, analysis.line.label_b]} />
    </div>
  );
}

function Transport({ frame, n, fps, playing, rate, onRate, onToggle, onSeek, events, labels }: {
  frame: number; n: number; fps: number; playing: boolean; rate: number; onRate: (r: number) => void;
  onToggle: () => void; onSeek: (f: number) => void; events: SummaryEvent[]; labels: [string, string];
}) {
  const duration = n / fps;
  const t = frame / fps;
  const scoreRef = useRef<HTMLDivElement>(null);
  const seekFromPointer = (clientX: number) => {
    const el = scoreRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const u = Math.min(1, Math.max(0, (clientX - r.left - 120) / (r.width - 120 - 12)));
    onSeek(Math.round(u * (n - 1)));
  };
  return (
    <div className="rounded-xl border border-ink-600/70 bg-ink-800/80 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={onToggle} aria-label={playing ? "Pause (Space)" : "Play (Space)"}
          className="grid h-9 w-9 place-items-center rounded-full bg-cyan text-ink-950 hover:bg-cyan/90">
          {playing ? (
            <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></svg>
          ) : (
            <svg viewBox="0 0 24 24" className="ml-0.5 h-4 w-4" fill="currentColor" aria-hidden><path d="M7 5v14l12-7z" /></svg>
          )}
        </button>
        <button type="button" onClick={() => onSeek(frame - 1)} aria-label="Previous frame (Left arrow)"
          className="grid h-8 w-8 place-items-center rounded-lg text-ink-200 hover:bg-ink-700">
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden><path d="M6 5h2v14H6zM20 5v14L9 12z" /></svg>
        </button>
        <button type="button" onClick={() => onSeek(frame + 1)} aria-label="Next frame (Right arrow)"
          className="grid h-8 w-8 place-items-center rounded-lg text-ink-200 hover:bg-ink-700">
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden><path d="M16 5h2v14h-2zM4 5v14l11-7z" /></svg>
        </button>
        <span className="ml-1 font-mono text-sm text-ink-100 tabular">{fmtTime(t)}</span>
        <span className="font-mono text-sm text-ink-400 tabular">/ {fmtTime(duration)}</span>
        <span className="ml-2 hidden font-mono text-xs text-ink-400 sm:inline tabular">frame {frame + 1}/{n}</span>
        <label className="ml-auto flex items-center gap-2 text-xs text-ink-300">
          Speed
          <select value={rate} onChange={(e) => onRate(Number(e.target.value))}
            className="rounded-md border border-ink-600 bg-ink-850 px-2 py-1 text-xs text-ink-100">
            {[0.25, 0.5, 1, 1.5, 2].map((r) => <option key={r} value={r}>{r}×</option>)}
          </select>
        </label>
      </div>
      <div className="mt-2 flex items-center">
        <span className="w-[120px] shrink-0 pr-2 text-[11px] text-ink-400">Seek</span>
        <input type="range" min={0} max={n - 1} step={1} value={frame} onChange={(e) => onSeek(Number(e.target.value))}
          aria-label="Seek" aria-valuetext={`${fmtTime(t)} of ${fmtTime(duration)}`} className="mr-[12px] min-w-0 flex-1" />
      </div>
      {/* Crossing score: one lane per direction; notes after the playhead are dimmed. Click to seek. */}
      <div ref={scoreRef} className="relative mt-1 h-14 cursor-pointer select-none" onClick={(e) => seekFromPointer(e.clientX)}
        role="img" aria-label={`Crossing score: ${events.length} crossings over the clip`}>
        {[0, 1].map((lane) => (
          <div key={lane} className="absolute left-0 right-0 flex items-center" style={{ top: lane * 28, height: 28 }}>
            <span className="w-[120px] shrink-0 truncate pr-2 text-[11px] font-medium" style={{ color: lane ? VIOLET : CYAN }} title={labels[lane]}>
              {lane ? "B" : "A"} · {labels[lane]}
            </span>
            <div className="relative mr-3 h-px flex-1 bg-ink-600" />
          </div>
        ))}
        <div className="absolute bottom-0 left-[120px] right-[12px] top-0">
          {events.map((e, i) => {
            const past = e.frame <= frame;
            return (
              <button key={i} type="button" title={`${fmtTime(e.time_s)} · #${e.track_id} ${e.class} · ${e.direction_label}`}
                aria-label={`Seek to crossing at ${fmtTime(e.time_s)}: ${e.class} ${e.direction_label}`}
                onClick={(ev) => { ev.stopPropagation(); onSeek(Math.max(0, e.frame - Math.round(fps))); }}
                className="absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity"
                style={{
                  left: `${(e.time_s / duration) * 100}%`, top: e.direction === "a" ? 14 : 42,
                  background: CLASS_COLOURS[e.class] ?? "#e6edf3", opacity: past ? 1 : 0.28,
                }} />
            );
          })}
          <div className="pointer-events-none absolute bottom-0 top-0 w-0.5 bg-ink-100" style={{ left: `${(frame / Math.max(1, n - 1)) * 100}%` }} />
        </div>
      </div>
    </div>
  );
}
