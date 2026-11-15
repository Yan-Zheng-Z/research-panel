"""Word / PDF export of one chat answer (Task 11).

Body text keeps its ``[n]`` markers; a "出处" list follows: file name + page, or URL, plus time.
PDF needs a CJK TrueType font (Q98): ``msyh.ttc`` → ``simhei.ttf`` → ``simsun.ttc`` in
``C:\\Windows\\Fonts`` (fpdf2 2.9 embeds the first face of a .ttc directly).
"""

import io
import os
import re
from pathlib import Path

from docx import Document
from fpdf import FPDF

from panel.errors import ApiError

FONT_DIR = Path(r"C:\Windows\Fonts")
FONT_NAMES = ("msyh.ttc", "simhei.ttf", "simsun.ttc")
SOURCES_HEADING = "出处"
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # XML-illegal control chars (keeps tab, newline)


def clean(value) -> str:
    return _ILLEGAL.sub("", str(value if value is not None else ""))


def find_cjk_font() -> Path:
    for name in FONT_NAMES:
        path = FONT_DIR / name
        if path.is_file():
            return path
    raise ApiError(422, "找不到中文字体，无法导出 PDF（可改导出 Word）")


def source_line(cite: dict) -> str:
    """``[n] 文件名 第 p 页`` / ``[n] 标题 网址 时间``: only the parts that exist."""
    parts = [f"[{cite.get('id')}]", clean(cite.get("title") or "资料")]
    if cite.get("page"):
        parts.append(f"第 {cite['page']} 页")
    for key in ("url", "time"):
        if cite.get(key):
            parts.append(clean(cite[key]))
    return " ".join(parts)


def _paragraphs(text: str) -> list[str]:
    return [line.rstrip() for line in (text or "").replace("\r\n", "\n").split("\n")]


def to_docx(title: str, text: str, citations: list[dict]) -> bytes:
    title, text = clean(title), clean(text)
    doc = Document()
    doc.add_heading(title or "AI 工作区回答", level=1)
    for line in _paragraphs(text):
        doc.add_paragraph(line)
    if citations:
        doc.add_heading(SOURCES_HEADING, level=2)
        for cite in citations:
            doc.add_paragraph(source_line(cite))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def to_pdf(title: str, text: str, citations: list[dict]) -> bytes:
    title, text = clean(title), clean(text)
    font = find_cjk_font()
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_font("cjk", fname=str(font))
    pdf.add_page()

    def write(content: str, size: int) -> None:
        pdf.set_font("cjk", size=size)
        pdf.multi_cell(0, size * 0.6, content or " ", new_x="LMARGIN", new_y="NEXT")

    write(title or "AI 工作区回答", 16)
    pdf.ln(3)
    for line in _paragraphs(text):
        write(line, 11)
    if citations:
        pdf.ln(4)
        write(SOURCES_HEADING, 13)
        for cite in citations:
            write(source_line(cite), 10)
    return bytes(pdf.output())


def check_dest(fmt: str, dest: str, overwrite: bool) -> tuple[str, Path]:
    """Validate an export request; returns (normalised format, destination path)."""
    fmt = fmt.strip().lower()
    if fmt not in ("docx", "pdf"):
        raise ApiError(422, "导出格式只能是 docx 或 pdf", field="format")
    path = Path(dest.strip()) if dest.strip() else None
    if path is not None and (str(path).startswith(("\\\\", "//")) or path.drive.startswith(("\\\\", "//"))):
        raise ApiError(422, "不能保存到网络路径，请选择本机文件夹", field="dest")
    if path is None or not path.is_absolute():
        raise ApiError(422, "请选择导出文件的保存位置", field="dest")
    if path.suffix.lower() != f".{fmt}":
        raise ApiError(422, f"文件扩展名应为 .{fmt}", field="dest")
    if not path.parent.is_dir():
        raise ApiError(422, "保存位置不存在", field="dest")
    if path.exists() and not overwrite:
        raise ApiError(409, "文件已存在，确认后覆盖", field="dest")
    return fmt, path


def render(fmt: str, title: str, text: str, citations: list[dict]) -> bytes:
    return (to_docx if fmt == "docx" else to_pdf)(title, text, citations)


def write_file(dest: Path, data: bytes) -> None:
    """Write via a temporary part file so a failed write never leaves a half file."""
    part = dest.with_name(f"{dest.name}.{os.getpid()}.part")
    try:
        part.write_bytes(data)
        os.replace(part, dest)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise ApiError(422, f"无法写入文件：{e.strerror or e}", field="dest") from None
