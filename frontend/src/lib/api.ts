import type {
  Job,
  ProcessOptions,
  Project,
  ProjectDetail,
  Segment,
  SegmentPatch,
  SystemStatus,
  Transcript,
} from "./types";

const BASE = "";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {};
  if (init?.body && typeof init.body === "string") {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(`${BASE}${url}`, { ...init, headers });
  if (!resp.ok) {
    let detail = `Ошибка ${resp.status}`;
    try {
      const data = await resp.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export const api = {
  status: () => request<SystemStatus>("/api/system/status"),
  getSettings: () => request<Record<string, string>>("/api/settings"),
  updateSettings: (values: Record<string, string>) =>
    request<Record<string, string>>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify(values),
    }),
  listProjects: () => request<Project[]>("/api/projects"),
  getProject: (id: string) => request<ProjectDetail>(`/api/projects/${id}`),
  deleteProject: (id: string) =>
    request<{ deleted: string }>(`/api/projects/${id}`, { method: "DELETE" }),
  transcript: (id: string) => request<Transcript>(`/api/projects/${id}/transcript`),
  saveTranscript: (id: string, revision: string, lines: { index: number; text: string }[]) =>
    request<Transcript>(`/api/projects/${id}/transcript`, {
      method: "PATCH", body: JSON.stringify({ revision, lines }),
    }),
  createSegment: (id: string, start: number, end: number) =>
    request<Segment>(`/api/projects/${id}/segments`, {
      method: "POST", body: JSON.stringify({ start, end, title: "Мой фрагмент" }),
    }),
  process: (id: string, options: ProcessOptions) =>
    request<{ job: Job; project_id: string }>(`/api/projects/${id}/process`, {
      method: "POST",
      body: JSON.stringify(options),
    }),
  cancel: (id: string) =>
    request<{ job_id: string; status: string }>(`/api/projects/${id}/cancel`, {
      method: "POST",
    }),
  updateSegment: (id: string, values: SegmentPatch) =>
    request<Segment>(`/api/segments/${id}`, {
      method: "PATCH",
      body: JSON.stringify(values),
    }),
  renderSegment: (id: string, options?: ProcessOptions) =>
    request<{ job: Job }>(`/api/segments/${id}/render`, { method: "POST", body: JSON.stringify(options ?? {}) }),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  downloadWhisper: (model: string) =>
    request<{ job: Job }>("/api/models/whisper", {
      method: "POST",
      body: JSON.stringify({ model }),
    }),
  pullOllama: (model: string) =>
    request<{ job: Job }>("/api/models/ollama", {
      method: "POST",
      body: JSON.stringify({ model }),
    }),
};

export function uploadProject(
  file: File,
  name: string,
  onProgress: (percent: number) => void,
): Promise<ProjectDetail> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    form.append("name", name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/projects");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText));
      } else {
        try {
          const data = JSON.parse(xhr.responseText);
          reject(new Error(typeof data.detail === "string" ? data.detail : "Ошибка загрузки"));
        } catch {
          reject(new Error(`Ошибка загрузки (${xhr.status})`));
        }
      }
    };
    xhr.onerror = () => reject(new Error("Не удалось загрузить файл"));
    xhr.send(form);
  });
}

export function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "—";
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return `${m} мин ${s} с`;
}

export function formatMb(mb: number): string {
  if (!mb) return "—";
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} ГБ` : `${mb} МБ`;
}
