"""Numbered sources per due-diligence checkpoint for one subject (design 5.2/5.3, Q132/Q136/Q137).

`gather` returns program-computed data sources (public facts, private NAV facts, custody
comparison) plus library hits, all numbered from 1 in checkpoint order. Reading files,
computing and searching never happen under `ctx.lock`; the lock is only taken for DB reads.

`by_checkpoint` has an entry (possibly empty) for every checkpoint. Manager reports: the data of
every product is flattened into `by_checkpoint` and also grouped per product in `groups[cid]`
for performance checkpoints that have data (other checkpoints have no `groups` entry).
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import date

from panel.ai import guard
from panel.dd import framework, nav_table, public, repo
from panel.instruments import repo as inst_repo
from panel.library import repo as lib
from panel.library import search
from panel.workspaces import workspace_dir

log = logging.getLogger(__name__)

CHUNKS_PER_CHECKPOINT = 3
DIFF_LIMIT = 20
DEFAULT_BENCHMARK = "沪深300"
LIBRARY_ERROR = "资料库检索不可用"
NOTE_NO_NAV = "尚未上传净值表"
NOTE_BAD_NAV = "净值表未能识别，请在尽调页选择列"
NOTE_NO_CUSTODY = "尚未上传托管估值表"
NOTE_NO_PRODUCT = "名下暂无产品，请先添加产品"
N_INDEX = public.N_INDEX


@dataclass
class Gathered:
    subject: dict
    sources: list[guard.Source] = field(default_factory=list)
    by_checkpoint: dict[str, list[int]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    groups: dict[str, list[dict]] = field(default_factory=dict)
    library_refs: dict[int, dict] = field(default_factory=dict)
    library_error: str | None = None


@dataclass
class _Product:
    subject: dict
    nav_item: dict | None
    custody_items: list[dict]


@dataclass
class _Facts:
    by: dict[str, list[guard.Source]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)


def latest_item(items: list[dict]) -> dict | None:
    return max(items, key=lambda i: (i.get("added_at") or "", i["id"])) if items else None


def _product(conn, subject: dict) -> _Product:
    nav = lib.list_items(conn, dd_subject_ids=[subject["id"]], dd_role="nav", limit=1000)
    custody = lib.list_items(conn, dd_subject_ids=[subject["id"]], dd_role="custody", limit=1000)
    return _Product(subject, latest_item(nav), custody)


def _read_rows(ws_dir, item: dict) -> list[list[str]]:
    path = lib.raw_path(ws_dir, item["sha256"], item["ext"] or "bin")
    return nav_table.read_rows(path.read_bytes(), item["ext"] or "")


def _nav_series(ws_dir, product: _Product) -> tuple[list[dict] | None, str | None]:
    """(series, note). A failure to read the user's own file is a note, never an error."""
    item = product.nav_item
    if item is None:
        return None, NOTE_NO_NAV
    try:
        rows = _read_rows(ws_dir, item)
        saved = product.subject.get("nav_columns")
        if saved and saved.get("item_id") == item["id"]:
            cols = saved
        else:
            cols = nav_table.detect_columns(rows)
        if cols is None:
            return None, NOTE_BAD_NAV
        pts = nav_table.series(rows, cols)
    except Exception as e:  # the user's own file; log the type only
        log.info("nav table unreadable: %s", type(e).__name__)
        return None, NOTE_BAD_NAV
    return (pts, None) if len(pts) >= 2 else (None, NOTE_BAD_NAV)


