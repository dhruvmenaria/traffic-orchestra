"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, uploadVideo } from "@/lib/api";
import { segmentLength } from "@/lib/geometry";
import { AMBER, CYAN, EXCLUDE, VIOLET, fmtBytes, fmtTime } from "@/lib/style";
import type {
  AnalysisConfig, Health, Job, Manifest, NormPoint, OverlayData, RenderConfig, ServerConfig, Summary, Timeline,
} from "@/lib/types";
import { FrameEditor, type LineDraft, type RegionDraft } from "./FrameEditor";
import { Player } from "./Player";
import { Downloads, FinalSummary, LiveStats, ProcessingInfo } from "./StatsPanel";
import { Button, Field, Panel, Segmented, Slider, Spinner, Toggle, cx } from "./ui";

type Settings = Omit<AnalysisConfig, "line" | "region" | "exclusions">;

const DEFAULT_SETTINGS: Settings = {
  confidence: 0.3, detector_resolution: 384, working_max_side: 1280, max_fps: 30, include_bicycle: false,
  stationary_threshold_s: 3, stationary_window_s: 1, stationary_motion_ratio: 0.08,
  crossing_deadband_frac: 0.006, crossing_confirm_s: 0.1, compensate_camera_motion: true,
};
const DEFAULT_RENDER: RenderConfig = { boxes: true, labels: true, trails: true, line: true, region: true, heatmap: false, trail_seconds: 1.5 };
const ACTIVE = new Set(["queued", "processing"]);
const STAGES = [
  ["normalising", "Normalise video"], ["detecting", "Detect & track"], ["analysing", "Measure"],
  ["rendering", "Render videos"], ["exporting", "Export & verify"],
] as const;

interface Results { overlay: OverlayData; timeline: Timeline; summary: Summary; manifest: Manifest | null }

/** Order-independent comparison of two analysis configs (a missing `exclusions` key equals no zones). */
function sameAnalysis(a: AnalysisConfig, b: AnalysisConfig): boolean {
  const canon = (v: unknown): unknown => Array.isArray(v) ? v.map(canon)
    : v && typeof v === "object" ? Object.fromEntries(Object.keys(v as object).sort().map((k) => [k, canon((v as Record<string, unknown>)[k])]))
    : v;
  const norm = (c: AnalysisConfig) => canon({ ...c, exclusions: c.exclusions ?? [] });
  return JSON.stringify(norm(a)) === JSON.stringify(norm(b));
}

function setJobInUrl(id: string | null) {
  const u = new URL(window.location.href);
  if (id) u.searchParams.set("job", id); else u.searchParams.delete("job");
  window.history.replaceState(null, "", u.toString());
}

