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


# ---- 改版：合并同一事件、分组（计划 2026-11-03 R2/R3） ----
from panel.briefing.rank import cluster, group_of  # noqa: E402


def _flash(title, time, source, content=None):
    return {"title": title, "content": content or title, "time": time, "source": source, "url": None}


def test_cluster_merges_same_event_from_two_outlets():
    items = [
        _flash("【快讯】费城半导体指数收涨2.3%，创三周新高", "2026-11-03 05:02:00", "财联社", "财联社正文"),
        _flash("费城半导体指数收涨2.3% 创三周新高", "2026-11-03 05:10:00", "东方财富", "东财正文"),
        _flash("央行开展3000亿元逆回购操作", "2026-11-03 09:15:00", "财联社"),
    ]
    groups = cluster(items)
    assert len(groups) == 2
    merged = next(g for g in groups if "费城" in g["title"])
    assert merged["outlets"] == ["东方财富", "财联社"]  # 主条目取最新，来源按时间新→旧
    assert merged["time"] == "2026-11-03 05:10:00"
    assert "【东方财富 05:10】东财正文" in merged["content"]
    assert "【财联社 05:02】财联社正文" in merged["content"]


def test_cluster_keeps_far_apart_or_different_titles():
    items = [
        _flash("费城半导体指数收涨2.3%", "2026-11-02 05:00:00", "财联社"),
        _flash("费城半导体指数收涨2.3%", "2026-11-03 05:00:00", "东方财富"),  # 相差 24 小时
        _flash("工信部：加快推动算力基础设施建设", "2026-11-03 07:40:00", "东方财富"),
    ]
    assert len(cluster(items)) == 3


def test_cluster_single_item_has_one_outlet():
    (g,) = cluster([_flash("某条快讯", "2026-11-03 07:00:00", "财联社", "正文")])
    assert g["outlets"] == ["财联社"] and g["content"] == "正文"


def test_group_of():
    terms = ["半导体", "020553"]
    assert group_of({"title": "费城半导体指数收涨", "content": ""}, terms) == "与持仓相关"
    assert group_of({"title": "央行开展逆回购操作", "content": ""}, terms) == "宏观政策"
    assert group_of({"title": "美国10月非农就业人数公布", "content": ""}, terms) == "宏观政策"
    assert group_of({"title": "某公司发布新品", "content": ""}, terms) == "其他要闻"
    assert group_of({"title": "某公司发布新品", "content": ""}, []) == "其他要闻"
