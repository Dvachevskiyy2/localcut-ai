export interface GpuInfo {
  available: boolean;
  name: string | null;
  vram_total_mb: number;
  vram_free_mb: number;
  driver: string | null;
}

export interface SystemStatus {
  os: string;
  python: string;
  cpu: { name: string; cores: number; arch: string };
  memory: { total_mb: number; available_mb: number; percent: number };
  disk: { total_gb: number; free_gb: number };
  gpu: GpuInfo;
  cuda: boolean;
  ffmpeg: { available: boolean; path: string | null; nvenc: boolean; subtitles_filter: boolean };
  ollama: { available: boolean; models: string[] };
  dependencies: Record<string, boolean>;
  whisper_models_cached: string[];
  performance_mode: string;
  frame_mode: string;
  modes: Record<string, { label: string; whisper_model: string; ollama_model: string }>;
  recommended_mode: string;
}

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled" | "interrupted";

export interface Job {
  id: string;
  project_id: string | null;
  type: string;
  status: JobStatus;
  progress: number;
  stage: string;
  message: string;
  error: string | null;
  created_at: number;
  updated_at: number;
  cancel_requested: number;
  payload?: Record<string, unknown>;
  result?: unknown;
}

export interface Project {
  id: string;
  name: string;
  source_path: string;
  status: string;
  duration: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  has_audio: number;
  language: string | null;
  error: string | null;
  created_at: number;
  updated_at: number;
  job?: Job | null;
  segments_total?: number;
  segments_done?: number;
}

export interface Segment {
  id: string;
  project_id: string;
  idx: number;
  start: number;
  end: number;
  score: number;
  title: string;
  reason: string;
  selected: number;
  face_x: number;
  output_path: string | null;
  output_url?: string;
  subtitle_url?: string;
  status: string;
}

export interface ProjectDetail {
  project: Project;
  segments: Segment[];
  job: Job | null;
  source_url: string;
  options?: ProcessOptions;
  has_transcript?: boolean;
}

export interface ProcessOptions {
  action?: "analyze" | "render" | "full";
  mode?: string;
  language?: string;
  max_segments?: number;
  reanalyze?: boolean;
  retranscribe?: boolean;
  resume?: boolean;
  use_llm?: boolean;
  nvenc?: boolean;
  frame_mode?: string;
  quality?: "high" | "balanced" | "fast";
  subtitle_style?: "karaoke" | "minimal" | "none";
  analysis_goal?: "general" | "tips" | "stories" | "opinions";
  min_duration?: number;
  max_duration?: number;
}

export interface TranscriptLine {
  start: number;
  end: number;
  text: string;
  words?: { start: number; end: number; word: string }[];
}

export interface Transcript {
  revision: string;
  language?: string;
  segments: TranscriptLine[];
}

export interface SegmentPatch {
  selected?: boolean;
  start?: number;
  end?: number;
  title?: string;
  reason?: string;
}
