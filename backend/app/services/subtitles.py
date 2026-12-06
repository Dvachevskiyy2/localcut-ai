from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_WORDS_PER_LINE = 4
MAX_CHARS_PER_LINE = 24
MAX_LINE_DURATION = 3.6
PAUSE_BREAK = 0.65

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,78,&H00FFFFFF,&H0000D7FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,4,1.5,2,40,40,190,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _clean(text: str) -> str:
    text = (text or "").replace("\\", "/").replace("\n", " ").replace("{", "(").replace("}", ")")
    return text.strip()


def _collect_words(transcript: dict[str, Any], start: float, end: float) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in transcript.get("segments", []):
        seg_start = float(seg.get("start", 0))
        seg_end = float(seg.get("end", 0))
        if seg_end < start or seg_start > end:
            continue
        seg_words = seg.get("words") or []
        if seg_words:
            for word in seg_words:
                ws = float(word.get("start", seg_start))
                we = float(word.get("end", ws + 0.25))
                if we <= start or ws >= end:
                    continue
                text = _clean(word.get("word", ""))
                if text:
                    words.append({"start": max(start, ws), "end": min(end, max(we, ws + 0.08)),
                                  "text": text})
        else:
            text = _clean(seg.get("text", ""))
            if not text:
                continue
            parts = text.split()
            if not parts:
                continue
            per = (seg_end - seg_start) / len(parts)
            for i, part in enumerate(parts):
                ws = seg_start + i * per
                if ws + per <= start or ws >= end:
                    continue
                words.append({"start": max(start, ws),
                              "end": min(end, ws + per), "text": part})
    words.sort(key=lambda w: w["start"])
    return words


def _group_lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for word in words:
        if current:
            gap = word["start"] - current[-1]["end"]
            too_long = len(current) >= MAX_WORDS_PER_LINE
            too_wide = sum(len(w["text"]) + 1 for w in current) + len(word["text"]) > MAX_CHARS_PER_LINE
            too_slow = word["end"] - current[0]["start"] > MAX_LINE_DURATION
            ends_sentence = current[-1]["text"].endswith((".", "!", "?", ",", ":", ";"))
            if gap > PAUSE_BREAK or too_long or too_wide or too_slow or ends_sentence:
                lines.append(current)
                current = []
        current.append(word)
    if current:
        lines.append(current)
    return lines


def write_ass(
    transcript: dict[str, Any],
    start: float,
    end: float,
    target: Path,
    font_size: int = 78,
    margin_v: int = 190,
    highlight_color: str = "&H0000D7FF",
    karaoke: bool = True,
) -> Path:
    header = ASS_HEADER.replace("Fontsize, ", f"Fontsize, ")
    header = header.replace("Arial,78,&H00FFFFFF,&H0000D7FF", f"Arial,{font_size},&H00FFFFFF,{highlight_color}")
    header = header.replace("40,40,190,1", f"40,40,{margin_v},1")

    words = _collect_words(transcript, start, end)
    lines = _group_lines(words)
    events: list[str] = []
    for line_idx, line in enumerate(lines):
        line_start = line[0]["start"]
        line_end = min(end, line[-1]["end"] + 0.12)
        if line_idx + 1 < len(lines):
            next_line_start = lines[line_idx + 1][0]["start"]
            if next_line_start > line_start:
                line_end = min(line_end, max(line[-1]["end"], next_line_start - 0.02))
        line_end = min(end, max(line_start + 0.01, line_end))
        parts: list[str] = []
        for i, word in enumerate(line):
            next_start = line[i + 1]["start"] if i + 1 < len(line) else line_end
            dur_cs = max(5, int(round((next_start - word["start"]) * 100)))
            parts.append((f"{{\\k{dur_cs}}}" if karaoke else "") + _clean(word['text']))
        text = "{\\fad(70,70)}" + " ".join(parts)
        events.append(
            f"Dialogue: 0,{_ass_time(line_start - start)},{_ass_time(line_end - start)},"
            f"Default,,0,0,0,,{text}"
        )

    target.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return target


def write_srt(transcript: dict[str, Any], start: float, end: float, target: Path) -> Path:
    words = _collect_words(transcript, start, end)
    lines = _group_lines(words)
    blocks: list[str] = []
    for idx, line in enumerate(lines, 1):
        line_start = line[0]["start"] - start
        line_end = min(end, line[-1]["end"] + 0.12) - start
        if idx < len(lines):
            next_line_start = lines[idx][0]["start"] - start
            if next_line_start > line_start:
                line_end = min(line_end, max(line[-1]["end"] - start, next_line_start - 0.02))
        line_end = min(end - start, max(line_start + 0.01, line_end))

        def fmt(t: float) -> str:
            total_ms = max(0, round(t * 1000))
            h, total_ms = divmod(total_ms, 3600000)
            m, total_ms = divmod(total_ms, 60000)
            s, ms = divmod(total_ms, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

        blocks.append(
            f"{idx}\n{fmt(line_start)} --> {fmt(line_end)}\n"
            + " ".join(w["text"] for w in line)
            + "\n"
        )
    target.write_text("\n".join(blocks), encoding="utf-8")
    return target
