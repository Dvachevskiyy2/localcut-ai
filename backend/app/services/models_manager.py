from __future__ import annotations

import gc
import json
from typing import Any

from .. import config, db
from . import transcriber


def download_whisper_model(job_id: str, model: str) -> dict[str, Any]:
    if model not in config.WHISPER_MODELS:
        raise ValueError(f"Неизвестная модель: {model}")
    db.update_job(job_id, progress=0.05, stage="download",
                  message=f"Загрузка модели Whisper {model}...")
    whisper = transcriber.load_whisper_model(model, "cpu", "int8")
    db.update_job(job_id, progress=0.95, stage="download",
                  message="Модель загружена")
    try:
        del whisper
    except Exception:
        pass
    gc.collect()
    return {"model": model, "status": "downloaded"}


def pull_ollama_model(job_id: str, model: str) -> dict[str, Any]:
    import httpx

    base = db.get_settings().get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    db.update_job(job_id, progress=0.02, stage="download",
                  message=f"Загрузка модели Ollama {model}...")
    try:
        with httpx.Client(timeout=3600) as client:
            with client.stream(
                "POST", f"{base}/api/pull",
                json={"model": model, "stream": True},
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if db.is_cancel_requested(job_id):
                        raise transcriber.CancelledError()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    status = data.get("status", "")
                    total = data.get("total")
                    completed = data.get("completed")
                    progress = 0.05
                    if total and completed:
                        progress = min(0.98, 0.05 + 0.93 * completed / total)
                    db.update_job(job_id, progress=progress, stage="download",
                                  message=f"Ollama: {status}")
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"Не удалось скачать модель Ollama. Убедитесь, что Ollama запущена. ({exc})"
        )
    return {"model": model, "status": "downloaded"}
