"""Local embedding model (bge-small-zh-v1.5, int8 ONNX). Loads lazily, once per process."""

import sys
import threading
from pathlib import Path
from typing import Protocol

import numpy as np

MODEL_ID = "bge-small-zh-v1.5-int8@75c43b0"
DIM = 512
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
_BATCH = 16
_MAX_LEN = 512
_MODEL_FILE = "model_quantized.onnx"
_TOKENIZER_FILE = "tokenizer.json"


class ModelMissing(Exception):
    pass


class Embedder(Protocol):
    model_id: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def model_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "models" / "bge-small-zh-v1.5"
    return Path(__file__).resolve().parents[3] / "packaging" / "cache" / "models" / "bge-small-zh-v1.5"


class OnnxEmbedder:
    model_id = MODEL_ID

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session = None
        self._tokenizer = None
        self._input_names: set[str] = set()

    def _load(self) -> None:
        if self._session is not None:
            return
        d = model_dir()
        model, tok = d / _MODEL_FILE, d / _TOKENIZER_FILE
        if not model.is_file() or not tok.is_file():
            raise ModelMissing("向量模型文件缺失，请重新安装")
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(tok))
        tokenizer.enable_truncation(_MAX_LEN)
        tokenizer.enable_padding()
        session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self._input_names = {i.name for i in session.get_inputs()}
        self._tokenizer = tokenizer
        self._session = session

    def embed(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            self._load()
            parts = []
            for i in range(0, len(texts), _BATCH):
                enc = self._tokenizer.encode_batch(texts[i : i + _BATCH])
                feed = {
                    "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                }
                if "token_type_ids" in self._input_names:
                    feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
                cls = self._session.run(None, feed)[0][:, 0]
                norm = np.linalg.norm(cls, axis=1, keepdims=True)
                parts.append((cls / np.maximum(norm, 1e-12)).astype(np.float32))
        if not parts:
            return np.zeros((0, DIM), dtype=np.float32)
        return np.concatenate(parts, axis=0)


_singleton: Embedder | None = None
_singleton_lock = threading.Lock()


def get_embedder() -> Embedder:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = OnnxEmbedder()
        return _singleton


def embed_query(text: str) -> np.ndarray:
    return get_embedder().embed([QUERY_PREFIX + text])[0]


def to_blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def from_blob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)
