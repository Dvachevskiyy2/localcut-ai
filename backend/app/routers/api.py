from __future__ import annotations

import json
import hashlib
import tempfile
import zipfile
from contextlib import contextmanager
import shutil
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, model_validator
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from .. import config, db
from ..services import ffmpeg_utils, jobs, pipeline, resource_manager, transcriber

router = APIRouter(prefix="/api")

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}
SETTINGS_KEYS = {
    "performance_mode", "whisper_language", "ollama_url",
    "keep_intermediate", "video_quality", "ollama_model_override", "frame_mode",
}


class ProcessRequest(BaseModel):
    action: Literal["analyze", "render", "full"] = "full"
    mode: str | None = None
    language: str | None = None
    max_segments: int | None = Field(default=None, ge=1, le=30)
    reanalyze: bool = False
    retranscribe: bool = False
    resume: bool = True
    use_llm: bool | None = None
    whisper_model: str | None = None
    ollama_model: str | None = None
    nvenc: bool | None = None
    quality: Literal["high", "balanced", "fast"] | None = None
    frame_mode: Literal["fit", "crop"] | None = None
    subtitle_style: Literal["karaoke", "minimal", "none"] | None = None
    analysis_goal: Literal["general", "tips", "stories", "opinions"] | None = None
    min_duration: int = Field(default=10, ge=5, le=120)
    max_duration: int = Field(default=60, ge=10, le=180)

    @model_validator(mode="after")
    def valid_duration_range(self):
        if self.min_duration > self.max_duration:
            raise ValueError("Минимальная длительность должна быть не больше максимальной")
        return self


class SegmentUpdate(BaseModel):
    selected: bool | None = None
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    title: str | None = None
    reason: str | None = None


class SegmentCreate(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    title: str = Field(default="Мой фрагмент", min_length=1, max_length=120)


class TranscriptLineUpdate(BaseModel):
    index: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=4000)


class TranscriptUpdate(BaseModel):
    revision: str
    lines: list[TranscriptLineUpdate] = Field(min_length=1, max_length=10000)


def _submit(job_type, project_id, payload):
    try:
        return jobs.manager.submit(job_type, project_id, payload)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@contextmanager
def _edit(project_id):
    # Share the submission lock so edits cannot race a newly submitted render.
    with jobs.manager._lock:
        if any(j["project_id"] == project_id for j in db.list_active_jobs()):
            raise HTTPException(409, "Сначала остановите обработку проекта")
        yield


def _transcript_payload(project_id):
    if not db.get_project(project_id):
        raise HTTPException(404, "Проект не найден")
    path = config.PROJECTS_DIR / project_id / "transcript.json"
    if not path.exists():
        return {"revision": "", "segments": []}
    raw = path.read_bytes()
    transcript = json.loads(raw)
    return {"revision": hashlib.sha256(raw).hexdigest(),
            "language": transcript.get("language"), "segments": transcript.get("segments", [])}


def _decorate_segment(seg):
    if seg.get("output_path") and Path(seg["output_path"]).is_file():
        path = Path(seg["output_path"])
        version = path.stat().st_mtime_ns
        seg["output_url"] = f"/media/{seg['project_id']}/outputs/{path.name}?v={version}"
        if path.with_suffix(".srt").exists():
            seg["subtitle_url"] = f"/media/{seg['project_id']}/outputs/{path.stem}.srt?v={version}"
    return seg


class WhisperDownload(BaseModel):
    model: str = "small"


class OllamaPull(BaseModel):
    model: str = "qwen2.5:3b"


def _project_payload(project_id: str) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    job = db.get_latest_job(project_id)
    if job:
        try:
            job["payload"] = json.loads(job.get("payload_json") or "{}")
        except Exception:
            job["payload"] = {}
        try:
            job["result"] = json.loads(job.get("result_json") or "null")
        except Exception:
            job["result"] = None
    segments = db.list_segments(project_id)
    segments = [_decorate_segment(seg) for seg in segments]
    return {
        "project": project,
        "segments": segments,
        "job": job,
        "source_url": f"/media/{project_id}/{Path(project['source_path']).name}",
        "options": pipeline.project_options(project),
        "has_transcript": (config.PROJECTS_DIR / project_id / "transcript.json").exists(),
    }


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": "2.0.0"}


@router.get("/system/status")
def system_status() -> dict[str, Any]:
    return resource_manager.get_system_status()


@router.get("/settings")
def get_settings() -> dict[str, str]:
    return db.get_settings()


@router.patch("/settings")
def update_settings(values: dict[str, str] = Body(...)) -> dict[str, str]:
    for key, value in values.items():
        if key not in SETTINGS_KEYS:
            continue
        db.set_setting(key, str(value))
    return db.get_settings()


