from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .transcriber import CancelledError

_ffmpeg_path: str | None = None
_ffprobe_path: str | None = None
_filters_cache: set[str] | None = None


def _candidate_paths(name: str) -> list[str]:
    exe = f"{name}.exe" if os.name == "nt" else name
    found: list[str] = []
    which = shutil.which(name)
    if which:
        found.append(which)
    if os.name == "nt":
        for base in (
            os.environ.get("LOCALAPPDATA", ""),
            os.environ.get("ProgramFiles", ""),
            r"C:\ffmpeg\bin",
        ):
            if base:
                found.append(str(Path(base) / "ffmpeg" / "bin" / exe))
                found.append(str(Path(base) / "Microsoft" / "WinGet" / "Links" / exe))
    return [p for p in found if p and Path(p).exists()]


def find_ffmpeg() -> str | None:
    global _ffmpeg_path
    if _ffmpeg_path and Path(_ffmpeg_path).exists():
        return _ffmpeg_path
    for candidate in _candidate_paths("ffmpeg"):
        _ffmpeg_path = candidate
        return candidate
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        if path and Path(path).exists():
            _ffmpeg_path = path
            return path
    except Exception:
        pass
    return None


def find_ffprobe() -> str | None:
    global _ffprobe_path
    if _ffprobe_path and Path(_ffprobe_path).exists():
        return _ffprobe_path
    for candidate in _candidate_paths("ffprobe"):
        _ffprobe_path = candidate
        return candidate
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.exists():
            _ffprobe_path = str(sibling)
            return _ffprobe_path
    return None


def ffmpeg_available() -> bool:
    return find_ffmpeg() is not None


def _run(cmd: list[str], cwd: str | None = None, timeout: int = 3600,
         is_cancelled=None) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            if is_cancelled and is_cancelled():
                raise CancelledError()
            if time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(cmd, timeout)
            try:
                stdout, stderr = process.communicate(timeout=0.25)
                return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def available_filters() -> set[str]:
    global _filters_cache
    if _filters_cache is not None:
        return _filters_cache
    ffmpeg = find_ffmpeg()
    filters: set[str] = set()
    if ffmpeg:
        try:
            proc = _run([ffmpeg, "-hide_banner", "-filters"], timeout=60)
            text = proc.stdout.decode("utf-8", "replace")
            for line in text.splitlines():
                parts = line.split()
                if len(parts) >= 2 and not line.strip().startswith("Filters:"):
                    filters.add(parts[1])
        except Exception:
            pass
    _filters_cache = filters
    return filters


def has_filter(name: str) -> bool:
    return name in available_filters()


def has_encoder(name: str) -> bool:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False
    try:
        proc = _run([ffmpeg, "-hide_banner", "-encoders"], timeout=60)
        return re.search(rf"\s{re.escape(name)}\s", proc.stdout.decode("utf-8", "replace")) is not None
    except Exception:
        return False


@dataclass
class MediaInfo:
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    has_video: bool = False
    audio_codec: str | None = None
    video_codec: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def probe(path: str | Path) -> MediaInfo:
    path = str(path)
    info = MediaInfo()

    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            proc = _run([
                ffprobe, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", path,
            ], timeout=120)
            data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
            info.raw = data
            fmt = data.get("format", {})
            info.duration = float(fmt.get("duration") or 0)
            for stream in data.get("streams", []):
                if stream.get("codec_type") == "video" and not info.has_video:
                    info.has_video = True
                    info.width = int(stream.get("width") or 0)
                    info.height = int(stream.get("height") or 0)
                    info.video_codec = stream.get("codec_name")
                    rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
                    try:
                        num, den = rate.split("/")
                        info.fps = float(num) / float(den) if float(den) else 0.0
                    except Exception:
                        info.fps = 0.0
                elif stream.get("codec_type") == "audio" and not info.has_audio:
                    info.has_audio = True
                    info.audio_codec = stream.get("codec_name")
            if info.duration and info.fps and info.duration > 0:
                pass
            return info
        except Exception:
            pass

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return info
    try:
        proc = _run([ffmpeg, "-hide_banner", "-i", path], timeout=120)
        text = proc.stderr.decode("utf-8", "replace")
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
        if m:
            info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", text)
        if m:
            info.has_video = True
            info.width, info.height = int(m.group(1)), int(m.group(2))
        m = re.search(r"(\d+(?:\.\d+)?)\s*fps", text)
        if m:
            info.fps = float(m.group(1))
        info.has_audio = "Audio:" in text
        return info
    except Exception:
        return info


def extract_audio(source: str | Path, target: str | Path, is_cancelled=None) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден. Запустите install.bat.")
    target = Path(target)
    partial = target.with_name(target.stem + ".partial.wav")
    try:
        proc = _run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source), "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", str(partial),
        ], is_cancelled=is_cancelled)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-2000:])
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _escape_filter_path(path: str) -> str:
    path = path.replace("\\", "/")
    path = path.replace(":", "\\:")
    path = path.replace("'", "\\'")
    return path


def _blur_filter() -> str:
    if has_filter("gblur"):
        return "gblur=sigma=30"
    return "boxblur=20:3"


def _normalize_keyframes(
    keyframes: list[tuple[float, float]], duration: float
) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for raw_t, raw_x in keyframes:
        try:
            t = float(raw_t)
            x = float(raw_x)
        except (TypeError, ValueError):
            continue
        points.append((min(max(0.0, t), duration), min(1.0, max(0.0, x))))
    if not points:
        return []
    points.sort(key=lambda p: p[0])
    if points[0][0] > 0.001:
        points.insert(0, (0.0, points[0][1]))
    if duration - points[-1][0] > 0.001:
        points.append((duration, points[-1][1]))
    return points


