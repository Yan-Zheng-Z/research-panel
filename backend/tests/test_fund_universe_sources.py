from pathlib import Path

import akshare
import pandas as pd
import pytest

from panel.data import fund_universe_sources as src

FX = Path(__file__).parent / "fixtures" / "akshare"
RANK_COLS = ["code", "name", "date", "nav", "ret_1w", "ret_1m", "ret_3m", "ret_6m", "ret_1y", "ret_3y"]


def _frame(name):
    return pd.read_csv(FX / name, dtype=str)


def test_open_rank_columns_and_numeric(monkeypatch):
    monkeypatch.setattr(akshare, "fund_open_fund_rank_em", lambda **kw: _frame("fund_open_rank.csv"))
    df = src.fetch_open_rank()
    assert list(df.columns) == RANK_COLS
    assert len(df) == 20
    first = df.iloc[0]
    assert first["code"] == "002910" and first["ret_1y"] == 114.78 and first["nav"] == 7.5428
    assert pd.api.types.is_float_dtype(df["ret_3y"])
    assert pd.isna(df.loc[1, "ret_3y"])  # 空串变 NaN


def test_open_rank_percent_strings_and_blank(monkeypatch):
    raw = _frame("fund_open_rank.csv").head(2)
    raw.loc[0, "近1周"] = "3.93%"
    raw.loc[1, "近1周"] = "---"
    monkeypatch.setattr(akshare, "fund_open_fund_rank_em", lambda **kw: raw)
    df = src.fetch_open_rank()
    assert df.loc[0, "ret_1w"] == 3.93 and pd.isna(df.loc[1, "ret_1w"])


def test_exchange_rank_columns(monkeypatch):
    monkeypatch.setattr(akshare, "fund_exchange_rank_em", lambda **kw: _frame("fund_exchange_rank.csv"))
    df = src.fetch_exchange_rank()
    assert list(df.columns) == RANK_COLS
    assert len(df) == 20 and df.iloc[0]["code"] == "159981" and df.iloc[0]["ret_6m"] == 9.74


def test_rank_missing_column_raises(monkeypatch):
    monkeypatch.setattr(
        akshare, "fund_exchange_rank_em", lambda **kw: _frame("fund_exchange_rank.csv").drop(columns=["近1年"])
    )
    with pytest.raises(ValueError):
        src.fetch_exchange_rank()


def _scale_patch(monkeypatch, frame=None, calls=None):
    def fake(symbol):
        if calls is not None:
            calls.append(symbol)
        return (frame if frame is not None else _frame("fund_scale_sina.csv")).copy()

    monkeypatch.setattr(akshare, "fund_scale_open_sina", fake)


def test_scale_columns_scale_yi_and_zero_pad(monkeypatch):
    calls = []
    _scale_patch(monkeypatch, calls=calls)
    df = src.fetch_scale()
    assert calls == ["股票型基金", "混合型基金", "债券型基金", "货币型基金", "QDII基金"]
    assert list(df.columns) == ["code", "name", "nav", "shares", "scale_yi", "inception", "managers"]
    assert df["code"].is_unique and len(df) == 16  # 五次调用返回同一张表，重复代码只留一条
    row = df[df["code"] == "510300"].iloc[0]
    assert row["scale_yi"] == pytest.approx(24119600000 * 4.1331 / 1e8)
    assert row["managers"] == "柳军"
    assert "009341" in set(df["code"])


def test_scale_int_codes_are_zero_padded(monkeypatch):
    raw = pd.DataFrame(
        {
            "基金代码": [9341, 510300],
            "基金简称": ["甲", "乙"],
            "单位净值": [2.0, 4.0],
            "最近总份额": [5e8, 1e10],
            "成立日期": ["2020-05-22", "2012-05-04"],
            "基金经理": ["A", None],
        }
    )
    _scale_patch(monkeypatch, raw)
    df = src.fetch_scale()
    assert list(df["code"]) == ["009341", "510300"]
    assert df.iloc[0]["scale_yi"] == pytest.approx(10.0)  # 5e8 × 2 / 1e8
    assert df.iloc[1]["managers"] == ""


def test_manager_tenure(monkeypatch):
    monkeypatch.setattr(akshare, "fund_manager_em", lambda **kw: _frame("fund_manager_table.csv"))
    df = src.fetch_manager_tenure()
    assert list(df.columns) == ["name", "fund_code", "tenure_days"]
    assert len(df) == 20
    first = df.iloc[0]
    assert first["name"] == "艾邦妮" and first["fund_code"] == "001924" and first["tenure_days"] == 1532


@pytest.mark.parametrize(
    "text,days",
    [("1234天", 1234), ("3年123天", 3 * 365 + 123), ("2年", 730), ("1532", 1532)],
)
def test_tenure_text_parsing(text, days):
    assert src._tenure_days(text) == days


def test_tenure_bad_text_is_nan():
    assert pd.isna(src._tenure_days("")) and pd.isna(src._tenure_days("未知"))


def test_scale_pages_past_cap(monkeypatch):
    monkeypatch.setattr(src, "_SINA_PAGE_SIZE", 3)
    cols = ["基金代码", "基金简称", "单位净值", "最近总份额", "成立日期", "基金经理"]

    def mk(codes):
        return pd.DataFrame({c: v for c, v in zip(cols, [codes, ["n"] * len(codes), [1.0] * len(codes), [1e8] * len(codes), ["2020-01-01"] * len(codes), ["m"] * len(codes)])})

    page1 = mk(["000001", "000002", "000003"])  # 满页
    page2 = mk(["000003", "000004"])  # 不足一页，含与上页重复的代码
    pages = []

    def fake_ak(symbol):
        return page1 if symbol == "混合型基金" else mk([f"1{_SCALE_SYMBOLS.index(symbol):05d}"])

    def fake_page(type2, page):
        pages.append((type2, page))
        return page2

    _SCALE_SYMBOLS = src._SCALE_SYMBOLS
    monkeypatch.setattr(akshare, "fund_scale_open_sina", fake_ak)
    monkeypatch.setattr(src, "_sina_page", fake_page)
    df = src.fetch_scale()
    assert pages == [("1", 2)]  # 只有满页的混合型基金继续翻页，且在不足一页处停止
    assert df["code"].is_unique
    assert {"000001", "000002", "000003", "000004"} <= set(df["code"])
    assert len(df) == 4 + 4