export default function Studio() {
  const [health, setHealth] = useState<Health | null | undefined>(undefined); // undefined = not checked yet
  const [serverCfg, setServerCfg] = useState<ServerConfig | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState<{ name: string; frac: number } | null>(null);
  const uploadAbort = useRef<AbortController | null>(null);
  const [line, setLine] = useState<LineDraft>({ a: null, b: null });
  const [region, setRegion] = useState<RegionDraft>({ points: [], closed: false });
  const [exclusions, setExclusions] = useState<NormPoint[][]>([]);
  const [exclusionDraft, setExclusionDraft] = useState<NormPoint[]>([]);
  const [labelA, setLabelA] = useState("Direction A");
  const [labelB, setLabelB] = useState("Direction B");
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [render, setRender] = useState<RenderConfig>(DEFAULT_RENDER);
  const [mode, setMode] = useState<"line" | "region" | "exclude">("line");
  const [preview, setPreview] = useState(1);
  const [results, setResults] = useState<Results | null>(null);
  const [frame, setFrame] = useState(0);
  const [centre, setCentre] = useState<"results" | "setup">("results");
  const [view, setView] = useState<"split" | "annotated" | "original">("split");
  const [jobsOpen, setJobsOpen] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [busy, setBusy] = useState(false);
  const loadedFor = useRef<string | null>(null);

  const adoptJob = (j: Job) => {
    setJob(j);
    setJobInUrl(j.id);
    setResults(null);
    loadedFor.current = null;
    setFrame(0);
    const ac = j.analysis_config;
    if (ac) {
      setLine({ a: ac.line.a, b: ac.line.b });
      setLabelA(ac.line.label_a);
      setLabelB(ac.line.label_b);
      setRegion(ac.region ? { points: ac.region, closed: true } : { points: [], closed: false });
      setExclusions(ac.exclusions ?? []);
      setExclusionDraft([]);
      const { line: _l, region: _r, exclusions: _x, ...rest } = ac;
      void _l; void _r; void _x;
      setSettings({ ...DEFAULT_SETTINGS, ...rest });
    } else {
      setLine({ a: null, b: null });
      setRegion({ points: [], closed: false });
      setExclusions([]);
      setExclusionDraft([]);
      setLabelA("Direction A");
      setLabelB("Direction B");
      setSettings(DEFAULT_SETTINGS);
    }
    if (j.render_config) setRender(j.render_config);
    setCentre(j.status === "completed" ? "results" : "setup");
    setMode("line");
    setPreview(1);
  };

  // ------------------------------------------------------------------ boot
  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null));
    api.config().then(setServerCfg).catch(() => {});
    const id = new URL(window.location.href).searchParams.get("job");
    if (id && /^[0-9a-f]{16}$/.test(id)) api.job(id).then(adoptJob).catch(() => setJobInUrl(null));
    const t = setInterval(() => api.health().then(setHealth).catch(() => setHealth(null)), 10000);
    return () => clearInterval(t);
  }, []);


  // ------------------------------------------------------------------ polling
  useEffect(() => {
    if (!job || !ACTIVE.has(job.status)) return;
    const t = setInterval(async () => {
      try {
        const j = await api.job(job.id);
        setJob(j);
        if (j.status === "completed") setCentre("results");
      } catch (e) {
        setError(e instanceof ApiError ? e.message : String(e));
      }
    }, 700);
    return () => clearInterval(t);
  }, [job]);

  // ------------------------------------------------------------------ results
  const version = job?.finished_at ? Math.round(job.finished_at) : 0;
  useEffect(() => {
    if (!job || job.status !== "completed" || !job.has_overlay) return;
    const key = `${job.id}:${version}`;
    if (loadedFor.current === key) return;
    loadedFor.current = key;
    Promise.all([api.overlay(job.id), api.timeline(job.id), api.summary(job.id), api.manifest(job.id).catch(() => null)])
      .then(([overlay, timeline, summary, manifest]) => setResults({ overlay, timeline, summary, manifest }))
      .catch((e) => setError(`Could not load results: ${e.message}`));
  }, [job, version]);

  // ------------------------------------------------------------------ actions
  const onFile = async (file: File) => {
    setError(null);
    const maxMb = serverCfg?.limits.max_upload_mb ?? 500;
    if (!/\.(mp4|mov)$/i.test(file.name)) return setError("Please choose an MP4 or MOV file.");
    if (file.size > maxMb * 1024 * 1024) return setError(`The file is ${fmtBytes(file.size)}; the limit is ${maxMb} MB.`);
    const ac = new AbortController();
    uploadAbort.current = ac;
    setUploading({ name: file.name, frac: 0 });
    try {
      const j = await uploadVideo(file, (frac) => setUploading({ name: file.name, frac }), ac.signal);
      adoptJob(j);
      if (j.status === "failed") setError(j.error ?? "The upload could not be prepared.");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setUploading(null);
    }
  };

  const lineOk = !!(line.a && line.b && segmentLength(line.a, line.b) >= 0.02);
  const regionOk = !region.points.length || (region.closed && region.points.length >= 3);
  const exclusionOk = exclusionDraft.length === 0;
  const analysis: AnalysisConfig | null = useMemo(() => (lineOk
    ? { ...settings, line: { a: line.a!, b: line.b!, label_a: labelA.trim() || "Direction A", label_b: labelB.trim() || "Direction B" },
        region: region.closed && region.points.length >= 3 ? region.points : null, exclusions }
    : null), [lineOk, settings, line, labelA, labelB, region, exclusions]);

  const start = async () => {
    if (!job || !analysis) return;
    setBusy(true);
    setError(null);
    try {
      const hasPrevious = job.has_overlay;
      const j = hasPrevious ? await api.reanalyse(job.id, analysis, render) : await api.start(job.id, analysis, render);
      setJob(j);
      setResults(null);
      loadedFor.current = null;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const rerender = async () => {
    if (!job) return;
    setBusy(true);
    try {
      setJob(await api.rerender(job.id, render));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    if (!job) return;
    try {
      await api.cancel(job.id);
      setJob(await api.job(job.id));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  };

  const openJobs = async () => {
    setJobsOpen(!jobsOpen);
    if (!jobsOpen) setJobs(await api.jobs().catch(() => []));
  };

  const deleteJob = async (id: string) => {
    if (!window.confirm("Delete this job and all of its files? This cannot be undone.")) return;
    try {
      await api.remove(id);
      setJobs(await api.jobs());
      if (job?.id === id) newSession();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  };

  const newSession = () => {
    setJob(null);
    setResults(null);
    setJobInUrl(null);
    setLine({ a: null, b: null });
    setRegion({ points: [], closed: false });
    setExclusions([]);
    setExclusionDraft([]);
    setError(null);
  };

  // ------------------------------------------------------------------ derived
  const active = !!job && ACTIVE.has(job.status);
  const editable = !!job && !active && job.previews.length > 0;
  const renderOnlyChanged = useMemo(() => {
    if (!job?.render_config || job.status !== "completed") return false;
    return JSON.stringify(job.render_config) !== JSON.stringify(render);
  }, [job, render]);
  const analysisChanged = useMemo(() => {
    if (!job?.analysis_config || !analysis) return true;
    return !sameAnalysis(job.analysis_config, analysis);
  }, [job, analysis]);
  const previewSize = job?.source.preview_size ?? [16, 9];

  return (
    <div className="mx-auto flex min-h-screen max-w-[1880px] flex-col px-3 pb-6 sm:px-5">
      <Header health={health} onJobs={openJobs} onNew={newSession} hasJob={!!job} />
      {jobsOpen && (
        <JobsList jobs={jobs} current={job?.id} onOpen={(j) => { adoptJob(j); setJobsOpen(false); }} onDelete={deleteJob}
          onClose={() => setJobsOpen(false)} />
      )}
      {error && (
        <div role="alert" className="mb-3 flex items-start gap-3 rounded-xl border border-danger/40 bg-danger/10 px-4 py-3 text-sm text-danger">
          <span className="flex-1">{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-xs underline">Dismiss</button>
        </div>
      )}

      <div className="grid flex-1 grid-cols-1 gap-4 xl:grid-cols-[320px_minmax(0,1fr)_330px]">
        {/* ------------------------------------------------------------ left: setup */}
        <aside className="order-2 space-y-4 xl:order-1" aria-label="Setup">
          <Panel title="Video" step={1}>
            {job ? (
              <div className="space-y-2 text-sm">
                <p className="truncate font-medium text-ink-100" title={job.display_name}>{job.display_name}</p>
                <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                  <dt className="text-ink-400">Duration</dt><dd className="text-right tabular">{fmtTime(job.source.container_duration_s ?? 0)}</dd>
                  <dt className="text-ink-400">Resolution</dt><dd className="text-right tabular">{job.source.display_width}×{job.source.display_height}</dd>
                  <dt className="text-ink-400">Frame rate</dt>
                  <dd className="text-right tabular">{job.source.avg_fps?.toFixed(2)} fps{job.source.variable_frame_rate ? " · VFR" : ""}</dd>
                  <dt className="text-ink-400">Codec · size</dt><dd className="text-right">{job.source.codec} · {fmtBytes(job.source.size_bytes)}</dd>
                  {!!job.source.rotation && (<><dt className="text-ink-400">Rotation</dt><dd className="text-right">{job.source.rotation}° (applied)</dd></>)}
                </dl>
                <p className="text-[11px] leading-snug text-ink-400">
                  Analysed as a constant-frame-rate working copy; audio is not used or exported.
                </p>
                <Button variant="ghost" className="w-full" onClick={newSession} disabled={active}>Upload a different video</Button>
              </div>
            ) : (
              <p className="text-sm text-ink-300">MP4 or MOV from a fixed camera, up to {serverCfg?.limits.max_duration_s ?? 60} s.</p>
            )}
          </Panel>

          <Panel title="Counting line" step={2} aside={lineOk ? <span className="text-[11px] text-ok">set</span> : <span className="text-[11px] text-ink-400">required</span>}>
            <div className={cx("space-y-3", !editable && "pointer-events-none opacity-50")}>
              <Segmented label="Editor mode" value={mode} onChange={(m) => { setMode(m); setCentre("setup"); }}
                options={[{ value: "line", label: "Line" }, { value: "region", label: "Region" }, { value: "exclude", label: "Exclude" }]} />
              <p className="text-[11px] leading-snug text-ink-400">
                {mode === "line"
                  ? "Click two points, or drag, across the lanes. Drag handles to adjust; arrow keys nudge a focused handle."
                  : mode === "region"
                    ? "Click to add region corners; click the first corner to close. Delete removes a focused corner."
                    : "Click around an off-road area (sign, footpath, parking); click the first corner to close the zone. Draw as many zones as needed."}
              </p>
              {mode === "line" && (
                <p className="text-[11px] leading-snug text-ink-400">
                  <span className="text-ink-200">Keep the line short and on one road.</span> At a roundabout, draw it across a single
                  entry/exit arm and name the directions, e.g. “Entering” / “Leaving”. A line through the middle crosses the ring
                  twice, so one vehicle can produce two crossing events.
                </p>
              )}
              <Field label="Direction A label" hint="arrow A" htmlFor="label-a">
                <input id="label-a" value={labelA} maxLength={40} onChange={(e) => setLabelA(e.target.value)}
                  className="w-full rounded-lg border border-ink-600 bg-ink-850 px-2.5 py-1.5 text-sm" style={{ borderLeftColor: CYAN, borderLeftWidth: 3 }} />
              </Field>
              <Field label="Direction B label" hint="arrow B" htmlFor="label-b">
                <input id="label-b" value={labelB} maxLength={40} onChange={(e) => setLabelB(e.target.value)}
                  className="w-full rounded-lg border border-ink-600 bg-ink-850 px-2.5 py-1.5 text-sm" style={{ borderLeftColor: VIOLET, borderLeftWidth: 3 }} />
              </Field>
              <div className="flex gap-2">
                <Button className="flex-1" disabled={!lineOk} onClick={() => setLine({ a: line.b, b: line.a })}
                  title="Reverse A→B, which swaps which arrow is A">Swap directions</Button>
                <Button variant="ghost" disabled={!line.a} onClick={() => setLine({ a: null, b: null })}>Clear</Button>
              </div>
            </div>
          </Panel>

          <Panel title="Region of interest" step={3} aside={<span className="text-[11px] text-ink-400">optional</span>}>
            <div className={cx("space-y-2", !editable && "pointer-events-none opacity-50")}>
              <p className="text-[11px] leading-snug text-ink-400">
                Only tracks whose anchor (bottom-centre of the box) is inside are counted, timed or added to the heatmap.
              </p>
              <div className="flex items-center gap-2 text-xs text-ink-300">
                <span className="tabular">{region.points.length} points</span>
                <span>·</span>
                <span>{region.closed ? "closed" : region.points.length ? "open – close it to use" : "none"}</span>
              </div>
              <div className="flex gap-2">
                <Button className="flex-1" onClick={() => { setMode("region"); setCentre("setup"); }}>Edit region</Button>
                {region.points.length >= 3 && !region.closed && (
                  <Button onClick={() => setRegion({ ...region, closed: true })}>Close</Button>
                )}
                <Button variant="ghost" disabled={!region.points.length} onClick={() => setRegion({ points: [], closed: false })}>Clear</Button>
              </div>
            </div>
          </Panel>

          <Panel title="Exclusion zones" step={4} aside={<span className="text-[11px] text-ink-400">optional</span>}>
            <div className={cx("space-y-2", !editable && "pointer-events-none opacity-50")}>
              <p className="text-[11px] leading-snug text-ink-400">
                Areas to ignore, such as signs, footpaths or parking that the detector mistakes for vehicles. A track is out of scope
                while its anchor (bottom-centre of the box) is inside a zone: it is not drawn and adds nothing to any measurement.
                Parked or queued vehicles outside the zones are kept.
              </p>
              <div className="flex items-center gap-2 text-xs text-ink-300">
                <span className="tabular" style={{ color: exclusions.length ? EXCLUDE : undefined }}>{exclusions.length} zone{exclusions.length === 1 ? "" : "s"}</span>
                {exclusionDraft.length > 0 && <><span>·</span><span>drawing ({exclusionDraft.length} points) – click the first corner to close</span></>}
              </div>
              <div className="flex gap-2">
                <Button className="flex-1" onClick={() => { setMode("exclude"); setCentre("setup"); }}>Add zone</Button>
                <Button variant="ghost" disabled={!exclusions.length && !exclusionDraft.length}
                  onClick={() => { if (exclusionDraft.length) setExclusionDraft([]); else setExclusions(exclusions.slice(0, -1)); }}>
                  {exclusionDraft.length ? "Cancel" : "Remove last"}</Button>
                <Button variant="ghost" disabled={!exclusions.length} onClick={() => { setExclusions([]); setExclusionDraft([]); }}>Clear</Button>
              </div>
            </div>
          </Panel>

          <SettingsPanel settings={settings} onChange={setSettings} disabled={!editable} />

          <Panel title={job?.has_overlay ? "Run again" : "Process"} step={6}>
            <div className="space-y-2">
              <Button variant="primary" className="w-full py-2.5" onClick={start}
                disabled={!editable || !lineOk || !regionOk || !exclusionOk || busy || (job?.status === "completed" && !analysisChanged && !renderOnlyChanged)}>
                {busy ? <Spinner /> : null}
                {job?.has_overlay ? "Re-run analysis" : "Start processing"}
              </Button>
              {job?.status === "completed" && renderOnlyChanged && !analysisChanged && (
                <Button className="w-full" onClick={rerender} disabled={busy}>Re-render exports with current overlays</Button>
              )}
              <p className="text-[11px] leading-snug text-ink-400">
                {job?.has_overlay
                  ? "Detections are reused when detector settings are unchanged, so line, region, exclusion and threshold edits re-measure everything and re-render."
                  : !lineOk ? "Draw a counting line first." : !regionOk ? "Close or clear the region first." : !exclusionOk ? "Close or cancel the exclusion zone you are drawing." : "Runs locally. Nothing is uploaded to the internet."}
              </p>
            </div>
          </Panel>
        </aside>

        {/* ------------------------------------------------------------ centre */}
        <main className="order-1 flex min-w-0 flex-col gap-3 xl:order-2 xl:sticky xl:top-3 xl:h-[calc(100dvh-96px)] xl:self-start" aria-label="Video">
          {!job ? (
            <Dropzone onFile={onFile} uploading={uploading} onCancel={() => uploadAbort.current?.abort()} limits={serverCfg?.limits} />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Segmented label="Centre view" value={job.status === "completed" && results ? centre : "setup"}
                  onChange={(c) => setCentre(c)}
                  options={[{ value: "setup", label: "Setup frame" }, ...(results ? [{ value: "results" as const, label: "Results" }] : [])]} />
                {centre === "results" && results && job.status === "completed" && (
                  <Segmented label="Layout" value={view} onChange={setView}
                    options={[{ value: "split", label: "Side by side" }, { value: "annotated", label: "Annotated" }, { value: "original", label: "Original" }]} />
                )}
                {(centre === "setup" || !results) && job.previews.length > 1 && (
                  <div className="ml-auto flex items-center gap-1.5" role="radiogroup" aria-label="Representative frame">
                    <span className="mr-1 text-xs text-ink-400">Frame</span>
                    {job.previews.map((p, i) => (
                      <button key={p} type="button" role="radio" aria-checked={preview === i} onClick={() => setPreview(i)}
                        aria-label={`Preview frame ${i + 1}`}
                        className={cx("h-9 w-14 overflow-hidden rounded-md ring-2 transition", preview === i ? "ring-cyan" : "ring-transparent opacity-60 hover:opacity-100")}>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img src={p} alt="" className="h-full w-full object-cover" />
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className={cx("relative w-full min-w-0", centre === "results" && results && job.status === "completed" ? cx("flex min-h-0 flex-col", view !== "split" && "xl:flex-1") : "aspect-video xl:aspect-auto xl:min-h-0 xl:flex-1")}>
                {centre === "results" && results && job.status === "completed" ? (
                  <Player src={api.workingUrl(job.id, version)} overlay={results.overlay} analysis={job.analysis_config!}
                    render={render} events={results.summary.crossings.events} onFrame={setFrame} view={view} />
                ) : job.previews.length ? (
                  <div className="absolute inset-0">
                    <FrameEditor imageUrl={job.previews[preview] ?? job.previews[0]} frameW={previewSize[0]} frameH={previewSize[1]}
                      mode={mode} line={line} region={region} labelA={labelA || "Direction A"} labelB={labelB || "Direction B"}
                      onLine={setLine} onRegion={setRegion} exclusions={exclusions} onExclusions={setExclusions}
                      exclusionDraft={exclusionDraft} onExclusionDraft={setExclusionDraft} disabled={!editable} />
                    {!lineOk && editable && (
                      <div className="pointer-events-none absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-ink-950/80 px-4 py-2 text-sm text-ink-100 ring-1 ring-ink-600">
                        {line.a ? "Click the second point of the counting line" : "Draw a counting line across the lanes"}
                      </div>
                    )}
                    {job.status !== "uploaded" && job.status !== "completed" && <StatusOverlay job={job} onCancel={cancel} onRetry={start} canRetry={!!analysis} />}
                  </div>
                ) : (
                  <div className="grid h-full place-items-center rounded-xl bg-ink-850 p-6 text-center text-sm text-danger">
                    {job.error ?? "This upload has no preview frames."}
                  </div>
                )}
              </div>
              {centre === "results" && results && job.status === "completed" && (
                <OverlayToggles render={render} onChange={setRender} hasRegion={!!job.analysis_config?.region} />
              )}
            </>
          )}
        </main>

        {/* ------------------------------------------------------------ right: stats */}
        <aside className="order-3 space-y-4" aria-label="Statistics">
          {job?.status === "completed" && results ? (
            <>
              <LiveStats timeline={results.timeline} frame={frame} labels={[job.analysis_config!.line.label_a, job.analysis_config!.line.label_b]}
                threshold={job.analysis_config!.stationary_threshold_s}
                cameraNote={results.summary.camera_motion?.level && results.summary.camera_motion.level !== "none"
                  ? "Camera motion detected: the counting line is fixed to the image, not the road. Only stationary episodes are motion-compensated."
                  : null} />
              <FinalSummary summary={results.summary} />
              <ProcessingInfo job={job} manifest={results.manifest} />
              <Downloads job={job} version={version} />
            </>
          ) : (
            <Panel title="Statistics">
              <p className="text-sm leading-relaxed text-ink-300">
                {active ? "Statistics appear when processing finishes." : "After processing, crossings by direction and class, tracks in view and stationary estimates follow the playback time here."}
              </p>
              <ul className="mt-3 space-y-1.5 text-xs text-ink-400">
                <li><span style={{ color: CYAN }}>■</span> counting line & direction A</li>
                <li><span style={{ color: VIOLET }}>■</span> region & direction B</li>
                <li><span style={{ color: AMBER }}>■</span> stationary estimate</li>
              </ul>
            </Panel>
          )}
        </aside>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------- pieces
function Header({ health, onJobs, onNew, hasJob }: { health: Health | null | undefined; onJobs: () => void; onNew: () => void; hasJob: boolean }) {
  const checking = health === undefined;
  const ok = checking || (!!health && !health.ffmpeg_error && health.worker_alive !== false);
  return (
    <header className="flex flex-wrap items-center gap-3 py-4">
      <div className="flex items-center gap-3">
        <Logo />
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-ink-100">Traffic Orchestra</h1>
          <p className="text-xs text-ink-400">Uploaded-video traffic analysis · runs locally</p>
        </div>
      </div>
      <div className="ml-auto flex items-center gap-2">
        <span className={cx("inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs ring-1",
          ok ? "text-ink-200 ring-ink-600" : "text-danger ring-danger/40")}
          title={health ? `${health.ffmpeg ?? health.ffmpeg_error ?? ""} · encoder ${health.h264_encoder ?? "?"}` : "server unreachable"}>
          <span className={cx("h-2 w-2 rounded-full", checking ? "bg-ink-400" : ok ? "bg-ok" : "bg-danger")} aria-hidden />
          {checking ? "Checking…" : !health ? "Server offline" : health.ffmpeg_error ? "FFmpeg missing" : health.worker_alive === false ? "Worker offline" : "Worker ready"}
        </span>
        <Button variant="ghost" onClick={onJobs}>Jobs</Button>
        {hasJob && <Button onClick={onNew}>New</Button>}
      </div>
    </header>
  );
}

function Logo() {
  return (
    <svg viewBox="0 0 40 40" className="h-9 w-9" aria-hidden>
      <rect x="1" y="1" width="38" height="38" rx="11" fill="#151a21" stroke="#232a35" />
      {[12, 20, 28].map((y) => <line key={y} x1="8" x2="32" y1={y} y2={y} stroke="#343d4b" strokeWidth="1.2" />)}
      <circle cx="13" cy="12" r="2.6" fill={CYAN} />
      <circle cx="24" cy="20" r="2.6" fill={VIOLET} />
      <circle cx="18" cy="28" r="2.6" fill={AMBER} />
      <line x1="29" y1="7" x2="29" y2="33" stroke="#e6edf3" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

function Dropzone({ onFile, uploading, onCancel, limits }: {
  onFile: (f: File) => void; uploading: { name: string; frac: number } | null; onCancel: () => void;
  limits?: ServerConfig["limits"];
}) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f && !uploading) onFile(f); }}
      className={cx("relative grid flex-1 place-items-center overflow-hidden rounded-2xl border-2 border-dashed p-8 text-center transition-colors",
        over ? "border-cyan bg-cyan/5" : "border-ink-600 bg-ink-850/60")}>
      <ScoreBackdrop />
      <div className="relative max-w-md space-y-4">
        {uploading ? (
          <>
            <p className="text-sm text-ink-200">Uploading <span className="font-medium text-ink-100">{uploading.name}</span></p>
            <div className="h-2 w-72 overflow-hidden rounded-full bg-ink-700" role="progressbar" aria-valuenow={Math.round(uploading.frac * 100)} aria-valuemin={0} aria-valuemax={100}>
              <div className="h-full bg-cyan transition-[width]" style={{ width: `${uploading.frac * 100}%` }} />
            </div>
            <p className="text-xs text-ink-400">{uploading.frac >= 1 ? "Inspecting the video…" : `${Math.round(uploading.frac * 100)}%`}</p>
            {uploading.frac < 1 && <Button variant="ghost" onClick={onCancel}>Cancel upload</Button>}
          </>
        ) : (
          <>
            <h2 className="text-2xl font-semibold tracking-tight text-ink-100">Drop a traffic clip to begin</h2>
            <p className="text-sm leading-relaxed text-ink-300">
              A short video from a fixed camera. Vehicles are detected with RF-DETR Nano, tracked with ByteTrack,
              and counted as they cross a line you draw.
            </p>
            <Button variant="primary" className="px-5 py-2.5" onClick={() => input.current?.click()}>Choose MP4 or MOV</Button>
            <input ref={input} type="file" accept="video/mp4,video/quicktime,.mp4,.mov" className="sr-only"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
            <p className="text-xs text-ink-400">
              Up to {limits?.max_duration_s ?? 60} s · {limits?.max_upload_mb ?? 500} MB · processed on this computer
            </p>
          </>
        )}
      </div>
    </div>
  );
}

/** Decorative "score" lines: static, low-contrast. */
function ScoreBackdrop() {
  const notes = [[8, 0, CYAN], [19, 1, VIOLET], [27, 0, "#e2e8f0"], [41, 1, "#fdba74"], [52, 0, "#e2e8f0"], [63, 1, VIOLET],
    [71, 0, CYAN], [83, 1, "#e2e8f0"], [91, 0, "#f0abfc"]] as const;
  return (
    <svg className="pointer-events-none absolute inset-x-0 bottom-8 mx-auto h-16 w-[80%] opacity-40" viewBox="0 0 100 20" preserveAspectRatio="none" aria-hidden>
      <line x1="0" x2="100" y1="5" y2="5" stroke="#343d4b" strokeWidth="0.2" />
      <line x1="0" x2="100" y1="15" y2="15" stroke="#343d4b" strokeWidth="0.2" />
      {notes.map(([x, lane, c], i) => <ellipse key={i} cx={x} cy={lane ? 15 : 5} rx="0.7" ry="2" fill={c} />)}
    </svg>
  );
}

function StatusOverlay({ job, onCancel, onRetry, canRetry }: { job: Job; onCancel: () => void; onRetry: () => void; canRetry: boolean }) {
  const active = ACTIVE.has(job.status);
  const stageIdx = STAGES.findIndex(([k]) => k === job.stage);
  const title = { queued: "Queued", processing: "Processing", failed: "Processing failed", cancelled: "Cancelled",
    interrupted: "Interrupted", uploaded: "", completed: "" }[job.status];
  return (
    <div className="absolute inset-0 grid place-items-center rounded-xl bg-ink-950/75 p-4 backdrop-blur-[2px]" role="status" aria-live="polite">
      <div className="w-full max-w-md rounded-2xl border border-ink-600 bg-ink-800 p-5 shadow-2xl">
        <div className="flex items-center gap-2">
          {active && <Spinner className="text-cyan" />}
          <h3 className={cx("text-base font-semibold", job.status === "failed" || job.status === "interrupted" ? "text-danger" : "text-ink-100")}>{title}</h3>
          {active && <span className="ml-auto font-mono text-sm text-ink-200 tabular">{Math.round(job.progress * 100)}%</span>}
        </div>
        {active && (
          <>
            <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-ink-700" role="progressbar" aria-valuenow={Math.round(job.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
              <div className="h-full bg-cyan transition-[width] duration-500" style={{ width: `${job.progress * 100}%` }} />
            </div>
            <ol className="mt-4 space-y-1.5 text-sm">
              {STAGES.map(([k, label], i) => (
                <li key={k} className="flex items-center gap-2">
                  <span className={cx("h-2 w-2 rounded-full", i < stageIdx ? "bg-ok" : i === stageIdx ? "animate-pulse-soft bg-cyan" : "bg-ink-500")} aria-hidden />
                  <span className={i === stageIdx ? "text-ink-100" : i < stageIdx ? "text-ink-300" : "text-ink-400"}>{label}</span>
                  {i === stageIdx && <span className="ml-auto font-mono text-xs text-ink-300 tabular">{Math.round(job.stage_progress * 100)}%</span>}
                </li>
              ))}
            </ol>
          </>
        )}
        <p className="mt-3 text-xs leading-relaxed text-ink-300">{job.message}</p>
        <div className="mt-4 flex gap-2">
          {active ? (
            <Button variant="danger" onClick={onCancel} disabled={job.cancel_requested}>{job.cancel_requested ? "Cancelling…" : "Cancel"}</Button>
          ) : (
            <Button variant="primary" onClick={onRetry} disabled={!canRetry}>Try again</Button>
          )}
        </div>
      </div>
    </div>
  );
}

function SettingsPanel({ settings, onChange, disabled }: { settings: Settings; onChange: (s: Settings) => void; disabled: boolean }) {
  const [adv, setAdv] = useState(false);
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => onChange({ ...settings, [k]: v });
  return (
    <Panel title="Analysis settings" step={5}>
      <div className={cx("space-y-4", disabled && "pointer-events-none opacity-50")}>
        <Slider label="Detection confidence" value={settings.confidence} min={0.1} max={0.8} step={0.05}
          onChange={(v) => set("confidence", v)} format={(v) => v.toFixed(2)}
          hint="Minimum detector score passed to the tracker. Lower finds more distant vehicles but more false boxes." />
        <Field label="Detector input size" hint="larger = slower, better for small vehicles">
          <Segmented label="Detector input size" value={settings.detector_resolution} onChange={(v) => set("detector_resolution", v)}
            options={[{ value: 384, label: "384" }, { value: 512, label: "512" }, { value: 576, label: "576" }]} />
        </Field>
        <Field label="Working resolution (long side)">
          <Segmented label="Working resolution" value={settings.working_max_side} onChange={(v) => set("working_max_side", v)}
            options={[{ value: 960, label: "960" }, { value: 1280, label: "1280" }, { value: 1920, label: "1920" }]} />
        </Field>
        <Slider label="Stationary threshold" value={settings.stationary_threshold_s} min={1} max={30} step={0.5}
          onChange={(v) => set("stationary_threshold_s", v)} format={(v) => `${v}s`}
          hint="Report a stationary estimate once a track has been still this long (video time)." />
        <Toggle label="Include bicycles" checked={settings.include_bicycle} onChange={(v) => set("include_bicycle", v)} />
        <button type="button" onClick={() => setAdv(!adv)} aria-expanded={adv} className="text-xs font-medium text-cyan hover:underline">
          {adv ? "Hide" : "Show"} advanced
        </button>
        {adv && (
          <div className="space-y-4 border-t border-ink-600 pt-3">
            <Slider label="Frame-rate cap" value={settings.max_fps} min={10} max={60} step={5} onChange={(v) => set("max_fps", v)}
              format={(v) => `${v} fps`} hint="Videos above this are resampled to it (documented in the manifest)." />
            <Slider label="Stationary window" value={settings.stationary_window_s} min={0.5} max={5} step={0.5}
              onChange={(v) => set("stationary_window_s", v)} format={(v) => `${v}s`} />
            <Slider label="Stationary motion limit" value={settings.stationary_motion_ratio} min={0.02} max={0.3} step={0.01}
              onChange={(v) => set("stationary_motion_ratio", v)} format={(v) => `${v.toFixed(2)} box-h`} />
            <Slider label="Line deadband" value={settings.crossing_deadband_frac} min={0} max={0.02} step={0.001}
              onChange={(v) => set("crossing_deadband_frac", v)} format={(v) => `${(v * 100).toFixed(1)}% diag`} />
            <Slider label="Crossing confirmation" value={settings.crossing_confirm_s} min={0} max={0.5} step={0.05}
              onChange={(v) => set("crossing_confirm_s", v)} format={(v) => `${v.toFixed(2)}s`} />
            <Toggle label="Compensate camera motion" checked={settings.compensate_camera_motion}
              onChange={(v) => set("compensate_camera_motion", v)}
              hint="Estimate camera drift or shake from the background and remove it before judging whether a vehicle is stationary." />
          </div>
        )}
      </div>
    </Panel>
  );
}

function OverlayToggles({ render, onChange, hasRegion }: { render: RenderConfig; onChange: (r: RenderConfig) => void; hasRegion: boolean }) {
  const set = (k: keyof RenderConfig, v: boolean) => onChange({ ...render, [k]: v });
  const items: [keyof RenderConfig, string, string?][] = [
    ["boxes", "Boxes"], ["labels", "Labels"], ["trails", "Trails"], ["line", "Counting line", CYAN],
    ["region", "Region", VIOLET], ["heatmap", "Heatmap", "#f98e09"],
  ];
  return (
    <fieldset className="flex flex-wrap items-center gap-x-5 gap-y-1 rounded-xl border border-ink-600/70 bg-ink-800/80 px-4 py-2">
      <legend className="sr-only">Overlay layers</legend>
      <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-300">Overlays</span>
      {items.map(([k, label, colour]) => (
        (k !== "region" || hasRegion) && (
          <div key={k} className="min-w-[118px] whitespace-nowrap">
            <Toggle label={label} colour={colour} checked={render[k] as boolean} onChange={(v) => set(k, v)}
              hint={k === "heatmap" ? "Image-space occupancy, cumulative up to the current time" : undefined} />
          </div>
        )
      ))}
      {render.heatmap && <span className="text-[11px] text-ink-400">heatmap: image-space occupancy, cumulative to now</span>}
    </fieldset>
  );
}

function JobsList({ jobs, current, onOpen, onDelete, onClose }: {
  jobs: Job[]; current?: string; onOpen: (j: Job) => void; onDelete: (id: string) => void; onClose: () => void;
}) {
  return (
    <div className="mb-4 rounded-2xl border border-ink-600 bg-ink-800 p-3" role="dialog" aria-label="Jobs">
      <div className="mb-2 flex items-center">
        <h2 className="text-[13px] font-semibold uppercase tracking-[0.08em] text-ink-200">Jobs</h2>
        <Button variant="ghost" className="ml-auto" onClick={onClose}>Close</Button>
      </div>
      {jobs.length === 0 ? <p className="px-1 py-2 text-sm text-ink-400">No jobs yet.</p> : (
        <ul className="divide-y divide-ink-600/60">
          {jobs.map((j) => (
            <li key={j.id} className={cx("flex items-center gap-3 px-1 py-2", j.id === current && "bg-ink-700/40")}>
              <span className={cx("h-2 w-2 rounded-full", { completed: "bg-ok", failed: "bg-danger", interrupted: "bg-danger", cancelled: "bg-ink-400", processing: "bg-cyan", queued: "bg-cyan", uploaded: "bg-ink-300" }[j.status])} aria-hidden />
              <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onOpen(j)}>
                <span className="block truncate text-sm text-ink-100">{j.display_name}</span>
                <span className="block text-[11px] text-ink-400">{j.status} · {new Date(j.created_at * 1000).toLocaleString()}</span>
              </button>
              {j.result && <span className="hidden text-xs text-ink-300 sm:inline tabular">{j.result.headline.crossings_total} crossings</span>}
              <Button variant="ghost" onClick={() => onDelete(j.id)} disabled={ACTIVE.has(j.status)} ariaLabel={`Delete ${j.display_name}`}>Delete</Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export type { NormPoint };
