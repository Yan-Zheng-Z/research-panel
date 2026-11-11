"""Manual check against the real model files. Run with PANEL_REAL_MODELS=1."""

import os

import numpy as np
import pytest

from panel.library import embed

pytestmark = pytest.mark.skipif(
    os.environ.get("PANEL_REAL_MODELS") != "1" or not (embed.model_dir() / "model_quantized.onnx").exists(),
    reason="需要 PANEL_REAL_MODELS=1 且模型文件存在",
)


def test_real_embedding_ranks_related_text_higher():
    e = embed.OnnxEmbedder()
    q = e.embed([embed.QUERY_PREFIX + "光伏组件价格下跌"])[0]
    docs = e.embed(["硅料价格持续走低，组件厂商盈利承压", "多晶硅产能过剩导致产业链降价", "白酒渠道库存去化，茅台批价企稳", "央行降准释放流动性"])
    assert docs.shape == (4, embed.DIM) and docs.dtype == np.float32
    scores = docs @ q
    assert min(scores[0], scores[1]) > max(scores[2], scores[3])


def test_real_ocr_reads_number():
    import io

    from PIL import Image, ImageDraw, ImageFont
    from rapidocr_onnxruntime import RapidOCR

    img = Image.new("RGB", (900, 160), "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 40)
    d.text((20, 20), "贵州茅台2025年三季度营收1309.04亿元", fill="black", font=f)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    res, _ = RapidOCR()(buf.getvalue())
    assert "1309.04" in "".join(str(r[1]) for r in (res or []))