@router.get("/projects")
def projects_list() -> list[dict[str, Any]]:
    projects = db.list_projects()
    for project in projects:
        job = db.get_latest_job(project["id"])
        project["job"] = job
        segments = db.list_segments(project["id"])
        project["segments_total"] = len(segments)
        project["segments_done"] = len([s for s in segments if s.get("status") == "done"])
    return projects


@router.post("/projects")
def create_project(
    file: UploadFile = File(...),
    name: str = Form(""),
) -> dict[str, Any]:
    suffix = Path(file.filename or "video.mp4").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Неподдерживаемый формат файла: {suffix or 'unknown'}")
    if not ffmpeg_utils.ffmpeg_available():
        raise HTTPException(500, "FFmpeg не найден. Запустите install.bat.")

    project_id = uuid.uuid4().hex[:12]
    pdir = pipeline.project_dir(project_id)
    target = pdir / f"source{suffix}"
    try:
        with target.open("wb") as out:
            shutil.copyfileobj(file.file, out, length=1024 * 1024)
    finally:
        file.file.close()

    info = ffmpeg_utils.probe(target)
    if not info.has_video:
        shutil.rmtree(pdir, ignore_errors=True)
        raise HTTPException(400, "Файл не содержит видеодорожки")

    project_name = (name or Path(file.filename or "Видео").stem).strip()[:120]
    project = db.create_project(
        project_name, str(target), info.duration, info.width, info.height,
        info.fps, info.has_audio, project_id=project_id,
    )
    try:
        thumb_at = min(max(1.0, (info.duration or 2) * 0.1), max(1.0, (info.duration or 2) - 0.5))
        ffmpeg_utils.make_thumbnail(target, pdir / "thumb.jpg", thumb_at)
    except Exception:
        pass
    return _project_payload(project["id"])


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict[str, Any]:
    return _project_payload(project_id)


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    with _edit(project_id):
        db.delete_project(project_id)
        shutil.rmtree(config.PROJECTS_DIR / project_id, ignore_errors=True)
    return {"deleted": project_id}


@router.post("/projects/{project_id}/process")
def process_project(project_id: str, request: ProcessRequest) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    active = db.list_active_jobs()
    if any(j["project_id"] == project_id for j in active):
        raise HTTPException(409, "Проект уже обрабатывается")
    if active:
        raise HTTPException(409, "Дождитесь завершения текущей задачи")

    payload = request.model_dump(exclude_none=True)
    mode = request.mode or db.get_settings().get("performance_mode", "balanced")
    payload["mode"] = mode
    if request.action == "render" and not transcriber.load_transcript(config.PROJECTS_DIR / project_id):
        raise HTTPException(400, "Сначала выполните анализ видео")
    job = _submit("process", project_id, payload)
    return {"job": db.get_job(job["id"]), "project_id": project_id}


@router.post("/projects/{project_id}/cancel")
def cancel_project(project_id: str) -> dict[str, Any]:
    job = db.get_latest_job(project_id)
    if not job or job["status"] not in ("queued", "running"):
        raise HTTPException(409, "Нет активной обработки")
    db.request_cancel(job["id"])
    return {"job_id": job["id"], "status": "cancelling"}


@router.get("/projects/{project_id}/job")
def project_job(project_id: str) -> dict[str, Any]:
    job = db.get_latest_job(project_id)
    if not job:
        return {"job": None}
    return {"job": job}


@router.patch("/segments/{segment_id}")
def update_segment(segment_id: str, update: SegmentUpdate) -> dict[str, Any]:
    seg = db.get_segment(segment_id)
    if not seg:
        raise HTTPException(404, "Фрагмент не найден")
    with _edit(seg["project_id"]):
        return _update_segment_values(segment_id, update)


def _update_segment_values(segment_id: str, update: SegmentUpdate) -> dict[str, Any]:
    seg = db.get_segment(segment_id)
    if not seg:
        raise HTTPException(404, "Фрагмент не найден")
    fields: dict[str, Any] = {}
    if update.selected is not None:
        fields["selected"] = int(update.selected)
        if not update.selected:
            fields["status"] = "skipped"
        elif seg.get("status") == "skipped":
            fields["status"] = "pending"
    if update.start is not None:
        fields["start"] = float(update.start)
    if update.end is not None:
        fields["end"] = float(update.end)
    if update.title is not None:
        fields["title"] = update.title[:120]
    if update.reason is not None:
        fields["reason"] = update.reason[:300]
    start = fields.get("start", seg["start"])
    end = fields.get("end", seg["end"])
    if end <= start or end - start < 1:
        raise HTTPException(400, "Некорректные границы фрагмента")
    if end - start > 180:
        raise HTTPException(400, "Фрагмент длиннее 180 секунд")
    project = db.get_project(seg["project_id"])
    if project and project.get("duration") and end > project["duration"] + 0.05:
        raise HTTPException(400, "Конец фрагмента выходит за пределы видео")
    if start != seg["start"] or end != seg["end"]:
        fields.update(status="pending" if fields.get("selected", seg["selected"]) else "skipped", output_path=None)
    db.update_segment(segment_id, **fields)
    return _decorate_segment(db.get_segment(segment_id))


