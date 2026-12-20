// Mirrors backend/traffic_orchestra/style.py - keep in sync so the in-app overlay matches the exported video.
export const CYAN = "#22d3ee";
export const VIOLET = "#a78bfa";
export const AMBER = "#fbbf24";
export const EXCLUDE = "#f87171"; // exclusion zones (out of scope)

export const CLASS_COLOURS: Record<string, string> = {
  car: "#e2e8f0",
  motorcycle: "#5eead4",
  bus: "#f0abfc",
  truck: "#fdba74",
  bicycle: "#93c5fd",
};

const TRACK_PALETTE = [
  "#22d3ee", "#a78bfa", "#fbbf24", "#34d399", "#f472b6", "#60a5fa",
  "#fb923c", "#c084fc", "#2dd4bf", "#fb7185", "#818cf8", "#a3e635",
];

export function trackColour(trackId: number): string {
  return TRACK_PALETTE[(trackId * 7) % TRACK_PALETTE.length];
}

// Inferno-like ramp used for the occupancy heatmap (matches OpenCV COLORMAP_INFERNO closely enough).
const INFERNO: [number, number, number][] = [
  [0, 0, 4], [40, 11, 84], [101, 21, 110], [159, 42, 99], [212, 72, 66], [245, 125, 21], [250, 193, 39], [252, 255, 164],
];

export function inferno(t: number): [number, number, number] {
  const x = Math.min(1, Math.max(0, t)) * (INFERNO.length - 1);
  const i = Math.min(INFERNO.length - 2, Math.floor(x));
  const f = x - i;
  const a = INFERNO[i];
  const b = INFERNO[i + 1];
  return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
}

export function fmtTime(s: number): string {
  if (!Number.isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const sec = s - m * 60;
  return `${String(m).padStart(2, "0")}:${sec.toFixed(1).padStart(4, "0")}`;
}

export function fmtBytes(n: number | null | undefined): string {
  if (!n) return "—";
  if (n > 1e9) return `${(n / 1e9).toFixed(2)} GB`;
  if (n > 1e6) return `${(n / 1e6).toFixed(1)} MB`;
  return `${(n / 1e3).toFixed(0)} kB`;
}
