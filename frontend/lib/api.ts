import type {
  AnalysisConfig,
  Health,
  Job,
  Manifest,
  OverlayData,
  RenderConfig,
  ServerConfig,
  Summary,
  Timeline,
} from "./types";

const BASE = process.env.NEXT_PUBLIC_API_BASE ?? "";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { cache: "no-store", ...init });
  } catch {
    throw new ApiError(0, "Cannot reach the Traffic Orchestra server. Is it running?");
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") msg = body.detail;
      else if (Array.isArray(body.detail)) msg = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    } catch {
      /* keep status text */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  health: () => request<Health>("/api/health"),
  config: () => request<ServerConfig>("/api/config"),
  jobs: () => request<Job[]>("/api/jobs"),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  start: (id: string, analysis: AnalysisConfig, render: RenderConfig) =>
    request<Job>(`/api/jobs/${id}/start`, json({ analysis, render })),
  reanalyse: (id: string, analysis: AnalysisConfig, render: RenderConfig) =>
    request<Job>(`/api/jobs/${id}/reanalyse`, json({ analysis, render })),
  rerender: (id: string, render: RenderConfig) => request<Job>(`/api/jobs/${id}/rerender`, json({ render })),
  cancel: (id: string) => request<{ status: string }>(`/api/jobs/${id}/cancel`, { method: "POST" }),
  remove: (id: string) => request<{ deleted: string }>(`/api/jobs/${id}`, { method: "DELETE" }),
  overlay: (id: string) => request<OverlayData>(`/api/jobs/${id}/data/overlay.json`),
  timeline: (id: string) => request<Timeline>(`/api/jobs/${id}/data/timeline.json`),
  summary: (id: string) => request<Summary>(`/api/jobs/${id}/data/summary.json`),
  manifest: (id: string) => request<Manifest>(`/api/jobs/${id}/data/manifest.json`),
  workingUrl: (id: string, v: number) => `${BASE}/api/jobs/${id}/media/working.mp4?v=${v}`,
  fileUrl: (id: string, name: string, download = false, v = 0) =>
    `${BASE}/api/jobs/${id}/files/${name}?v=${v}${download ? "&download=1" : ""}`,
};

/** Upload with progress (fetch has no upload progress). The body is the raw file, streamed by the server. */
export function uploadVideo(
  file: File,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<Job> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/api/uploads`);
    xhr.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      let body: { detail?: unknown } = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* non-JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Job);
      else reject(new ApiError(xhr.status, typeof body.detail === "string" ? body.detail : `Upload failed (${xhr.status})`));
    };
    xhr.onerror = () => reject(new ApiError(0, "Upload failed: the server could not be reached."));
    xhr.onabort = () => reject(new ApiError(0, "Upload cancelled."));
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(file);
  });
}
