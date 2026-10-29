import pandas as pd

_FUND_COLUMNS = {"基金代码": "code", "基金简称": "name", "基金类型": "fund_type"}


def fetch_stocks() -> pd.DataFrame:
    import akshare as ak

    df = ak.stock_info_a_code_name()
    return df[["code", "name"]].astype(str)


def fetch_funds() -> pd.DataFrame:
    import akshare as ak

    df = ak.fund_name_em().rename(columns=_FUND_COLUMNS)
    return df[["code", "name", "fund_type"]].astype(str)
