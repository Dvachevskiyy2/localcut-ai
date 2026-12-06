from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("AIVE_DATA_DIR", PROJECT_ROOT / "data")).resolve()
PROJECTS_DIR = DATA_DIR / "projects"
MODELS_DIR = DATA_DIR / "models"
LOGS_DIR = DATA_DIR / "logs"
DB_PATH = DATA_DIR / "app.db"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

HOST = os.environ.get("AIVE_HOST", "127.0.0.1")
PORT = int(os.environ.get("AIVE_PORT", "8765"))

WHISPER_MODELS = {
    "tiny": {"label": "Tiny", "vram_mb": 500, "speed": 5, "quality": 1},
    "base": {"label": "Base", "vram_mb": 700, "speed": 4, "quality": 2},
    "small": {"label": "Small", "vram_mb": 1200, "speed": 3, "quality": 3},
    "medium": {"label": "Medium", "vram_mb": 2800, "speed": 2, "quality": 4},
    "large-v3": {"label": "Large v3", "vram_mb": 4800, "speed": 1, "quality": 5},
}

OLLAMA_MODELS = {
    "qwen2.5:3b": {"label": "Qwen 2.5 3B", "vram_mb": 2600},
    "qwen2.5:1.5b": {"label": "Qwen 2.5 1.5B", "vram_mb": 1500},
}

PERFORMANCE_MODES = {
    "fast": {
        "label": "Быстрый",
        "whisper_model": "small",
        "whisper_fallback": "base",
        "compute_type_gpu": "int8_float16",
        "compute_type_cpu": "int8",
        "ollama_model": "qwen2.5:3b",
        "ollama_num_ctx": 4096,
        "face_fps": 1.0,
        "prefer_gpu": True,
        "use_llm": True,
        "max_segments": 8,
        "nvenc": True,
    },
    "balanced": {
        "label": "Сбалансированный",
        "whisper_model": "small",
        "whisper_fallback": "base",
        "compute_type_gpu": "int8_float16",
        "compute_type_cpu": "int8",
        "ollama_model": "qwen2.5:3b",
        "ollama_num_ctx": 3072,
        "face_fps": 0.8,
        "prefer_gpu": True,
        "use_llm": True,
        "max_segments": 12,
        "nvenc": True,
    },
    "economy": {
        "label": "Экономный",
        "whisper_model": "base",
        "whisper_fallback": "tiny",
        "compute_type_gpu": "int8",
        "compute_type_cpu": "int8",
        "ollama_model": "qwen2.5:3b",
        "ollama_num_ctx": 2048,
        "face_fps": 0.5,
        "prefer_gpu": False,
        "use_llm": True,
        "max_segments": 10,
        "nvenc": False,
    },
}

DEFAULT_SETTINGS = {
    "performance_mode": "balanced",
    "whisper_language": "auto",
    "ollama_url": "http://127.0.0.1:11434",
    "keep_intermediate": "1",
    "video_quality": "balanced",
    "frame_mode": "fit",
}

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920


def ensure_dirs() -> None:
    for path in (DATA_DIR, PROJECTS_DIR, MODELS_DIR, LOGS_DIR):
        path.mkdir(parents=True, exist_ok=True)
