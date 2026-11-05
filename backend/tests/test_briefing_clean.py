"""晨报只保留已核实数字（用户 2026-11-04）：生成、显示旧晨报、归档都经过同一个清理。"""

from panel.ai import guard
from panel.briefing.clean import clean_record

SOURCES = [
    {"id": 1, "kind": "news", "title": "业绩", "time": None, "text": "营业收入 120000000 元，净利润 5 亿元。",
     "url": None, "fields": None, "keywords": []},
    {"id": 2, "kind": "news", "title": "公告", "time": None, "text": "毛利 20 亿元。", "url": None,
     "fields": None, "keywords": []},
]


def _record(content: dict) -> dict:
    return {"day": "2026-11-04", "status": "done", "sources": SOURCES, "content": content}


def _content() -> dict:
    return {
        "highlights": {
            "items": [
                {"text": "营收 1.2 亿元 [1]，利润 9.9 亿元 [1]。", "checks": [], "consistent": False,
                 "consistency_reason": "资料写的是净利润 5 亿元 [1]，不是 9.9 亿元。"},
            ],
            "error": None,
            "consistency_done": True,
        },
        "holdings": [
            {
                "instrument": {"kind": "stock", "code": "600519", "name": "贵州茅台"},
                "news": [{"source": 2, "title": "公告", "impact": "毛利 20 亿元，涨 30% [2]", "checks": []}],
                "summary": {"text": "毛利 20 亿元 [2]，增速 15%", "stance": "利好", "checks": []},
            }
        ],
        "verification": {"total": 9, "verified": 4, "unverified": 5},
        "stripped": True,
    }


def test_every_ai_text_keeps_only_verified_numbers():
    out = clean_record(_record(_content()))
    hl = out["content"]["highlights"]["items"][0]
    assert hl["text"] == f"营收 1.2 亿元 [1]，利润 {guard.DELETED_MARK} [1]。"
    # 复核理由也逐个核对：5 亿元在来源里，9.9 亿元不在
    assert hl["consistency_reason"] == f"资料写的是净利润 5 亿元 [1]，不是 {guard.DELETED_MARK}。"
    news = out["content"]["holdings"][0]["news"][0]
    assert news["impact"] == f"毛利 20 亿元，涨 {guard.DELETED_MARK} [2]"
    summary = out["content"]["holdings"][0]["summary"]
    assert summary["text"] == f"毛利 20 亿元 [2]，增速 {guard.DELETED_MARK}"
    # 剩下的数字全部已核实，偏移对得上清理后的文字
    for item in (hl, news, summary):
        text = item.get("text") or item.get("impact")
        assert all(c["status"] == "verified" for c in item["checks"])
        assert all(text[c["start"]:c["end"]] == c["raw"] for c in item["checks"])
    v = out["content"]["verification"]
    assert v == {"total": 3, "verified": 3, "unverified": 0, "removed": 4}
    assert "stripped" not in out["content"]


def test_clean_is_idempotent_and_does_not_touch_input():
    record = _record(_content())
    once = clean_record(record)
    twice = clean_record(once)
    assert twice["content"] == once["content"]
    assert twice["content"]["verification"]["removed"] == 4  # 不会因为再清理一次而丢掉计数
    assert record["content"]["highlights"]["items"][0]["text"].endswith("9.9 亿元 [1]。")


