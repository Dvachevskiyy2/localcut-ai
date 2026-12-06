from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .. import config, db
from ..services import ffmpeg_utils, jobs, models_manager, pipeline, resource_manager

router = APIRouter(prefix="/api")

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}
SETTINGS_KEYS = {
    "performance_mode", "whisper_language", "ollama_url",
    "keep_intermediate", "video_quality", "ollama_model_override", "frame_mode",
}


class ProcessRequest(BaseModel):
    mode: str | None = None
    language: str | None = None
    max_segments: int | None = Field(default=None, ge=1, le=30)
    reanalyze: bool = False
    resume: bool = True
    use_llm: bool | None = None
    whisper_model: str | None = None
    ollama_model: str | None = None
    nvenc: bool | None = None
    quality: str | None = None
    frame_mode: str | None = None


class SegmentUpdate(BaseModel):
    selected: bool | None = None
    start: float | None = Field(default=None, ge=0)
    end: float | None = Field(default=None, ge=0)
    title: str | None = None
    reason: str | None = None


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
    for seg in segments:
        if seg.get("output_path"):
            seg["output_url"] = (
                f"/media/{project_id}/outputs/{Path(seg['output_path']).name}"
            )
    return {
        "project": project,
        "segments": segments,
        "job": job,
        "source_url": f"/media/{project_id}/{Path(project['source_path']).name}",
    }


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": "1.0.0"}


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
async def create_project(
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
        await file.close()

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
    job = db.get_latest_job(project_id)
    if job and job["status"] in ("queued", "running"):
        raise HTTPException(409, "Сначала остановите обработку проекта")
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
    job = db.create_job("process", project_id, payload)
    jobs.manager.enqueue(job["id"])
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
    db.update_segment(segment_id, **fields)
    return db.get_segment(segment_id)  # type: ignore[return-value]


@router.post("/segments/{segment_id}/render")
def render_segment(segment_id: str) -> dict[str, Any]:
    seg = db.get_segment(segment_id)
    if not seg:
        raise HTTPException(404, "Фрагмент не найден")
    active = db.list_active_jobs()
    if active:
        raise HTTPException(409, "Дождитесь завершения текущей задачи")
    job = db.create_job("render_segment", seg["project_id"], {"segment_id": segment_id})
    jobs.manager.enqueue(job["id"])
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
    job = db.create_job("whisper_download", None, {"model": req.model})
    jobs.manager.enqueue(job["id"])
    return {"job": db.get_job(job["id"])}


@router.post("/models/ollama")
def pull_ollama(req: OllamaPull) -> dict[str, Any]:
    job = db.create_job("ollama_pull", None, {"model": req.model})
    jobs.manager.enqueue(job["id"])
    return {"job": db.get_job(job["id"])}
