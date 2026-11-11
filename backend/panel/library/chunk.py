"""Structure-aware chunking: Block list -> library_chunks row dicts. Never logs text."""

import re

from panel.library.parse import Block

_SENT_END = "。！？；\n!?;"
_SENT_RE = re.compile(r"[^。！？；\n!?;]*[。！？；\n!?;]+|[^。！？；\n!?;]+$")
_SEP = "\n\n"


def _sentences(doc: str, start: int, end: int, limit: int):
    """Split doc[start:end] at sentence ends; pieces longer than limit are hard-cut."""
    out = []
    for m in _SENT_RE.finditer(doc, start, end):
        s, e = m.start(), m.end()
        while e - s > limit:
            out.append((s, s + limit))
            s += limit
        if doc[s:e].strip():
            out.append((s, e))
    return out


def _table_chunks(block: Block, base: int, mx: int) -> list[tuple[str, int, int]]:
    """(body, start, end) pieces for a table; whole if it fits, else split by rows with header."""
    if not block.rows or len(block.text) <= mx:
        return [(block.text, base, base + len(block.text))]
    lines = [" | ".join(r) for r in block.rows]
    offs, pos = [], base
    for ln in lines:
        offs.append((pos, pos + len(ln)))
        pos += len(ln) + 1
    head = lines[0]
    out: list[tuple[str, int, int]] = []
    cur: list[int] = []
    size = 0

    def flush():
        nonlocal cur, size
        if not cur:
            return
        body = "\n".join(([head] if cur[0] != 0 else []) + [lines[i] for i in cur])
        out.append((body, offs[cur[0]][0], offs[cur[-1]][1]))
        cur, size = [], 0

    for i in range(1, len(lines)):
        add = len(lines[i]) + 1
        if cur and len(head) + 1 + size + add > mx:
            flush()
        cur.append(i)
        size += add
    flush()
    if out:  # first piece carries the header row itself
        b, s, e = out[0]
        out[0] = (head + "\n" + b, offs[0][0], e)
    return out


def chunk(blocks: list[Block], *, title: str, target=(500, 800), overlap=100) -> list[dict]:
    """Cut parsed blocks into chunks.

    Offsets: the document text is the blocks' text joined with "\\n\\n"; `start`/`end`
    are character offsets into it. For text chunks body == doc[start:end] (the overlap
    prefix is included, so start precedes the new content). For split table chunks the
    range covers the rows included; body additionally repeats the header row.
    Text blocks merge only within the same heading and page (the chunk keeps that
    page); tables are standalone chunks and never take or give overlap. A chunk that
    mixes OCR and native text is marked ocr=1.
    """
    mn, mx = target
    doc_parts, bases, pos = [], [], 0
    for b in blocks:
        bases.append(pos)
        doc_parts.append(b.text)
        pos += len(b.text) + len(_SEP)
    doc = _SEP.join(doc_parts)

    out: list[dict] = []

    def emit(body, start, end, page, heading, kind, ocr):
        header = f"{title} · {heading}" if heading else title
        out.append({"seq": len(out), "header": header, "body": body, "page": page,
                    "heading": heading, "block_kind": kind, "ocr": 1 if ocr else 0,
                    "start": start, "end": end})

    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind == "table":
            for body, s, e in _table_chunks(b, bases[i], mx):
                emit(body, s, e, b.page, b.heading, "table", b.ocr)
            i += 1
            continue
        j = i
        while (j < len(blocks) and blocks[j].kind == "text"
               and blocks[j].heading == b.heading and blocks[j].page == b.page):
            j += 1
        # pieces of this group: (start, end, ocr)
        pieces = []
        for k in range(i, j):
            for s, e in _sentences(doc, bases[k], bases[k] + len(blocks[k].text), max(mx - overlap, 1)):
                pieces.append((s, e, blocks[k].ocr))
        cur: list[tuple[int, int, bool]] = []
        prev_end = None

        def flush():
            nonlocal cur, prev_end
            if not cur:
                return
            s, e = cur[0][0], cur[-1][1]
            if prev_end is not None and overlap > 0:
                s = max(prev_end - overlap, 0)
            emit(doc[s:e], s, e, b.page, b.heading, "text", any(p[2] for p in cur))
            prev_end = cur[-1][1]
            cur = []

        for p in pieces:
            if cur:
                s0 = cur[0][0]
                if prev_end is not None and overlap > 0:
                    s0 = max(prev_end - overlap, 0)
                if p[1] - s0 > mx:
                    flush()
            cur.append(p)
        flush()
        i = j
    return out
