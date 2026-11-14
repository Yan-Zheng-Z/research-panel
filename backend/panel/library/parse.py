"""File parsers: bytes -> text blocks. Never logs document text."""

import io
from dataclasses import dataclass
from typing import Literal

from panel.library import ocr as ocr_mod

_MIN_PAGE_CHARS = 20
_IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"BM", b"GIF8")


class ParseError(Exception):
    pass


@dataclass
class Block:
    text: str
    page: int | None
    heading: str | None
    kind: Literal["text", "table"]
    ocr: bool
    rows: list[list[str]] | None = None


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def detect_type(filename: str, data: bytes) -> str:
    ext = _ext(filename)
    head = data[:16]
    if ext == "pdf" and data[:1024].lstrip().startswith(b"%PDF"):
        return "pdf"
    if ext in ("docx", "xlsx") and head.startswith(b"PK"):
        return ext
    if ext in ("png", "jpg", "jpeg", "bmp", "gif", "webp"):
        if head.startswith(_IMAGE_MAGIC) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            return "image"
    if ext in ("html", "htm"):
        return "html"
    if ext in ("txt", "md", "csv") and b"\x00" not in data[:1024] and not head.startswith(b"%PDF"):
        return "text"
    raise ParseError("不支持的文件类型")


def _engine(ocr):
    # looked up on the module at call time so tests can swap get_engine
    if ocr is not None:
        return ocr
    try:
        return ocr_mod.get_engine()
    except Exception:
        raise ParseError("OCR 引擎不可用") from None


def _parse_pdf(data: bytes, ocr) -> list[Block]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ParseError("PDF 已加密")
        pages = list(reader.pages)
    except ParseError:
        raise
    except Exception:
        raise ParseError("PDF 无法解析") from None
    blocks: list[Block] = []
    for n, page in enumerate(pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        native = text.strip()
        if len("".join(text.split())) >= _MIN_PAGE_CHARS:
            blocks.append(Block(native, n, None, "text", False))
            continue
        if native:
            blocks.append(Block(native, n, None, "text", False))
        try:
            images = [im.data for im in page.images]
        except Exception:
            images = []
        lines: list[str] = []
        engine = _engine(ocr) if images else None  # engine failure surfaces as ParseError
        for img in images:
            try:
                lines += engine(img)
            except Exception:
                continue  # one undecodable image does not fail the page
        joined = "\n".join(s for s in lines if s.strip())
        if joined:
            blocks.append(Block(joined, n, None, "text", True))
        elif not native:
            blocks.append(Block(f"〔第 {n} 页无法识别〕", n, None, "text", False))
    return blocks


def _parse_docx(data: bytes) -> list[Block]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = docx.Document(io.BytesIO(data))
        items = list(doc.iter_inner_content())
    except Exception:
        raise ParseError("DOCX 无法解析") from None
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    for it in items:
        heading = " > ".join(t for _, t in path) or None
        if isinstance(it, Paragraph):
            text = it.text.strip()
            if not text:
                continue
            style = it.style.name if it.style is not None else ""
            if style.startswith("Heading ") and style[8:].isdigit():
                level = int(style[8:])
                while path and path[-1][0] >= level:
                    path.pop()
                path.append((level, text))
                continue
            blocks.append(Block(text, None, heading, "text", False))
        elif isinstance(it, Table):
            rows = [[c.text.strip() for c in r.cells] for r in it.rows]
            rows = [r for r in rows if any(r)]
            if rows:
                blocks.append(
                    Block("\n".join(" | ".join(r) for r in rows), None, heading, "table", False, rows)
                )
    return blocks


def _parse_xlsx(data: bytes) -> list[Block]:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        blocks: list[Block] = []
        for ws in wb.worksheets:
            rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(c.strip() for c in r)]
            if rows:
                blocks.append(
                    Block("\n".join(" | ".join(r) for r in rows), None, ws.title, "table", False, rows)
                )
        wb.close()
    except Exception:
        raise ParseError("XLSX 无法解析") from None
    return blocks


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def html_to_text(html: str) -> tuple[str | None, list[Block]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else None
    for t in soup(["script", "style", "nav", "header", "footer", "noscript"]):
        t.decompose()
    tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote"]
    root = soup.body or soup
    blocks: list[Block] = []
    heading: str | None = None
    for el in root.find_all(tags):
        if el.find_parent(tags):
            continue  # nested inside another block tag: already covered by the parent
        text = " ".join(el.get_text(" ", strip=True).split())
        if not text:
            continue
        if len(el.name) == 2 and el.name[0] == "h":
            heading = text
            continue
        blocks.append(Block(text, None, heading, "text", False))
    if not blocks:
        text = " ".join(root.get_text(" ", strip=True).split())
        if text:
            blocks.append(Block(text, None, None, "text", False))
    return title, blocks


def parse(kind: str, data: bytes, *, ocr=None) -> list[Block]:
    if not data:
        raise ParseError("文件为空")
    if kind == "pdf":
        return _parse_pdf(data, ocr)
    if kind == "docx":
        return _parse_docx(data)
    if kind == "xlsx":
        return _parse_xlsx(data)
    if kind == "image":
        engine = _engine(ocr)
        try:
            lines = engine(data)
        except Exception:
            raise ParseError("图片无法识别") from None
        text = "\n".join(s for s in lines if s.strip())
        return [Block(text, None, None, "text", True)] if text else []
    if kind == "text":
        text = _decode(data).strip()
        return [Block(text, None, None, "text", False)] if text else []
    if kind == "html":
        return html_to_text(_decode(data))[1]
    raise ParseError("不支持的文件类型")
