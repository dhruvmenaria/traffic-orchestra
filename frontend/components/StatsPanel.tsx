"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { AMBER, CLASS_COLOURS, CYAN, VIOLET, fmtBytes, fmtTime } from "@/lib/style";
import type { Job, Manifest, Summary, Timeline } from "@/lib/types";
import { Panel, cx } from "./ui";

function byClassAt(series: Record<string, number[]>, classes: string[], f: number) {
  return classes.map((c) => ({ c, v: series[c]?.[f] ?? 0 }));
}

function ClassChips({ items }: { items: { c: string; v: number }[] }) {
  const nz = items.filter((x) => x.v > 0);
  if (!nz.length) return <span className="text-xs text-ink-400">none</span>;
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      {nz.map(({ c, v }) => (
        <span key={c} className="inline-flex items-center gap-1.5 text-xs text-ink-200">
          <span className="h-2 w-2 rounded-full" style={{ background: CLASS_COLOURS[c] }} aria-hidden />
          <span className="tabular">{v}</span> {c}
        </span>
      ))}
    </div>
  );
}

export function LiveStats({ timeline, frame, labels, threshold, cameraNote }: {
  timeline: Timeline; frame: number; labels: [string, string]; threshold: number; cameraNote?: string | null;
}) {
  const f = Math.min(frame, timeline.n_frames - 1);
  const a = byClassAt(timeline.crossings_a, timeline.classes, f);
  const b = byClassAt(timeline.crossings_b, timeline.classes, f);
  const vis = byClassAt(timeline.visible, timeline.classes, f);
  const sum = (x: { v: number }[]) => x.reduce((s, y) => s + y.v, 0);
  const visTotal = sum(vis);
  return (
    <Panel title="At this moment" aside={<span className="font-mono text-xs text-ink-300 tabular">{fmtTime(f / timeline.fps)}</span>}>
      <div className="space-y-4" aria-live="off">
        {cameraNote && (
          <p role="note" className="rounded-lg border border-amber/30 bg-amber/10 px-3 py-2 text-[11px] leading-snug text-amber">
            {cameraNote}
          </p>
        )}
        {[{ lab: labels[0], items: a, col: CYAN, k: "A" }, { lab: labels[1], items: b, col: VIOLET, k: "B" }].map((d) => (
          <div key={d.k} className="rounded-xl bg-ink-850 p-3">
            <div className="flex items-baseline justify-between gap-2">
              <span className="truncate text-[11px] font-semibold uppercase tracking-[0.08em]" style={{ color: d.col }}>
                {d.k} · {d.lab}
              </span>
              <span className="text-[11px] text-ink-400" title="Crossing events at the line, not unique vehicles">crossing events so far</span>
            </div>
            <div className="mt-1 text-4xl font-semibold leading-none text-ink-100 tabular">{sum(d.items)}</div>
            <div className="mt-2"><ClassChips items={d.items} /></div>
          </div>
        ))}
        <div className="grid grid-cols-2 gap-3">
          <div className="rounded-xl bg-ink-850 p-3">
            <div className="text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-300">Tracks in view</div>
            <div className="mt-1 text-3xl font-semibold leading-none tabular">{visTotal}</div>
          </div>
          <div className="rounded-xl bg-ink-850 p-3">
            <div className="text-[11px] font-semibold uppercase tracking-[0.08em]" style={{ color: AMBER }}>Stationary episodes</div>
            <div className="mt-1 text-3xl font-semibold leading-none tabular">{timeline.stationary_now[f] ?? 0}</div>
            <div className="mt-1 text-[11px] text-ink-400" title="Episodes, not unique vehicles: an ID switch can split one stop">active now · still ≥ {threshold}s</div>
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-300">In view by class</div>
          <ClassChips items={vis} />
        </div>
      </div>
    </Panel>
  );
}

