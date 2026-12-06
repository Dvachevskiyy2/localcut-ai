from __future__ import annotations

import json
import re
from typing import Any, Callable

from .transcriber import CancelledError, transcript_to_prompt

SYSTEM_PROMPT = (
    "Ты — профессиональный видеомонтажёр коротких вертикальных роликов. "
    "Ты анализируешь транскрипцию видео и выбираешь лучшие самостоятельные фрагменты. "
    "Фрагмент должен быть понятен без контекста, содержать законченную мысль, "
    "интригу или полезный совет. Отвечай ТОЛЬКО валидным JSON без пояснений."
)

USER_PROMPT = """Ниже транскрипция видео в формате [индекс] время текст.

Выбери до {max_segments} лучших фрагментов для вертикальных роликов (Shorts/Reels/TikTok).
Требования:
- длительность каждого фрагмента от 10 до 60 секунд;
- фрагменты не должны пересекаться;
- каждый фрагмент — законченная мысль с началом и концом;
- начало и конец указывай по индексам фраз из транскрипции.

Верни JSON строго такого вида:
{{"clips": [{{"start_idx": 0, "end_idx": 4, "title": "Короткий заголовок", "reason": "Почему фрагмент цепляет", "score": 9}}]}}

score — от 1 до 10.

Транскрипция:
{transcript}
"""

KEYWORDS = {
    "почему": 2, "как ": 1, "секрет": 3, "ошибк": 3, "совет": 2, "важно": 2,
    "главное": 2, "проблем": 2, "результат": 2, "деньг": 2, "лайфхак": 3,
    "никогда": 2, "всегда": 1, "способ": 2, "лучш": 2, "шок": 3, "правда": 2,
    "внимание": 2, "запомни": 2, "попробуй": 2, "ошибка": 3, "интересн": 1,
    "секретный": 3, "работает": 1, "не работает": 3, "потрясающ": 3,
    "why": 2, "secret": 3, "mistake": 3, "best": 2, "never": 2, "how to": 2,
}


def _ollama_chat(ollama_url: str, model: str, prompt: str, num_ctx: int,
                 timeout: float = 300.0) -> str | None:
    import httpx

    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "keep_alive": "5m",
        "options": {
            "temperature": 0.2,
            "num_ctx": num_ctx,
            "num_predict": 2048,
        },
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return (data.get("message") or {}).get("content")
    except Exception:
        return None


def unload_ollama_model(ollama_url: str, model: str) -> None:
    import httpx

    try:
        with httpx.Client(timeout=10) as client:
            client.post(
                f"{ollama_url.rstrip('/')}/api/generate",
                json={"model": model, "keep_alive": 0},
            )
    except Exception:
        pass


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"clips": data}
    except Exception:
        pass
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        try:
            data = json.loads(fenced.group(1).strip())
            return data if isinstance(data, dict) else {"clips": data}
        except Exception:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    return None


def _clip_from_llm(item: dict[str, Any], transcript: dict[str, Any]) -> dict[str, Any] | None:
    segs = transcript.get("segments", [])
    if not segs:
        return None
    try:
        if "start_idx" in item and "end_idx" in item:
            si = max(0, min(len(segs) - 1, int(item["start_idx"])))
            ei = max(si, min(len(segs) - 1, int(item["end_idx"])))
            start = float(segs[si]["start"])
            end = float(segs[ei]["end"])
        else:
            start = float(item.get("start", 0))
            end = float(item.get("end", 0))
    except Exception:
        return None
    if end <= start:
        return None
    dur = end - start
    if dur < 6:
        return None
    if dur > 90:
        end = start + 90
    return {
        "start": round(start, 2),
        "end": round(end, 2),
        "title": str(item.get("title") or "Интересный фрагмент")[:120],
        "reason": str(item.get("reason") or "")[:300],
        "score": float(item.get("score", 5) or 5),
        "source": "llm",
    }


def _dedupe(clips: list[dict[str, Any]], max_segments: int) -> list[dict[str, Any]]:
    clips = sorted(clips, key=lambda c: (-c["score"], c["start"]))
    chosen: list[dict[str, Any]] = []
    for clip in clips:
        overlap = False
        for other in chosen:
            a0, a1 = clip["start"], clip["end"]
            b0, b1 = other["start"], other["end"]
            inter = max(0.0, min(a1, b1) - max(a0, b0))
            if inter > 0.25 * min(a1 - a0, b1 - b0):
                overlap = True
                break
        if not overlap:
            chosen.append(clip)
        if len(chosen) >= max_segments:
            break
    return sorted(chosen, key=lambda c: c["start"])


