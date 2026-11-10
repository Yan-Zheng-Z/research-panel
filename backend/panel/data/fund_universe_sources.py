"""全市场基金数据适配：开放式/场内基金排行、新浪规模表、基金经理任职天数。

每个函数只调用一个数据源，返回固定英文列的 DataFrame，数值列为数值；失败直接抛出
（调用方用 fetch_frame / call_source 记录）。这里不访问数据库、不缓存、不重试。
"""

import re

import requests
import pandas as pd

_RANK_COLS = ["code", "name", "date", "nav", "ret_1w", "ret_1m", "ret_3m", "ret_6m", "ret_1y", "ret_3y"]
_RANK_SOURCE = {
    "基金代码": "code",
    "基金简称": "name",
    "日期": "date",
    "单位净值": "nav",
    "近1周": "ret_1w",
    "近1月": "ret_1m",
    "近3月": "ret_3m",
    "近6月": "ret_6m",
    "近1年": "ret_1y",
    "近3年": "ret_3y",
}
_RANK_NUMERIC = ["nav", "ret_1w", "ret_1m", "ret_3m", "ret_6m", "ret_1y", "ret_3y"]
_SCALE_COLS = ["code", "name", "nav", "shares", "scale_yi", "inception", "managers"]
_SCALE_SYMBOLS = ("股票型基金", "混合型基金", "债券型基金", "货币型基金", "QDII基金")
_MANAGER_COLS = ["name", "fund_code", "tenure_days"]
_TENURE = re.compile(r"^\s*(?:(\d+)\s*年)?\s*(?:(\d+)\s*天)?\s*$")


def _num(series: pd.Series) -> pd.Series:
    """去掉百分号和千分位逗号后转数值（"1,234.5" → 1234.5）；空串/横线变 NaN。"""
    text = series.astype(str).str.strip().str.rstrip("%").str.replace(",", "", regex=False)
    return pd.to_numeric(text, errors="coerce")


def _code(series: pd.Series) -> pd.Series:
    """补足 6 位；缺失代码给 NaN（调用方丢弃），不会变成 "000nan"。"""
    text = series.astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    text = text.where(series.notna() & ~text.str.lower().isin(["", "nan", "none", "nat", "<na>"]))
    return text.str.zfill(6)


def _require(df, columns: list[str], what: str) -> None:
    if df is None or df.empty:
        raise ValueError(f"{what}返回空表")
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ValueError(f"{what}缺少列：{'、'.join(missing)}")


def _rank_frame(df: pd.DataFrame, what: str) -> pd.DataFrame:
    _require(df, list(_RANK_SOURCE), what)
    out = df[list(_RANK_SOURCE)].rename(columns=_RANK_SOURCE).copy()
    out["code"] = _code(out["code"])
    out = out.dropna(subset=["code"])
    out["name"] = out["name"].astype(str).str.strip()
    out["date"] = out["date"].astype(str).str.strip()
    for col in _RANK_NUMERIC:
        out[col] = _num(out[col])
    return out[_RANK_COLS].reset_index(drop=True)


def fetch_open_rank() -> pd.DataFrame:
    """开放式基金全市场排行（东方财富）。"""
    import akshare as ak

    return _rank_frame(ak.fund_open_fund_rank_em(symbol="全部"), "开放式基金排行")


def fetch_exchange_rank() -> pd.DataFrame:
    """场内（ETF/LOF 等）基金排行（东方财富）。"""
    import akshare as ak

    return _rank_frame(ak.fund_exchange_rank_em(), "场内基金排行")


_SINA_URL = (
    "http://vip.stock.finance.sina.com.cn/fund_center/data/jsonp.php/IO.XSRV2."
    "CallbackList['J2cW8KXheoWKdSHc']/NetValueReturn_Service.NetValueReturnOpen"
)
_SINA_TYPE2 = {"股票型基金": "2", "混合型基金": "1", "债券型基金": "3", "货币型基金": "5", "QDII基金": "6"}
_SINA_RENAME = {
    "symbol": "基金代码",
    "sname": "基金简称",
    "dwjz": "单位净值",
    "zmjgm": "总募集规模",
    "zjzfe": "最近总份额",
    "clrq": "成立日期",
    "jjjl": "基金经理",
    "jzrq": "更新日期",
}
# 新浪接口一页最多 10000 行（AKShare 固定只取第 1 页），按总募集规模降序排列；
# 混合型基金超过一页，只取第 1 页会丢掉规模最小的那批基金，所以满页时继续翻页。
_SINA_PAGE_SIZE = 10000
_SINA_MAX_PAGES = 10


