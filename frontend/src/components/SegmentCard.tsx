import { useEffect, useState } from "react";
import { formatTime } from "../lib/api";
import type { Segment, SegmentPatch } from "../lib/types";

interface Props {
  segment: Segment;
  jobActive: boolean;
  onUpdate: (id: string, values: SegmentPatch) => void;
  onRender: (id: string) => void;
  onPreview: (segment: Segment) => void;
}

const STATUS_LABELS: Record<string, string> = {
  pending: "Ожидает",
  rendering: "Рендер...",
  done: "Готов",
  skipped: "Пропущен",
};

export default function SegmentCard({
  segment,
  jobActive,
  onUpdate,
  onRender,
  onPreview,
}: Props) {
  const [start, setStart] = useState(segment.start.toFixed(1));
  const [end, setEnd] = useState(segment.end.toFixed(1));
  const [title, setTitle] = useState(segment.title);

  useEffect(() => {
    setStart(segment.start.toFixed(1));
    setEnd(segment.end.toFixed(1));
    setTitle(segment.title);
  }, [segment.start, segment.end, segment.title]);

  const commitTimes = () => {
    const s = Number(start);
    const e = Number(end);
    if (!Number.isFinite(s) || !Number.isFinite(e) || e - s < 1) return;
    if (Math.abs(s - segment.start) > 0.05 || Math.abs(e - segment.end) > 0.05) {
      onUpdate(segment.id, { start: s, end: e });
    }
  };

  const duration = segment.end - segment.start;
  const fileName = segment.output_url?.split("/").pop();

  return (
    <div className={`segment-card ${segment.selected ? "" : "disabled"}`}>
      <div className="segment-head">
        <label className="segment-check">
          <input
            type="checkbox"
            checked={Boolean(segment.selected)}
            onChange={(e) => onUpdate(segment.id, { selected: e.target.checked })}
          />
          <span className={`segment-index ${segment.status}`}>#{segment.idx + 1}</span>
        </label>
        <input
          className="segment-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => {
            if (title !== segment.title) onUpdate(segment.id, { title });
          }}
        />
        <span className="segment-score">★ {segment.score.toFixed(1)}</span>
      </div>

      <div className="segment-toolbar">
        <div className="time-fields">
          <button className="btn tiny ghost" onClick={() => onPreview(segment)} title="Показать в плеере">
            ▶
          </button>
          <label>
            Начало
            <input
              type="number"
              step="0.1"
              min="0"
              value={start}
              onChange={(e) => setStart(e.target.value)}
              onBlur={commitTimes}
              onKeyDown={(e) => e.key === "Enter" && commitTimes()}
            />
          </label>
          <label>
            Конец
            <input
              type="number"
              step="0.1"
              min="0"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
              onBlur={commitTimes}
              onKeyDown={(e) => e.key === "Enter" && commitTimes()}
            />
          </label>
          <span className="muted small">
            {formatTime(segment.start)} → {formatTime(segment.end)} · {duration.toFixed(1)} с
          </span>
        </div>
        <span className={`badge ${segment.status}`}>
          {STATUS_LABELS[segment.status] ?? segment.status}
        </span>
      </div>

      {segment.reason && <p className="segment-reason">{segment.reason}</p>}

      <div className="segment-footer">
        <span className="muted small">
          Кадр по лицу: {Math.round(segment.face_x * 100)}%
        </span>
        <div className="button-row">
          {segment.output_url && (
            <>
              <a className="btn tiny ghost" href={segment.output_url} target="_blank" rel="noreferrer">
                Открыть
              </a>
              <a className="btn tiny" href={segment.output_url} download={fileName}>
                Скачать
              </a>
            </>
          )}
          <button
            className="btn tiny ghost"
            disabled={jobActive || !segment.selected}
            onClick={() => onRender(segment.id)}
          >
            {segment.output_url ? "Перерендерить" : "Сделать ролик"}
          </button>
        </div>
      </div>
    </div>
  );
}
