import json
from pathlib import Path

import pytest

from panel.ai import guard
from panel.llm.client import estimate_tokens

FIXTURE = Path(__file__).parent / "fixtures" / "guard" / "known_answer.json"


def _sources(items: list[dict]) -> list[guard.Source]:
    return [guard.Source(**item) for item in items]


def test_verify_known_answer_set():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(cases) >= 20
    for case in cases:
        checks = guard.verify(case["text"], _sources(case["sources"]))
        got = []
        for check in checks:
            item = {"raw": check.raw, "status": check.status}
            if check.reason is not None:
                item["reason"] = check.reason
            got.append(item)
        assert got == case["expect"], case["text"]


def test_extract_ignores_citation_and_list_markers():
    assert [n[2] for n in guard.extract_numbers("1. 茅台收涨 1.29%[2]")] == ["1.29%"]


def test_unit_conversion_yi_to_yuan():
    sources = [
        guard.Source(
            id=1,
            kind="market",
            title="财务数据",
            time="2026-10-30",
            text="营业收入 120000000",
        )
    ]
    checks = guard.verify("营收 1.2 亿元[1]", sources)
    assert len(checks) == 1
    assert checks[0].raw == "1.2 亿元"
    assert checks[0].unit == "亿元"
    assert checks[0].status == "verified"
    assert checks[0].reason is None


def test_number_only_in_source_title_is_verified():
    sources = [
        guard.Source(
            id=1,
            kind="news",
            title="三季度营收增长 15%",
            time="2026-10-30 07:30:00",
            text="公司发布三季报。",
        )
    ]
    checks = guard.verify("营收增长 15%[1]。", sources)
    assert len(checks) == 1
    assert checks[0].raw == "15%"
    assert checks[0].status == "verified"
    assert checks[0].reason is None


def test_currency_and_time_units_do_not_cross_match():
    usd = guard.verify(
        "营收 1.2 亿美元[1]。",
        [guard.Source(id=1, kind="market", title="财务", time="2026-10-30", text="营收 1.2 亿元")],
    )
    years = guard.verify(
        "项目周期 3 年[1]。",
        [guard.Source(id=1, kind="notice", title="项目", time="2026-10-30", text="项目周期 3 个月")],
    )
    assert [check.status for check in usd] == ["unverified"]
    assert [check.status for check in years] == ["unverified"]


def test_strip_unverified_replaces_only_bad_numbers():
    sources = [
        guard.Source(
            id=1,
            kind="market",
            title="财务数据",
            time="2026-10-30",
            text="营业收入 120000000",
        )
    ]
    text = "营收 1.2 亿元[1]，利润 3.4 亿元[1]。"
    checks = guard.verify(text, sources)
    assert [c.status for c in checks] == ["verified", "unverified"]
    assert guard.strip_unverified(text, checks) == (
        "营收 1.2 亿元[1]，利润 〔未核实数字已删除〕[1]。"
    )


def test_parse_json_tolerates_code_fence_and_prose():
    fenced = '以下是结果：\n```json\n{"a": 1, "b": [2, 3]}\n```\n请查收。'
    assert guard.parse_json(fenced) == {"a": 1, "b": [2, 3]}
    assert guard.parse_json("结果：[1, 2, 3] 完毕") == [1, 2, 3]
    with pytest.raises(ValueError):
        guard.parse_json("这里没有任何 JSON。")


def test_system_prompt_contains_rules():
    prompt = guard.SYSTEM_PROMPT
    assert "[n]" in prompt
    assert "[1][3]" in prompt
    assert "资料中未提及" in prompt
    assert "分析：" in prompt
    assert "不要编造来源编号" in prompt


def test_select_sources_respects_budget_and_priority():
    a = guard.Source(id=3, kind="news", title="A", time="2026-10-30", text="甲" * 40)
    b = guard.Source(id=1, kind="news", title="B", time="2026-10-30", text="乙" * 40)
    c = guard.Source(id=2, kind="news", title="C", time="2026-10-30", text="丙" * 40)
    priority = {3: 1, 1: 2, 2: 3}
    budget = estimate_tokens(guard.format_sources([a, b]))
    assert estimate_tokens(guard.format_sources([a, b, c])) > budget

    selected, omitted = guard.select_sources(
        [a, b, c], budget, lambda s: (priority[s.id],)
    )
    assert [s.id for s in selected] == [3, 1]
    assert omitted == 1