def _sina_page(type2: str, page: int) -> pd.DataFrame:
    """直接请求新浪规模接口的一页，列名与 AKShare 的结果一致。"""
    from akshare.utils import demjson

    params = {
        "page": str(page),
        "num": str(_SINA_PAGE_SIZE),
        "sort": "zmjgm",
        "asc": "0",
        "ccode": "",
        "type2": type2,
        "type3": "",
    }
    resp = requests.get(_SINA_URL, params=params, timeout=60)
    resp.raise_for_status()
    text = resp.text
    data = demjson.decode(text[text.find("({") + 1 : -2])["data"]
    df = pd.DataFrame(data)
    if df.empty:
        return pd.DataFrame(columns=list(_SINA_RENAME.values()))
    _require(df, list(_SINA_RENAME), "新浪规模表分页")
    return df[list(_SINA_RENAME)].rename(columns=_SINA_RENAME)


def _fetch_scale_category(symbol: str) -> pd.DataFrame:
    """某一类基金的规模表：第 1 页走 AKShare，满页则自己继续翻页，直到不足一页。"""
    import akshare as ak

    first = ak.fund_scale_open_sina(symbol=symbol)
    _require(first, ["基金代码", "基金简称", "单位净值", "最近总份额", "成立日期", "基金经理"], f"新浪规模表（{symbol}）")
    parts = [first]
    last = first
    page = 1
    while len(last) >= _SINA_PAGE_SIZE and page < _SINA_MAX_PAGES:
        page += 1
        last = _sina_page(_SINA_TYPE2[symbol], page)
        if last.empty:
            break
        parts.append(last)
    return pd.concat(parts, ignore_index=True)


def fetch_scale() -> pd.DataFrame:
    """新浪基金规模表：按类别逐个取（超过一页的翻页）再合并；重复代码保留第一条。
    scale_yi = 份额 × 净值 / 1e8。"""
    raw = pd.concat([_fetch_scale_category(symbol) for symbol in _SCALE_SYMBOLS], ignore_index=True)
    inception = pd.to_datetime(raw["成立日期"], errors="coerce").dt.strftime("%Y-%m-%d")
    out = pd.DataFrame(
        {
            "code": _code(raw["基金代码"]),
            "name": raw["基金简称"].astype(str).str.strip(),
            "nav": _num(raw["单位净值"]),
            "shares": _num(raw["最近总份额"]),
            "inception": inception.astype(object).where(inception.notna(), None),
            "managers": raw["基金经理"].fillna("").astype(str).str.strip(),
        }
    )
    out = out.dropna(subset=["code"])
    out["scale_yi"] = out["shares"] * out["nav"] / 1e8
    out = out.drop_duplicates(subset="code", keep="first").reset_index(drop=True)
    return out[_SCALE_COLS]


def _tenure_days(value) -> float:
    """"1234"、"1234天"、"3年123天" 都转成天数（一年按 365 天）；无法解析为 NaN。"""
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    match = _TENURE.match(text)
    if not text or not match or not any(match.groups()):
        return float("nan")
    return int(match.group(1) or 0) * 365 + int(match.group(2) or 0)


def fetch_manager_tenure() -> pd.DataFrame:
    """基金经理任职：每行一个（经理，现任基金），带累计从业天数。"""
    import akshare as ak

    df = ak.fund_manager_em()
    _require(df, ["姓名", "现任基金代码", "累计从业时间"], "基金经理表")
    out = pd.DataFrame(
        {
            "name": df["姓名"].astype(str).str.strip(),
            "fund_code": _code(df["现任基金代码"]),
            "tenure_days": df["累计从业时间"].map(_tenure_days),
        }
    ).dropna(subset=["fund_code"])
    return out[_MANAGER_COLS].reset_index(drop=True)
