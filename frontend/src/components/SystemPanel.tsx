import { useEffect, useState } from "react";
import { api, formatMb } from "../lib/api";
import type { Job, SystemStatus } from "../lib/types";

interface Props {
  status: SystemStatus | null;
  modelJob: Job | null;
  onDownloadWhisper: (model: string) => void;
  onPullOllama: (model: string) => void;
  notify: (text: string, error?: boolean) => void;
}

const DEP_LABELS: Record<string, string> = {
  faster_whisper: "Faster-Whisper",
  cv2: "OpenCV",
  mediapipe: "MediaPipe (опционально)",
  numpy: "NumPy",
  psutil: "psutil",
  httpx: "HTTP-клиент",
};

const MODE_LABELS: Record<string, string> = {
  fast: "Быстрый",
  balanced: "Сбалансированный",
  economy: "Экономный",
};

export default function SystemPanel({
  status,
  modelJob,
  onDownloadWhisper,
  onPullOllama,
  notify,
}: Props) {
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api.getSettings().then(setSettings).catch(() => undefined);
  }, []);

  const saveSettings = async (patch: Record<string, string>) => {
    const next = { ...settings, ...patch };
    setSettings(next);
    setSaving(true);
    try {
      setSettings(await api.updateSettings(patch));
      notify("Настройки сохранены");
    } catch (err) {
      notify((err as Error).message, true);
    } finally {
      setSaving(false);
    }
  };

  const whisperCached = status?.whisper_models_cached ?? [];
  const ollamaModels = status?.ollama.models ?? [];
  const modelBusy = modelJob && (modelJob.status === "running" || modelJob.status === "queued");

  return (
    <div className="panel-stack">
      <section className="card hero-card">
        <div>
          <h2>Локальный AI-видеоредактор</h2>
          <p>
            Загрузите длинное видео: приложение распознает речь, найдёт лучшие моменты,
            нарежет вертикальные ролики 9:16 с динамическими субтитрами. Всё считается
            на этом компьютере — видео никуда не отправляется.
          </p>
        </div>
        <ol className="steps">
          <li>Загрузите видео слева</li>
          <li>Запустите обработку в проекте</li>
          <li>Проверьте фрагменты и скачайте ролики</li>
        </ol>
      </section>

      <section className="card">
        <h3>Оборудование</h3>
        <div className="grid-4">
          <div className="stat">
            <span className="stat-label">Процессор</span>
            <strong>{status?.cpu.name || "—"}</strong>
            <span className="muted">{status?.cpu.cores ?? "—"} потоков</span>
          </div>
          <div className="stat">
            <span className="stat-label">Оперативная память</span>
            <strong>{status ? `${(status.memory.total_mb / 1024).toFixed(1)} ГБ` : "—"}</strong>
            <span className="muted">
              свободно {status ? (status.memory.available_mb / 1024).toFixed(1) : "—"} ГБ
            </span>
          </div>
          <div className="stat">
            <span className="stat-label">Видеокарта</span>
            <strong>{status?.gpu.available ? status.gpu.name : "Не найдена"}</strong>
            <span className="muted">
              {status?.gpu.available
                ? `VRAM ${formatMb(status.gpu.vram_total_mb)}, свободно ${formatMb(status.gpu.vram_free_mb)}`
                : "будет использован CPU"}
            </span>
          </div>
          <div className="stat">
            <span className="stat-label">Диск</span>
            <strong>{status ? `${status.disk.free_gb} ГБ свободно` : "—"}</strong>
            <span className="muted">данные хранятся локально</span>
          </div>
        </div>
      </section>

      <div className="grid-2">
        <section className="card">
          <h3>Зависимости и ускорение</h3>
          <ul className="check-list">
            <li>
              <span className={status?.ffmpeg.available ? "dot ok" : "dot bad"} />
              FFmpeg {status?.ffmpeg.available ? "готов" : "не найден"}
            </li>
            <li>
              <span className={status?.ffmpeg.nvenc ? "dot ok" : "dot warn"} />
              NVENC {status?.ffmpeg.nvenc ? "доступен" : "недоступен"}
            </li>
            <li>
              <span className={status?.ffmpeg.subtitles_filter ? "dot ok" : "dot warn"} />
              Прожигание субтитров (libass)
            </li>
            <li>
              <span className={status?.cuda ? "dot ok" : "dot warn"} />
              CUDA {status?.cuda ? "доступна" : "нет — будет CPU"}
            </li>
            {Object.entries(status?.dependencies ?? {}).map(([key, value]) => (
              <li key={key}>
                <span className={value ? "dot ok" : "dot bad"} />
                {DEP_LABELS[key] ?? key} {value ? "установлен" : "нет"}
              </li>
            ))}
          </ul>
        </section>

        <section className="card">
          <h3>AI-модели</h3>
          <div className="model-row">
            <div>
              <strong>Whisper</strong>
              <div className="muted small">
                Модель по умолчанию:{" "}
                {(status ? status.modes[status.performance_mode]?.whisper_model : null) ?? "small"}
              </div>
              {whisperCached.length > 0 && (
                <div className="muted small mono">{whisperCached.join(", ")}</div>
              )}
            </div>
            <div className="button-row">
              <button
                className="btn ghost"
                disabled={!!modelBusy}
                onClick={() => onDownloadWhisper("small")}
              >
                Скачать small
              </button>
              <button
                className="btn ghost"
                disabled={!!modelBusy}
                onClick={() => onDownloadWhisper("medium")}
              >
                Скачать medium
              </button>
            </div>
          </div>
          <div className="model-row">
            <div>
              <strong>Ollama</strong>
              <div className="muted small">
                {status?.ollama.available
                  ? `Запущена. Модели: ${ollamaModels.length ? ollamaModels.join(", ") : "нет"}`
                  : "Не запущена. Без неё используется быстрый эвристический отбор."}
              </div>
            </div>
            <div className="button-row">
              <button
                className="btn ghost"
                disabled={!status?.ollama.available || !!modelBusy}
                onClick={() => onPullOllama("qwen2.5:3b")}
              >
                Скачать qwen2.5:3b
              </button>
            </div>
          </div>
          <p className="muted small">
            Модели скачиваются один раз и работают офлайн. Скачивание требует интернета.
          </p>
        </section>
      </div>

      <section className="card">
        <h3>Настройки</h3>
        <div className="settings-grid">
          <label>
            Режим производительности
            <select
              value={settings.performance_mode ?? "balanced"}
              onChange={(e) => saveSettings({ performance_mode: e.target.value })}
            >
              {Object.entries(MODE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                  {status?.recommended_mode === value ? " (рекомендуется)" : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            Язык речи
            <select
              value={settings.whisper_language ?? "auto"}
              onChange={(e) => saveSettings({ whisper_language: e.target.value })}
            >
              <option value="auto">Определять автоматически</option>
              <option value="ru">Русский</option>
              <option value="en">Английский</option>
              <option value="uk">Украинский</option>
              <option value="kk">Казахский</option>
            </select>
          </label>
          <label>
            Ollama URL
            <input
              value={settings.ollama_url ?? "http://127.0.0.1:11434"}
              onChange={(e) => setSettings({ ...settings, ollama_url: e.target.value })}
              onBlur={(e) => saveSettings({ ollama_url: e.target.value })}
            />
          </label>
          <label>
            Кадрирование
            <select
              value={settings.frame_mode ?? "fit"}
              onChange={(e) => saveSettings({ frame_mode: e.target.value })}
            >
              <option value="fit">Вписать весь экран (размытый фон)</option>
              <option value="crop">Умное по лицам</option>
            </select>
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={(settings.keep_intermediate ?? "1") === "1"}
              onChange={(e) =>
                saveSettings({ keep_intermediate: e.target.checked ? "1" : "0" })
              }
            />
            Хранить промежуточные файлы (аудио, транскрипция)
          </label>
        </div>
        {saving && <div className="muted small">Сохранение...</div>}
      </section>
    </div>
  );
}
