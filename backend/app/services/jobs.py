from __future__ import annotations

import json
import queue
import threading
import traceback
from typing import Any, Callable

from .. import db
from . import models_manager, pipeline


class JobManager:
    def __init__(self) -> None:
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            db.recover_stale_jobs()
            self._thread = threading.Thread(target=self._loop, name="job-worker", daemon=True)
            self._thread.start()
            for job in db.list_active_jobs():
                self._queue.put(job["id"])

    def enqueue(self, job_id: str) -> None:
        self._queue.put(job_id)

    def submit(self, job_type: str, project_id: str | None, payload: dict[str, Any]) -> dict[str, Any]:
        # Check and insert under the same lock: simultaneous API requests cannot race.
        with self._lock:
            if db.list_active_jobs():
                raise ValueError("Дождитесь завершения текущей задачи")
            job = db.create_job(job_type, project_id, payload)
            self.enqueue(job["id"])
            return job

    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                if not job_id:
                    continue
                self._run(job_id)
            finally:
                self._queue.task_done()

    def _run(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job or job["status"] in ("done", "failed", "cancelled", "interrupted"):
            return
        payload = {}
        try:
            payload = json.loads(job.get("payload_json") or "{}")
        except Exception:
            payload = {}

        db.update_job(job_id, status="running", progress=0.005, message="Запуск...")
        if job.get("project_id"):
            db.update_project(job["project_id"], status="processing")

        try:
            if db.is_cancel_requested(job_id):
                raise pipeline.Cancelled()
            if job["type"] == "process":
                result = pipeline.process_project(job_id, job["project_id"], payload)
            elif job["type"] == "render_segment":
                result = pipeline.render_single_segment(job_id, payload.get("segment_id", ""), payload.get("options"))
            elif job["type"] == "whisper_download":
                result = models_manager.download_whisper_model(
                    job_id, payload.get("model", "small")
                )
            elif job["type"] == "ollama_pull":
                result = models_manager.pull_ollama_model(
                    job_id, payload.get("model", "qwen2.5:3b")
                )
            else:
                raise pipeline.PipelineError(f"Неизвестный тип задачи: {job['type']}")

            db.update_job(
                job_id, status="done", progress=1.0, stage="done",
                message="Фрагменты готовы к проверке" if result.get("next") == "review" else "Завершено",
                result_json=json.dumps(result, ensure_ascii=False, default=str),
            )
            if job.get("project_id") and job["type"] != "process":
                db.update_project(job["project_id"], status="done")
        except pipeline.Cancelled:
            db.update_job(job_id, status="cancelled", stage="cancelled",
                          message="Остановлено пользователем")
            if job.get("project_id"):
                db.update_project(job["project_id"], status="paused")
        except pipeline.PipelineError as exc:
            db.update_job(job_id, status="failed", stage="failed", error=str(exc),
                          message=str(exc))
            if job.get("project_id"):
                db.update_project(job["project_id"], status="error", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc()
            db.update_job(job_id, status="failed", stage="failed",
                          error=f"{exc}", message="Внутренняя ошибка обработки")
            if job.get("project_id"):
                db.update_project(job["project_id"], status="error", error=str(exc))
            try:
                from .. import config

                (config.LOGS_DIR / "errors.log").open("a", encoding="utf-8").write(
                    f"\n[{job_id}] {job['type']}\n{tb}\n"
                )
            except Exception:
                pass


manager = JobManager()