def test_clean_strips_focus_and_headline_numbers():
    content = {
        "headline": {"text": "营收 1.2 亿元 [1]，利润 9.9 亿元 [1]", "checks": []},
        "focus": {"items": [{"source": 2, "analysis": {"text": "分析：毛利 20 亿元，涨 30% [2]", "checks": []}},
                            {"source": 1, "analysis": None}], "error": None},
        "watch": {"items": [{"text": "关注增速 15% [2]", "checks": []}], "error": None},
        "review": {"items": [{"text": "旧事项", "from": "close", "verdict": "应验",
                              "reason": {"text": "净利润 5 亿元 [1]，不是 9.9 亿元 [1]", "checks": []}}], "error": None},
        "angles": [{"key": "a", "analysis": {"text": "分析：毛利 20 亿元 [2]，增速 15%", "checks": []}}],
        "verification": {"total": 0, "verified": 0, "unverified": 0},
    }
    out = clean_record(_record(content))["content"]
    assert out["headline"]["text"] == f"营收 1.2 亿元 [1]，利润 {guard.DELETED_MARK} [1]"
    assert out["focus"]["items"][0]["analysis"]["text"] == f"分析：毛利 20 亿元，涨 {guard.DELETED_MARK} [2]"
    assert out["focus"]["items"][1]["analysis"] is None
    assert out["watch"]["items"][0]["text"] == f"关注增速 {guard.DELETED_MARK} [2]"
    assert out["review"]["items"][0]["reason"]["text"] == f"净利润 5 亿元 [1]，不是 {guard.DELETED_MARK} [1]"
    assert out["angles"][0]["analysis"]["text"] == f"分析：毛利 20 亿元 [2]，增速 {guard.DELETED_MARK}"
    # 未核实：9.9、30%、15%、9.9、15% 共 5 个
    assert out["verification"]["removed"] == 5
    assert out["verification"]["unverified"] == 0
    assert out["headline"]["checks"] and all(c["status"] == "verified" for c in out["headline"]["checks"])
    assert clean_record(_record(out))["content"] == out  # 幂等


def test_clean_old_record_without_new_keys():
    old = {
        "highlights": {"items": [{"text": "营收 1.2 亿元 [1]", "checks": []}], "error": None},
        "holdings": [],
        "verification": {"total": 0, "verified": 0, "unverified": 0},
    }
    out = clean_record(_record(old))["content"]
    assert set(out) == {"highlights", "holdings", "verification"}
    assert out["verification"]["removed"] == 0


MARKET = {"id": 103, "kind": "market", "title": "行业板块涨跌幅排名", "time": "2026-11-04", "text": "",
          "url": None, "fields": {"领涨1": "半导体 +10.55%", "领涨2": "贵金属 +10.08%", "领跌1": "白酒 -1.68%"},
          "keywords": []}


def _placeholder_record(text: str) -> dict:
    return {"day": "2026-11-04", "status": "done", "sources": [MARKET],
            "content": {"highlights": {"items": [{"text": text, "checks": []}], "error": None}}}


def test_clean_fills_placeholders_then_verifies():
    out = clean_record(_placeholder_record("半导体〔F103-1〕领涨，白酒〔F103-3〕领跌"))
    item = out["content"]["highlights"]["items"][0]
    assert item["text"] == "半导体+10.55%[103]领涨，白酒-1.68%[103]领跌"
    assert [c["status"] for c in item["checks"]] == ["verified", "verified"]
    assert out["content"]["verification"]["removed"] == 0


def test_clean_unknown_placeholder_counts_removed():
    out = clean_record(_placeholder_record("半导体领涨〔F999-1〕，白酒跌〔F103-3〕"))
    item = out["content"]["highlights"]["items"][0]
    assert item["text"] == "半导体领涨，白酒跌1.68%[103]"
    assert out["content"]["verification"]["removed"] == 1


def test_clean_without_placeholders_unchanged():
    first = clean_record(_record(_content()))
    again = clean_record(first)
    assert again["content"] == first["content"]


def test_clause_citing_missing_source_is_dropped():
    """引用不存在的来源的分句是编造的：整句删掉，而不只是删数字（2026-11-05）。"""
    out = clean_record(_placeholder_record(
        "电网设备板块早盘异动，顺钠股份涨停[106]；半导体〔F103-1〕领涨，分析：板块催化延续"))
    item = out["content"]["highlights"]["items"][0]
    assert item["text"] == "电网设备板块早盘异动，半导体+10.55%[103]领涨，分析：板块催化延续"
    assert "106" not in item["text"]