export function FinalSummary({ summary }: { summary: Summary }) {
  const [open, setOpen] = useState(false);
  const labels = [summary.line.labels.a, summary.line.labels.b];
  const cam = summary.camera_motion;
  return (
    <Panel title="Final summary" aside={<span className="text-xs text-ink-400">whole clip · {fmtTime(summary.clip.duration_s)}</span>}>
      {cam?.warning && cam.level && cam.level !== "none" && (
        <p role="note" className={cx("mb-3 rounded-lg border px-3 py-2 text-xs leading-relaxed",
          cam.level === "strong" ? "border-danger/40 bg-danger/10 text-danger" : "border-amber/30 bg-amber/10 text-amber")}>
          {cam.warning}
        </p>
      )}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
        {labels.map((l, i) => (
          <div key={l + i}>
            <dt className="truncate text-xs" style={{ color: i ? VIOLET : CYAN }} title="Crossing events, not unique vehicles">{l} · crossings</dt>
            <dd className="text-xl font-semibold tabular">{summary.crossings.by_direction[l] ?? 0}</dd>
          </div>
        ))}
        <div>
          <dt className="text-xs text-ink-300">Track IDs (temporary)</dt>
          <dd className="text-xl font-semibold tabular">{summary.tracks.confirmed_track_ids}</dd>
        </div>
        <div>
          <dt className="text-xs text-ink-300">Peak tracks in view</dt>
          <dd className="text-xl font-semibold tabular">{summary.peak_visible_tracks}</dd>
        </div>
        <div>
          <dt className="text-xs" style={{ color: AMBER }}>Stationary episodes</dt>
          <dd className="text-xl font-semibold tabular">{summary.stationary.episodes}</dd>
        </div>
        <div>
          <dt className="text-xs text-ink-300">Tracks with gaps</dt>
          <dd className="text-xl font-semibold tabular">{summary.tracks.tracks_with_gaps}</dd>
        </div>
      </dl>
      {summary.stationary.note && (
        <p className="mt-3 text-[11px] leading-snug text-ink-400">{summary.stationary.note}</p>
      )}
      {!!summary.tracks.tracks_never_in_scope && (
        <p className="mt-2 text-[11px] leading-snug text-ink-400">
          {summary.tracks.tracks_never_in_scope} track{summary.tracks.tracks_never_in_scope === 1 ? " was" : "s were"} never in
          scope (outside the region or inside an exclusion zone) and {summary.tracks.tracks_never_in_scope === 1 ? "is" : "are"} not
          drawn or counted anywhere.
        </p>
      )}
      {summary.crossing_candidates && (
        <p className="mt-2 text-[11px] leading-snug text-ink-400">
          Crossing candidates: {summary.crossing_candidates.total} ({summary.crossing_candidates.counted ?? 0} counted
          {summary.crossing_candidates.suppressed ? `, ${summary.crossing_candidates.suppressed} suppressed as tracker artefacts` : ""}
          {summary.crossing_candidates.rejected ? `, ${summary.crossing_candidates.rejected} rejected` : ""}). Reasons are in candidates.csv.
        </p>
      )}
      {summary.stationary.items.length > 0 && (
        <ul className="mt-3 max-h-32 space-y-1 overflow-auto text-xs text-ink-200">
          {summary.stationary.items.map((s, i) => (
            <li key={i} className="flex justify-between gap-2">
              <span>#{s.track_id} {s.class}</span>
              <span className="tabular text-ink-300">{fmtTime(s.start_s)}–{fmtTime(s.end_s)} · {s.stationary_s.toFixed(1)}s</span>
            </li>
          ))}
        </ul>
      )}
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="mt-3 text-xs font-medium text-cyan hover:underline">
        {open ? "Hide" : "Show"} measurement definitions & limitations
      </button>
      {open && (
        <div className="mt-2 space-y-2 text-xs leading-relaxed text-ink-300">
          {Object.entries(summary.definitions).map(([k, v]) => (
            <p key={k}><span className="font-semibold text-ink-200">{k.replace(/_/g, " ")}:</span> {v}</p>
          ))}
          <ul className="list-disc space-y-1 pl-4">
            {summary.limitations.map((l) => <li key={l}>{l}</li>)}
          </ul>
        </div>
      )}
    </Panel>
  );
}

export function ProcessingInfo({ job, manifest }: { job: Job; manifest: Manifest | null }) {
  const r = job.result;
  const model = (manifest?.model ?? {}) as Record<string, string | number | null>;
  const rows: [string, string][] = [
    ["Source", `${job.source.display_width}×${job.source.display_height} · ${job.source.avg_fps?.toFixed(2)} fps${job.source.variable_frame_rate ? " (variable)" : ""}`],
    ["Working copy", r ? `${r.working.width}×${r.working.height} · ${r.working.fps.toFixed(2)} fps constant` : "—"],
    ["Detector input", manifest ? `${manifest.processing_resolution.detector_input.join("×")} px` : "—"],
    ["Processing speed", r?.processing_fps ? `${r.processing_fps.toFixed(2)} frames/s (detect + track)` : "—"],
    ["Device", model.device ? `${model.device}${model.gpu ? ` · ${model.gpu}` : ""}` : "—"],
    ["Total time", r ? `${r.timings_s.total?.toFixed(1)} s${r.detections_reused ? " (detections reused)" : ""}` : "—"],
    ["Playback", "real time (1×); audio omitted"],
  ];
  return (
    <Panel title="Processing">
      <dl className="space-y-1.5 text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3">
            <dt className="shrink-0 text-ink-400">{k}</dt>
            <dd className="truncate text-right text-ink-200 tabular" title={v}>{v}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

const DOWNLOADS: { name: string; label: string; desc: string }[] = [
  { name: "comparison.mp4", label: "Comparison video", desc: "1920×1080 side-by-side with live counters" },
  { name: "annotated.mp4", label: "Annotated video", desc: "working resolution, overlays burned in" },
  { name: "events.csv", label: "Events CSV", desc: "counted crossings and stationary episodes" },
  { name: "candidates.csv", label: "Crossing candidates CSV", desc: "every candidate, with the reason if not counted" },
  { name: "summary.json", label: "Summary JSON", desc: "totals, definitions, limitations" },
  { name: "heatmap.png", label: "Occupancy heatmap", desc: "image-space, cumulative" },
  { name: "run_manifest.json", label: "Run manifest", desc: "hash, versions, settings, timings" },
];

export function Downloads({ job, version }: { job: Job; version: number }) {
  return (
    <Panel title="Downloads">
      <ul className="space-y-1">
        {DOWNLOADS.map((d) => {
          const ok = job.outputs[d.name];
          return (
            <li key={d.name}>
              <a href={ok ? api.fileUrl(job.id, d.name, true, version) : undefined} aria-disabled={!ok}
                className={cx("flex items-center gap-3 rounded-lg px-2 py-1.5 transition-colors",
                  ok ? "hover:bg-ink-700" : "pointer-events-none opacity-40")}>
                <svg viewBox="0 0 24 24" className="h-4 w-4 shrink-0 text-cyan" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                  <path d="M12 4v11m0 0-4-4m4 4 4-4M5 19h14" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <span className="min-w-0">
                  <span className="block text-sm text-ink-100">{d.label}</span>
                  <span className="block truncate text-[11px] text-ink-400">{d.desc}</span>
                </span>
              </a>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 text-[11px] text-ink-400">Source {fmtBytes(job.source.size_bytes)} · SHA-256 {job.source.sha256?.slice(0, 12)}…</p>
    </Panel>
  );
}
