"""Local OCR (RapidOCR / onnxruntime). The engine loads lazily, once per process."""

import threading
from typing import Protocol


class OcrEngine(Protocol):
    def __call__(self, image: bytes) -> list[str]: ...


_lock = threading.Lock()
_engine: OcrEngine | None = None


def get_engine() -> OcrEngine:
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR

            rapid = RapidOCR()

            def run(image: bytes) -> list[str]:
                result, _ = rapid(image)
                return [str(line[1]) for line in (result or []) if str(line[1]).strip()]

            _engine = run
        return _engine