def _custody_source(ws_dir, product: _Product, nav: list[dict], label: str):
    """(source | None, note | None) for checkpoint 4-1."""
    if not product.custody_items:
        return None, NOTE_NO_CUSTODY
    files, bad = [], 0
    for item in product.custody_items:
        try:
            rows = _read_rows(ws_dir, item)
            if nav_table.custody_points([rows]):
                files.append(rows)
            else:
                bad += 1
        except Exception as e:
            log.info("custody table unreadable: %s", type(e).__name__)
            bad += 1
    note = f"{bad} 份托管估值表未能识别" if bad else None
    points = nav_table.custody_points(files) if files else []
    if not points:
        return None, note or "托管估值表中未找到净值数据"
    cmp = nav_table.compare(nav, points)
    differ = cmp["differ"]
    checked = cmp["matched"] + len(differ)
    lines = [f"{d['date']} 管理人净值 {d['manager']:.4f}，托管净值 {d['custody']:.4f}，差 {d['diff']:.4f}"
             for d in differ[:DIFF_LIMIT]]
    text = (f"托管估值表与管理人净值逐日核对（两边取 4 位小数，差的绝对值不小于 0.0002 记为不一致）；"
            f"核对 {checked} 天，不一致 {len(differ)} 天，仅托管有数据 {cmp['custody_only']} 天。")
    if lines:
        text += "不一致日期：" + "；".join(lines) + "。"
        if len(differ) > DIFF_LIMIT:
            text += f"仅列出前 {DIFF_LIMIT} 天。"
    prefix = f"{label}：" if label else ""
    src = guard.Source(
        id=0, kind="data", title=prefix + "托管估值表净值核对",
        time=points[-1]["date"], text=text,
        fields={"核对天数": str(checked), "不一致天数": str(len(differ)),
                "仅托管有数据天数": str(cmp["custody_only"])})
    return src, note


def _product_facts(ctx, ws_dir, product: _Product, label: str, index_cache: dict) -> _Facts:
    out = _Facts()
    perf = [c.id for c in framework.CHECKPOINTS if c.performance]
    nav, note = _nav_series(ws_dir, product)
    if nav is None:
        for cid in perf:
            out.notes[cid] = note
        return out

    def index(symbol: str):
        if symbol not in index_cache:
            index_cache[symbol] = public.index_series(ctx, symbol)
        return index_cache[symbol][0]

    bench_name = product.subject.get("benchmark") or DEFAULT_BENCHMARK
    symbol = public.BENCHMARKS.get(bench_name) or public.BENCHMARKS[DEFAULT_BENCHMARK]
    bench = index(symbol)
    style_all = {n: index(s) for n, s in public.STYLE_INDICES.items()}
    style = {n: s for n, s in style_all.items() if s}
    style_ok = len(style) == len(style_all)
    out.by = public.nav_facts(nav, bench, style if style_ok else {}, label=label)
    if bench is None:
        for cid in ("3-3", "4-3"):
            out.errors[cid] = [N_INDEX]  # 3-3 keeps its drawdown source (needs no benchmark)
    if not style_ok:
        for cid in ("2-2", "4-2"):
            out.errors[cid] = [N_INDEX]
    src, cnote = _custody_source(ws_dir, product, nav, label)
    if src is not None:
        out.by.setdefault("4-1", []).append(src)
    if cnote:
        out.notes["4-1"] = cnote
    return out


_PCT_KEY = re.compile(r"^(.*?)\s*[(（]%[)）]$")
_BARE_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def units_into_values(fields: dict) -> dict:
    """``{"占比(%)": "42.62"}`` -> ``{"占比": "42.62%"}``: the unit travels with the number, so the
    program fills it back with its unit and the check sees it (briefing convention, Q160)."""
    out = {}
    for key, value in fields.items():
        m = _PCT_KEY.match(key)
        text = str(value).strip() if value is not None else ""
        if m and (_BARE_NUMBER.match(text) or text.endswith("%")):
            out[m.group(1)] = text if text.endswith("%") else text + "%"
        else:
            out[key] = value
    return out


