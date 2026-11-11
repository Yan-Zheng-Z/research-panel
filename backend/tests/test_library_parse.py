import io

import pytest

from panel.library import parse as P


def _pdf_text(pages: list[str]) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    w = PdfWriter()
    for t in pages:
        page = w.add_blank_page(width=300, height=300)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})
        })
        s = DecodedStreamObject()
        s.set_data(f"BT /F1 12 Tf 10 200 Td ({t}) Tj ET".encode())
        page[NameObject("/Contents")] = w._add_object(s)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def _png() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(b, "PNG")
    return b.getvalue()


def _image_pdf() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (60, 60), "white").save(b, "PDF")
    return b.getvalue()


def test_detect_type_rejects_mismatch():
    with pytest.raises(P.ParseError, match="不支持的文件类型"):
        P.detect_type("a.pdf", b"<html><body>x</body></html>")
    with pytest.raises(P.ParseError):
        P.detect_type("a.exe", b"MZ....")
    with pytest.raises(P.ParseError):
        P.detect_type("a.docx", b"%PDF-1.4")
    assert P.detect_type("a.PDF", b"%PDF-1.4 ...") == "pdf"
    assert P.detect_type("a.png", _png()) == "image"
    assert P.detect_type("a.md", "你好".encode()) == "text"
    assert P.detect_type("a.htm", b"<p>x</p>") == "html"


def test_pdf_text_pages():
    long1 = "Quarterly revenue grew strongly in the period"
    long2 = "Operating margin improved across all segments"
    blocks = P.parse("pdf", _pdf_text([long1, long2]))
    assert [b.page for b in blocks] == [1, 2]
    assert long1 in blocks[0].text and long2 in blocks[1].text
    assert all(not b.ocr and b.kind == "text" for b in blocks)


def test_pdf_scanned_page_uses_ocr():
    blocks = P.parse("pdf", _image_pdf(), ocr=lambda img: ["扫描件第一行", "第二行"])
    assert len(blocks) == 1
    assert blocks[0].ocr is True and blocks[0].page == 1
    assert "扫描件第一行" in blocks[0].text


def test_pdf_scanned_page_default_engine_is_fake():
    blocks = P.parse("pdf", _image_pdf())
    assert blocks[0].ocr and "假OCR文字" in blocks[0].text


def test_pdf_blank_page_marked_unrecognized():
    blocks = P.parse("pdf", _pdf_text([""]))  # no text layer, no image
    assert blocks[0].text == "〔第 1 页无法识别〕" and not blocks[0].ocr


def test_pdf_encrypted_raises():
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    w.append(PdfReader(io.BytesIO(_pdf_text(["secret text here for page"]))))
    w.encrypt("pw")
    b = io.BytesIO()
    w.write(b)
    with pytest.raises(P.ParseError, match="PDF 已加密"):
        P.parse("pdf", b.getvalue())


def test_docx_headings_and_table():
    import docx

    d = docx.Document()
    d.add_heading("第一章", 1)
    d.add_heading("1.1 小节", 2)
    d.add_paragraph("正文内容甲")
    t = d.add_table(rows=2, cols=2)
    for i, v in enumerate(["项目", "金额", "收入", "100"]):
        t.cell(i // 2, i % 2).text = v
    d.add_heading("第二章", 1)
    d.add_paragraph("正文内容乙")
    b = io.BytesIO()
    d.save(b)
    blocks = P.parse("docx", b.getvalue())
    assert blocks[0].text == "正文内容甲" and blocks[0].heading == "第一章 > 1.1 小节"
    assert blocks[1].kind == "table" and blocks[1].rows == [["项目", "金额"], ["收入", "100"]]
    assert blocks[1].heading == "第一章 > 1.1 小节"
    assert blocks[2].heading == "第二章"


def test_xlsx_sheet_as_table():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "利润表"
    ws.append(["科目", "金额"])
    ws.append(["收入", 100])
    wb.create_sheet("空表")
    b = io.BytesIO()
    wb.save(b)
    blocks = P.parse("xlsx", b.getvalue())
    assert len(blocks) == 1
    assert blocks[0].kind == "table" and blocks[0].heading == "利润表"
    assert blocks[0].rows == [["科目", "金额"], ["收入", "100"]]


def test_image_ocr_blocks_flagged():
    blocks = P.parse("image", _png(), ocr=lambda img: ["一行", "二行"])
    assert len(blocks) == 1 and blocks[0].ocr is True
    assert blocks[0].text == "一行\n二行"


def test_html_to_text_strips_scripts():
    html = (
        "<html><head><title>标题X</title><style>.a{}</style></head><body>"
        "<nav>菜单</nav><header>页眉</header><script>alert(1)</script>"
        "<h1>大标题</h1><p>第一段</p><ul><li>条目<p>嵌套</p></li></ul>"
        "<footer>页脚</footer></body></html>"
    )
    title, blocks = P.html_to_text(html)
    text = " ".join(b.text for b in blocks)
    assert title == "标题X"
    for bad in ("菜单", "页眉", "alert", "页脚", ".a{}"):
        assert bad not in text
    assert "第一段" in text and blocks[0].heading == "大标题"


def test_empty_file_raises():
    for kind in ("pdf", "docx", "text", "image"):
        with pytest.raises(P.ParseError):
            P.parse(kind, b"")


def _title_plus_image_pdf() -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    w.append(PdfReader(io.BytesIO(_pdf_text(["Title"]))))
    w.pages[0].merge_page(PdfReader(io.BytesIO(_image_pdf())).pages[0])
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def test_pdf_short_text_layer_kept_with_ocr_block():
    blocks = P.parse("pdf", _title_plus_image_pdf(), ocr=lambda img: ["图中文字"])
    assert [(b.ocr, b.page) for b in blocks] == [(False, 1), (True, 1)]
    assert "Title" in blocks[0].text and "图中文字" in blocks[1].text


def _broken_engine(monkeypatch):
    from panel.library import ocr as ocr_mod

    def boom():
        raise ImportError("no onnx")

    monkeypatch.setattr(ocr_mod, "get_engine", boom)


def test_pdf_ocr_engine_unavailable_raises(monkeypatch):
    _broken_engine(monkeypatch)
    with pytest.raises(P.ParseError, match="OCR 引擎不可用"):
        P.parse("pdf", _image_pdf())


def test_image_ocr_engine_unavailable_raises(monkeypatch):
    _broken_engine(monkeypatch)
    with pytest.raises(P.ParseError, match="OCR 引擎不可用"):
        P.parse("image", _png())
