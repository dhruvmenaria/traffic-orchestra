import { fitLetterbox, normalUnit, pxToContainer, type Letterbox, type Pt } from "@/lib/geometry";
import { AMBER, CYAN, EXCLUDE, VIOLET, inferno, trackColour } from "@/lib/style";
import type { NormPoint, OverlayData, RenderConfig } from "@/lib/types";

export interface HeatSnapshots {
  gw: number;
  gh: number;
  step: number; // frames per snapshot
  images: ImageData[]; // pre-coloured RGBA at grid resolution
}

const DS = 8; // grid downscale vs working frame

/** Cumulative occupancy (vehicle-seconds at in-region anchors) snapshotted every 0.5 s of video time. */
export function buildHeatSnapshots(ov: OverlayData): HeatSnapshots {
  const gw = Math.ceil(ov.width / DS);
  const gh = Math.ceil(ov.height / DS);
  const acc = new Float32Array(gw * gh);
  const step = Math.max(1, Math.round(ov.fps * 0.5));
  const dt = 1 / ov.fps;
  const images: ImageData[] = [];
  for (let f = 0; f < ov.n_frames; f++) {
    for (const r of ov.frames[f] ?? []) {
      if (!r[6]) continue;
      const gx = Math.floor((r[2] + r[4]) / 2 / DS);
      const gy = Math.floor(r[5] / DS);
      if (gx >= 0 && gx < gw && gy >= 0 && gy < gh) acc[gy * gw + gx] += dt;
    }
    if (f % step === 0 || f === ov.n_frames - 1) images.push(colourise(blur(acc, gw, gh), gw, gh));
  }
  return { gw, gh, step, images };
}

function blur(src: Float32Array, w: number, h: number): Float32Array {
  // two passes of a separable 5-tap box blur ~ Gaussian
  const a = src.slice();
  const b = new Float32Array(a.length);
  for (let pass = 0; pass < 2; pass++) {
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        let s = 0, n = 0;
        for (let k = -2; k <= 2; k++) { const xx = x + k; if (xx >= 0 && xx < w) { s += a[y * w + xx]; n++; } }
        b[y * w + x] = s / n;
      }
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        let s = 0, n = 0;
        for (let k = -2; k <= 2; k++) { const yy = y + k; if (yy >= 0 && yy < h) { s += b[yy * w + x]; n++; } }
        a[y * w + x] = s / n;
      }
  }
  return a;
}

function colourise(g: Float32Array, w: number, h: number): ImageData {
  const pos: number[] = [];
  for (let i = 0; i < g.length; i++) if (g[i] > 0) pos.push(g[i]);
  pos.sort((x, y) => x - y);
  const ref = pos.length ? pos[Math.min(pos.length - 1, Math.floor(pos.length * 0.99))] : 1;
  const img = new ImageData(w, h);
  for (let i = 0; i < g.length; i++) {
    const v = Math.min(1, g[i] / (ref || 1));
    const [r, gg, b] = inferno(v);
    img.data[i * 4] = r;
    img.data[i * 4 + 1] = gg;
    img.data[i * 4 + 2] = b;
    img.data[i * 4 + 3] = Math.round(255 * Math.min(1, Math.max(0, (v - 0.04) / 0.5)) * 0.6);
  }
  return img;
}

export interface DrawArgs {
  ctx: CanvasRenderingContext2D;
  cssW: number;
  cssH: number;
  frame: number;
  ov: OverlayData;
  rc: RenderConfig;
  line: { a: NormPoint; b: NormPoint; label_a: string; label_b: string } | null;
  region: NormPoint[] | null;
  exclusions?: NormPoint[][];
  stationaryThreshold: number;
  heat: HeatSnapshots | null;
  heatCanvas: HTMLCanvasElement | null;
  flashes: { x: number; y: number; dir: "a" | "b"; age: number }[];
}

