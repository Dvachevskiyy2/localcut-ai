import { formatTime } from "../lib/api";
import type { Project } from "../lib/types";

interface Props {
  projects: Project[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const STATUS_LABELS: Record<string, string> = {
  created: "Новый",
  processing: "Обработка",
  review: "На проверке",
  done: "Готово",
  paused: "Пауза",
  error: "Ошибка",
};

export default function ProjectList({ projects, selectedId, onSelect }: Props) {
  if (!projects.length) {
    return <div className="empty-side">Загрузите первое видео, чтобы начать</div>;
  }
  return (
    <div className="project-list">
      <div className="sidebar-title">Проекты</div>
      {projects.map((project) => {
        const job = project.job;
        const running = job?.status === "running" || job?.status === "queued";
        return (
          <button
            key={project.id}
            className={`project-item ${selectedId === project.id ? "active" : ""}`}
            onClick={() => onSelect(project.id)}
          >
            <div className="project-item-top">
              <span className="project-name">{project.name}</span>
              <span className={`badge ${project.status}`}>
                {STATUS_LABELS[project.status] ?? project.status}
              </span>
            </div>
            <div className="project-meta">
              <span>{project.duration ? formatTime(project.duration) : "—"}</span>
              <span>{project.width && project.height ? `${project.width}×${project.height}` : ""}</span>
              {typeof project.segments_total === "number" && project.segments_total > 0 && (
                <span>
                  {project.segments_done}/{project.segments_total} роликов
                </span>
              )}
            </div>
            {running && (
              <div className="project-progress">
                <div style={{ width: `${Math.round((job?.progress ?? 0) * 100)}%` }} />
              </div>
            )}
          </button>
        );
      })}
    </div>
  );
}