@router.post("/segments/{segment_id}/render")
def render_segment(segment_id: str, request: ProcessRequest = Body(default=ProcessRequest())) -> dict[str, Any]:
    seg = db.get_segment(segment_id)
    if not seg:
        raise HTTPException(404, "Фрагмент не найден")
    active = db.list_active_jobs()
    if active:
        raise HTTPException(409, "Дождитесь завершения текущей задачи")
    job = _submit("render_segment", seg["project_id"], {"segment_id": segment_id,
                  "options": request.model_dump(exclude_none=True)})
    return {"job": db.get_job(job["id"])}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Задача не найдена")
    return job


@router.post("/models/whisper")
def download_whisper(req: WhisperDownload) -> dict[str, Any]:
    if req.model not in config.WHISPER_MODELS:
        raise HTTPException(400, "Неизвестная модель")
    job = _submit("whisper_download", None, {"model": req.model})
    return {"job": db.get_job(job["id"])}


@router.post("/models/ollama")
def pull_ollama(req: OllamaPull) -> dict[str, Any]:
    job = _submit("ollama_pull", None, {"model": req.model})
    return {"job": db.get_job(job["id"])}


@router.get("/projects/{project_id}/transcript")
def get_transcript(project_id: str):
    return _transcript_payload(project_id)


@router.patch("/projects/{project_id}/transcript")
def update_transcript(project_id: str, update: TranscriptUpdate):
    with _edit(project_id):
        current = _transcript_payload(project_id)
        if not current["revision"] or update.revision != current["revision"]:
            raise HTTPException(409, "Транскрипция изменилась. Обновите текст перед сохранением")
        path = config.PROJECTS_DIR / project_id / "transcript.json"
        transcript = json.loads(path.read_text(encoding="utf-8"))
        changed = []
        for line in update.lines:
            if line.index >= len(transcript["segments"]) or not line.text.strip():
                raise HTTPException(400, "Некорректная строка транскрипции")
            phrase = transcript["segments"][line.index]
            text = " ".join(line.text.split())
            if text == phrase["text"]:
                continue
            phrase["text"] = text
            tokens = text.split()
            old_words = phrase.get("words") or []
            if len(old_words) == len(tokens):
                phrase["words"] = [{**word, "word": token} for word, token in zip(old_words, tokens)]
            else:
                duration = (phrase["end"] - phrase["start"]) / len(tokens)
                phrase["words"] = [{"word": token, "start": phrase["start"] + i * duration,
                                    "end": phrase["start"] + (i + 1) * duration}
                                   for i, token in enumerate(tokens)]
            changed.append(phrase)
        if changed:
            temporary = path.with_suffix(".editing.json")
            temporary.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
            for seg in db.list_segments(project_id):
                if any(p["start"] < seg["end"] and p["end"] > seg["start"] for p in changed):
                    db.update_segment(seg["id"], output_path=None, status="pending" if seg["selected"] else "skipped")
            db.update_project(project_id, status="review")
        return _transcript_payload(project_id)


@router.post("/projects/{project_id}/segments")
def create_segment(project_id: str, request: SegmentCreate):
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    if not 1 <= request.end - request.start <= 180 or request.end > (project.get("duration") or 0) + 0.05:
        raise HTTPException(400, "Укажите фрагмент от 1 до 180 секунд в пределах видео")
    with _edit(project_id):
        return db.add_segment(project_id, request.start, request.end, request.title)


@router.get("/projects/{project_id}/export")
def export_project(project_id: str):
    project = db.get_project(project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    with _edit(project_id):
        segments = [s for s in db.list_segments(project_id)
                    if s["selected"] and s.get("output_path") and Path(s["output_path"]).is_file()]
        if not segments:
            raise HTTPException(400, "Нет выбранных готовых роликов")
        archive = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        try:
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as bundle:
                manifest = []
                for seg in segments:
                    path = Path(seg["output_path"])
                    bundle.write(path, path.name)
                    if path.with_suffix(".srt").exists():
                        bundle.write(path.with_suffix(".srt"), path.with_suffix(".srt").name)
                    manifest.append({k: seg[k] for k in ("title", "start", "end", "score", "reason")})
                bundle.writestr("clips.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            size = archive.tell()
            archive.seek(0)
        except Exception:
            archive.close()
            raise
    def chunks():
        while chunk := archive.read(1024 * 1024):
            yield chunk
    return StreamingResponse(chunks(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="localcut-{project_id}.zip"',
                                      "Content-Length": str(size)},
                             background=BackgroundTask(archive.close))
