export type NormPoint = [number, number];

export type JobStatus =
  | "uploaded"
  | "queued"
  | "processing"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface LineConfig {
  a: NormPoint;
  b: NormPoint;
  label_a: string;
  label_b: string;
}

export interface AnalysisConfig {
  line: LineConfig;
  region: NormPoint[] | null;
  /** Exclusion zones: a track is out of scope while its anchor is inside any of them. */
  exclusions: NormPoint[][];
  confidence: number;
  detector_resolution: 384 | 512 | 576;
  working_max_side: 640 | 960 | 1280 | 1920;
  max_fps: number;
  include_bicycle: boolean;
  stationary_threshold_s: number;
  stationary_window_s: number;
  stationary_motion_ratio: number;
  crossing_deadband_frac: number;
  crossing_confirm_s: number;
  compensate_camera_motion: boolean;
}

export interface RenderConfig {
  boxes: boolean;
  labels: boolean;
  trails: boolean;
  line: boolean;
  region: boolean;
  heatmap: boolean;
  trail_seconds: number;
}

export interface SourceInfo {
  container_duration_s: number | null;
  display_width: number | null;
  display_height: number | null;
  avg_fps: number | null;
  variable_frame_rate: boolean | null;
  rotation: number | null;
  codec: string | null;
  has_audio: boolean | null;
  size_bytes: number | null;
  sha256: string | null;
  preview_size: [number, number] | null;
}

export interface JobResult {
  headline: {
    crossings_total: number;
    by_direction: Record<string, number>;
    stationary_episodes: number;
    confirmed_track_ids: number;
  };
  processing_fps: number | null;
  detections_reused: boolean;
  timings_s: Record<string, number>;
  working: { width: number; height: number; fps: number; n_frames: number; duration_s: number };
}

export interface Job {
  id: string;
  status: JobStatus;
  task: string | null;
  stage: string | null;
  progress: number;
  stage_progress: number;
  message: string | null;
  error: string | null;
  display_name: string;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
  cancel_requested: boolean;
  source: SourceInfo;
  previews: string[];
  analysis_config: AnalysisConfig | null;
  render_config: RenderConfig | null;
  result: JobResult | null;
  processing_fps: number | null;
  outputs: Record<string, boolean>;
  has_working: boolean;
  has_overlay: boolean;
}

/** [track_id, stable_class, x1, y1, x2, y2, in_region(0|1), stationary_s] in working-frame pixels */
export type OverlayRow = [number, string, number, number, number, number, number, number];

export interface OverlayData {
  fps: number;
  width: number;
  height: number;
  n_frames: number;
  classes: string[];
  frames: OverlayRow[][];
}

export interface Timeline {
  fps: number;
  n_frames: number;
  classes: string[];
  visible: Record<string, number[]>;
  crossings_a: Record<string, number[]>;
  crossings_b: Record<string, number[]>;
  stationary_now: number[];
}

export interface SummaryEvent {
  time_s: number;
  frame: number;
  track_id: number;
  class: string;
  direction: "a" | "b";
  direction_label: string;
}

export interface Summary {
  clip: { duration_s: number; frames: number; fps: number; width: number; height: number };
  line: { a_px: number[]; b_px: number[]; labels: { a: string; b: string } };
  crossings: {
    total: number;
    by_direction: Record<string, number>;
    by_direction_and_class: Record<string, Record<string, number>>;
    events: SummaryEvent[];
  };
  stationary: {
    note?: string;
    threshold_s: number;
    episodes: number;
    total_stationary_s: number;
    items: { track_id: number; class: string; start_s: number; end_s: number; stationary_s: number }[];
  };
  tracks: Record<string, unknown> & { confirmed_track_ids: number; tracks_with_gaps: number; reappearances_after_gap: number; tracks_never_in_scope?: number };
  peak_visible_tracks: number;
  definitions: Record<string, string>;
  limitations: string[];
  heatmap: { total_vehicle_seconds: number; definition: string; mode: string };
  crossing_candidates?: { total: number; counted?: number; suppressed?: number; rejected?: number };
  camera_motion?: {
    level?: "none" | "moderate" | "strong";
    warning?: string;
    max_displacement_px?: number;
    max_displacement_frac_of_diagonal?: number;
    compensated?: string[];
    unreliable_frames?: number;
  };
}

export interface Manifest {
  model: Record<string, unknown> | null;
  tracker: Record<string, unknown> | null;
  dependencies: Record<string, string | null>;
  timings_s: Record<string, number>;
  fps: { source_avg: number; working: number; processing_detect_track: number | null; note: string };
  processing_resolution: { working: number[]; detector_input: number[] };
  audio: string;
}

export interface Health {
  app: string;
  version: string;
  ffmpeg?: string;
  ffmpeg_error?: string;
  h264_encoder?: string;
  worker_alive?: boolean;
  worker_restarts?: number;
  free_disk_gb?: number;
}

export interface ServerConfig {
  limits: { max_upload_mb: number; max_duration_s: number; max_source_side: number; max_decoded_frames: number };
  defaults: { render: RenderConfig; analysis: Omit<AnalysisConfig, "line" | "region" | "exclusions"> };
}
