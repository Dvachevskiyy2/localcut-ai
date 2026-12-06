import { useEffect, useMemo, useRef, useState } from "react";
import { api, formatTime } from "../lib/api";
import type {
  ProcessOptions,
  ProjectDetail,
  Segment,
  SegmentPatch,
  SystemStatus,
} from "../lib/types";
import SegmentCard from "./SegmentCard";

interface Props {
  detail: ProjectDetail;
  status: SystemStatus | null;
  busy: boolean;
  onProcess: (options: ProcessOptions) => void;
  onCancel: () => void;
  onDelete: () => void;
  onSegmentUpdate: (id: string, values: SegmentPatch) => void;
  onRenderSegment: (id: string) => void;
}

const STAGE_LABELS: Record<string, string> = {
  prepare: "Подготовка",
  audio: "Извлечение аудио",
  transcribe: "Транскрибация",
  analyze: "Анализ лучших моментов",
  vision: "Кадрирование по лицам",
  render: "Рендер вертикальных видео",
  done: "Готово",
  failed: "Ошибка",
  cancelled: "Остановлено",
};

const STATUS_LABELS: Record<string, string> = {
  created: "Новый",
  processing: "Обработка",
  done: "Готово",
  paused: "Пауза",
  error: "Ошибка",
};

function ModeSelect({
  value,
  status,
  onChange,
}: {
  value: string;
  status: SystemStatus | null;
  onChange: (value: string) => void;
}) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      {Object.entries(
        status?.modes ?? {
          fast: { label: "Быстрый" },
          balanced: { label: "Сбалансированный" },
          economy: { label: "Экономный" },
        },
      ).map(([key, mode]) => (
        <option key={key} value={key}>
          {(mode as { label: string }).label}
          {status?.recommended_mode === key ? " (рекомендуется)" : ""}
        </option>
      ))}
    </select>
  );
}

