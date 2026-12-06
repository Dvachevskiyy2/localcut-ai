from __future__ import annotations

import math
from typing import Any, Callable

from .transcriber import CancelledError

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover
    cv2 = None
    np = None

_cascade = None
_mediapipe_detector = None
_mediapipe_broken = False


def _get_cascade():
    global _cascade
    if _cascade is not None:
        return _cascade
    if cv2 is None:
        return None
    path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    cascade = cv2.CascadeClassifier(path)
    if cascade.empty():
        return None
    _cascade = cascade
    return cascade


def _get_mediapipe():
    global _mediapipe_detector, _mediapipe_broken
    if _mediapipe_detector is not None or _mediapipe_broken:
        return _mediapipe_detector
    try:
        import mediapipe as mp

        _mediapipe_detector = mp.solutions.face_detection.FaceDetection(
            model_selection=0, min_detection_confidence=0.5
        )
    except Exception:
        _mediapipe_broken = True
        _mediapipe_detector = None
    return _mediapipe_detector


def _detect_faces(frame) -> list[tuple[int, int, int, int]]:
    h, w = frame.shape[:2]
    boxes: list[tuple[int, int, int, int]] = []

    detector = _get_mediapipe()
    if detector is not None:
        try:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            result = detector.process(rgb)
            if result.detections:
                for det in result.detections:
                    bbox = det.location_data.relative_bounding_box
                    x = int(max(0.0, bbox.xmin) * w)
                    y = int(max(0.0, bbox.ymin) * h)
                    bw = int(bbox.width * w)
                    bh = int(bbox.height * h)
                    if bw > 10 and bh > 10:
                        boxes.append((x, y, bw, bh))
                if boxes:
                    return boxes
        except Exception:
            pass

    cascade = _get_cascade()
    if cascade is not None:
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            scale = 1.0
            if max(h, w) > 720:
                scale = 720.0 / max(h, w)
                gray = cv2.resize(gray, (int(w * scale), int(h * scale)))
            found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5,
                                            minSize=(30, 30))
            for (x, y, bw, bh) in found:
                boxes.append((int(x / scale), int(y / scale), int(bw / scale), int(bh / scale)))
        except Exception:
            pass
    return boxes


def analyze_segment_faces(
    video_path: str,
    start: float,
    end: float,
    face_fps: float,
    on_progress: Callable[[float], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    result = {"face_x": 0.5, "keyframes": [], "faces_found": 0, "samples": 0}
    if cv2 is None or np is None:
        return result

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return result

    duration = max(0.05, end - start)
    step = 1.0 / max(0.25, face_fps)
    max_samples = 150
    step = max(step, duration / max_samples)

    xs: list[float] = []
    times: list[float] = []
    t = 0.0
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000.0)
        while t < duration:
            if is_cancelled and is_cancelled():
                raise CancelledError()
            ok, frame = cap.read()
            if not ok:
                break
            boxes = _detect_faces(frame)
            if boxes:
                h, w = frame.shape[:2]
                bx, by, bw, bh = max(boxes, key=lambda b: b[2] * b[3])
                cx = (bx + bw / 2.0) / max(1, w)
                xs.append(float(min(1.0, max(0.0, cx))))
                times.append(t)
            if on_progress:
                on_progress(min(1.0, t / duration))
            target_ms = (start + t + step) * 1000.0
            cap.set(cv2.CAP_PROP_POS_MSEC, target_ms)
            t += step
    finally:
        cap.release()

    result["samples"] = len(times)
    result["faces_found"] = len(xs)
    if not xs:
        return result

    smooth: list[float] = []
    window = 3
    for i in range(len(xs)):
        lo = max(0, i - window)
        hi = min(len(xs), i + window + 1)
        smooth.append(sum(xs[lo:hi]) / (hi - lo))

    result["face_x"] = round(float(sorted(xs)[len(xs) // 2]), 4)

    keyframes = list(zip(times, smooth))
    if len(keyframes) > 40:
        stride = math.ceil(len(keyframes) / 40)
        keyframes = keyframes[::stride]
    result["keyframes"] = [
        [round(float(t), 2), round(float(x), 4)] for t, x in keyframes
    ]
    return result
