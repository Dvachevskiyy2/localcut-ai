from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import threading
from functools import lru_cache
from typing import Any

from .. import config
from . import ffmpeg_utils

gpu_lock = threading.Lock()


@lru_cache(maxsize=1)
def get_gpu_info() -> dict[str, Any]:
    info: dict[str, Any] = {"available": False, "name": None, "vram_total_mb": 0,
                            "vram_free_mb": 0, "driver": None}
    if not shutil.which("nvidia-smi"):
        return info
    try:
        proc = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,memory.total,memory.free,driver_version",
             "--format=csv,noheader,nounits"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if proc.returncode != 0:
            return info
        line = proc.stdout.decode("utf-8", "replace").strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            info.update({
                "available": True,
                "name": parts[0],
                "vram_total_mb": int(float(parts[1])),
                "vram_free_mb": int(float(parts[2])),
                "driver": parts[3] if len(parts) > 3 else None,
            })
    except Exception:
        pass
    return info


@lru_cache(maxsize=1)
def get_cpu_info() -> dict[str, Any]:
    name = platform.processor() or ""
    try:
        if os.name == "nt":
            proc = subprocess.run(
                ["wmic", "cpu", "get", "name"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            lines = [l.strip() for l in proc.stdout.decode("utf-8", "replace").splitlines() if l.strip()]
            if len(lines) > 1:
                name = lines[1]
    except Exception:
        pass
    return {"name": name, "cores": os.cpu_count() or 1, "arch": platform.machine()}


def get_memory_info() -> dict[str, Any]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        return {
            "total_mb": int(vm.total / 1024 / 1024),
            "available_mb": int(vm.available / 1024 / 1024),
            "percent": vm.percent,
        }
    except Exception:
        return {"total_mb": 0, "available_mb": 0, "percent": 0}


def disk_info() -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(str(config.DATA_DIR))
        return {
            "total_gb": round(usage.total / 1024 ** 3, 1),
            "free_gb": round(usage.free / 1024 ** 3, 1),
        }
    except Exception:
        return {"total_gb": 0, "free_gb": 0}


def module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def whisper_models_cached() -> list[str]:
    cached = []
    if config.MODELS_DIR.exists():
        for entry in config.MODELS_DIR.iterdir():
            if entry.is_dir() and entry.name.startswith(("models--", "whisper", "Systran")):
                cached.append(entry.name)
    return sorted(cached)


def _ollama_request(path: str, timeout: float = 3.0) -> Any:
    import httpx

    from .. import db

    base = db.get_settings().get("ollama_url", "http://127.0.0.1:11434")
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{base.rstrip('/')}{path}")
            resp.raise_for_status()
            return resp.json()
    except Exception:
        return None


def ollama_status() -> dict[str, Any]:
    tags = _ollama_request("/api/tags")
    if tags is None:
        return {"available": False, "models": []}
    return {"available": True, "models": [m.get("name") for m in tags.get("models", [])]}


def get_system_status() -> dict[str, Any]:
    from .. import db

    gpu = get_gpu_info()
    memory = get_memory_info()
    ollama = ollama_status()
    settings = db.get_settings()
    status = {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cpu": get_cpu_info(),
        "memory": memory,
        "disk": disk_info(),
        "gpu": gpu,
        "cuda": gpu["available"] and module_available("ctranslate2"),
        "ffmpeg": {
            "available": ffmpeg_utils.ffmpeg_available(),
            "path": ffmpeg_utils.find_ffmpeg(),
            "nvenc": ffmpeg_utils.has_encoder("h264_nvenc"),
            "subtitles_filter": ffmpeg_utils.has_filter("subtitles"),
        },
        "ollama": ollama,
        "dependencies": {
            "faster_whisper": module_available("faster_whisper"),
            "cv2": module_available("cv2"),
            "mediapipe": module_available("mediapipe"),
            "numpy": module_available("numpy"),
            "psutil": module_available("psutil"),
            "httpx": module_available("httpx"),
        },
        "whisper_models_cached": whisper_models_cached(),
        "performance_mode": settings.get("performance_mode", "balanced"),
        "frame_mode": settings.get("frame_mode", "fit"),
        "modes": {
            key: {
                "label": value["label"],
                "whisper_model": value["whisper_model"],
                "ollama_model": value["ollama_model"],
            }
            for key, value in config.PERFORMANCE_MODES.items()
        },
        "recommended_mode": recommend_mode(
            gpu["vram_total_mb"] if gpu["available"] else 0,
            memory["total_mb"],
        ),
    }
    return status


def recommend_mode(vram_mb: int, ram_mb: int) -> str:
    if vram_mb >= 5000 and ram_mb >= 12000:
        return "fast" if vram_mb >= 8000 else "balanced"
    if vram_mb >= 3000 and ram_mb >= 8000:
        return "balanced"
    return "economy"


def resolve_mode(mode: str | None = None) -> tuple[str, dict[str, Any]]:
    from .. import db

    settings = db.get_settings()
    mode_name = mode or settings.get("performance_mode", "balanced")
    if mode_name not in config.PERFORMANCE_MODES:
        mode_name = "balanced"
    mode_conf = dict(config.PERFORMANCE_MODES[mode_name])

    gpu = get_gpu_info()
    memory = get_memory_info()
    vram = gpu["vram_free_mb"] if gpu["available"] else 0

    use_gpu = bool(gpu["available"] and mode_conf.get("prefer_gpu"))
    if use_gpu:
        needed = config.WHISPER_MODELS.get(mode_conf["whisper_model"], {}).get("vram_mb", 1500)
        if vram and vram < needed:
            fallback = mode_conf.get("whisper_fallback", "base")
            mode_conf["whisper_model"] = fallback
            needed = config.WHISPER_MODELS.get(fallback, {}).get("vram_mb", 700)
            if vram < needed:
                use_gpu = False

    mode_conf["device"] = "cuda" if use_gpu else "cpu"
    mode_conf["compute_type"] = (
        mode_conf["compute_type_gpu"] if use_gpu else mode_conf["compute_type_cpu"]
    )
    mode_conf["mode"] = mode_name
    mode_conf["gpu_name"] = gpu.get("name")
    mode_conf["ram_available_mb"] = memory["available_mb"]
    mode_conf["ollama_model"] = settings.get(
        "ollama_model_override", mode_conf["ollama_model"]
    )
    return mode_name, mode_conf