def _crop_expression(keyframes: list[tuple[float, float]], duration: float) -> str | None:
    keyframes = _normalize_keyframes(keyframes, duration)
    if not keyframes:
        return None
    if len(keyframes) == 1:
        return f"{keyframes[0][1]:.4f}*iw-ow/2"
    expr = f"{keyframes[-1][1]:.4f}*iw-ow/2"
    for i in range(len(keyframes) - 2, -1, -1):
        t0, x0 = keyframes[i]
        t1, x1 = keyframes[i + 1]
        dt = max(0.001, t1 - t0)
        seg_expr = f"({x0:.4f}*iw+(({x1:.4f}-{x0:.4f})*iw)*((t-{t0:.3f})/{dt:.3f})-ow/2)"
        expr = f"if(lt(t,{t1:.3f}),{seg_expr},{expr})"
    return expr


def render_vertical_clip(
    source: str | Path,
    output: str | Path,
    start: float,
    end: float,
    workdir: str | Path,
    subtitle_name: str | None = None,
    crop_keyframes: list[tuple[float, float]] | None = None,
    nvenc: bool = False,
    quality: str = "balanced",
    fps: float = 0.0,
    frame_mode: str = "fit",
    progress_callback=None,
    is_cancelled=None,
) -> str:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден. Запустите install.bat.")
    duration = max(0.1, end - start)
    output = Path(output)
    partial = output.with_name(output.stem + ".partial.mp4")
    workdir = Path(workdir)
    if frame_mode not in ("fit", "crop"):
        frame_mode = "fit"

    has_subtitles = bool(subtitle_name) and has_filter("subtitles")
    if subtitle_name and not has_subtitles:
        raise RuntimeError("В FFmpeg отсутствует фильтр субтитров. Выберите стиль «Без субтитров» или установите FFmpeg с libass.")
    tail_filters: list[str] = []
    if fps:
        tail_filters.append(f"fps={fps:.6f}")
    if has_subtitles:
        tail_filters.append(f"subtitles={subtitle_name}")
    tail = ("," + ",".join(tail_filters)) if tail_filters else ""

    use_complex = frame_mode == "fit"
    if use_complex:
        background = (
            "scale=540:960:force_original_aspect_ratio=increase,"
            "crop=540:960,"
            f"{_blur_filter()},"
            "scale=1080:1920:flags=bicubic,"
            "eq=brightness=-0.05:saturation=0.85"
        )
        foreground = "scale=1080:1920:force_original_aspect_ratio=decrease"
        filter_complex = (
            f"[0:v]setpts=PTS-STARTPTS,split=2[bg][fg];"
            f"[bg]{background}[bgz];"
            f"[fg]{foreground}[fgz];"
            f"[bgz][fgz]overlay=(W-w)/2:(H-h)/2{tail}[vout]"
        )
        base = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "0:a?",
        ]
    else:
        filters: list[str] = ["setpts=PTS-STARTPTS"]
        crop_expr = _crop_expression(crop_keyframes or [], duration)
        crop = "crop=w='min(iw,ih*9/16)':h=ih:x='clip((iw-ow)/2,0,iw-ow)':y=0"
        if crop_expr:
            crop = f"crop=w='min(iw,ih*9/16)':h=ih:x='clip({crop_expr},0,iw-ow)':y=0"
        filters.append(crop)
        filters.append("scale=1080:1920:flags=lanczos")
        filters.extend(tail_filters)
        base = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
            "-vf", ",".join(filters),
        ]

    quality_map = {
        "high": ["-preset", "slow", "-crf", "18"],
        "balanced": ["-preset", "medium", "-crf", "21"],
        "fast": ["-preset", "veryfast", "-crf", "23"],
    }
    vq = quality_map.get(quality, quality_map["balanced"])

    encoders: list[list[str]] = []
    if nvenc and has_encoder("h264_nvenc"):
        preset, cq = {"high": ("p6", "18"), "fast": ("p2", "25")}.get(quality, ("p4", "21"))
        encoders.append(["-c:v", "h264_nvenc", "-preset", preset, "-cq", cq, "-b:v", "0", "-pix_fmt", "yuv420p"])
    encoders.append(["-c:v", "libx264", *vq, "-pix_fmt", "yuv420p"])

    last_error = ""
    try:
        for enc in encoders:
            cmd = base + enc + [
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
                "-movflags", "+faststart", "-shortest", str(partial),
            ]
            proc = _run(cmd, cwd=str(workdir), timeout=7200, is_cancelled=is_cancelled)
            info = probe(partial) if proc.returncode == 0 else None
            if info and info.has_video and abs(info.duration - duration) <= max(0.75, duration * 0.05):
                partial.replace(output)
                if progress_callback:
                    progress_callback(duration)
                return str(output)
            last_error = proc.stderr.decode("utf-8", "replace")[-3000:] or "Проверка выходного файла не пройдена"
        raise RuntimeError(f"FFmpeg не смог отрендерить фрагмент: {last_error}")
    finally:
        partial.unlink(missing_ok=True)


def make_thumbnail(source: str | Path, target: str | Path, at: float = 1.0) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return
    _run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, at):.2f}", "-i", str(source),
        "-frames:v", "1", "-q:v", "3", str(target),
    ], timeout=120)
