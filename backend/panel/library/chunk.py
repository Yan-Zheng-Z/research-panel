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
    """(body, start, end) pieces for a table; whole if it fits, else split by rows.

    Every piece body has the header row exactly once; a row too long for one chunk is
    hard-cut into pieces (each still prefixed by the header).
    """
    if not block.rows or len(block.text) <= mx:
        return [(block.text, base, base + len(block.text))]
    lines = [" | ".join(r) for r in block.rows]
    head = lines[0]
    budget = max(mx - len(head) - 1, mx // 4, 1)
    items: list[tuple[str, int, int]] = []
    pos = base + len(head) + 1
    for ln in lines[1:]:
        for k in range(0, max(len(ln), 1), budget):
            items.append((ln[k:k + budget], pos + k, pos + min(k + budget, len(ln))))
        pos += len(ln) + 1
    if not items:
        return [(head, base, base + len(head))]
    out: list[tuple[str, int, int]] = []
    cur: list[tuple[str, int, int]] = []
    size = 0
    for it in items:
        if cur and len(head) + 1 + size + len(it[0]) + 1 > mx:
            out.append((head + "\n" + "\n".join(c[0] for c in cur), cur[0][1], cur[-1][2]))
            cur, size = [], 0
        cur.append(it)
        size += len(it[0]) + 1
    out.append((head + "\n" + "\n".join(c[0] for c in cur), cur[0][1], cur[-1][2]))
    return out


def chunk(blocks: list[Block], *, title: str, target=(500, 800), overlap=100) -> list[dict]:
    """Cut parsed blocks into chunks.

    Offsets: the document text is the blocks' text joined with "\\n\\n"; `start`/`end`
    are character offsets into it. For text chunks body == doc[start:end] (the overlap
    prefix is included, so start precedes the new content). For split table chunks the
    range covers the rows included; body additionally repeats the header row.
    Text blocks merge within the same heading AND the same page (blocks without a page,
    e.g. docx/text, merge with each other), so a chunk and its overlap never cross a page
    and the chunk's page is exactly where its text is; tables are standalone chunks and never take or give overlap. A chunk that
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
               and blocks[j].heading == b.heading
               and blocks[j].page == b.page):
            j += 1
        # pieces of this group: (start, end, ocr)
        pieces = []
        for k in range(i, j):
            for s, e in _sentences(doc, bases[k], bases[k] + len(blocks[k].text), max(mx - overlap, 1)):
                pieces.append((s, e, blocks[k].ocr, blocks[k].page))
        cur: list[tuple[int, int, bool, int | None]] = []
        prev_end = None

        def flush():
            nonlocal cur, prev_end
            if not cur:
                return
            s, e = cur[0][0], cur[-1][1]
            if prev_end is not None and overlap > 0:
                s = max(prev_end - overlap, bases[i])
            emit(doc[s:e], s, e, cur[0][3], b.heading, "text", any(p[2] for p in cur))
            prev_end = cur[-1][1]
            cur = []

        for p in pieces:
            if cur:
                s0 = cur[0][0]
                if prev_end is not None and overlap > 0:
                    s0 = max(prev_end - overlap, bases[i])
                if p[1] - s0 > mx:
                    flush()
            cur.append(p)
        flush()
        i = j
    return out
