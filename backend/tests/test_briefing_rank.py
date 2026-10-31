from panel.briefing.rank import top_market_news


def _item(title, text, time):
    return {"title": title, "text": text, "time": time}


def test_rank_top10_by_keyword_hits_then_time():
    keywords = {"stock:600519": ["贵州茅台", "茅台", "600519", "白酒"]}
    items = [
        _item("无关新闻", "今天的天气", "2026-10-30 09:00"),
        _item("茅台发布三季报", "白酒行业承压", "2026-10-30 08:00"),
        _item("贵州茅台获增持", "600519 获机构增持", "2026-10-30 07:00"),
        _item("白酒板块走强", "多家酒企上涨", "2026-10-30 10:00"),
    ]
    top = top_market_news(items, keywords, n=3)
    # "贵州茅台获增持" hits three terms; "茅台发布三季报" hits two (茅台 + 白酒);
    # the 白酒-only item hits once. Ties would be broken by the newer timestamp.
    assert [item["title"] for item in top] == [
        "贵州茅台获增持",
        "茅台发布三季报",
        "白酒板块走强",
    ]


def test_rank_keeps_newest_when_no_keyword_hits():
    keywords = {"stock:600519": ["贵州茅台"]}
    items = [
        _item("第一条", "无关", "2026-10-30 08:00"),
        _item("第二条", "无关", "2026-10-30 10:00"),
        _item("第三条", "无关", "2026-10-30 09:00"),
    ]
    top = top_market_news(items, keywords, n=2)
    assert [item["title"] for item in top] == ["第二条", "第三条"]
