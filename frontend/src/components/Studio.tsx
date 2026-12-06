import { useEffect, useMemo, useRef, useState } from "react";
import { api, formatTime } from "../lib/api";
import type { ProcessOptions, ProjectDetail, Segment, SegmentPatch, SystemStatus } from "../lib/types";
import SegmentCard from "./SegmentCard";
import TranscriptEditor from "./TranscriptEditor";

interface Props {
  detail: ProjectDetail;
  status: SystemStatus | null;
  busy: boolean;
  onProcess: (options: ProcessOptions) => void;
  onCancel: () => void;
  onDelete: () => void;
  onSegmentUpdate: (id: string, values: SegmentPatch) => Promise<void>;
  onRenderSegment: (id: string, options?: ProcessOptions) => void;
  onRefresh: () => Promise<void>;
  onDirty: (dirty: boolean) => void;
}

const labels: Record<string, string> = {
  created: "Новое видео", processing: "В работе", review: "На проверке", done: "Готово",
  paused: "Приостановлено", error: "Требует внимания",
};
const stageLabels: Record<string, string> = {
  prepare: "Подготовка", audio: "Аудиодорожка", transcribe: "Распознавание речи",
  analyze: "Поиск моментов", render: "Экспорт роликов", done: "Готово", cancelled: "Остановлено", failed: "Ошибка",
};

