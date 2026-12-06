"""Isolated browser-test server. Never reads or edits the user's projects."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def main():
    with tempfile.TemporaryDirectory(prefix="localcut-e2e-") as temporary:
        os.environ["AIVE_DATA_DIR"] = temporary
        from app import config, db
        from app.services import ffmpeg_utils, pipeline
        import uvicorn

        db.init_db()
        project_id = "studio-demo"
        pdir = pipeline.project_dir(project_id)
        source = pdir / "source.mp4"
        ffmpeg = ffmpeg_utils.find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("FFmpeg is required for end-to-end tests")
        result = ffmpeg_utils._run([
            ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", "12",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
        ])
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace"))
        ffmpeg_utils.make_thumbnail(source, pdir / "thumb.jpg", 1)
        db.create_project("Демонстрация студии", str(source), 12, 640, 360, 24, True, project_id)
        texts = ["Почему короткие видео удерживают внимание?", "Один инструмент помогает рассказать три истории.",
                 "Исправьте субтитры перед экспортом роликов."]
        transcript = {"language": "ru", "duration": 12, "segments": [
            {"start": i * 4, "end": (i + 1) * 4, "text": text, "words": []} for i, text in enumerate(texts)
        ]}
        (pdir / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False), encoding="utf-8")
        for i, text in enumerate(texts):
            seg = db.add_segment(project_id, i * 4, (i + 1) * 4, text)
            db.update_segment(seg["id"], score=8.5 - i * 0.5,
                              reason="Демонстрационный фрагмент для проверки редактора")
        db.update_project(project_id, status="review", language="ru",
                          settings_json=json.dumps({"mode": "economy", "quality": "fast", "nvenc": False}))
        uvicorn.run("app.main:app", host="127.0.0.1", port=8877, log_level="warning")


if __name__ == "__main__":
    main()
