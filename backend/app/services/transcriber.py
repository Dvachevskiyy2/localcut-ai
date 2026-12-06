from __future__ import annotations

import gc
import json
import os
from pathlib import Path
from typing import Any, Callable

from .. import config


class CancelledError(Exception):
    pass


def _setup_nvidia_dlls() -> None:
    try:
        import site

        roots: set[str] = set()
        try:
            roots.update(site.getsitepackages())
        except Exception:
            pass
        try:
            roots.add(site.getusersitepackages())
        except Exception:
            pass
        for root in roots:
            nvidia_dir = Path(root) / "nvidia"
            if not nvidia_dir.is_dir():
                continue
            for package in nvidia_dir.iterdir():
                bin_dir = package / "bin"
                if bin_dir.is_dir():
                    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                    try:
                        os.add_dll_directory(str(bin_dir))
                    except Exception:
                        pass
    except Exception:
        pass


def _is_gpu_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    markers = ("cublas", "cudnn", "cuda", "nvcuda", "gpu", "device")
    return any(marker in text for marker in markers)


def _unload_cuda() -> None:
    try:
        import torch  # type: ignore

        torch.cuda.empty_cache()
    except Exception:
        pass


def load_whisper_model(model_size: str, device: str, compute_type: str):
    _setup_nvidia_dlls()
    from faster_whisper import WhisperModel

    cpu_threads = max(2, min(8, (os.cpu_count() or 4) - 1))
    try:
        model = WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            download_root=str(config.MODELS_DIR),
            cpu_threads=cpu_threads,
        )
        model._aive_device = device
        model._aive_compute_type = compute_type
        return model
    except Exception as exc:
        if device != "cpu":
            try:
                model = WhisperModel(
                    model_size,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(config.MODELS_DIR),
                    cpu_threads=cpu_threads,
                )
                model._aive_device = "cpu"
                model._aive_compute_type = "int8"
                return model
            except Exception:
                raise exc
        raise


def _vad_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("onnxruntime") is not None


def _read_wav_16k(path: str | Path):
    import wave

    import numpy as np

    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != 16000 or wav.getnchannels() != 1:
            raise RuntimeError("Ожидается WAV 16 кГц моно")
        frames = wav.readframes(wav.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return audio


def _run_whisper(
    model: Any,
    audio: Any,
    device: str,
    language: str | None,
    duration: float,
    on_progress: Callable[[float, str], None],
    is_cancelled: Callable[[], bool],
) -> tuple[list[dict[str, Any]], Any, float]:
    kwargs: dict[str, Any] = {
        "beam_size": 5 if device == "cuda" else 3,
        "word_timestamps": True,
        "language": language or None,
        "condition_on_previous_text": False,
    }
    if _vad_available():
        segments_iter, info = model.transcribe(
            audio, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 120},
            **kwargs,
        )
    else:
        segments_iter, info = model.transcribe(audio, vad_filter=False, **kwargs)

    result_segments: list[dict[str, Any]] = []
    total = float(duration or getattr(info, "duration", 0) or 0)
    for seg in segments_iter:
        if is_cancelled():
            raise CancelledError()
        words = []
        for word in getattr(seg, "words", None) or []:
            words.append({
                "start": round(float(word.start), 3),
                "end": round(float(word.end), 3),
                "word": word.word.strip(),
            })
        result_segments.append({
            "start": round(float(seg.start), 3),
            "end": round(float(seg.end), 3),
            "text": seg.text.strip(),
            "words": words,
            "avg_logprob": round(float(getattr(seg, "avg_logprob", 0) or 0), 3),
            "no_speech_prob": round(float(getattr(seg, "no_speech_prob", 0) or 0), 3),
        })
        if total > 0:
            pct = min(0.98, float(seg.end) / total)
            on_progress(0.05 + pct * 0.4, f"Распознавание речи: {int(pct * 100)}%")
    return result_segments, info, total


def transcribe(
    audio_path: str | Path,
    project_dir: Path,
    duration: float,
    mode_conf: dict[str, Any],
    language: str | None,
    on_progress: Callable[[float, str], None],
    is_cancelled: Callable[[], bool],
) -> dict[str, Any]:
    model_size = mode_conf["whisper_model"]
    device = mode_conf["device"]
    compute_type = mode_conf["compute_type"]

    on_progress(0.02, f"Загрузка модели Whisper ({model_size}, {device})...")
    model = load_whisper_model(model_size, device, compute_type)
    actual_device = getattr(model, "_aive_device", device)
    if actual_device != device:
        on_progress(0.04, "GPU/CUDA недоступна — используется CPU")
        device = actual_device
        compute_type = "int8"

    try:
        on_progress(0.05, "Распознавание речи...")
        audio = _read_wav_16k(audio_path)
        try:
            result_segments, info, total = _run_whisper(
                model, audio, device, language, duration, on_progress, is_cancelled
            )
        except CancelledError:
            raise
        except Exception as exc:
            if device == "cpu" or not _is_gpu_error(exc):
                raise
            on_progress(0.06, "CUDA недоступна — переключаюсь на CPU")
            try:
                del model
            except Exception:
                pass
            gc.collect()
            _unload_cuda()
            device = "cpu"
            compute_type = "int8"
            model = load_whisper_model(model_size, "cpu", "int8")
            result_segments, info, total = _run_whisper(
                model, audio, device, language, duration, on_progress, is_cancelled
            )

        transcript = {
            "language": getattr(info, "language", None),
            "language_probability": round(float(getattr(info, "language_probability", 0) or 0), 3),
            "duration": total,
            "model": model_size,
            "device": device,
            "compute_type": compute_type,
            "segments": result_segments,
        }
        temporary = project_dir / "transcript.partial.json"
        temporary.write_text(
            json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(project_dir / "transcript.json")
        on_progress(0.46, f"Готово: {len(result_segments)} фраз ({device})")
        return transcript
    finally:
        try:
            del model
        except Exception:
            pass
        gc.collect()
        if device != "cpu":
            _unload_cuda()


def load_transcript(project_dir: Path) -> dict[str, Any] | None:
    path = project_dir / "transcript.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def transcript_to_prompt(transcript: dict[str, Any], max_chars: int = 18000) -> str:
    lines = []
    for i, seg in enumerate(transcript.get("segments", [])):
        start = float(seg.get("start", 0))
        mm, ss = divmod(int(start), 60)
        lines.append(f"[{i}] {mm:02d}:{ss:02d} {seg.get('text', '')}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n..."
    return text