export default function Studio({ detail, status, busy, onProcess, onCancel, onDelete, onSegmentUpdate, onRenderSegment, onRefresh, onDirty }: Props) {
  const { project, segments, job, source_url } = detail;
  const saved = detail.options ?? {};
  const videoRef = useRef<HTMLVideoElement>(null);
  const previewEnd = useRef<number | null>(null);
  const [tab, setTab] = useState<"clips" | "transcript" | "exports">("clips");
  const [transcriptOpened, setTranscriptOpened] = useState(false);
  const [mode, setMode] = useState(saved.mode ?? status?.performance_mode ?? "balanced");
  const [language, setLanguage] = useState(saved.language ?? "auto");
  const [maxSegments, setMaxSegments] = useState(saved.max_segments ?? 10);
  const [useLlm, setUseLlm] = useState(saved.use_llm ?? true);
  const [nvenc, setNvenc] = useState(saved.nvenc ?? Boolean(status?.gpu.available && status?.ffmpeg.nvenc));
  const [frameMode, setFrameMode] = useState(saved.frame_mode ?? status?.frame_mode ?? "fit");
  const [style, setStyle] = useState<"karaoke" | "minimal" | "none">(saved.subtitle_style ?? "karaoke");
  const [quality, setQuality] = useState<"high" | "balanced" | "fast">(saved.quality ?? "balanced");
  const [goal, setGoal] = useState<"general" | "tips" | "stories" | "opinions">(saved.analysis_goal ?? "general");
  const [length, setLength] = useState(saved.max_duration === 35 ? "short" : saved.max_duration === 90 ? "long" : "standard");
  const [retranscribe, setRetranscribe] = useState(false);
  const [sort, setSort] = useState("score");
  const [filter, setFilter] = useState("");
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [editing, setEditing] = useState(false);
  const [dirtyTranscript, setDirtyTranscript] = useState(false);
  useEffect(() => { onDirty(dirtyTranscript); }, [dirtyTranscript, onDirty]);
  const [error, setError] = useState("");
  const jobActive = job?.status === "running" || job?.status === "queued";
  const locked = Boolean(jobActive || busy || editing || dirtyTranscript);
  const selected = segments.filter(s => s.selected);
  const outputs = segments.filter(s => s.output_url);
  const selectedOutputs = outputs.filter(s => s.selected);
  const totalTime = selected.reduce((total, s) => total + s.end - s.start, 0);
  const duration = project.duration ?? 0;
  const options = (action: "analyze" | "render", reanalyze = false): ProcessOptions => ({
    action, mode, language, max_segments: maxSegments, use_llm: useLlm, nvenc,
    frame_mode: frameMode, subtitle_style: style, quality, resume: true, reanalyze,
    retranscribe: action === "analyze" && retranscribe, analysis_goal: goal,
    min_duration: length === "short" ? 10 : length === "long" ? 45 : 20,
    max_duration: length === "short" ? 35 : length === "long" ? 90 : 60,
  });
  const visible = useMemo(() => segments.filter(s => (!selectedOnly || s.selected) &&
    `${s.title} ${s.reason}`.toLowerCase().includes(filter.toLowerCase()))
    .sort((a, b) => sort === "score" ? b.score - a.score : sort === "duration" ? (b.end - b.start) - (a.end - a.start) : a.start - b.start),
    [segments, selectedOnly, filter, sort]);
  const seek = (time: number, end?: number) => {
    const video = videoRef.current;
    if (!video) return;
    previewEnd.current = end ?? null;
    video.currentTime = time;
    setCurrentTime(time);
    void video.play().catch(() => undefined);
  };
  const toggleAll = async (value: boolean) => {
    setEditing(true);
    try { await Promise.all(segments.filter(s => Boolean(s.selected) !== value).map(s => onSegmentUpdate(s.id, { selected: value }))); }
    finally { setEditing(false); }
  };
  const addClip = async () => {
    setEditing(true); setError("");
    try {
      await api.createSegment(project.id, Math.max(0, Math.min(currentTime, duration - 1)), Math.min(duration, currentTime + 30));
      await onRefresh();
    } catch (e) { setError((e as Error).message); }
    finally { setEditing(false); }
  };
  return <div className="panel-stack studio">
    <section className="studio-heading">
      <div><div className="eyebrow">РАБОЧАЯ СТУДИЯ</div><h2>{project.name}</h2>
        <div className="project-meta-row"><span className={`badge ${project.status}`}>{labels[project.status] ?? project.status}</span>
          <span>{formatTime(duration)}</span><span>{project.width} × {project.height}</span>
          {project.language && <span>{project.language.toUpperCase()}</span>}<span>Обработка на вашем компьютере</span></div>
      </div>
      <button className="btn danger ghost" disabled={locked} onClick={onDelete}>Удалить проект</button>
    </section>

    <div className="workflow" aria-label="Этапы работы">
      {[{ n: "01", name: "Исходник", note: "Видео загружено", done: true },
        { n: "02", name: "Моменты", note: segments.length ? `${segments.length} кандидатов` : "Анализ речи и смысла", done: !!segments.length },
        { n: "03", name: "Редактура", note: `${selected.length} выбрано · ${formatTime(totalTime)}`, done: !!selected.length },
        { n: "04", name: "Экспорт", note: `${outputs.length} готовых роликов`, done: !!outputs.length }].map(step =>
          <div className={`workflow-step ${step.done ? "complete" : ""}`} key={step.n}><span className="step-number">{step.n}</span>
            <div><strong>{step.name}</strong><span>{step.note}</span></div></div>)}
    </div>

    <div className="studio-grid">
      <section className="card source-panel">
        <div className="section-head"><h3>Исходное видео</h3><span className="muted small">{formatTime(currentTime)} / {formatTime(duration)}</span></div>
        <video ref={videoRef} key={source_url} src={source_url} controls preload="metadata" poster={`/media/${project.id}/thumb.jpg`}
          onSeeking={() => { if (previewEnd.current !== null && videoRef.current && videoRef.current.currentTime > previewEnd.current) previewEnd.current = null; }}
          onTimeUpdate={() => {
            const video = videoRef.current;
            if (!video) return;
            setCurrentTime(video.currentTime);
            if (previewEnd.current !== null && video.currentTime >= previewEnd.current) { video.pause(); previewEnd.current = null; }
          }} />
        <div className="clip-timeline" aria-label="Фрагменты на видео">
          {duration > 0 && segments.map(segment => <button key={segment.id} title={`${segment.title} · ${formatTime(segment.start)}`}
            aria-label={`Просмотреть ${segment.title}`} className={segment.selected ? "selected" : ""}
            style={{ left: `${100 * segment.start / duration}%`, width: `${Math.max(0.5, 100 * (segment.end - segment.start) / duration)}%` }}
            onClick={() => seek(segment.start, segment.end)} />)}
          {duration > 0 && <span className="timeline-playhead" style={{ left: `${100 * currentTime / duration}%` }} />}
        </div>
        <div className="source-footer"><span className="muted small">Нажмите на фрагмент на шкале для предпросмотра</span>
          <button className="btn tiny ghost" disabled={locked || duration < 1} onClick={addClip}>+ Фрагмент от курсора</button></div>
      </section>

      <section className="card studio-controls">
        <div className="eyebrow">НАСТРОЙКИ ВЫПУСКА</div><h3>От записи к готовым роликам</h3>
        <fieldset disabled={Boolean(jobActive || busy || editing)}><div className="control-grid">
          <label>Производительность<select value={mode} onChange={e => setMode(e.target.value)}>
            <option value="fast">Быстрый</option><option value="balanced">Сбалансированный</option><option value="economy">Экономный · CPU</option></select></label>
          <label>Язык<select value={language} onChange={e => setLanguage(e.target.value)}>
            <option value="auto">Определить автоматически</option><option value="ru">Русский</option><option value="en">Английский</option><option value="uk">Украинский</option><option value="kk">Казахский</option></select></label>
          <label>Кандидатов<input type="number" min={1} max={30} value={maxSegments} onChange={e => setMaxSegments(Math.max(1, Math.min(30, Number(e.target.value) || 1)))} /></label>
          <label>Длительность<select value={length} onChange={e => setLength(e.target.value)}><option value="short">10–35 секунд</option><option value="standard">20–60 секунд</option><option value="long">45–90 секунд</option></select></label>
          <label>Что искать<select value={goal} onChange={e => setGoal(e.target.value as typeof goal)}><option value="general">Самостоятельные мысли</option><option value="tips">Практические советы</option><option value="stories">Истории</option><option value="opinions">Яркие мнения</option></select></label>
          <label>Кадрирование<select value={frameMode} onChange={e => setFrameMode(e.target.value)}>
            <option value="fit">Весь кадр + размытый фон</option><option value="crop">Вертикальный кроп по лицам</option></select></label>
          <label>Субтитры<select value={style} onChange={e => setStyle(e.target.value as typeof style)}>
            <option value="karaoke">Караоке · подсветка слов</option><option value="minimal">Минимализм · белый текст</option><option value="none">Без субтитров</option></select></label>
          <label>Качество<select value={quality} onChange={e => setQuality(e.target.value as typeof quality)}>
            <option value="balanced">Сбалансированное</option><option value="high">Высокое</option><option value="fast">Быстрый экспорт</option></select></label>
        </div>
        <div className="studio-toggles"><label className="checkbox-label"><input type="checkbox" checked={useLlm} onChange={e => setUseLlm(e.target.checked)} />Анализ через Ollama</label>
          <label className="checkbox-label"><input type="checkbox" checked={nvenc} disabled={!status?.gpu.available || !status?.ffmpeg.nvenc} onChange={e => setNvenc(e.target.checked)} />Рендер NVIDIA</label></div></fieldset>
        {detail.has_transcript && <label className="checkbox-label small"><input type="checkbox" checked={retranscribe} disabled={locked} onChange={e => setRetranscribe(e.target.checked)} />Перераспознать речь при новом поиске</label>}
        <div className="studio-actions"><button className="btn ghost" disabled={locked} onClick={() => {
          if (!segments.length || window.confirm(retranscribe ? "Перераспознать речь и найти моменты заново? Правки текста и текущие фрагменты будут заменены." : "Найти моменты заново? Текущий список фрагментов будет заменён. Текст транскрипции сохранится.")) onProcess(options("analyze", !!segments.length));
        }}>{segments.length ? "Найти заново" : "Найти моменты"}</button>
          <button className="btn primary" disabled={locked || !selected.length || !detail.has_transcript} onClick={() => onProcess(options("render"))}>Экспортировать · {selected.length}</button></div>
        <p className="muted small">Сначала найдите и проверьте моменты. Экспортируются только выбранные фрагменты.</p>
      </section>
    </div>

    {(project.error || error) && <div className="banner error" role="alert">{error || project.error}</div>}
    {job && <div className={`studio-job ${job.status}`} role="status"><div className="job-row"><strong>{stageLabels[job.stage] ?? "Задача"}</strong>
      <span>{Math.round(job.progress * 100)}% {jobActive && <button className="btn tiny danger ghost" onClick={onCancel} disabled={Boolean(job.cancel_requested)}>{job.cancel_requested ? "Останавливаем…" : "Остановить"}</button>}</span></div>
      <div className="progress"><div style={{ width: `${Math.max(1, job.progress * 100)}%` }} /></div><p className="muted small">{job.error || job.message}</p></div>}

    <nav className="studio-tabs" aria-label="Материалы проекта">
      <button className={tab === "clips" ? "active" : ""} onClick={() => setTab("clips")}>Моменты <span>{segments.length}</span></button>
      <button className={tab === "transcript" ? "active" : ""} onClick={() => { setTab("transcript"); setTranscriptOpened(true); }}>Текст и субтитры {dirtyTranscript && "●"}</button>
      <button className={tab === "exports" ? "active" : ""} onClick={() => setTab("exports")}>Готовые ролики <span>{outputs.length}</span></button>
    </nav>
    {dirtyTranscript && tab !== "transcript" && <div className="banner warn">Сохраните правки во вкладке «Текст и субтитры» перед запуском обработки.</div>}

    {tab === "clips" && <section className="card">
      <div className="section-head"><div><h3>Найдите истории, которые стоит рассказать</h3><p className="muted small">Оценка помогает сравнивать кандидатов и не является прогнозом просмотров.</p></div>
        <div className="button-row"><button className="btn tiny ghost" disabled={locked} onClick={() => toggleAll(true)}>Выбрать все</button><button className="btn tiny ghost" disabled={locked} onClick={() => toggleAll(false)}>Снять выбор</button></div></div>
      {!!segments.length && <div className="studio-toolbar"><input aria-label="Поиск моментов" placeholder="Поиск по названию и описанию…" value={filter} onChange={e => setFilter(e.target.value)} />
        <select aria-label="Сортировка моментов" value={sort} onChange={e => setSort(e.target.value)}><option value="score">По оценке</option><option value="time">По времени</option><option value="duration">По длительности</option></select>
        <label className="checkbox-label"><input type="checkbox" checked={selectedOnly} onChange={e => setSelectedOnly(e.target.checked)} />Выбранные</label></div>}
      {!visible.length ? <div className="studio-empty"><span className="empty-glyph">✦</span><h3>{segments.length ? "Нет совпадений" : "Лучшие моменты ещё впереди"}</h3>
        <p>{segments.length ? "Измените поиск или фильтр." : "Нажмите «Найти моменты»: программа распознает речь и предложит фрагменты из всего видео."}</p></div> :
        <div className="segments">{visible.map(segment => <SegmentCard key={segment.id} segment={segment} jobActive={Boolean(jobActive || busy || editing)}
          onUpdate={async (id, patch) => { setEditing(true); try { await onSegmentUpdate(id, patch); } finally { setEditing(false); } }}
          onRender={id => { if (!locked) onRenderSegment(id, options("render")); }} onPreview={(seg: Segment) => seek(seg.start, seg.end)} />)}</div>}
    </section>}
    {transcriptOpened && <div hidden={tab !== "transcript"}><TranscriptEditor projectId={project.id} disabled={Boolean(jobActive)} onSeek={seek} onSaved={onRefresh} onDirty={setDirtyTranscript} /></div>}
    {tab === "exports" && <section className="card"><div className="section-head"><div><h3>Готово к публикации</h3><p className="muted small">MP4 · 1080 × 1920 · отдельные субтитры SRT</p></div>
      {!!selectedOutputs.length && !jobActive && <a className="btn primary" href={`/api/projects/${project.id}/export`}>Скачать ZIP · {selectedOutputs.length}</a>}</div>
      {!outputs.length ? <div className="studio-empty"><h3>Здесь появятся готовые ролики</h3><p>Проверьте выбранные моменты и нажмите «Экспортировать».</p></div> :
        <div className="outputs">{outputs.map(segment => <article className="output-card" key={segment.id}>
          <video src={segment.output_url} controls preload="metadata" /><div className="output-meta"><strong>{segment.title}</strong>
            <span className="muted small">{formatTime(segment.start)} — {formatTime(segment.end)}</span><div className="button-row">
              <a className="btn tiny primary" href={segment.output_url} download={`clip-${segment.idx + 1}.mp4`}>Скачать MP4</a>
              {segment.subtitle_url && <a className="btn tiny ghost" href={segment.subtitle_url} download={`clip-${segment.idx + 1}.srt`}>SRT</a>}</div></div></article>)}</div>}
    </section>}
  </div>;
}
