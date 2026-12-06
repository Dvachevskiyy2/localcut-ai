import { useEffect, useMemo, useState } from "react";
import { api, formatTime } from "../lib/api";
import type { Transcript } from "../lib/types";

interface Props {
  projectId: string;
  disabled: boolean;
  onSeek: (time: number) => void;
  onSaved: () => Promise<void>;
  onDirty: (dirty: boolean) => void;
}

export default function TranscriptEditor({ projectId, disabled, onSeek, onSaved, onDirty }: Props) {
  const [data, setData] = useState<Transcript | null>(null);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const load = async () => {
    try { setData(await api.transcript(projectId)); setDrafts({}); setError(""); }
    catch (e) { setError((e as Error).message); }
  };
  useEffect(() => { if (!disabled && !Object.keys(drafts).length) void load(); }, [projectId, disabled]);
  useEffect(() => { onDirty(Object.keys(drafts).length > 0 || saving); }, [drafts, saving, onDirty]);
  useEffect(() => {
    if (!Object.keys(drafts).length) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [drafts]);
  const lines = useMemo(() => (data?.segments ?? []).map((line, index) => ({ ...line, index }))
    .filter(line => (drafts[line.index] ?? line.text).toLowerCase().includes(query.toLowerCase())), [data, drafts, query]);
  const save = async () => {
    if (!data) return;
    setSaving(true); setError("");
    try {
      const updated = await api.saveTranscript(projectId, data.revision,
        Object.entries(drafts).map(([index, text]) => ({ index: Number(index), text })));
      setData(updated); setDrafts({}); await onSaved();
    } catch (e) { setError((e as Error).message); }
    finally { setSaving(false); }
  };
  return <section className="card transcript-editor">
    <div className="section-head"><div><h3>Текст и субтитры</h3><p className="muted small">Исправьте имена и ошибки распознавания. При изменении числа слов тайминги внутри фразы распределяются заново.</p></div>
      <button className="btn primary" disabled={disabled || saving || !Object.keys(drafts).length} onClick={save}>
        {saving ? "Сохранение…" : `Сохранить${Object.keys(drafts).length ? ` · ${Object.keys(drafts).length}` : ""}`}
      </button></div>
    <div className="studio-toolbar"><input aria-label="Поиск по транскрипции" placeholder="Поиск по транскрипции…" value={query} onChange={e => setQuery(e.target.value)} />
      <button className="btn ghost" disabled={saving || disabled} onClick={() => {
        if (!Object.keys(drafts).length || window.confirm("Сбросить несохранённые правки?")) void load();
      }}>Обновить текст</button></div>
    {error && <div className="banner error" role="alert">{error}</div>}
    {!data && !error && <p className="muted">Загрузка текста…</p>}
    {data && !data.segments.length && <div className="studio-empty">Транскрипция появится после анализа видео.</div>}
    <div className="transcript-lines">{lines.map(line => <div className={`transcript-line ${drafts[line.index] !== undefined ? "edited" : ""}`} key={line.index}>
      <button className="timecode" title="Перейти к фразе" onClick={() => onSeek(line.start)}>{formatTime(line.start)}</button>
      <textarea aria-label={`Фраза ${line.index + 1}`} rows={2} disabled={disabled || saving} value={drafts[line.index] ?? line.text}
        onChange={e => setDrafts(prev => {
          const next = { ...prev }; if (e.target.value === line.text) delete next[line.index]; else next[line.index] = e.target.value; return next;
        })} />
    </div>)}</div>
    {!!Object.keys(drafts).length && <p className="caption-warning">Есть несохранённые правки. Сохраните их перед переходом к экспорту.</p>}
  </section>;
}
