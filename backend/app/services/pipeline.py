from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from .. import config, db
from . import analyzer, ffmpeg_utils, resource_manager, subtitles, transcriber, vision


class PipelineError(Exception):
    pass


Cancelled = transcriber.CancelledError


def project_dir(project_id: str) -> Path:
    path = config.PROJECTS_DIR / project_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _update_job(job_id: str, *, progress: float | None = None, stage: str | None = None,
                message: str | None = None) -> None:
    fields: dict[str, Any] = {}
    if progress is not None:
        fields["progress"] = round(max(0.0, min(1.0, progress)), 4)
    if stage is not None:
        fields["stage"] = stage
    if message is not None:
        fields["message"] = message
    if fields:
        db.update_job(job_id, **fields)


def _check_cancel(job_id: str) -> None:
    if db.is_cancel_requested(job_id):
        raise Cancelled()


def _segment_keyframes_path(pdir: Path, segment_id: str) -> Path:
    return pdir / f"keyframes_{segment_id}.json"


def process_project(job_id: str, project_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    project = db.get_project(project_id)
    if not project:
        raise PipelineError("Проект не найден")

    pdir = project_dir(project_id)
    source = Path(project["source_path"])
    if not source.exists():
        raise PipelineError("Исходный файл видео не найден")

    reanalyze = bool(payload.get("reanalyze", False))
    resume = bool(payload.get("resume", True))
    language_setting = payload.get("language") or db.get_settings().get("whisper_language", "auto")
    language = None if language_setting in ("auto", "", None) else language_setting

    mode_name, mode_conf = resource_manager.resolve_mode(payload.get("mode"))
    if payload.get("whisper_model"):
        mode_conf["whisper_model"] = payload["whisper_model"]
    if payload.get("ollama_model"):
        mode_conf["ollama_model"] = payload["ollama_model"]
    if payload.get("use_llm") is not None:
        mode_conf["use_llm"] = bool(payload["use_llm"])
    if payload.get("nvenc") is not None:
        mode_conf["nvenc"] = bool(payload["nvenc"])
    if payload.get("quality"):
        mode_conf["video_quality"] = payload["quality"]
    max_segments = int(payload.get("max_segments") or mode_conf.get("max_segments", 10))
    frame_mode = str(payload.get("frame_mode") or db.get_settings().get("frame_mode", "fit"))
    if frame_mode not in ("fit", "crop"):
        frame_mode = "fit"

    db.update_project(project_id, status="processing", error=None)
    _update_job(job_id, stage="prepare", progress=0.01,
                message=f"Режим: {mode_conf['mode']} / {mode_conf['device'].upper()}")

    info = ffmpeg_utils.probe(source)
    duration = float(project.get("duration") or info.duration or 0.0)
    if info.duration and not project.get("duration"):
        db.update_project(project_id, duration=info.duration, width=info.width,
                          height=info.height, fps=info.fps, has_audio=int(info.has_audio))
    if not info.has_audio:
        raise PipelineError("В видео отсутствует аудиодорожка — транскрибация невозможна")

    audio_path = pdir / "audio.wav"
    if not (resume and audio_path.exists() and audio_path.stat().st_size > 1024):
        _check_cancel(job_id)
        _update_job(job_id, stage="audio", progress=0.02, message="Извлечение аудиодорожки...")
        ffmpeg_utils.extract_audio(source, audio_path)
    _check_cancel(job_id)

    transcript = None
    if resume and not reanalyze:
        transcript = transcriber.load_transcript(pdir)
    if transcript is None or not transcript.get("segments"):
        def whisper_progress(value: float, message: str) -> None:
            _update_job(job_id, progress=value, stage="transcribe", message=message)

        transcript = transcriber.transcribe(
            audio_path, pdir, duration, mode_conf, language,
            whisper_progress, lambda: db.is_cancel_requested(job_id),
        )
        if not transcript.get("segments"):
            raise PipelineError("Речь не распознана. Проверьте аудиодорожку видео.")
    else:
        _update_job(job_id, stage="transcribe", progress=0.46,
                    message="Используется сохранённая транскрипция")
    db.update_project(project_id, language=transcript.get("language"))

    _check_cancel(job_id)

    existing_segments = db.list_segments(project_id)
    if existing_segments and resume and not reanalyze:
        segments = existing_segments
        _update_job(job_id, stage="analyze", progress=0.5,
                    message=f"Используются найденные фрагменты: {len(segments)}")
    else:
        def analyze_progress(value: float, message: str) -> None:
            _update_job(job_id, progress=value, stage="analyze", message=message)

        clips, method = analyzer.analyze_transcript(
            transcript, mode_conf,
            db.get_settings().get("ollama_url", "http://127.0.0.1:11434"),
            max_segments, analyze_progress, lambda: db.is_cancel_requested(job_id),
        )
        if not clips:
            raise PipelineError("Не удалось выбрать фрагменты")
        db.replace_segments(project_id, clips)
        segments = db.list_segments(project_id)
        _update_job(job_id, progress=0.55, stage="analyze",
                    message=f"Найдено фрагментов: {len(segments)} ({method})")

    _check_cancel(job_id)

    selected = [s for s in segments if s.get("selected")]
    if not selected:
        raise PipelineError("Не выбрано ни одного фрагмента для рендера")

    _update_job(job_id, stage="vision", progress=0.56, message="Анализ лиц и кадрирования...")
    for i, seg in enumerate(selected):
        _check_cancel(job_id)
        kf_path = _segment_keyframes_path(pdir, seg["id"])
        data: dict[str, Any]
        if kf_path.exists() and resume and not reanalyze:
            try:
                data = json.loads(kf_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        else:
            data = vision.analyze_segment_faces(
                str(source), float(seg["start"]), float(seg["end"]),
                float(mode_conf.get("face_fps", 0.8)),
                is_cancelled=lambda: db.is_cancel_requested(job_id),
            )
            kf_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        db.update_segment(seg["id"], face_x=float(data.get("face_x", 0.5)))
        seg["face_x"] = float(data.get("face_x", 0.5))
        _update_job(job_id, progress=0.56 + 0.16 * (i + 1) / len(selected),
                    message=f"Кадрирование: {i + 1}/{len(selected)}")

    _check_cancel(job_id)

    out_dir = pdir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[dict[str, Any]] = []
    for i, seg in enumerate(selected):
        _check_cancel(job_id)
        idx = seg.get("idx", i)
        out_path = out_dir / f"vertical_{idx + 1:02d}.mp4"
        if resume and out_path.exists() and out_path.stat().st_size > 4096:
            db.update_segment(seg["id"], output_path=str(out_path), status="done")
            rendered.append({"id": seg["id"], "path": str(out_path)})
            continue

        db.update_segment(seg["id"], status="rendering")
        _update_job(job_id, stage="render",
                    progress=0.72 + 0.26 * i / len(selected),
                    message=f"Рендер вертикального видео {i + 1}/{len(selected)}...")

        kf_path = _segment_keyframes_path(pdir, seg["id"])
        keyframes = None
        if kf_path.exists():
            try:
                keyframes = json.loads(kf_path.read_text(encoding="utf-8")).get("keyframes")
            except Exception:
                keyframes = None
        if not keyframes:
            keyframes = [[0.0, float(seg.get("face_x", 0.5))]]

        sub_name = f"subs_{idx + 1:02d}.ass"
        subtitles.write_ass(
            transcript, float(seg["start"]), float(seg["end"]),
            pdir / sub_name,
        )
        try:
            subtitles.write_srt(
                transcript, float(seg["start"]), float(seg["end"]),
                out_dir / f"vertical_{idx + 1:02d}.srt",
            )
        except Exception:
            pass

        ffmpeg_utils.render_vertical_clip(
            source, out_path,
            float(seg["start"]), float(seg["end"]),
            workdir=pdir,
            subtitle_name=sub_name,
            crop_keyframes=keyframes,
            nvenc=bool(mode_conf.get("nvenc")),
            quality=str(mode_conf.get("video_quality", "balanced")),
            frame_mode=frame_mode,
        )
        db.update_segment(seg["id"], output_path=str(out_path), status="done")
        rendered.append({"id": seg["id"], "path": str(out_path)})
        _update_job(job_id, progress=0.72 + 0.26 * (i + 1) / len(selected),
                    message=f"Готово роликов: {i + 1}/{len(selected)}")

    for seg in segments:
        if not seg.get("selected"):
            db.update_segment(seg["id"], status="skipped")

    db.update_project(project_id, status="done")
    _update_job(job_id, stage="done", progress=1.0,
                message=f"Экспортировано роликов: {len(rendered)}")
    return {"rendered": len(rendered), "outputs": rendered}


def render_single_segment(job_id: str, segment_id: str) -> dict[str, Any]:
    seg = db.get_segment(segment_id)
    if not seg:
        raise PipelineError("Фрагмент не найден")
    project = db.get_project(seg["project_id"])
    if not project:
        raise PipelineError("Проект не найден")
    pdir = project_dir(seg["project_id"])
    transcript = transcriber.load_transcript(pdir)
    if not transcript:
        raise PipelineError("Нет транскрипции — запустите обработку проекта")
    source = Path(project["source_path"])

    mode_name, mode_conf = resource_manager.resolve_mode(None)
    frame_mode = db.get_settings().get("frame_mode", "fit")
    if frame_mode not in ("fit", "crop"):
        frame_mode = "fit"
    out_dir = pdir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    idx = int(seg.get("idx", 0))
    out_path = out_dir / f"vertical_{idx + 1:02d}.mp4"

    _update_job(job_id, stage="render", progress=0.1, message="Рендер фрагмента...")
    kf_path = _segment_keyframes_path(pdir, seg["id"])
    keyframes = [[0.0, float(seg.get("face_x", 0.5))]]
    if kf_path.exists():
        try:
            keyframes = json.loads(kf_path.read_text(encoding="utf-8")).get("keyframes") or keyframes
        except Exception:
            pass

    sub_name = f"subs_{idx + 1:02d}.ass"
    subtitles.write_ass(transcript, float(seg["start"]), float(seg["end"]), pdir / sub_name)
    ffmpeg_utils.render_vertical_clip(
        source, out_path, float(seg["start"]), float(seg["end"]),
        workdir=pdir, subtitle_name=sub_name, crop_keyframes=keyframes,
        nvenc=bool(mode_conf.get("nvenc")),
        frame_mode=frame_mode,
    )
    db.update_segment(segment_id, output_path=str(out_path), status="done")
    _update_job(job_id, stage="done", progress=1.0, message="Фрагмент готов")
    return {"path": str(out_path)}


def cleanup_temp(project_id: str) -> None:
    pdir = project_dir(project_id)
    for pattern in ("*.ass", "*.srt"):
        for file in pdir.glob(pattern):
            if file.name.startswith("subs_"):
                file.unlink(missing_ok=True)
    keep = db.get_settings().get("keep_intermediate", "1") == "1"
    if not keep:
        for name in ("audio.wav", "transcript.json"):
            (pdir / name).unlink(missing_ok=True)
        for file in pdir.glob("keyframes_*.json"):
            file.unlink(missing_ok=True)
