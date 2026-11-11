import numpy as np
import pytest

from panel.library import embed


def test_blob_roundtrip():
    v = np.random.default_rng(1).standard_normal(embed.DIM).astype(np.float32)
    b = embed.to_blob(v)
    assert isinstance(b, bytes) and len(b) == embed.DIM * 4
    back = embed.from_blob(b)
    assert back.dtype == np.float32 and np.array_equal(back, v)


def test_query_prefix_added(monkeypatch):
    seen = []

    class Rec:
        model_id = "rec"

        def embed(self, texts):
            seen.extend(texts)
            return np.ones((len(texts), embed.DIM), dtype=np.float32)

    monkeypatch.setattr(embed, "get_embedder", lambda: Rec())
    vec = embed.embed_query("光伏")
    assert seen == [embed.QUERY_PREFIX + "光伏"]
    assert vec.shape == (embed.DIM,)


def test_missing_model_raises_model_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(embed, "model_dir", lambda: tmp_path / "nope")
    with pytest.raises(embed.ModelMissing, match="向量模型文件缺失"):
        embed.OnnxEmbedder().embed(["x"])


def test_fake_embedder_similarity_order():
    e = embed.get_embedder()  # conftest fake
    q, a, b = e.embed(["光伏组件价格下跌", "光伏组件价格大幅下跌", "白酒渠道库存去化"])
    assert e.embed(["x"]).shape == (1, embed.DIM)
    assert float(np.linalg.norm(q)) == pytest.approx(1.0, abs=1e-5)
    assert float(q @ a) > float(q @ b)
    assert np.array_equal(e.embed(["光伏组件价格下跌"])[0], q)