export function drawOverlay(d: DrawArgs): Letterbox {
  const { ctx, cssW, cssH, ov, rc, frame } = d;
  const lb = fitLetterbox(ov.width, ov.height, cssW, cssH);
  ctx.clearRect(0, 0, cssW, cssH);
  const P = (x: number, y: number): Pt => pxToContainer(lb, [x, y], ov.width, ov.height);
  const N = (p: NormPoint): Pt => [lb.offsetX + p[0] * lb.contentW, lb.offsetY + p[1] * lb.contentH];
  const s = Math.max(0.6, lb.scale * (Math.max(ov.width, ov.height) / 1280));

  if (rc.heatmap && d.heat && d.heatCanvas) {
    const snap = d.heat.images[Math.min(d.heat.images.length - 1, Math.floor(frame / d.heat.step))];
    const hc = d.heatCanvas;
    hc.width = d.heat.gw;
    hc.height = d.heat.gh;
    hc.getContext("2d")!.putImageData(snap, 0, 0);
    ctx.save();
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(hc, lb.offsetX, lb.offsetY, lb.contentW, lb.contentH);
    ctx.restore();
  }

  if (rc.region && d.region && d.region.length >= 3) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(lb.offsetX, lb.offsetY, lb.contentW, lb.contentH);
    const pts = d.region.map(N);
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (const p of pts.slice(1)) ctx.lineTo(p[0], p[1]);
    ctx.closePath();
    ctx.fillStyle = "rgba(11,14,18,0.45)";
    ctx.fill("evenodd");
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (const p of pts.slice(1)) ctx.lineTo(p[0], p[1]);
    ctx.closePath();
    ctx.strokeStyle = VIOLET;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.restore();
  }
  if (rc.region && d.exclusions?.length) {
    ctx.save();
    for (const z of d.exclusions) {
      if (z.length < 3) continue;
      const pts = z.map(N);
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (const p of pts.slice(1)) ctx.lineTo(p[0], p[1]);
      ctx.closePath();
      ctx.fillStyle = "rgba(11,14,18,0.45)";
      ctx.fill();
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = EXCLUDE;
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    ctx.restore();
  }

  // Only in-scope observations (anchor inside the region and outside every exclusion zone, r[6] = 1) are drawn, the
  // same rule as the exported videos: excluded objects get no box, label or trail.
  const rows = (ov.frames[frame] ?? []).filter((r) => r[6]);

  if (rc.trails) {
    const k = Math.max(2, Math.round(rc.trail_seconds * ov.fps));
    for (const r of rows) {
      const tid = r[0];
      const pts: Pt[] = [];
      for (let f = Math.max(0, frame - k); f <= frame; f++) {
        const rr = ov.frames[f]?.find((x) => x[0] === tid);
        if (rr && rr[6]) pts.push(P((rr[2] + rr[4]) / 2, rr[5]));
      }
      if (pts.length < 2) continue;
      const col = trackColour(tid);
      for (let i = 1; i < pts.length; i++) {
        ctx.strokeStyle = col;
        ctx.globalAlpha = 0.25 + 0.75 * (i / pts.length);
        ctx.lineWidth = (1 + 3 * (i / pts.length)) * s;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(pts[i - 1][0], pts[i - 1][1]);
        ctx.lineTo(pts[i][0], pts[i][1]);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }
  }

  if (rc.line && d.line) {
    const A = N(d.line.a);
    const B = N(d.line.b);
    ctx.save();
    ctx.lineCap = "round";
    ctx.strokeStyle = CYAN;
    ctx.globalAlpha = 0.28;
    ctx.lineWidth = 10 * s;
    ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.lineTo(B[0], B[1]); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.lineWidth = 3 * s;
    ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.lineTo(B[0], B[1]); ctx.stroke();
    ctx.fillStyle = CYAN;
    for (const p of [A, B]) { ctx.beginPath(); ctx.arc(p[0], p[1], 5 * s, 0, Math.PI * 2); ctx.fill(); }
    const [nx, ny] = normalUnit([d.line.a[0] * ov.width, d.line.a[1] * ov.height], [d.line.b[0] * ov.width, d.line.b[1] * ov.height]);
    const m: Pt = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2];
    const L = 30 * s;
    const arrow = (from: Pt, to: Pt, col: string) => {
      const ang = Math.atan2(to[1] - from[1], to[0] - from[0]);
      ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = 3 * s;
      ctx.beginPath(); ctx.moveTo(from[0], from[1]); ctx.lineTo(to[0], to[1]); ctx.stroke();
      const hd = 9 * s;
      ctx.beginPath();
      ctx.moveTo(to[0], to[1]);
      ctx.lineTo(to[0] - hd * Math.cos(ang - 0.45), to[1] - hd * Math.sin(ang - 0.45));
      ctx.lineTo(to[0] - hd * Math.cos(ang + 0.45), to[1] - hd * Math.sin(ang + 0.45));
      ctx.closePath(); ctx.fill();
    };
    const t: Pt = [ny * 10 * s, -nx * 10 * s];
    arrow([m[0] - nx * L * 0.3 + t[0], m[1] - ny * L * 0.3 + t[1]], [m[0] + nx * L + t[0], m[1] + ny * L + t[1]], CYAN);
    arrow([m[0] + nx * L * 0.3 - t[0], m[1] + ny * L * 0.3 - t[1]], [m[0] - nx * L - t[0], m[1] - ny * L - t[1]], VIOLET);
    for (const fl of d.flashes) {
      const p = P(fl.x, fl.y);
      ctx.globalAlpha = Math.max(0, 1 - fl.age);
      ctx.strokeStyle = fl.dir === "a" ? CYAN : VIOLET;
      ctx.lineWidth = 3 * s;
      ctx.beginPath(); ctx.arc(p[0], p[1], (8 + 28 * fl.age) * s, 0, Math.PI * 2); ctx.stroke();
    }
    ctx.restore();
  }

  if (rc.boxes || rc.labels) {
    ctx.save();
    ctx.font = `600 ${Math.round(12 * Math.max(0.85, s))}px var(--font-inter), system-ui, sans-serif`;
    // Same rule as the exported video: stationary and nearer (larger) vehicles first; skip a label that would overlap one
    // already placed (its box is still drawn).
    const placed: [number, number, number, number][] = [];
    const ordered = [...rows].sort((p, q) =>
      (Number(p[7] < d.stationaryThreshold) - Number(q[7] < d.stationaryThreshold)) || ((q[5] - q[3]) - (p[5] - p[3])));
    for (const r of ordered) {
      const [tid, cls, x1, y1, x2, y2, , st] = r;
      const p1 = P(x1, y1);
      const p2 = P(x2, y2);
      const stationary = st >= d.stationaryThreshold;
      const col = stationary ? AMBER : trackColour(tid);
      if (rc.boxes) {
        ctx.strokeStyle = col;
        ctx.lineWidth = 2 * s;
        ctx.strokeRect(p1[0], p1[1], p2[0] - p1[0], p2[1] - p1[1]);
      }
      if (rc.labels) {
        const text = `#${tid} ${cls}${stationary ? `  stationary ${st.toFixed(0)}s` : ""}`;
        const tw = ctx.measureText(text).width;
        const th = 12 * Math.max(0.85, s);
        const pad = 4 * s;
        let ly = p1[1] - th - 2 * pad - 2;
        if (ly < lb.offsetY) ly = p1[1] + 2;
        const lx = Math.min(p1[0], lb.offsetX + lb.contentW - tw - 2 * pad);
        const rect: [number, number, number, number] = [lx, ly, lx + tw + 2 * pad, ly + th + 2 * pad];
        const collides = placed.some((q) => rect[0] < q[2] && q[0] < rect[2] && rect[1] < q[3] && q[1] < rect[3]);
        if (collides) continue;
        placed.push(rect);
        ctx.fillStyle = col;
        ctx.globalAlpha = 0.92;
        ctx.beginPath();
        ctx.roundRect(lx, ly, tw + 2 * pad, th + 2 * pad, 4 * s);
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.fillStyle = "#0b0e12";
        ctx.textBaseline = "top";
        ctx.fillText(text, lx + pad, ly + pad + 0.5);
      }
    }
    ctx.restore();
  }
  return lb;
}
