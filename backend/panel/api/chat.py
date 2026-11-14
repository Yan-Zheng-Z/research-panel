"""AI workspace endpoints: conversations, streamed Q&A (SSE), check, save to note / archive,
Word / PDF export and uploads into a conversation (Task 11).

``ask`` runs ``chat.service.ask`` in a worker thread and feeds its events through a queue to
the ``StreamingResponse``; if the client goes away the thread still finishes and stores the
answer. Logs carry ids and counts only — never questions, answers or sources.
"""

import json
from dataclasses import replace
import logging
import os
import queue
import threading
from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from panel.ai import guard
from panel.ai.consistency import cited_ids
from panel.chat import repo as chat_repo
from panel.chat import service as chat_service
from panel.clock import stamp
from panel.docs import repo as docs_repo
from panel.errors import ApiError
from panel.instruments import repo as instruments
from panel.library import export, ingest
from panel.library import parse as parse_mod

router = APIRouter()
log = logging.getLogger("panel.chat")

MAX_TITLE = 100
MAX_MESSAGE_CHARS = 20000
MAX_QUESTION_CHARS = 4000
HEARTBEAT_SECONDS = 15.0
_CITATION_KEYS = ("id", "kind", "title", "time", "url", "page", "item_id", "chunk_id",
                  "archive_id", "instrument_id", "ocr")

_threads: set[threading.Thread] = set()
_threads_lock = threading.Lock()
_running: set[tuple[str, int]] = set()  # (workspace id, conversation id) with an answer in progress


class ConversationBody(BaseModel):
    instrument_id: int | None = None
    title: str | None = None


class PatchBody(BaseModel):
    title: str | None = None
    context: dict | None = None


class AskBody(BaseModel):
    question: str


class EditBody(BaseModel):
    content: str


class CheckBody(BaseModel):
    content: str | None = None


class SaveBody(BaseModel):
    confirm_user_numbers: bool = False


class ExportBody(BaseModel):
    format: str
    dest: str
    confirm_user_numbers: bool = False
    overwrite: bool = False


# ------------------------------------------------------------------ helpers


def _title(value: str | None) -> str:
    title = (value or "").strip()
    if not title:
        raise ApiError(422, "标题不能为空", field="title")
    if len(title) > MAX_TITLE:
        raise ApiError(422, f"标题最多 {MAX_TITLE} 个字", field="title")
    return title


def _conversation(ctx, cid: int) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        conversation = chat_repo.get_conversation(ctx.conn, cid)
    if conversation is None:
        raise ApiError(404, "对话不存在")
    return conversation


def _message(ctx, mid: int) -> tuple[dict, dict]:
    """The (non-summary) message and its conversation; 404 otherwise."""
    ctx.ensure_connection()
    with ctx.lock:
        message = chat_repo.get_message(ctx.conn, mid)
        if message is None or message["role"] == "summary":
            raise ApiError(404, "消息不存在")
        conversation = chat_repo.get_conversation(ctx.conn, message["conversation_id"])
    return message, conversation


def _stored(message: dict) -> list[dict]:
    raw = message.get("sources")
    return list(raw.get("sources") or []) if isinstance(raw, dict) else []


def _guard_sources(message: dict) -> list[guard.Source]:
    return [
        guard.Source(
            id=int(s["id"]), kind=s.get("kind") or "", title=s.get("source_title") or s.get("title") or "",
            time=s.get("time"), text=s.get("text") or "", url=s.get("url"), fields=s.get("fields"),
        )
        for s in _stored(message)
        if isinstance(s, dict) and s.get("id") is not None
    ]


def _unverified(message: dict, content: str) -> list[guard.NumberCheck]:
    """Check the user's text like a model answer (citations normalized first, Q123);
    offsets are mapped back to ``content`` so the editor highlights the right characters."""
    text, back = guard.normalize_citations_mapped(content)
    checks = guard.verify(text, _guard_sources(message))
    out = []
    for c in checks:
        if c.status != "unverified":
            continue
        start, end = back[c.start], back[c.end - 1] + 1 if c.end > c.start else back[c.start]
        out.append(replace(c, start=start, end=end, raw=content[start:end]))
    return out