def test_missing_codes_dropped_and_inception_none(monkeypatch):
    raw = pd.DataFrame(
        {
            "基金代码": [None, 9341, float("nan")],
            "基金简称": ["x", "y", "z"],
            "单位净值": [1.0, 2.0, 1.0],
            "最近总份额": [1e8, 1e8, 1e8],
            "成立日期": ["2020-01-01", None, "2020-01-01"],
            "基金经理": ["a", "b", "c"],
        }
    )
    monkeypatch.setattr(akshare, "fund_scale_open_sina", lambda symbol: raw.copy())
    df = src.fetch_scale()
    assert list(df["code"]) == ["009341"] and df.iloc[0]["inception"] is None

    ranks = _frame("fund_open_rank.csv").head(2)
    ranks.loc[0, "基金代码"] = None
    monkeypatch.setattr(akshare, "fund_open_fund_rank_em", lambda **kw: ranks)
    assert list(src.fetch_open_rank()["code"]) == ["021179"]


def test_comma_formatted_numbers_parse(monkeypatch):
    raw = _frame("fund_open_rank.csv").head(1)
    raw.loc[0, "单位净值"] = "1,234.5"
    raw.loc[0, "近1年"] = "1,050.25%"
    monkeypatch.setattr(akshare, "fund_open_fund_rank_em", lambda **kw: raw)
    df = src.fetch_open_rank()
    assert df.loc[0, "nav"] == 1234.5 and df.loc[0, "ret_1y"] == 1050.25

    scale = pd.DataFrame({"基金代码": ["000001"], "基金简称": ["甲"], "单位净值": ["1,000.5"],
                          "最近总份额": ["200,000,000"], "成立日期": ["2020-01-01"], "基金经理": ["A"]})
    monkeypatch.setattr(akshare, "fund_scale_open_sina", lambda symbol: scale.copy())
    out = src.fetch_scale()
    assert out.iloc[0]["nav"] == 1000.5 and out.iloc[0]["shares"] == 2e8
    assert out.iloc[0]["scale_yi"] == pytest.approx(2001.0)


def test_scale_empty_or_missing_columns_raise(monkeypatch):
    monkeypatch.setattr(akshare, "fund_scale_open_sina", lambda symbol: pd.DataFrame())
    with pytest.raises(ValueError):
        src.fetch_scale()
    monkeypatch.setattr(akshare, "fund_scale_open_sina",
                        lambda symbol: _frame("fund_scale_sina.csv").drop(columns=["最近总份额"]))
    with pytest.raises(ValueError):
        src.fetch_scale()


def test_manager_empty_or_missing_columns_raise(monkeypatch):
    monkeypatch.setattr(akshare, "fund_manager_em", lambda **kw: pd.DataFrame())
    with pytest.raises(ValueError):
        src.fetch_manager_tenure()
    monkeypatch.setattr(akshare, "fund_manager_em",
                        lambda **kw: _frame("fund_manager_table.csv").drop(columns=["累计从业时间"]))
    with pytest.raises(ValueError):
        src.fetch_manager_tenure()


class _Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def _stub_get(monkeypatch, text):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append({"url": url, "params": params, "timeout": timeout})
        return _Resp(text)

    monkeypatch.setattr(src.requests, "get", fake_get)
    return calls


def test_sina_page_params_and_jsonp(monkeypatch):
    body = (  # Sina wraps the object as callback(({...})) behind a script comment
        "/*<script>location.href='//sina.com';</script>*/\n"
        "IO.XSRV2.CallbackList['J2cW8KXheoWKdSHc'](({total_num:\"2\",data:["
        "{symbol:\"000001\",sname:\"甲\",dwjz:\"1.5\",zmjgm:\"9\",zjzfe:\"100\",clrq:\"2020-01-01\","
        "jjjl:\"A\",jzrq:\"2026-11-10\",extra:\"x\"}]}))"
    )
    calls = _stub_get(monkeypatch, body)
    df = src._sina_page("1", 3)
    assert calls[0]["url"] == src._SINA_URL and calls[0]["timeout"] == 60
    assert calls[0]["params"] == {"page": "3", "num": str(src._SINA_PAGE_SIZE), "sort": "zmjgm", "asc": "0",
                                  "ccode": "", "type2": "1", "type3": ""}
    assert list(df.columns) == list(src._SINA_RENAME.values())
    assert df.iloc[0]["基金代码"] == "000001" and df.iloc[0]["基金经理"] == "A"


def test_sina_page_empty_page(monkeypatch):
    _stub_get(monkeypatch, "IO.XSRV2.CallbackList['J2cW8KXheoWKdSHc'](({total_num:\"0\",data:[]}))")
    df = src._sina_page("1", 2)
    assert df.empty and list(df.columns) == list(src._SINA_RENAME.values())


def test_sina_page_missing_columns_raise(monkeypatch):
    _stub_get(monkeypatch, "IO.XSRV2.CallbackList['J2cW8KXheoWKdSHc'](({data:[{symbol:\"000001\"}]}))")
    with pytest.raises(ValueError):
        src._sina_page("1", 2)
