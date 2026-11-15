from panel.industry_research.framework import fund_points, point, points_for, POINTS


def test_framework_points_match_appendix_a():
    assert len(POINTS) == 11 and all(p.query for p in POINTS)
    assert point("4-2").question.startswith("量价齐升 / 以价换量 / 量价齐跌")
    assert "1-4" not in [p.id for p in points_for("industry")]
    assert len(points_for("stock")) == 11
    assert point("1-4").scope == "company" and point("4-3").scope == "market"
    assert point("1-1").title == "产业链结构" and point("4-3").materials == "无（程序数据取不到时稍后重试）"


def test_fund_points_merge_materials():
    pts = fund_points(2)
    assert [p.id for p in pts] == ["2-1", "2-2", "2-3", "2-4"]
    assert [p.title for p in pts] == ["产业链", "供需", "竞争格局", "景气度"]
    assert "产业链结构图" in pts[0].materials and "各环节代表公司毛利率对比" in pts[0].materials
    assert "无（" not in pts[3].materials and pts[3].scope == "market"
    assert pts[3].materials.count("该行业月度价格、产量、库存、开工率数据") == 1
    four = fund_points(1)[3].materials
    assert "同 4-1" not in four and "该行业月度价格、产量、库存、开工率数据" in four
