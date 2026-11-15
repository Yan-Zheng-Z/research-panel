"""Numbered sources per research point (design 4.1, Q166/Q167).

`gather` returns program data (market sources, company profile, fund industry weights) plus
library hits, numbered from 1 in point order. Network calls and searches never run under
`ctx.lock`; the lock is only taken for DB reads.
"""

import logging
from dataclasses import dataclass, field
from datetime import date

from panel import settings_store
from panel.ai import guard
from panel.data import akshare_stock
from panel.data.source import fetch_frame
from panel.dd.sources import units_into_values
from panel.industry_research import framework, market
from panel.instruments import repo as inst_repo
from panel.library import search

log = logging.getLogger(__name__)

CHUNKS_PER_POINT = 3
LIBRARY_ERROR = "资料库检索不可用"
NOTE_NO_LIBRARY = "资料库中暂无该行业资料"
NOTE_PROFILE_MISSING = "公司资料暂时取不到"
PROFILE_NAME = "公司资料"
MISSING_TARGET = "标的不存在"


@dataclass
class Gathered:
    subject: dict
    sources: list[guard.Source] = field(default_factory=list)
    by_point: dict[str, list[int]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    sections: list[dict] = field(default_factory=list)
    summary_sources: list[int] = field(default_factory=list)
    library_refs: dict[int, dict] = field(default_factory=dict)
    library_error: str | None = None


def _instrument(ctx, target: str, kind: str) -> dict:
    try:
        iid = int(target)
    except (TypeError, ValueError):
        raise ValueError(MISSING_TARGET) from None
    with ctx.lock:
        row = inst_repo.get_instrument(ctx.conn, iid)
    if row is None or row["kind"] != kind:
        raise ValueError(MISSING_TARGET)
    return dict(row)


def _fetch_profile_source(ctx, code: str) -> guard.Source | None:
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
    try:
        df = fetch_frame(PROFILE_NAME, lambda: akshare_stock.fetch_profile(code),
                         settings=settings, retries=0)
    except Exception as e:  # noqa: BLE001 - the profile is optional
        log.warning("industry profile fetch failed: %s", type(e).__name__)
        return None
    if df is None or len(df) == 0:
        return None
    row = df.iloc[0]

    def cell(key):
        v = row.get(key)
        return "" if v is None or v != v else str(v).strip()

    fields = {k: v for k, v in (("公司名称", cell("company")), ("所属行业", cell("industry"))) if v}
    text = cell("main_business")
    if not fields and not text:
        return None
    return guard.Source(id=0, kind="data", title=PROFILE_NAME, time=None, text=text, fields=fields)


def _weight_source(resolved: dict) -> guard.Source:
    fields, lines = {}, []
    for ind in resolved["industries"]:
        fields[f"{ind['name']}合计占比"] = f"{float(ind['weight_pct']):.2f}%"
        names = "、".join(s["name"] for s in ind["stocks"])
        lines.append(f"{ind['name']}：{names}")
    unmatched = resolved.get("unmatched") or []
    if unmatched:
        total = sum(float(s["weight_pct"]) for s in unmatched)
        fields["未识别持仓合计占比"] = f"{total:.2f}%"
        lines.append("未识别：" + "、".join(s["name"] for s in unmatched))
    return guard.Source(id=0, kind="data", title="行业权重", time=resolved.get("as_of"),
                        text="\n".join(lines), fields=fields)


def _copy(src: guard.Source) -> guard.Source:
    return guard.Source(id=0, kind=src.kind, title=src.title, time=src.time, text=src.text,
                        url=src.url, fields=dict(src.fields) if src.fields else None,
                        keywords=list(src.keywords))


def gather(ctx, kind: str, target: str, params: dict, *, today: date,
           resolved: dict | None = None) -> Gathered:
    ctx.ensure_connection()
    inst = None
    if kind == "industry":
        subject = {"kind": "industry", "target": target, "name": target, "industry": target}
        plan = [(target, framework.points_for("industry"))]
    elif kind == "stock":
        inst = _instrument(ctx, target, "stock")
        industry = (resolved or {}).get("industry")
        if not industry:
            raise ValueError("请先选择所属行业")
        subject = {"kind": "stock", "target": str(inst["id"]), "name": inst["name"],
                   "code": inst["code"], "industry": industry}
        plan = [(industry, framework.points_for("stock"))]
    elif kind == "fund":
        inst = _instrument(ctx, target, "fund")
        inds = (resolved or {}).get("industries") or []
        if not inds:
            raise ValueError("前十大持仓都没有对应到同花顺行业")
        subject = {"kind": "fund", "target": str(inst["id"]), "name": inst["name"],
                   "code": inst["code"]}
        plan = [(ind["name"], framework.fund_points(i)) for i, ind in enumerate(inds, start=1)]
    else:
        raise ValueError("不支持的类型")

    g = Gathered(subject=subject)
    if kind == "fund":
        g.sections = [{"index": i, "industry": ind["name"], "weight_pct": ind["weight_pct"]}
                      for i, ind in enumerate(resolved["industries"], start=1)]

    def add(src: guard.Source) -> int:
        src.id = len(g.sources) + 1
        if src.fields:
            src.fields = units_into_values(src.fields)
        g.sources.append(src)
        return src.id

    # Network work first, all outside the lock.
    market_by_industry: dict[str, tuple[list[guard.Source], list[str]]] = {}
    for name, _points in plan:
        if name not in market_by_industry:
            market_by_industry[name] = market.market_sources(ctx, name, params, today=today)
    profile = _fetch_profile_source(ctx, subject["code"]) if kind == "stock" else None

    use_library = params.get("include_library", True)
    chunk_ids: dict[int, int] = {}

    def search_once(query: str, **filters) -> list[dict]:
        if g.library_error is not None:
            return []
        try:
            res = search.search_ctx(ctx, query, limit=CHUNKS_PER_POINT,
                                    exclude_dd_roles=["nav", "custody"], **filters)
        except Exception as e:  # noqa: BLE001 - e.g. embedding model missing
            log.warning("industry library search failed: %s", type(e).__name__)
            g.library_error = LIBRARY_ERROR
            return []
        return list(res.get("chunks", []))[:CHUNKS_PER_POINT]

    for name, points in plan:
        msources, merrors = market_by_industry[name]
        for p in points:
            ids: list[int] = []
            if p.scope == "market":
                ids = [add(_copy(src)) for src in msources]
                if merrors:
                    g.errors[p.id] = list(merrors)
                g.by_point[p.id] = ids
                continue
            profile_missing = p.id == "1-4" and kind == "stock" and profile is None
            if p.id == "1-4" and profile is not None:
                ids.append(add(_copy(profile)))
            searched = False
            if use_library and g.library_error is None:
                chunks = search_once(p.query, industry=name)
                if p.scope == "company":
                    chunks += search_once(p.query, instrument_id=inst["id"])
                searched = g.library_error is None
                for ch in chunks:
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
            if profile_missing:
                if any(i in g.library_refs for i in ids):
                    g.notes[p.id] = NOTE_PROFILE_MISSING
                else:
                    g.errors[p.id] = [PROFILE_NAME]
            g.by_point[p.id] = ids
            if g.library_error is not None and not ids:
                g.notes[p.id] = LIBRARY_ERROR
            elif searched and not ids:
                g.notes[p.id] = NOTE_NO_LIBRARY

    if kind == "fund":
        g.summary_sources.append(add(_weight_source(resolved)))
    return g