def test_format_sources_briefs_long_news():
    news = guard.Source(
        id=1,
        kind="news",
        title="长新闻",
        time="2026-10-30",
        text="第一句包含 1.2%。" + "无关内容。" * 100,
        keywords=["茅台"],
    )
    data = guard.Source(
        id=2,
        kind="market",
        title="收盘",
        time="2026-10-30",
        text="道指 42350 点",
        fields={"道指": "42350 点", "涨跌幅": "0.85%", "说明": "数" * 200},
    )
    out = guard.format_sources([news, data])
    assert "【资料 1】news｜2026-10-30｜长新闻" in out
    news_block = out.split("【资料 2】")[0]
    news_body = news_block.split("\n", 1)[1].strip()
    assert len(news_body) <= 300
    assert "道指: 42350 点" in out
    assert "说明: " + "数" * 200 in out


def test_brief_text_prefers_sentences_with_numbers_and_keywords():
    text = "开头无关。中间有 3 个。结尾无关。"
    primary = "中间有 3 个。"
    limit = len(primary) + len("开头无关。")
    out = guard.brief_text(text, [], limit=limit)
    assert out == primary + "开头无关。"
    assert len(out) <= limit

    news = "今天天气很好。茅台收涨 1.29%。行业整体走弱。"
    preferred = "茅台收涨 1.29%。"
    out = guard.brief_text(news, ["茅台"], limit=len(preferred))
    assert out == preferred


# ---- 实测漏匹配（2026-11-04 用户晨报，17/18 个被误删的数字） ----


def _market(text: str, title: str = "NYMEX原油") -> list[guard.Source]:
    return [guard.Source(id=1, kind="market", title=title, time="2026-11-04", text=text)]


def _statuses(text: str, sources) -> dict[str, str]:
    return {c.raw: c.status for c in guard.verify(text, sources)}


def test_down_words_match_negative_source_numbers():
    src = _market("最新价: 95.638 涨跌: -0.45 涨跌幅: -0.47%")
    assert _statuses("原油跌0.45，跌幅0.47%[1]", src) == {"0.45": "verified", "0.47%": "verified"}
    assert _statuses("道指下跌0.47%[1]", src)["0.47%"] == "verified"
    assert _statuses("收跌0.47%[1]", src)["0.47%"] == "verified"


def test_direction_is_still_checked():
    src = _market("涨跌: -0.45 涨跌幅: -0.47%")
    # 写反了方向不能核实
    assert _statuses("原油涨0.45，涨幅0.47%[1]", src) == {"0.45": "unverified", "0.47%": "unverified"}
    # “涨跌幅”不是方向词；来源是正数时照常核实
    up = _market("涨跌: 207.69 涨跌幅: 0.83%")
    assert _statuses("纳指涨跌幅0.83%[1]", up)["0.83%"] == "verified"
    assert _statuses("纳指跌0.83%[1]", up)["0.83%"] == "unverified"


def test_scale_declared_in_source_title_matches_bare_numbers():
    src = _market("事件: 美国API原油库存变动(万桶) 公布: -526.7 预期: None 前值: -203.1",
                  title="美国截至10月30日当周API原油库存变动(万桶)")
    got = _statuses("API原油库存变动公布-526.7万桶，前值-203.1万桶[1]", src)
    assert got == {"-526.7万": "verified", "-203.1万": "verified"}


def test_scale_without_declaration_still_needs_real_magnitude():
    src = _market("公布: 142.7", title="某指标")  # 没写“(万…)”，142.7 万 ≠ 142.7
    assert _statuses("公布142.7万桶[1]", src)["142.7万"] == "unverified"


def test_level_after_down_word_is_not_a_change():
    # “降至 / 跌至 / 跌破”后面是降到的水平，来源里是正数
    src = _market("SPDR黄金持仓: 1037.66 吨，前值 1040.51", title="SPDR黄金持仓")
    assert _statuses("SPDR黄金持仓降至1037.66吨[1]", src)["1037.66"] == "verified"
    assert _statuses("持仓跌至1037.66吨[1]", src)["1037.66"] == "verified"
    idx = _market("收盘: 3990.5", title="上证指数")
    assert _statuses("上证跌破3990.5点[1]", idx)["3990.5点"] == "verified"


def _fields_source(sid, title, fields):
    return guard.Source(id=sid, kind="market", title=title, time="2026-11-04", text="", fields=fields)


