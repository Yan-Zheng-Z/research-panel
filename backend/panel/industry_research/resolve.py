"""股票所属的同花顺行业，以及基金前十大持仓的重仓行业。

对应顺序：已记住（任何来源）→ 研报里的行业 → 公司资料里的行业 → 对不上（交给用户手选）。
网络请求都在锁外；写库在锁内，且写前核对工作空间（切换了就不写，只返回结果）。"""

import math
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date

from panel import settings_store
from panel.data import akshare_fund, akshare_stock
from panel.data.source import fetch_frame
from panel.industry.service import best_matches
from panel.industry_research import repo

STOCK_TIMEOUT_S = 30.0
MAX_WORKERS = 4
TOP_STOCKS = 10
TOP_INDUSTRIES = 3


def _settings(ctx) -> dict:
    with ctx.lock:
        if ctx.conn is None:
            return {}
        return settings_store.get_all(ctx.conn)


def _remembered(ctx, code: str):
    with ctx.lock:
        if ctx.conn is None:
            return None
        return repo.get_stock_industry(ctx.conn, code)


def _remember(ctx, workspace_id, code, industry, origin, source_name) -> None:
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return
        repo.set_stock_industry(ctx.conn, code, industry, origin, source_name)


def _first_industry(df) -> str | None:
    if df is None or len(df) == 0 or "industry" not in df.columns:
        return None
    for value in df["industry"]:
        text = "" if value is None else str(value).strip()
        if text and text.lower() not in ("nan", "none"):
            return text
    return None


def _match(raw: str | None, names: list[str]) -> str | None:
    if not raw:
        return None
    found = best_matches(raw, names)
    return sorted(found)[0] if found else None


def stock_industry(ctx, code: str, *, names: list[str]) -> dict:
    row = _remembered(ctx, code)
    if row is not None:
        return {"industry": row["industry"], "origin": row["origin"],
                "source_name": row["source_name"], "candidates": []}
    workspace_id = ctx.workspace_id
    settings = _settings(ctx)
    steps = (
        ("report", "个股研报行业", akshare_stock.fetch_research),
        ("profile", "公司资料行业", akshare_stock.fetch_profile),
    )
    for origin, source, fn in steps:
        try:
            df = fetch_frame(source, lambda fn=fn: fn(code), settings=settings,
                             retries=0, allow_empty=True)
        except Exception:  # noqa: BLE001 - one failed source just moves on
            continue
        raw = _first_industry(df)
        hit = _match(raw, names)
        if hit:
            _remember(ctx, workspace_id, code, hit, origin, raw)
            return {"industry": hit, "origin": origin, "source_name": raw, "candidates": []}
    return {"industry": None, "origin": None, "source_name": None, "candidates": list(names)}


def choose(ctx, code: str, industry: str, *, names: list[str]) -> dict:
    workspace_id = ctx.workspace_id
    if industry not in names:
        raise ValueError("没有这个同花顺行业")
    _remember(ctx, workspace_id, code, industry, "user", None)
    return {"industry": industry, "origin": "user", "source_name": None, "candidates": []}


def _w(value) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return 0.0
    return f if math.isfinite(f) else 0.0


def fund_industries(ctx, fund_code: str, *, names: list[str], today: date) -> dict:
    """前十大持仓（失败抛 DataUnavailable）→ 逐只对应行业 → 权重前 3 个行业 + 未识别。"""
    settings = _settings(ctx)
    df = fetch_frame("基金持仓", lambda: akshare_fund.fetch_holdings(fund_code, today),
                     settings=settings, retries=0)
    df = df.copy()
    df["_w"] = df["weight_pct"].map(_w)
    df = df.sort_values("_w", ascending=False, kind="stable").head(TOP_STOCKS)
    as_of = str(df["quarter"].iloc[0]) if len(df) else None
    holdings = [{"code": str(r["stock_code"]), "name": str(r["stock_name"]), "weight_pct": r["_w"]}
                for _, r in df.iterrows()]

    pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="fund-ind")
    try:
        futures = [pool.submit(stock_industry, ctx, h["code"], names=names) for h in holdings]
        budget = STOCK_TIMEOUT_S * math.ceil(len(futures) / MAX_WORKERS)
        done, _pending = wait(futures, timeout=budget)
        results = []
        for fut in futures:
            try:
                results.append(fut.result().get("industry") if fut in done else None)
            except Exception:  # noqa: BLE001
                results.append(None)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    groups: dict[str, dict] = {}
    unmatched = []
    for h, industry in zip(holdings, results):
        item = {"code": h["code"], "name": h["name"], "weight_pct": round(h["weight_pct"], 2)}
        if industry is None:
            unmatched.append(item)
            continue
        g = groups.setdefault(industry, {"name": industry, "_sum": 0.0, "stocks": []})
        g["_sum"] += h["weight_pct"]
        g["stocks"].append(item)
    ranked = sorted(groups.values(), key=lambda g: -g["_sum"])[:TOP_INDUSTRIES]
    industries = [{"name": g["name"], "weight_pct": round(g["_sum"], 2), "stocks": g["stocks"]}
                  for g in ranked]
    return {"as_of": as_of, "industries": industries, "unmatched": unmatched}