def _confirmed(message: dict, content: str, confirm: bool) -> None:
    bad = _unverified(message, content)
    if bad and not confirm:
        raise ApiError(409, f"有 {len(bad)} 个数字没有出处，请确认后再保存")


def _answer_message(ctx, mid: int) -> tuple[dict, dict]:
    message, conversation = _message(ctx, mid)
    if message["role"] != "assistant":
        raise ApiError(422, "只能保存 AI 的回答")
    return message, conversation


def _same_workspace(ctx, ws) -> None:
    """Call inside ``ctx.lock`` before writing: the user may have switched workspace
    since the message was read."""
    if ctx.workspace_id != ws or ctx.conn is None:
        raise ApiError(409, "工作空间已切换，已放弃保存")


def _citations(message: dict) -> list[dict]:
    wanted = set(cited_ids(message["content"]))
    return [{k: s.get(k) for k in _CITATION_KEYS} for s in _stored(message) if s.get("id") in wanted]


def _question_title(ctx, message: dict, conversation: dict) -> str:
    with ctx.lock:
        rows = chat_repo.messages(ctx.conn, message["conversation_id"], include_excluded=True)
    asked = [r["content"] for r in rows if r["role"] == "user" and r["id"] < message["id"]]
    text = (asked[-1] if asked else conversation["title"]).strip().replace("\n", " ")
    if len(text) > 30:
        return text[:29] + "…"  # Q126: show that the question was cut
    return text or "AI 问答"


# ------------------------------------------------------------------ conversations


@router.get("/api/chat/conversations")
def list_conversations(request: Request, instrument_id: int | None = None, general: int = 0):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return chat_repo.list_conversations(ctx.conn, instrument_id, bool(general))


