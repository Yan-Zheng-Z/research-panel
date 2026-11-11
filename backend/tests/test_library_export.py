"""Word / PDF export of a chat answer."""

import io

import pytest
from docx import Document

from panel.errors import ApiError
from panel.library import export

CITES = [
    {"id": 1, "title": "年报.pdf", "page": 3, "url": None, "time": None},
    {"id": 2, "title": "公告", "page": None, "url": "https://example.com/a", "time": "2026-11-01"},
]
TEXT = "营业收入为 120 亿元[1]。\n\n分析：增长稳定[2]。"


def test_export_docx_contains_citations():
    data = export.to_docx("茅台问答", TEXT, CITES)
    doc = Document(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "茅台问答" in text and "营业收入为 120 亿元[1]。" in text
    assert "出处" in text
    assert "[1] 年报.pdf 第 3 页" in text
    assert "[2] 公告 https://example.com/a 2026-11-01" in text


def test_export_pdf_uses_cjk_font():
    data = export.to_pdf("茅台问答", TEXT, CITES)
    assert data.startswith(b"%PDF")
    assert b"/FontFile2" in data  # a real CJK TrueType font is embedded
    assert export.find_cjk_font().name in ("msyh.ttc", "simhei.ttf", "simsun.ttc")


def test_export_pdf_long_line_without_spaces():
    data = export.to_pdf("长文", "字" * 600, [])
    assert data.startswith(b"%PDF")


def test_find_cjk_font_missing_is_422(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "FONT_DIR", tmp_path)
    with pytest.raises(ApiError) as e:
        export.find_cjk_font()
    assert e.value.status == 422 and "找不到中文字体" in e.value.message


def test_control_characters_do_not_break_export():
    title, text = "标\x00题\x0b", "正文\x0c里\x1f有\x08控制符\n第二行\t制表"
    cites = [{"id": 1, "title": "文\x00件", "page": 1, "url": None, "time": None}]
    doc = Document(io.BytesIO(export.to_docx(title, text, cites)))
    joined = "\n".join(p.text for p in doc.paragraphs)
    assert "标题" in joined and "正文里有控制符" in joined and "文件" in joined
    assert export.to_pdf(title, text, cites).startswith(b"%PDF")
