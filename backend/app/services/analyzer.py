from __future__ import annotations

import json
import math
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
- длительность каждого фрагмента от {min_duration} до {max_duration} секунд;
- фрагменты не должны пересекаться;
- каждый фрагмент — законченная мысль с началом и концом;
- начало и конец указывай по индексам фраз из транскрипции.

Верни JSON строго такого вида:
{{"clips": [{{"start_idx": 0, "end_idx": 4, "title": "Короткий заголовок", "reason": "Почему фрагмент цепляет", "score": 9}}]}}

score — от 1 до 10.
Редакторская задача: {goal}. Оцени начало, самостоятельность мысли и завершённость.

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
                 timeout: float = 300.0, is_cancelled=lambda: False) -> str | None:
    import httpx

    payload = {
        "model": model,
        "stream": True,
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
        with httpx.Client(timeout=httpx.Timeout(timeout, read=15)) as client:
            with client.stream("POST", f"{ollama_url.rstrip('/')}/api/chat", json=payload) as resp:
                resp.raise_for_status()
                parts = []
                for line in resp.iter_lines():
                    if is_cancelled():
                        raise CancelledError()
                    if line:
                        data = json.loads(line)
                        if data.get("error"):
                            return None
                        parts.append((data.get("message") or {}).get("content", ""))
                return "".join(parts)
    except CancelledError:
        raise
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


def _clip_from_llm(item: dict[str, Any], transcript: dict[str, Any], min_duration=10, max_duration=60) -> dict[str, Any] | None:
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
    total = float(transcript.get("duration") or segs[-1]["end"])
    start, end = max(0, start), min(total, end)
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        return None
    dur = end - start
    if dur < min_duration or dur > max_duration:
        return None
    try:
        score = float(item.get("score", 5) or 5)
    except (ValueError, TypeError):
        score = 5
    score = min(10, max(1, score)) if math.isfinite(score) else 5
    return {
        "start": round(start, 2),
        "end": round(end, 2),
        "title": str(item.get("title") or "Интересный фрагмент")[:120],
        "reason": str(item.get("reason") or "")[:300],
        "score": score,
        "source": "llm",
    }


def _dedupe(clips: list[dict[str, Any]], max_segments: int) -> list[dict[str, Any]]:
    remaining = list(clips)
    chosen: list[dict[str, Any]] = []
    while remaining and len(chosen) < max_segments:
        # Equal scores should cover the recording rather than favor its beginning.
        clip = max(remaining, key=lambda c: (
            c["score"], min((abs(c["start"] - p["start"]) for p in chosen), default=0), -c["start"]))
        chosen.append(clip)
        remaining = [c for c in remaining if c["end"] <= clip["start"] or c["start"] >= clip["end"]]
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


def heuristic_analyze(transcript: dict[str, Any], max_segments: int,
                      min_duration: float = 10, max_duration: float = 60) -> list[dict[str, Any]]:
    segs = transcript.get("segments", [])
    if not segs:
        return []
    target = min(max_duration, max(min_duration, 35))
    clips: list[dict[str, Any]] = []
    for i, first in enumerate(segs):
        start = float(first["start"])
        bucket = []
        for phrase in segs[i:]:
            length = float(phrase["end"]) - start
            if length > max_duration:
                break
            bucket.append(phrase)
            if length >= target and str(phrase.get("text", "")).rstrip().endswith((".", "!", "?")):
                break
        if not bucket:
            continue
        end = float(bucket[-1]["end"])
        if end - start < min_duration:
            continue
        text = " ".join(s.get("text", "") for s in bucket).strip()
        lower = text.lower()
        hook = str(first.get("text", "")).lower()
        keyword_score = min(2, sum(weight * 0.15 for kw, weight in KEYWORDS.items() if kw in lower))
        strong_start = any(kw in hook for kw in ("почему", "как ", "ошиб", "секрет", "why", "how ", "never"))
        complete = text.endswith((".", "!", "?"))
        speech = sum(float(s["end"]) - float(s["start"]) for s in bucket) / max(1, end - start)
        score = 3 + keyword_score + strong_start * 1.2 + complete * 1.2 + min(1, speech) * 0.8
        reason = ["Отбор по тексту и паузам"]
        if strong_start:
            reason.append("вопрос или акцент в начале")
        if complete:
            reason.append("граница предложения в конце")
        clips.append({"start": round(start, 2), "end": round(end, 2),
                      "title": str(first.get("text") or "Фрагмент")[:70],
                      "reason": "; ".join(reason), "score": round(score, 2), "source": "heuristic"})
    return _dedupe(clips, max_segments)


def transcript_windows(transcript: dict[str, Any], max_chars: int = 4500) -> list[dict[str, Any]]:
    """Cover every phrase, with a 60-second overlap for clips near boundaries."""
    segments = transcript.get("segments", [])
    windows = []
    start = 0
    while start < len(segments):
        end, size = start, 0
        while end < len(segments):
            cost = len(str(segments[end].get("text", ""))) + 32
            if end > start and size + cost > max_chars:
                break
            size += cost
            end += 1
        windows.append({**transcript, "segments": segments[start:end]})
        if end == len(segments):
            break
        next_start = end
        boundary = float(segments[end - 1]["end"]) - 60
        minimum_next = start + max(1, (end - start) // 2)
        while next_start > minimum_next and float(segments[next_start - 1]["start"]) >= boundary:
            next_start -= 1
        start = next_start
    return windows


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
    min_duration = float(mode_conf.get("min_duration", 10))
    max_duration = float(mode_conf.get("max_duration", 60))
    goals = {"general": "найти самые самостоятельные и интересные мысли", "tips": "найти практические советы и инструкции",
             "stories": "найти истории с завязкой и результатом", "opinions": "найти яркие аргументированные мнения"}

    if use_llm:
        ctx = int(mode_conf.get("ollama_num_ctx", 3072))
        windows = transcript_windows(transcript, max_chars=max(1000, (ctx - 1000)))
        llm_windows = 0
        ollama_failed = False
        try:
            for index, window in enumerate(windows):
                if is_cancelled():
                    raise CancelledError()
                on_progress(0.47 + 0.05 * index / max(1, len(windows)),
                            f"Поиск моментов: часть {index + 1}/{len(windows)}")
                prompt = USER_PROMPT.format(
                    max_segments=min(max_segments, 5),
                    min_duration=min_duration, max_duration=max_duration,
                    goal=goals.get(mode_conf.get("analysis_goal", "general"), goals["general"]),
                    transcript=transcript_to_prompt(window, max_chars=10**9),
                )
                content = None if ollama_failed else _ollama_chat(ollama_url, model, prompt, ctx, is_cancelled=is_cancelled)
                if content is None:
                    ollama_failed = True
                data = _extract_json(content) if content else None
                candidates = []
                if data and isinstance(data.get("clips"), list):
                    for item in data["clips"]:
                        if isinstance(item, dict):
                            clip = _clip_from_llm(item, window, min_duration, max_duration)
                            if clip:
                                candidates.append(clip)
                if candidates:
                    llm_windows += 1
                else:
                    candidates = heuristic_analyze(window, max_segments, min_duration, max_duration)
                clips.extend(candidates)
            method = "llm" if llm_windows == len(windows) and windows else "mixed" if llm_windows else "heuristic"
        finally:
            unload_ollama_model(ollama_url, model)

    if not clips:
        on_progress(0.5, "Ollama недоступна — используется локальный эвристический анализ")
        clips = heuristic_analyze(transcript, max_segments, min_duration, max_duration)

    if is_cancelled():
        raise CancelledError()

    clips = _dedupe(clips, max_segments)
    if not clips and transcript.get("segments"):
        segs = transcript["segments"]
        clips = [{
            "start": float(segs[0]["start"]),
            "end": min(float(segs[-1]["end"]), float(segs[0]["start"]) + max_duration),
            "title": "Фрагмент",
            "reason": "Резервный выбор",
            "score": 5,
            "source": "fallback",
        }]

    on_progress(0.52, f"Выбрано фрагментов: {len(clips)} ({method})")
    return clips, method
