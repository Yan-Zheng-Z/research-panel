from panel.library.chunk import chunk
from panel.library.parse import Block


def T(text, page=None, heading=None, ocr=False):
    return Block(text, page, heading, "text", ocr)


def test_chunks_within_target_and_overlap():
    paras = [T("这是第%d段内容。" % i + "测试文字" * 20 + "。") for i in range(30)]
    cs = chunk(paras, title="文档")
    assert len(cs) > 3
    assert all(len(c["body"]) <= 800 for c in cs)
    assert all(len(c["body"]) >= 500 for c in cs[:-1])
    assert [c["seq"] for c in cs] == list(range(len(cs)))
    for a, b in zip(cs, cs[1:]):
        assert b["start"] < a["end"]  # overlap
        assert a["end"] - b["start"] <= 100
    doc = "\n\n".join(p.text for p in paras)
    assert all(c["body"] == doc[c["start"]:c["end"]] for c in cs)


def test_split_at_sentence_end():
    text = "".join("第%d句话内容比较长一些。" % i for i in range(200))
    cs = chunk([T(text)], title="t", overlap=0)
    assert len(cs) > 1
    assert all(c["body"].endswith("。") for c in cs)
    assert all(len(c["body"]) <= 800 for c in cs)


def test_table_kept_whole_or_split_with_header():
    small = Block("a | b\n1 | 2", None, None, "table", False, [["a", "b"], ["1", "2"]])
    cs = chunk([T("前文。"), small, T("后文。")], title="t")
    assert [c["block_kind"] for c in cs] == ["text", "table", "text"]
    assert cs[1]["body"] == "a | b\n1 | 2"
    assert cs[0]["end"] <= cs[1]["start"] and cs[2]["start"] >= cs[1]["end"]  # no overlap
    rows = [["名称", "数值"]] + [["行%d" % i, "x" * 60] for i in range(40)]
    big = Block("\n".join(" | ".join(r) for r in rows), None, None, "table", False, rows)
    cs = chunk([big], title="t")
    assert len(cs) > 1
    assert all(c["block_kind"] == "table" and c["body"].startswith("名称 | 数值") for c in cs)
    assert all(len(c["body"]) <= 800 for c in cs)
    body_rows = [ln for c in cs for ln in c["body"].split("\n") if ln.startswith("行")]
    assert len(body_rows) == 40


def test_heading_in_header():
    cs = chunk([T("甲。", heading="第一章 > 概述"), T("乙。", heading="第二章")], title="年报")
    assert [c["header"] for c in cs] == ["年报 · 第一章 > 概述", "年报 · 第二章"]
    assert chunk([T("丙。")], title="年报")[0]["header"] == "年报"


def test_page_recorded():
    cs = chunk([T("第一页文字。", page=1, heading="A"), T("第二页文字。", page=2, heading="B")], title="t")
    assert [c["page"] for c in cs] == [1, 2]


def test_ocr_mixed_marks_ocr():
    cs = chunk([T("原生。", page=1), T("识别。", page=1, ocr=True)], title="t")
    assert len(cs) == 1 and cs[0]["ocr"] == 1


def test_table_single_header_per_chunk():
    rows = [["名称", "数值"]] + [["行%d" % i, "x" * 60] for i in range(40)]
    big = Block("\n".join(" | ".join(r) for r in rows), None, None, "table", False, rows)
    for c in chunk([big], title="t"):
        assert c["body"].split("\n").count("名称 | 数值") == 1
        assert len(c["body"]) <= 800


def test_table_long_row_hard_cut():
    rows = [["名称", "数值"], ["长行", "y" * 900], ["短", "1"]]
    big = Block("\n".join(" | ".join(r) for r in rows), None, None, "table", False, rows)
    cs = chunk([big], title="t")
    assert len(cs) >= 2
    assert all(len(c["body"]) <= 800 and c["body"].startswith("名称 | 数值\n") for c in cs)
    assert sum(c["body"].count("y") for c in cs) == 900


def test_merge_across_pages_same_heading():
    # 只有没有页码的块（docx/文本）才跨块合并；有页码的块不跨页合并
    cs = chunk([T("第一段短文字。"), T("第二段短文字。")], title="t")
    assert len(cs) == 1 and cs[0]["page"] is None
    cs = chunk([T("第一页短文字。", page=1, heading="章"), T("第二页短文字。", page=2, heading="章")], title="t")
    assert [c["page"] for c in cs] == [1, 2]
    cs = chunk([T("甲。", page=1, heading="A"), T("乙。", page=2, heading="B")], title="t")
    assert len(cs) == 2


def test_text_chunks_do_not_cross_pages():
    p1 = [T("第一页内容%d。" % k + "甲" * 60, page=1, heading="章") for k in range(12)]
    p2 = [T("第二页内容%d。" % k + "乙" * 60, page=2, heading="章") for k in range(12)]
    cs = chunk(p1 + p2, title="t")
    assert {c["page"] for c in cs} == {1, 2}
    for c in cs:
        has1, has2 = "第一页" in c["body"], "第二页" in c["body"]
        assert has1 != has2
        assert c["page"] == (1 if has1 else 2)