def test_clause_without_citation_uses_item_citations():
    """2026-11-04 复盘：模型把编号写在整段末尾，分号前那半句没有编号；数字在同条引用的来源里都有。"""
    text = (
        "行业板块中半导体涨10.55%、贵金属涨10.08%，半导体净流入236.12亿；"
        "白酒跌1.68%、饮料制造跌1.47% [103][104]"
    )
    sources = [
        _fields_source(103, "行业板块涨跌幅排名", {"领涨1": "半导体 +10.55%", "领涨2": "贵金属 +10.08%",
                                       "领跌1": "白酒 -1.68%", "领跌2": "饮料制造 -1.47%"}),
        _fields_source(104, "行业资金流向排名", {"净流入1": "半导体 +236.12亿元"}),
    ]
    checks = guard.verify(text, sources)
    assert [(c.raw, c.status) for c in checks] == [
        ("10.55%", "verified"),
        ("10.08%", "verified"),
        ("236.12亿", "verified"),
        ("1.68%", "verified"),
        ("1.47%", "verified"),
    ]
    assert checks[0].cited == [103, 104]


def test_item_citation_fallback_still_rejects_numbers_not_in_sources():
    text = "半导体涨12.3%；白酒跌1.68% [103]"
    sources = [_fields_source(103, "行业板块涨跌幅排名", {"领涨1": "半导体 +10.55%", "领跌1": "白酒 -1.68%"})]
    checks = {c.raw: c for c in guard.verify(text, sources)}
    assert checks["12.3%"].status == "unverified"
    assert checks["12.3%"].reason == guard.REASON_NOT_FOUND
    assert checks["1.68%"].status == "verified"


def test_system_prompt_asks_citation_in_every_clause():
    assert "每个分句" in guard.SYSTEM_PROMPT


def test_format_sources_marks_field_numbers():
    market = _fields_source(103, "行业板块涨跌幅排名", {"领涨1": "半导体 +10.55%"})
    news = guard.Source(id=5, kind="flash", title="快讯", time=None, text="营收增长 20%")
    assert "半导体 +10.55%〔F103-1〕" in guard.format_sources([market])
    assert "〔F" not in guard.format_sources([news])


def test_format_sources_budget_counts_placeholders():
    market = _fields_source(103, "行业板块涨跌幅排名", {f"领涨{i}": f"板块{i} +{i}.5%" for i in range(1, 9)})
    header = f"【资料 103】market｜2026-11-04｜行业板块涨跌幅排名"
    plain = header + "\n" + "\n".join(f"{k}: {v}" for k, v in market.fields.items())
    assert estimate_tokens(guard.format_sources([market])) > estimate_tokens(plain)


def test_system_prompt_mentions_placeholders():
    assert "〔F编号〕" in guard.SYSTEM_PROMPT


def test_normalize_citations_comma_list():
    n = guard.normalize_citations
    assert n("营收18.6亿元[1, 2]。") == "营收18.6亿元[1][2]。"
    assert n("a[1,2]b[3 ， 4]c[5、6]") == "a[1][2]b[3][4]c[5][6]"


def test_normalize_citations_range():
    n = guard.normalize_citations
    for dash in "-–—~～":
        assert n(f"x[1{dash}3]") == "x[1][2][3]"
    assert n("x[1, 3-5]") == "x[1][3][4][5]"


def test_normalize_citations_fullwidth():
    n = guard.normalize_citations
    assert n("x【1】y［2］") == "x[1]y[2]"
    assert n("x【1,2】") == "x[1][2]"
    assert n("x【1-2】") == "x[1][2]"


def test_normalize_citations_leaves_placeholders_and_plain():
    n = guard.normalize_citations
    for s in ("x[12]", "〔F1-2〕", "〔1〕", "共3-5家，增长12%", "[2026年]报告", "[2026-2027]"):
        assert n(s) == s


def test_normalize_citations_range_too_wide_unchanged():
    assert guard.normalize_citations("x[1-30]") == "x[1-30]"
    assert guard.normalize_citations("x[5-3]") == "x[5-3]"


def test_normalize_citations_leaves_thousands_separators():
    n = guard.normalize_citations
    for s in ("区间[1,000]", "[3,000, 3,200]", "x[01]", "x[0]", "x[1, 000]"):
        assert n(s) == s
    assert n("x[1, 2]") == "x[1][2]"