@router.post("/api/chat/conversations")
def create_conversation(body: ConversationBody, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    title = _title(body.title) if body.title is not None else "新对话"
    with ctx.lock:
        if body.instrument_id is not None and instruments.get_instrument(ctx.conn, body.instrument_id) is None:
            raise ApiError(404, "标的不存在")
        cid = chat_repo.create_conversation(ctx.conn, body.instrument_id, title)
        return chat_repo.get_conversation(ctx.conn, cid)


@router.patch("/api/chat/conversations/{cid}")
def patch_conversation(cid: int, body: PatchBody, request: Request):
    ctx = request.app.state.ctx
    _conversation(ctx, cid)
    title = _title(body.title) if body.title is not None else None
    with ctx.lock:
        if title is not None:
            chat_repo.rename(ctx.conn, cid, title)
        if body.context is not None:
            chat_repo.set_context(ctx.conn, cid, body.context)
        return chat_repo.get_conversation(ctx.conn, cid)


@router.delete("/api/chat/conversations/{cid}")
def delete_conversation(cid: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        if not chat_repo.delete_conversation(ctx.conn, cid):
            raise ApiError(404, "对话不存在")
    return {"ok": True}


@router.get("/api/chat/conversations/{cid}/messages")
def list_messages(cid: int, request: Request):
    ctx = request.app.state.ctx
    _conversation(ctx, cid)
    with ctx.lock:
        rows = chat_repo.messages(ctx.conn, cid, include_excluded=True)
    return [m for m in rows if m["role"] != "summary"]


@router.post("/api/chat/conversations/{cid}/upload")
def upload(cid: int, request: Request, file: UploadFile = File(...)):
    ctx = request.app.state.ctx
    conversation = _conversation(ctx, cid)
    limit = ingest.MAX_FILE_BYTES
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(422, "文件过大（上限 50 MB）", field="file")
    name = file.filename or "file"
    try:
        parse_mod.detect_type(name, data)
    except parse_mod.ParseError as e:
        raise ApiError(422, str(e) or "不支持的文件类型", field="file") from None
    added = ingest.add_file(ctx, name, data, instrument_id=conversation["instrument_id"])
    item_id = added["item_id"]
    with ctx.lock:
        current = chat_repo.get_conversation(ctx.conn, cid)
        if current is None:
            raise ApiError(404, "对话不存在")
        context = chat_repo.set_context(ctx.conn, cid, {"items": [*current["context"]["items"], item_id]})
    return {**added, "context": context}


# ------------------------------------------------------------------ ask (SSE)


def _start_ask(ctx, cid: int, question: str) -> "queue.Queue[dict | None]":
    """Run ``chat.service.ask`` in a worker thread; events go to the returned queue
    (``None`` ends it). The thread outlives a disconnected client."""
    events: queue.Queue = queue.Queue()
    key = (ctx.workspace_id, cid)
    with _threads_lock:
        if key in _running:
            raise ApiError(409, "上一个问题还在回答中，请稍候")
        _running.add(key)

    def run() -> None:
        try:
            chat_service.ask(ctx, cid, question, events.put)
        except Exception as exc:  # noqa: BLE001 - ask() should not raise; never leave the stream open
            log.warning("chat ask thread error cid=%s type=%s", cid, type(exc).__name__)
            events.put({"type": "error", "message": chat_service.INTERNAL_ERROR})
        finally:
            events.put(None)
            with _threads_lock:
                _running.discard(key)
                _threads.discard(threading.current_thread())

    thread = threading.Thread(target=run, name=f"chat-ask-{cid}", daemon=True)
    with _threads_lock:
        _threads.add(thread)
    thread.start()
    return events


def join_all(timeout: float = 10.0) -> None:
    """Wait for running ask threads (tests, shutdown)."""
    with _threads_lock:
        threads = list(_threads)
    for t in threads:
        t.join(timeout)


def _sse(events: "queue.Queue[dict | None]"):
    while True:
        try:
            event = events.get(timeout=HEARTBEAT_SECONDS)
        except queue.Empty:
            yield ": ping\n\n"
            continue
        if event is None:
            return
        data = json.dumps(event, ensure_ascii=False, default=str)
        yield f"event: {event.get('type', 'message')}\ndata: {data}\n\n"


@router.post("/api/chat/conversations/{cid}/ask")
def ask(cid: int, body: AskBody, request: Request):
    ctx = request.app.state.ctx
    _conversation(ctx, cid)
    question = body.question.strip()
    if not question:
        raise ApiError(422, "问题不能为空", field="question")
    if len(question) > MAX_QUESTION_CHARS:
        raise ApiError(422, f"问题最多 {MAX_QUESTION_CHARS} 个字", field="question")
    events = _start_ask(ctx, cid, question)
    return StreamingResponse(
        _sse(events), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ------------------------------------------------------------------ messages


@router.put("/api/chat/messages/{mid}")
def edit_message(mid: int, body: EditBody, request: Request):
    ctx = request.app.state.ctx
    _message(ctx, mid)
    content = body.content.strip()
    if not content:
        raise ApiError(422, "内容不能为空", field="content")
    if len(content) > MAX_MESSAGE_CHARS:
        raise ApiError(422, f"内容最多 {MAX_MESSAGE_CHARS} 个字", field="content")
    with ctx.lock:
        chat_repo.update_message(ctx.conn, mid, content)
        return chat_repo.get_message(ctx.conn, mid)


@router.post("/api/chat/messages/{mid}/check")
def check_message(mid: int, request: Request, body: CheckBody | None = None):
    ctx = request.app.state.ctx
    message, _ = _message(ctx, mid)
    content = body.content if body and body.content is not None else message["content"]
    return {"unverified": [{"start": c.start, "end": c.end, "raw": c.raw}
                           for c in _unverified(message, content)]}


@router.post("/api/chat/messages/{mid}/save-note")
def save_note(mid: int, request: Request, body: SaveBody | None = None):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    ws = ctx.workspace_id
    message, conversation = _answer_message(ctx, mid)
    iid = conversation["instrument_id"]
    if iid is None:
        raise ApiError(422, "综合对话没有对应的标的，无法存入笔记；可改为归档或导出")
    _confirmed(message, message["content"], bool(body and body.confirm_user_numbers))
    text = message["content"]
    cites = _citations(message)
    if cites:
        text += "\n出处\n" + "\n".join(export.source_line(c) for c in cites)
    with ctx.lock:
        _same_workspace(ctx, ws)
        if instruments.get_instrument(ctx.conn, iid) is None:
            raise ApiError(404, "标的不存在")
        added = docs_repo.append_ai_note(ctx.conn, iid, text, mid)
    queued = ingest.sync_existing(ctx, iid)  # re-index the note (AI sections are skipped)
    log.info("chat message saved to note mid=%s added=%s", mid, added)
    return {"saved": added, "queued": queued}


@router.post("/api/chat/messages/{mid}/archive")
def archive_message(mid: int, request: Request, body: SaveBody | None = None):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    ws = ctx.workspace_id
    message, conversation = _answer_message(ctx, mid)
    _confirmed(message, message["content"], bool(body and body.confirm_user_numbers))
    title = _question_title(ctx, message, conversation)
    ref = f"{message['conversation_id']}:{mid}"
    payload = {"title": title, "text": message["content"], "citations": _citations(message),
               "conversation_id": message["conversation_id"], "message_id": mid}
    with ctx.lock:
        _same_workspace(ctx, ws)
        ctx.conn.execute(
            "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json)"
            " VALUES ('chat', ?, ?, ?, ?)"
            " ON CONFLICT(kind, ref) DO UPDATE SET title=excluded.title,"
            " archived_at=excluded.archived_at, payload_json=excluded.payload_json",
            (ref, title, stamp(), json.dumps(payload, ensure_ascii=False)),
        )
        ctx.conn.commit()
        row = ctx.conn.execute(
            "SELECT id FROM library_archive WHERE kind='chat' AND ref=?", (ref,)
        ).fetchone()
    log.info("chat message archived mid=%s", mid)
    return {"archive_id": row["id"]}


@router.post("/api/chat/messages/{mid}/export")
def export_message(mid: int, body: ExportBody, request: Request):
    ctx = request.app.state.ctx
    fmt = body.format.strip().lower()
    if fmt not in ("docx", "pdf"):
        raise ApiError(422, "导出格式只能是 docx 或 pdf", field="format")
    dest = Path(body.dest.strip()) if body.dest.strip() else None
    if dest is not None and (str(dest).startswith(("\\\\", "//")) or dest.drive.startswith(("\\\\", "//"))):
        raise ApiError(422, "不能保存到网络路径，请选择本机文件夹", field="dest")
    if dest is None or not dest.is_absolute():
        raise ApiError(422, "请选择导出文件的保存位置", field="dest")
    if dest.suffix.lower() != f".{fmt}":
        raise ApiError(422, f"文件扩展名应为 .{fmt}", field="dest")
    if not dest.parent.is_dir():
        raise ApiError(422, "保存位置不存在", field="dest")
    if dest.exists() and not body.overwrite:
        raise ApiError(409, "文件已存在，确认后覆盖", field="dest")
    message, conversation = _answer_message(ctx, mid)
    _confirmed(message, message["content"], body.confirm_user_numbers)
    title = _question_title(ctx, message, conversation)
    render = export.to_docx if fmt == "docx" else export.to_pdf
    data = render(title, message["content"], _citations(message))  # raises 422 without a CJK font
    part = dest.with_name(f"{dest.name}.{os.getpid()}.part")
    try:
        part.write_bytes(data)
        os.replace(part, dest)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise ApiError(422, f"无法写入文件：{e.strerror or e}", field="dest") from None
    log.info("chat message exported mid=%s format=%s", mid, fmt)
    return {"path": str(dest)}
