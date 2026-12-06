"""Run: backend/.venv/Scripts/python -m unittest discover -s backend/tests -v"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import config, db
from app.main import app
from app.services import analyzer, ffmpeg_utils, jobs, pipeline, subtitles


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patches = [patch.object(config, name, self.root / suffix) for name, suffix in {
            "DATA_DIR": "", "PROJECTS_DIR": "projects", "MODELS_DIR": "models",
            "LOGS_DIR": "logs", "DB_PATH": "app.db",
        }.items()]
        self.patches.append(patch.object(jobs, "manager", jobs.JobManager()))
        for item in self.patches:
            item.start()
        db.init_db()
        self.client = TestClient(app)
        self.project = db.create_project("Test studio", "", 12, 320, 180, 24, True, project_id="testproject")
        self.pdir = pipeline.project_dir(self.project["id"])
        self.source = self.pdir / "source.mp4"
        self.source.write_bytes(b"fixture")
        db.update_project(self.project["id"], source_path=str(self.source))
        self.project = db.get_project(self.project["id"])
        self.transcript = {"language": "ru", "duration": 12, "segments": [
            {"start": 0, "end": 6, "text": "Первый полезный совет.", "words": [
                {"start": 0, "end": 2, "word": "Первый"}, {"start": 2, "end": 4, "word": "полезный"},
                {"start": 4, "end": 6, "word": "совет."}]},
            {"start": 6, "end": 12, "text": "Вторая законченная мысль.", "words": []},
        ]}
        (self.pdir / "transcript.json").write_text(json.dumps(self.transcript, ensure_ascii=False), encoding="utf-8")
        self.segment = db.add_segment("testproject", 0, 3, "Первый ролик")

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def test_analysis_stops_for_review_without_rendering_or_retranscribing(self):
        with patch.object(ffmpeg_utils, "probe", return_value=ffmpeg_utils.MediaInfo(duration=12, has_video=True, has_audio=True)), \
             patch.object(ffmpeg_utils, "extract_audio"), \
             patch.object(pipeline.transcriber, "transcribe") as transcribe, \
             patch.object(pipeline, "_render_selected") as render:
            job = db.create_job("process", "testproject", {})
            result = pipeline.process_project(job["id"], "testproject",
                                              {"action": "analyze", "reanalyze": True, "use_llm": False})
        self.assertEqual(result["next"], "review")
        self.assertEqual(db.get_project("testproject")["status"], "review")
        render.assert_not_called()
        transcribe.assert_not_called()

    def test_editing_boundaries_invalidates_output_and_checks_source_duration(self):
        db.update_segment(self.segment["id"], output_path="old.mp4", status="done")
        response = self.client.patch(f"/api/segments/{self.segment['id']}", json={"end": 4})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["output_path"])
        self.assertEqual(response.json()["status"], "pending")
        response = self.client.patch(f"/api/segments/{self.segment['id']}", json={"end": 20})
        self.assertEqual(response.status_code, 400)

    def test_transcript_revision_prevents_lost_updates_and_invalidates_only_overlaps(self):
        other = db.add_segment("testproject", 7, 10, "Не меняется")
        db.update_segment(self.segment["id"], output_path="old.mp4", status="done")
        db.update_segment(other["id"], output_path="other.mp4", status="done")
        current = self.client.get("/api/projects/testproject/transcript").json()
        change = {"revision": current["revision"], "lines": [{"index": 0, "text": "Первый важный совет."}]}
        response = self.client.patch("/api/projects/testproject/transcript", json=change)
        self.assertEqual(response.status_code, 200)
        words = response.json()["segments"][0]["words"]
        self.assertEqual(words[1], {"start": 2, "end": 4, "word": "важный"})
        self.assertIsNone(db.get_segment(self.segment["id"])["output_path"])
        self.assertEqual(db.get_segment(other["id"])["output_path"], "other.mp4")
        self.assertEqual(self.client.patch("/api/projects/testproject/transcript", json=change).status_code, 409)

    def test_active_job_blocks_edits_and_second_submission(self):
        response = self.client.post("/api/projects/testproject/process", json={"action": "analyze"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.post("/api/projects/testproject/process", json={}).status_code, 409)
        self.assertEqual(self.client.patch(f"/api/segments/{self.segment['id']}", json={"end": 4}).status_code, 409)
        self.assertEqual(self.client.delete("/api/projects/testproject").status_code, 409)

    def test_cancelled_queued_job_does_not_start_pipeline(self):
        job = db.create_job("process", "testproject", {})
        db.request_cancel(job["id"])
        with patch.object(pipeline, "process_project") as process:
            jobs.manager._run(job["id"])
        process.assert_not_called()
        self.assertEqual(db.get_job(job["id"])["status"], "cancelled")

    def test_zip_contains_only_selected_exports_and_subtitles(self):
        outputs = self.pdir / "outputs"
        outputs.mkdir()
        output = outputs / "vertical_01.mp4"
        output.write_bytes(b"video")
        output.with_suffix(".srt").write_text("subtitle")
        db.update_segment(self.segment["id"], output_path=str(output), status="done")
        other = db.add_segment("testproject", 7, 10, "Не выбран")
        db.update_segment(other["id"], selected=0, output_path=str(output), status="done")
        response = self.client.get("/api/projects/testproject/export")
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(set(archive.namelist()), {"vertical_01.mp4", "vertical_01.srt", "clips.json"})
            self.assertEqual(len(json.loads(archive.read("clips.json"))), 1)

    def test_subtitles_are_clipped_and_times_roll_over(self):
        path = self.root / "test.srt"
        subtitles.write_srt(self.transcript, 8, 12, path)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("Вторая", text)  # its word ends before the clip begins
        self.assertIn("мысль.", text)
        self.assertEqual(subtitles._ass_time(59.999), "0:01:00.00")

    def test_ffmpeg_cancellation_terminates_child(self):
        started = time.monotonic()
        with self.assertRaises(pipeline.Cancelled):
            ffmpeg_utils._run([sys.executable, "-c", "import time; time.sleep(20)"],
                              is_cancelled=lambda: time.monotonic() - started > 0.1)
        self.assertLess(time.monotonic() - started, 3)

    def test_real_render_cache_and_changed_settings(self):
        ffmpeg = ffmpeg_utils.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("FFmpeg not installed")
        generated = ffmpeg_utils._run([
            ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", "4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(self.source),
        ])
        self.assertEqual(generated.returncode, 0, generated.stderr)
        job = db.create_job("process", "testproject", {})
        conf = {"nvenc": False, "face_fps": 0.5}
        opts = {"quality": "fast", "frame_mode": "fit", "subtitle_style": "minimal"}
        first = pipeline._render_one(job["id"], self.project, self.segment, self.transcript, conf, opts)
        self.assertFalse(first["reused"])
        self.assertTrue(ffmpeg_utils.probe(first["path"]).has_video)
        second = pipeline._render_one(job["id"], self.project, self.segment, self.transcript, conf, opts)
        self.assertTrue(second["reused"])
        edited = json.loads(json.dumps(self.transcript))
        edited["segments"][0]["text"] = "Исправленный полезный совет."
        edited["segments"][0]["words"][0]["word"] = "Исправленный"
        after_edit = pipeline._render_one(job["id"], self.project, self.segment, edited, conf, opts)
        self.assertFalse(after_edit["reused"])
        self.assertIn("Исправленный", Path(first["path"]).with_suffix(".srt").read_text(encoding="utf-8"))
        changed = pipeline._render_one(job["id"], self.project, self.segment, self.transcript, conf,
                                       {**opts, "subtitle_style": "none"})
        self.assertFalse(changed["reused"])
        # A matching cache manifest cannot make a truncated MP4 look complete.
        Path(changed["path"]).write_bytes(b"incomplete render")
        repaired = pipeline._render_one(job["id"], self.project, self.segment, self.transcript, conf,
                                       {**opts, "subtitle_style": "none"})
        self.assertFalse(repaired["reused"])
        with patch.object(pipeline.vision, "analyze_segment_faces",
                          return_value={"keyframes": [[0, 0.3], [3, 0.7]], "face_x": 0.5}) as vision:
            cropped = pipeline._render_one(job["id"], self.project, self.segment, self.transcript, conf,
                                           {**opts, "frame_mode": "crop"})
            vision.assert_called_once()
        self.assertEqual(ffmpeg_utils.probe(cropped["path"]).width, 1080)
        self.assertFalse(list(self.pdir.rglob("*.partial.*")))


class AnalyzerTests(unittest.TestCase):
    def test_ollama_can_be_cancelled_while_waiting_for_first_token(self):
        import asyncio
        import httpx
        real_client = httpx.AsyncClient
        async def wait_for_model(request):
            await asyncio.sleep(20)
            return httpx.Response(200, json={})
        started = time.monotonic()
        with patch.object(httpx, "AsyncClient", side_effect=lambda **kwargs: real_client(transport=httpx.MockTransport(wait_for_model), **kwargs)):
            with self.assertRaises(pipeline.Cancelled):
                analyzer._ollama_chat("http://local", "model", "prompt", 2048,
                                      is_cancelled=lambda: time.monotonic() - started > 0.1)
        self.assertLess(time.monotonic() - started, 2)

    def test_long_transcript_covers_tail_and_uses_global_times(self):
        phrases = [{"start": i * 5, "end": (i + 1) * 5, "text": f"Phrase {i}: " + "some words " * 20}
                   for i in range(160)]
        transcript = {"duration": 800, "segments": phrases}
        windows = analyzer.transcript_windows(transcript, max_chars=1800)
        seen = {p["start"] for w in windows for p in w["segments"]}
        self.assertEqual(seen, {p["start"] for p in phrases})
        calls = []
        def fake_chat(url, model, prompt, ctx, **kwargs):
            calls.append(prompt)
            return json.dumps({"clips": [{"start_idx": 0, "end_idx": 1, "score": 7}]})
        with patch.object(analyzer, "_ollama_chat", side_effect=fake_chat), \
             patch.object(analyzer, "unload_ollama_model"):
            clips, method = analyzer.analyze_transcript(transcript, {"ollama_num_ctx": 2800}, "local", 30,
                                                        lambda *args: None, lambda: False)
        self.assertGreater(len(calls), 1)
        self.assertTrue(any("Phrase 159:" in prompt for prompt in calls))
        self.assertTrue(any(clip["start"] > 600 for clip in clips))
        self.assertEqual(method, "llm")
        for left, right in zip(clips, clips[1:]):
            self.assertLessEqual(left["end"], right["start"])

    def test_invalid_model_output_is_rejected_without_breaking_analysis(self):
        transcript = {"duration": 20, "segments": [{"start": 0, "end": 10}, {"start": 10, "end": 20}]}
        clip = analyzer._clip_from_llm({"start_idx": 0, "end_idx": 1, "score": "bad"}, transcript)
        self.assertEqual(clip["score"], 5)
        self.assertIsNone(analyzer._clip_from_llm({"start": 100, "end": 120}, transcript))


if __name__ == "__main__":
    unittest.main()
