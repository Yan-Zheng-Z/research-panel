from panel.ai import facts
from panel.ai.guard import Source


def _src(sid=103, fields=None):
    return Source(
        id=sid,
        kind="market",
        title="行业板块涨跌幅排名",
        time="2026-11-04",
        text="",
        fields=fields
        if fields is not None
        else {"领涨1": "半导体 +10.55%", "领涨2": "贵金属 +10.08%", "领跌1": "白酒 -1.68%"},
    )


def test_facts_of_numbers_in_field_order():
    assert facts.facts_of(_src()) == [
        ("〔F103-1〕", "+10.55%"),
        ("〔F103-2〕", "+10.08%"),
        ("〔F103-3〕", "-1.68%"),
    ]


def test_facts_of_ignores_sources_without_fields():
    news = Source(id=5, kind="flash", title="快讯", time=None, text="营收增长 20%")
    assert facts.facts_of(news) == []


def test_annotate_fields_inserts_placeholders():
    assert facts.annotate_fields(_src()) == {
        "领涨1": "半导体 +10.55%〔F103-1〕",
        "领涨2": "贵金属 +10.08%〔F103-2〕",
        "领跌1": "白酒 -1.68%〔F103-3〕",
    }


def test_fill_replaces_with_value_and_citation():
    text, removed = facts.fill("半导体〔F103-1〕领涨", [_src()])
    assert (text, removed) == ("半导体+10.55%[103]领涨", 0)


def test_fill_unknown_placeholder_removed():
    text, removed = facts.fill("半导体领涨〔F999-1〕，主线延续", [_src()])
    assert (text, removed) == ("半导体领涨，主线延续", 1)


def test_fill_no_duplicate_citation():
    text, _ = facts.fill("半导体〔F103-1〕[103]领涨", [_src()])
    assert text == "半导体+10.55%[103]领涨"


def test_fill_drops_sign_after_direction_word():
    up, _ = facts.fill("半导体涨〔F103-1〕", [_src()])
    down, _ = facts.fill("白酒跌〔F103-3〕", [_src()])
    assert up == "半导体涨10.55%[103]"
    assert down == "白酒跌1.68%[103]"


def test_fill_keeps_negative_sign_without_direction_word():
    text, _ = facts.fill("白酒〔F103-3〕", [_src()])
    assert text == "白酒-1.68%[103]"


def test_fill_without_placeholders_is_identity():
    assert facts.fill("没有占位符 1.5%[103]", [_src()]) == ("没有占位符 1.5%[103]", 0)


def test_non_value_fields_get_no_placeholders():
    macro = Source(id=7, kind="macro", title="CPI", time=None, text="", fields={
        "时间": "2026-11-04 20:30", "地区": "美国", "事件": "10月CPI年率", "公布": "3.1%",
        "预期": "3.0%", "前值": "2.9%", "重要性": 3})
    assert facts.facts_of(macro) == [("〔F7-1〕", "3.1%"), ("〔F7-2〕", "3.0%"), ("〔F7-3〕", "2.9%")]
    shown = facts.annotate_fields(macro)
    assert shown["时间"] == "2026-11-04 20:30"
    assert shown["事件"] == "10月CPI年率"
    assert shown["公布"] == "3.1%〔F7-1〕"


def test_fill_keeps_sign_after_neutral_words():
    for word in ("涨跌", "止跌", "止涨"):
        text, _ = facts.fill(f"白酒{word}〔F103-3〕", [_src()])
        assert text == f"白酒{word}-1.68%[103]"


def _gold():
    return Source(id=92, kind="market", title="COMEX黄金", time=None, text="",
                  fields={"时间": "2026-11-05 09:11", "最新价": 4106.687, "涨跌幅": "0.83%"})


def test_fill_does_not_duplicate_number_the_model_already_wrote():
    """2026-11-05 晨报：模型照抄“数值〔F编号〕”，填完变成 4106.6874106.687 被误删。"""
    text, removed = facts.fill("COMEX黄金升至4106.687〔F92-1〕，涨跌幅0.83%〔F92-2〕", [_gold()])
    assert (text, removed) == ("COMEX黄金升至4106.687[92]，涨跌幅0.83%[92]", 0)


def test_fill_replaces_a_wrong_number_written_before_placeholder():
    text, _ = facts.fill("COMEX黄金升至4100〔F92-1〕", [_gold()])
    assert text == "COMEX黄金升至4106.687[92]"


def test_fill_keeps_model_number_with_space_before_placeholder():
    text, _ = facts.fill("涨跌幅 0.83% 〔F92-2〕", [_gold()])
    assert text == "涨跌幅 0.83%[92]"


def _inventory():
    return Source(id=7, kind="macro", title="COMEX黄金库存", time=None, text="",
                  fields={"事件": "COMEX黄金库存", "公布": "231246.7", "前值": "231413.18"})


def test_fill_normalizes_bracket_citations():
    """模型把出处写成〔7〕：按 [7] 处理，不再把编号当成无出处数字删掉（2026-11-05）。"""
    text, _ = facts.fill("均与资料〔7〕、〔8〕一致", [_inventory()])
    assert text == "均与资料[7]、[8]一致"


def test_fill_drops_placeholder_used_as_trailing_citation():
    """句末又写一遍〔F编号〕当出处：同一数值和出处前文已有，不再重复填数（2026-11-05）。"""
    text, removed = facts.fill(
        "库存降至〔F7-1〕、低于前值〔F7-2〕，需关注库存去化的扰动〔F7-1〕〔F7-2〕", [_inventory()]
    )
    assert text == "库存降至231246.7[7]、低于前值231413.18[7]，需关注库存去化的扰动"
    assert removed == 0


def test_fill_separates_adjacent_placeholders():
    # Real trial 2026-11-15: "分别为〔F15-4〕〔F15-5〕" became "0.15[15]-0.04[15]".
    text, removed = facts.fill("分别为〔F103-1〕〔F103-2〕〔F103-3〕。", [_src()])
    assert removed == 0
    assert text == "分别为+10.55%[103]、+10.08%[103]、-1.68%[103]。"


def test_fill_keeps_repeated_value_after_predicate():
    # Real trial 2026-11-15: "当日涨跌幅与近1个月涨跌幅同为〔F1-1〕，" lost its number.
    text, removed = facts.fill("领涨1为〔F103-1〕[103]；两者同为〔F103-1〕，", [_src()])
    assert removed == 0
    assert text == "领涨1为+10.55%[103]；两者同为+10.55%[103]，"