def gather(ctx, subject_id: int, params: dict, *, today: date) -> Gathered:
    ctx.ensure_connection()
    with ctx.lock:
        subject = repo.get_subject(ctx.conn, subject_id)
        if subject is None:
            raise ValueError("尽调对象不存在")
        scope = repo.scope_ids(ctx.conn, subject_id)
        inst = None
        products: list[_Product] = []
        if subject["kind"] == "public":
            row = inst_repo.get_instrument(ctx.conn, subject["instrument_id"])
            if row is None:
                raise ValueError("基金不存在")
            inst = dict(row)
        elif subject["kind"] == "product":
            products = [_product(ctx.conn, subject)]
        else:
            products = [_product(ctx.conn, c) for c in repo.children(ctx.conn, subject_id)]
        ws_dir = workspace_dir(ctx.data_root, ctx.workspace_id)

    g = Gathered(subject=subject)
    data: dict[str, list[guard.Source]] = {}
    per_product: dict[str, list[tuple[str, list[guard.Source]]]] = {}
    perf = [c.id for c in framework.CHECKPOINTS if c.performance]

    if subject["kind"] == "public":
        facts = public.gather_public(ctx, inst, params, today=today)
        data = {k: list(v) for k, v in facts.by_checkpoint.items()}
        g.errors = dict(facts.errors)
    elif subject["kind"] == "product":
        f = _product_facts(ctx, ws_dir, products[0], "", {})
        data, g.errors, g.notes = f.by, f.errors, f.notes
    else:
        if not products:
            g.notes = {cid: NOTE_NO_PRODUCT for cid in perf}
        cache: dict = {}
        facts_by = [(p.subject["name"], _product_facts(ctx, ws_dir, p, p.subject["name"], cache))
                    for p in products]
        for name, f in facts_by:
            for cid, srcs in f.by.items():
                data.setdefault(cid, []).extend(srcs)
                per_product.setdefault(cid, []).append((name, srcs))
            for cid, names in f.errors.items():
                have = g.errors.setdefault(cid, [])
                have += [n for n in names if n not in have]
        for cid in perf:
            notes = [f"{name}：{f.notes[cid]}" for name, f in facts_by if cid in f.notes]
            if notes:
                g.notes[cid] = "；".join(notes)

    use_library = params.get("include_library", True)
    chunk_ids: dict[int, int] = {}

    def add(src: guard.Source) -> int:
        src.id = len(g.sources) + 1
        if src.fields:
            src.fields = units_into_values(src.fields)
        g.sources.append(src)
        return src.id

    for cp in framework.CHECKPOINTS:
        ids: list[int] = []
        seen: dict[int, int] = {}
        for src in data.get(cp.id, []):
            seen[id(src)] = add(src)
            ids.append(seen[id(src)])
        if cp.id in per_product:
            g.groups[cp.id] = [{"name": n, "sources": [seen[id(s)] for s in srcs]}
                               for n, srcs in per_product[cp.id]]
        if use_library and g.library_error is None:
            filters = ({"instrument_id": subject["instrument_id"]} if subject["kind"] == "public"
                       else {"dd_subject_ids": scope})
            try:
                res = search.search_ctx(ctx, cp.query, limit=CHUNKS_PER_CHECKPOINT,
                                       exclude_dd_roles=["nav", "custody"], **filters)
            except Exception as e:  # e.g. embedding model missing
                log.warning("dd library search failed: %s", type(e).__name__)
                g.library_error = LIBRARY_ERROR
                res = {"chunks": []}
            for ch in res.get("chunks", [])[:CHUNKS_PER_CHECKPOINT]:
                sid = chunk_ids.get(ch["chunk_id"])
                if sid is None:
                    page = ch.get("page")
                    title = f"《{ch['title']}》" + (f"第{page}页" if page else "")
                    sid = add(guard.Source(id=0, kind="library", title=title,
                                           time=ch.get("doc_date"), text=ch["body"]))
                    chunk_ids[ch["chunk_id"]] = sid
                    g.library_refs[sid] = {"item_id": ch["item_id"], "page": page}
                if sid not in ids:
                    ids.append(sid)
        g.by_checkpoint[cp.id] = ids
    return g