def _merge_short(clips: list[dict[str, Any]], min_dur: float = 7.0,
                 max_gap: float = 2.5) -> list[dict[str, Any]]:
    clips = [dict(c) for c in sorted(clips, key=lambda c: c["start"])]
    i = 0
    while i < len(clips):
        clip = clips[i]
        if clip["end"] - clip["start"] >= min_dur:
            i += 1
            continue
        merged = False
        if i + 1 < len(clips):
            nxt = clips[i + 1]
            if nxt["start"] - clip["end"] <= max_gap and nxt["end"] - clip["start"] <= 80:
                clip["end"] = nxt["end"]
                clip["score"] = max(clip["score"], nxt["score"])
                if len(nxt.get("title", "")) > len(clip.get("title", "")):
                    clip["title"] = nxt["title"]
                del clips[i + 1]
                merged = True
        if not merged and i > 0:
            prv = clips[i - 1]
            if clip["start"] - prv["end"] <= max_gap and clip["end"] - prv["start"] <= 80:
                prv["end"] = clip["end"]
                prv["score"] = max(prv["score"], clip["score"])
                del clips[i]
                i = max(0, i - 1)
                merged = True
        if not merged:
            i += 1
    return clips


def heuristic_analyze(transcript: dict[str, Any], max_segments: int) -> list[dict[str, Any]]:
    segs = transcript.get("segments", [])
    if not segs:
        return []
    total = float(transcript.get("duration") or segs[-1]["end"])

    target = max(12.0, min(45.0, total / max(3, max_segments)))
    clips: list[dict[str, Any]] = []
    bucket: list[dict[str, Any]] = []
    bucket_start = float(segs[0]["start"])

    def flush() -> None:
        nonlocal bucket, bucket_start
        if not bucket:
            return
        start = float(bucket[0]["start"])
        end = float(bucket[-1]["end"])
        if end - start >= 3:
            text = " ".join(s.get("text", "") for s in bucket).lower()
            score = 4.0
            for kw, weight in KEYWORDS.items():
                score += text.count(kw) * weight
            score += 0.6 * (text.count("?") + text.count("!"))
            if 8 <= end - start <= 60:
                score += 1.5
            if len(text) > 160:
                score += 1.0
            clips.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "title": (bucket[0].get("text") or "Фрагмент")[:70].strip(),
                "reason": "Автоматический выбор по паузам и ключевым словам",
                "score": round(min(10.0, score), 2),
                "source": "heuristic",
            })
        bucket = []

    prev_end = float(segs[0]["start"])
    for seg in segs:
        gap = float(seg["start"]) - prev_end
        if bucket and (float(seg["end"]) - bucket_start > target or gap > 1.2):
            flush()
            bucket_start = float(seg["start"])
        bucket.append(seg)
        prev_end = float(seg["end"])
    flush()

    return _merge_short(_dedupe(clips, max_segments))


def analyze_transcript(
    transcript: dict[str, Any],
    mode_conf: dict[str, Any],
    ollama_url: str,
    max_segments: int,
    on_progress: Callable[[float, str], None],
    is_cancelled: Callable[[], bool],
) -> tuple[list[dict[str, Any]], str]:
    use_llm = bool(mode_conf.get("use_llm", True))
    model = mode_conf.get("ollama_model", "qwen2.5:3b")
    clips: list[dict[str, Any]] = []
    method = "heuristic"

    if use_llm:
        on_progress(0.47, f"Анализ транскрипции через Ollama ({model})...")
        prompt = USER_PROMPT.format(
            max_segments=max_segments,
            transcript=transcript_to_prompt(transcript),
        )
        content = _ollama_chat(
            ollama_url, model, prompt,
            int(mode_conf.get("ollama_num_ctx", 3072)),
        )
        if is_cancelled():
            raise CancelledError()
        if content:
            data = _extract_json(content)
            if data and isinstance(data.get("clips"), list):
                for item in data["clips"]:
                    if isinstance(item, dict):
                        clip = _clip_from_llm(item, transcript)
                        if clip:
                            clips.append(clip)
        if clips:
            method = "llm"
        unload_ollama_model(ollama_url, model)

    if not clips:
        on_progress(0.5, "Ollama недоступна — используется локальный эвристический анализ")
        clips = heuristic_analyze(transcript, max_segments)

    if is_cancelled():
        raise CancelledError()

    clips = _merge_short(_dedupe(clips, max_segments))
    if not clips and transcript.get("segments"):
        segs = transcript["segments"]
        clips = [{
            "start": float(segs[0]["start"]),
            "end": float(segs[min(len(segs) - 1, 8)]["end"]),
            "title": "Фрагмент",
            "reason": "Резервный выбор",
            "score": 5,
            "source": "fallback",
        }]

    on_progress(0.52, f"Выбрано фрагментов: {len(clips)} ({method})")
    return clips, method