export default function ProjectView({
  detail,
  status,
  busy,
  onProcess,
  onCancel,
  onDelete,
  onSegmentUpdate,
  onRenderSegment,
}: Props) {
  const { project, segments, job, source_url } = detail;
  const videoRef = useRef<HTMLVideoElement>(null);
  const [mode, setMode] = useState(status?.performance_mode ?? "balanced");
  const [language, setLanguage] = useState("auto");
  const [maxSegments, setMaxSegments] = useState(10);
  const [useLlm, setUseLlm] = useState(true);
  const [nvenc, setNvenc] = useState(Boolean(status?.ffmpeg.nvenc));
  const [frameMode, setFrameMode] = useState(status?.frame_mode ?? "fit");
  const [reanalyze, setReanalyze] = useState(false);

  useEffect(() => {
    if (status?.frame_mode) setFrameMode(status.frame_mode);
  }, [status?.frame_mode]);

  const changeFrameMode = (value: string) => {
    setFrameMode(value);
    api.updateSettings({ frame_mode: value }).catch(() => undefined);
  };

  const jobActive = job?.status === "running" || job?.status === "queued";
  const selectedCount = segments.filter((s) => s.selected).length;
  const outputs = useMemo(() => segments.filter((s) => s.output_url), [segments]);

  const previewSegment = (segment: Segment) => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = Math.max(0, segment.start - 0.2);
    video.play().catch(() => undefined);
  };

  const start = () => {
    onProcess({
      mode,
      language,
      max_segments: maxSegments,
      use_llm: useLlm,
      nvenc,
      frame_mode: frameMode,
      resume: !reanalyze,
      reanalyze,
    });
  };

  const toggleAll = (value: boolean) => {
    segments.forEach((segment) => {
      if (Boolean(segment.selected) !== value) {
        onSegmentUpdate(segment.id, { selected: value });
      }
    });
  };

  return (
    <div className="panel-stack">
      <section className="card project-head">
        <div>
          <div className="project-title-row">
            <h2>{project.name}</h2>
            <span className={`badge ${project.status}`}>
              {STATUS_LABELS[project.status] ?? project.status}
            </span>
          </div>
          <div className="project-meta-row">
            <span>{project.duration ? formatTime(project.duration) : "—"}</span>
            <span>{project.width && project.height ? `${project.width}×${project.height}` : "—"}</span>
            <span>{project.fps ? `${project.fps.toFixed(1)} fps` : ""}</span>
            <span>{project.has_audio ? "аудио есть" : "без аудио"}</span>
            {project.language && <span>язык: {project.language}</span>}
          </div>
        </div>
        <button className="btn danger ghost" onClick={onDelete} disabled={jobActive}>
          Удалить проект
        </button>
      </section>

      <div className="project-grid">
        <section className="card video-card">
          <video
            ref={videoRef}
            key={source_url}
            src={source_url}
            controls
            preload="metadata"
            poster={`/media/${project.id}/thumb.jpg`}
          />
        </section>

        <section className="card controls-card">
          <h3>Обработка</h3>
          {project.error && <div className="banner error">{project.error}</div>}
          <div className="control-grid">
            <label>
              Режим
              <ModeSelect value={mode} status={status} onChange={setMode} />
            </label>
            <label>
              Язык речи
              <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                <option value="auto">Авто</option>
                <option value="ru">Русский</option>
                <option value="en">Английский</option>
                <option value="uk">Украинский</option>
                <option value="kk">Казахский</option>
              </select>
            </label>
            <label>
              Максимум роликов
              <input
                type="number"
                min={1}
                max={30}
                value={maxSegments}
                onChange={(e) => setMaxSegments(Number(e.target.value))}
              />
            </label>
            <label>
              Кадрирование
              <select value={frameMode} onChange={(e) => changeFrameMode(e.target.value)}>
                <option value="fit">Вписать весь экран (размытый фон)</option>
                <option value="crop">Умное по лицам</option>
              </select>
            </label>
          </div>
          <div className="toggle-list">
            <label className="checkbox-label">
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
              Использовать Ollama для анализа
            </label>
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={nvenc}
                disabled={!status?.ffmpeg.nvenc}
                onChange={(e) => setNvenc(e.target.checked)}
              />
              NVENC (аппаратный рендер)
            </label>
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={reanalyze}
                onChange={(e) => setReanalyze(e.target.checked)}
              />
              Начать анализ заново
            </label>
          </div>
          <div className="button-row wide">
            <button className="btn primary grow" onClick={start} disabled={jobActive || busy}>
              {segments.length ? "Продолжить / обработать" : "Запустить обработку"}
            </button>
            {jobActive && (
              <button className="btn danger" onClick={onCancel}>
                Остановить
              </button>
            )}
          </div>
          <p className="muted small">
            Уже готовые файлы и транскрипция переиспользуются при повторном запуске.
          </p>

          {job && (
            <div className={`job-box ${job.status}`}>
              <div className="job-row">
                <span>{STAGE_LABELS[job.stage] ?? (job.stage || "Задача")}</span>
                <span>{Math.round(job.progress * 100)}%</span>
              </div>
              <div className="progress">
                <div style={{ width: `${Math.max(2, job.progress * 100)}%` }} />
              </div>
              <div className="job-message">
                {job.status === "failed" ? job.error : job.message}
              </div>
            </div>
          )}
        </section>
      </div>

      <section className="card">
        <div className="section-head">
          <h3>
            Фрагменты <span className="muted">({segments.length})</span>
          </h3>
          <div className="button-row">
            <span className="muted small">выбрано: {selectedCount}</span>
            <button className="btn tiny ghost" onClick={() => toggleAll(true)}>
              Все
            </button>
            <button className="btn tiny ghost" onClick={() => toggleAll(false)}>
              Ни одного
            </button>
          </div>
        </div>
        {segments.length === 0 ? (
          <p className="muted">
            Фрагменты появятся после транскрибации и анализа. Нажмите «Запустить обработку».
          </p>
        ) : (
          <div className="segments">
            {segments.map((segment) => (
              <SegmentCard
                key={segment.id}
                segment={segment}
                jobActive={jobActive}
                onUpdate={onSegmentUpdate}
                onRender={onRenderSegment}
                onPreview={previewSegment}
              />
            ))}
          </div>
        )}
      </section>

      {outputs.length > 0 && (
        <section className="card">
          <div className="section-head">
            <h3>Готовые вертикальные ролики</h3>
            <span className="muted small">{outputs.length}</span>
          </div>
          <div className="outputs">
            {outputs.map((segment) => (
              <div key={segment.id} className="output-card">
                <video src={segment.output_url} controls preload="metadata" />
                <div className="output-meta">
                  <span className="output-title">{segment.title}</span>
                  <div className="button-row">
                    <a
                      className="btn tiny ghost"
                      href={segment.output_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Открыть
                    </a>
                    <a
                      className="btn tiny primary"
                      href={segment.output_url}
                      download={segment.output_url?.split("/").pop()}
                    >
                      Скачать
                    </a>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
