import { useCallback, useEffect, useRef, useState } from "react";
import SystemPanel from "./components/SystemPanel";
import ProjectList from "./components/ProjectList";
import ProjectView from "./components/Studio";
import UploadZone from "./components/UploadZone";
import { api, uploadProject } from "./lib/api";
import type {
  Job,
  ProcessOptions,
  Project,
  ProjectDetail,
  SegmentPatch,
  SystemStatus,
} from "./lib/types";

export default function App() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState(0);
  const [busy, setBusy] = useState(false);
  const [transcriptDirty, setTranscriptDirty] = useState(false);
  const [modelJob, setModelJob] = useState<Job | null>(null);
  const [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null);
  const toastTimer = useRef<number | null>(null);
  const pendingEdits = useRef(0);
  const detailEpoch = useRef(0);

  const notify = useCallback((text: string, error = false) => {
    setToast({ text, error });
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await api.status());
    } catch {
      /* backend may still be starting */
    }
  }, []);

  const refreshProjects = useCallback(async () => {
    try {
      setProjects(await api.listProjects());
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    refreshProjects();
    const timer = window.setInterval(refreshStatus, 15000);
    return () => window.clearInterval(timer);
  }, [refreshStatus, refreshProjects]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let stopped = false;
    const load = async () => {
      const epoch = detailEpoch.current;
      try {
        const data = await api.getProject(selectedId);
        if (!stopped && !pendingEdits.current && epoch === detailEpoch.current) setDetail(data);
      } catch (err) {
        if (!stopped) {
          setSelectedId(null);
          notify((err as Error).message, true);
        }
      }
    };
    load();
    const timer = window.setInterval(load, 1200);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [selectedId, notify]);

  useEffect(() => {
    if (!detail?.job) {
      refreshProjects();
      return;
    }
    if (detail.job.status !== "running" && detail.job.status !== "queued") {
      refreshProjects();
      refreshStatus();
    }
  }, [detail?.job?.status, refreshProjects, refreshStatus]);

  const modelJobId =
    modelJob && modelJob.status !== "done" && modelJob.status !== "failed"
      ? modelJob.id
      : null;

  useEffect(() => {
    if (!modelJobId) return;
    let stopped = false;
    const timer = window.setInterval(async () => {
      try {
        const job = await api.job(modelJobId);
        if (stopped) return;
        setModelJob(job);
        if (job.status === "done") {
          notify(job.message || "Модель загружена");
          refreshStatus();
        } else if (job.status === "failed") {
          notify(job.error || "Не удалось скачать модель", true);
        }
      } catch {
        /* ignore */
      }
    }, 1200);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [modelJobId, notify, refreshStatus]);

  const handleUpload = async (file: File, name: string) => {
    if (transcriptDirty && !window.confirm("В тексте есть несохранённые правки. Перейти к новому видео и сбросить их?")) return;
    setTranscriptDirty(false);
    setUploading(true);
    setUploadPercent(0);
    try {
      const data = await uploadProject(file, name, setUploadPercent);
      notify("Видео загружено. Нажмите «Найти моменты».");
      await refreshProjects();
      setSelectedId(data.project.id);
    } catch (err) {
      notify((err as Error).message, true);
    } finally {
      setUploading(false);
    }
  };

  const handleProcess = async (options: ProcessOptions) => {
    if (!selectedId) return;
    setBusy(true);
    try {
      await api.process(selectedId, options);
      notify("Обработка запущена");
      const data = await api.getProject(selectedId);
      setDetail(data);
    } catch (err) {
      notify((err as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (!selectedId) return;
    try {
      await api.cancel(selectedId);
      notify("Останавливаем обработку...");
    } catch (err) {
      notify((err as Error).message, true);
    }
  };

  const handleDelete = async () => {
    if (!selectedId) return;
    if (!window.confirm("Удалить проект и все готовые ролики?")) return;
    try {
      await api.deleteProject(selectedId);
      setSelectedId(null);
      setDetail(null);
      notify("Проект удалён");
      await refreshProjects();
    } catch (err) {
      notify((err as Error).message, true);
    }
  };

  const handleSegmentUpdate = async (id: string, values: SegmentPatch) => {
    const previous = detail?.segments.find(segment => segment.id === id);
    pendingEdits.current += 1;
    detailEpoch.current += 1;
    setDetail(prev => prev ? { ...prev, segments: prev.segments.map(segment => segment.id === id ? {
      ...segment, ...values, selected: values.selected === undefined ? segment.selected : Number(values.selected),
    } : segment) } : prev);
    try {
      const updated = await api.updateSegment(id, values);
      setDetail((prev) =>
        prev
          ? { ...prev, segments: prev.segments.map((s) => (s.id === id ? updated : s)) }
          : prev,
      );
    } catch (err) {
      if (previous) setDetail(prev => prev ? { ...prev, segments: prev.segments.map(segment => segment.id === id ? previous : segment) } : prev);
      notify((err as Error).message, true);
    } finally {
      pendingEdits.current -= 1;
      detailEpoch.current += 1;
    }
  };

  const handleRenderSegment = async (id: string, options?: ProcessOptions) => {
    try {
      const res = await api.renderSegment(id, options);
      setDetail((prev) => (prev ? { ...prev, job: res.job } : prev));
      notify("Рендер фрагмента запущен");
    } catch (err) {
      notify((err as Error).message, true);
    }
  };

  const handleDownloadWhisper = async (model: string) => {
    try {
      const res = await api.downloadWhisper(model);
      setModelJob(res.job);
      notify(`Загрузка Whisper ${model}...`);
    } catch (err) {
      notify((err as Error).message, true);
    }
  };

  const handlePullOllama = async (model: string) => {
    try {
      const res = await api.pullOllama(model);
      setModelJob(res.job);
      notify(`Загрузка модели Ollama ${model}...`);
    } catch (err) {
      notify((err as Error).message, true);
    }
  };

  const ready = status?.ffmpeg.available && status?.dependencies.faster_whisper;
  const selectProject = (id: string | null) => {
    if (id === selectedId) return;
    if (transcriptDirty && !window.confirm("Сбросить несохранённые правки текста и перейти?")) return;
    setTranscriptDirty(false);
    setSelectedId(id);
    setDetail(null);
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="brand-logo">
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <path d="M26 18v28l20-14z" fill="url(#brandGradient)" />
              <defs>
                <linearGradient id="brandGradient" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0" stopColor="#8b5cff" />
                  <stop offset="1" stopColor="#22d3ee" />
                </linearGradient>
              </defs>
            </svg>
          </div>
          <div>
            <h1>LocalCut AI</h1>
            <span>STUDIO · видео в короткие истории</span>
          </div>
        </div>
        <div className="status-chips">
          <span className={`chip ${status?.gpu.available ? "ok" : "warn"}`}>
            {status?.gpu.available ? `GPU: ${status.gpu.name}` : "GPU не найдена"}
          </span>
          <span className={`chip ${status?.ffmpeg.available ? "ok" : "bad"}`}>
            FFmpeg {status?.ffmpeg.available ? "OK" : "нет"}
          </span>
          <span className={`chip ${status?.dependencies.faster_whisper ? "ok" : "bad"}`}>
            Whisper {status?.dependencies.faster_whisper ? "OK" : "нет"}
          </span>
          <span className={`chip ${status?.ollama.available ? "ok" : "warn"}`}>
            Ollama {status?.ollama.available ? "OK" : "офлайн"}
          </span>
          <span className="chip">
            RAM {status ? Math.round(status.memory.available_mb / 1024) : "—"} ГБ
          </span>
        </div>
      </header>

      {!ready && status && (
        <div className="banner warn">
          Не все зависимости установлены. Запустите <code>install.bat</code> и проверьте,
          что FFmpeg и Faster-Whisper доступны. Без них полный цикл обработки не запустится.
        </div>
      )}

      {modelJob && modelJob.status !== "done" && (
        <div className="banner info">
          <strong>{modelJob.type === "ollama_pull" ? "Ollama" : "Whisper"}:</strong>{" "}
          {modelJob.message} {Math.round(modelJob.progress * 100)}%
          <div className="mini-progress">
            <div style={{ width: `${Math.round(modelJob.progress * 100)}%` }} />
          </div>
        </div>
      )}

      <div className="layout">
        <aside className="sidebar">
          <button className={`btn workspace-home ${!selectedId ? "active" : "ghost"}`} onClick={() => selectProject(null)}>Обзор и настройки</button>
          <UploadZone uploading={uploading} percent={uploadPercent} onUpload={handleUpload} />
          <ProjectList projects={projects} selectedId={selectedId} onSelect={selectProject} />
        </aside>

        <main className="content">
          {detail ? (
            <ProjectView
              key={detail.project.id}
              detail={detail}
              status={status}
              busy={busy}
              onProcess={handleProcess}
              onCancel={handleCancel}
              onDelete={handleDelete}
              onSegmentUpdate={handleSegmentUpdate}
              onRenderSegment={handleRenderSegment}
              onRefresh={async () => { if (selectedId) setDetail(await api.getProject(selectedId)); }}
              onDirty={setTranscriptDirty}
            />
          ) : (
            <SystemPanel
              status={status}
              modelJob={modelJob}
              onDownloadWhisper={handleDownloadWhisper}
              onPullOllama={handlePullOllama}
              notify={notify}
            />
          )}
        </main>
      </div>

      {toast && <div className={`toast ${toast.error ? "error" : ""}`}>{toast.text}</div>}
    </div>
  );
}
