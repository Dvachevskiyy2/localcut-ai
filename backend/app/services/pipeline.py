from __future__ import annotations

import json
import hashlib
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


def project_options(project: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(project.get("settings_json") or "{}")
    except (ValueError, TypeError):
        return {}


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _render_one(job_id: str, project: dict[str, Any], seg: dict[str, Any],
                transcript: dict[str, Any], mode_conf: dict[str, Any], options: dict[str, Any],
                force: bool = False) -> dict[str, Any]:
    _check_cancel(job_id)
    pdir = project_dir(project["id"])
    source = Path(project["source_path"])
    frame_mode = options.get("frame_mode", "fit")
    style = options.get("subtitle_style", "karaoke")
    quality = options.get("quality", "balanced")
    idx = int(seg["idx"]) + 1
    out_dir = pdir / "outputs"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"vertical_{idx:02d}.mp4"
    manifest_path = out_path.with_suffix(".json")
    stat = source.stat()
    relevant = [s for s in transcript.get("segments", [])
                if float(s["end"]) > seg["start"] and float(s["start"]) < seg["end"]]
    fingerprint = _fingerprint({
        "version": 2, "source": [stat.st_size, stat.st_mtime_ns],
        "start": seg["start"], "end": seg["end"], "transcript": relevant,
        "frame_mode": frame_mode, "style": style, "quality": quality,
        "nvenc": bool(mode_conf.get("nvenc")), "face_fps": mode_conf.get("face_fps"),
    })
    if not force and out_path.exists() and manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest.get("fingerprint") == fingerprint:
                info = ffmpeg_utils.probe(out_path)
                if info.has_video and abs(info.duration - (seg["end"] - seg["start"])) < 0.75:
                    db.update_segment(seg["id"], output_path=str(out_path), status="done")
                    return {"id": seg["id"], "path": str(out_path), "reused": True}
        except (ValueError, OSError):
            pass
    db.update_segment(seg["id"], status="rendering", output_path=None)
    # Never leave an old manifest paired with a newly replaced video after a crash.
    manifest_path.unlink(missing_ok=True)
    try:
        keyframes = [[0, 0.5]]
        if frame_mode == "crop":
            kf_path = _segment_keyframes_path(pdir, seg["id"])
            face_key = _fingerprint([stat.st_size, stat.st_mtime_ns, seg["start"], seg["end"], mode_conf.get("face_fps")])
            try:
                data = json.loads(kf_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if data.get("fingerprint") != face_key:
                data = vision.analyze_segment_faces(
                    str(source), float(seg["start"]), float(seg["end"]),
                    float(mode_conf.get("face_fps", 0.8)),
                    is_cancelled=lambda: db.is_cancel_requested(job_id),
                )
                data["fingerprint"] = face_key
                kf_path.write_text(json.dumps(data), encoding="utf-8")
            keyframes = data.get("keyframes") or [[0, data.get("face_x", 0.5)]]
            db.update_segment(seg["id"], face_x=float(data.get("face_x", 0.5)))
        sub_name = f"subs_{idx:02d}.ass"
        if style != "none":
            subtitles.write_ass(transcript, seg["start"], seg["end"], pdir / sub_name,
                                font_size=64 if style == "minimal" else 78,
                                karaoke=style == "karaoke")
        _check_cancel(job_id)
        ffmpeg_utils.render_vertical_clip(
            source, out_path, seg["start"], seg["end"], workdir=pdir,
            subtitle_name=sub_name if style != "none" else None,
            crop_keyframes=keyframes, nvenc=bool(mode_conf.get("nvenc")),
            quality=quality, frame_mode=frame_mode,
            is_cancelled=lambda: db.is_cancel_requested(job_id),
        )
        subtitles.write_srt(transcript, seg["start"], seg["end"], out_path.with_suffix(".srt"))
        manifest_path.write_text(json.dumps({"fingerprint": fingerprint}), encoding="utf-8")
        db.update_segment(seg["id"], output_path=str(out_path), status="done")
        return {"id": seg["id"], "path": str(out_path), "reused": False}
    except Exception:
        db.update_segment(seg["id"], status="pending", output_path=None)
        raise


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
    action = payload.get("action", "full")
    saved = project_options(project)
    language_setting = payload.get("language") or db.get_settings().get("whisper_language", "auto")
    language = None if language_setting in ("auto", "", None) else language_setting

    mode_name, mode_conf = resource_manager.resolve_mode(payload.get("mode") or saved.get("mode"))
    if payload.get("whisper_model"):
        mode_conf["whisper_model"] = payload["whisper_model"]
    if payload.get("ollama_model"):
        mode_conf["ollama_model"] = payload["ollama_model"]
    if payload.get("use_llm") is not None:
        mode_conf["use_llm"] = bool(payload["use_llm"])
    if payload.get("nvenc") is not None:
        mode_conf["nvenc"] = bool(payload["nvenc"])
    elif "nvenc" in saved:
        mode_conf["nvenc"] = bool(saved["nvenc"])
    if payload.get("quality"):
        mode_conf["video_quality"] = payload["quality"]
    for key in ("analysis_goal", "min_duration", "max_duration"):
        if key in payload:
            mode_conf[key] = payload[key]
    max_segments = int(payload.get("max_segments") or mode_conf.get("max_segments", 10))
    frame_mode = str(payload.get("frame_mode") or saved.get("frame_mode") or db.get_settings().get("frame_mode", "fit"))
    if frame_mode not in ("fit", "crop"):
        frame_mode = "fit"
    options = {**saved, **payload, "frame_mode": frame_mode,
               "subtitle_style": payload.get("subtitle_style", saved.get("subtitle_style", "karaoke")),
               "quality": payload.get("quality", saved.get("quality", "balanced")), "mode": mode_name}
    db.update_project(project_id, settings_json=json.dumps(options, ensure_ascii=False))
    if action == "render":
        transcript = transcriber.load_transcript(pdir)
        if not transcript:
            raise PipelineError("Сначала выполните анализ видео")
        return _render_selected(job_id, project, transcript, mode_conf, options)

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
        ffmpeg_utils.extract_audio(source, audio_path, is_cancelled=lambda: db.is_cancel_requested(job_id))
    _check_cancel(job_id)

    transcript = None
    if resume and not payload.get("retranscribe"):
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
    if action == "analyze":
        db.update_project(project_id, status="review")
        _update_job(job_id, stage="done", progress=1, message="Фрагменты готовы к проверке")
        return {"analyzed": len(segments), "next": "review"}
    return _render_selected(job_id, project, transcript, mode_conf, options)


def _render_selected(job_id, project, transcript, mode_conf, options):
    segments = db.list_segments(project["id"])
    selected = [s for s in segments if s["selected"]]
    if not selected:
        raise PipelineError("Выберите хотя бы один фрагмент для экспорта")
    rendered = []
    for i, seg in enumerate(selected):
        _update_job(job_id, stage="render", progress=0.56 + 0.42 * i / len(selected),
                    message=f"Экспорт ролика {i + 1}/{len(selected)}")
        rendered.append(_render_one(job_id, project, seg, transcript, mode_conf, options,
                                    force=not options.get("resume", True)))
    _check_cancel(job_id)
    db.update_project(project["id"], status="done", error=None)
    _update_job(job_id, stage="done", progress=1, message=f"Экспортировано роликов: {len(rendered)}")
    cleanup_temp(project["id"])
    return {"rendered": len(rendered), "outputs": rendered}


def render_single_segment(job_id: str, segment_id: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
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

    options = {**project_options(project), **(overrides or {})}
    db.update_project(project["id"], settings_json=json.dumps(options, ensure_ascii=False))
    _, mode_conf = resource_manager.resolve_mode(options.get("mode"))
    if "nvenc" in options:
        mode_conf["nvenc"] = options["nvenc"]
    result = _render_one(job_id, project, seg, transcript, mode_conf, options, force=True)
    _update_job(job_id, stage="done", progress=1.0, message="Фрагмент готов")
    return result


def cleanup_temp(project_id: str) -> None:
    pdir = project_dir(project_id)
    for pattern in ("*.ass", "*.srt"):
        for file in pdir.glob(pattern):
            if file.name.startswith("subs_"):
                file.unlink(missing_ok=True)
    keep = db.get_settings().get("keep_intermediate", "1") == "1"
    if not keep:
        # Transcript is editable project content, not a disposable cache.
        for name in ("audio.wav",):
            (pdir / name).unlink(missing_ok=True)
        for file in pdir.glob("keyframes_*.json"):
            file.unlink(missing_ok=True)
