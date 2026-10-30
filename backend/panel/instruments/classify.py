from typing import Literal

Kind = Literal["stock", "etf", "fund"]
KIND_ORDER = {"stock": 0, "etf": 1, "fund": 2}
_ETF_PREFIXES = ("51", "56", "58", "159")


def stock_exchange(code: str) -> str | None:
    if code.startswith("6"):
        return "SH"
    if code.startswith(("0", "3")):
        return "SZ"
    return None


def fund_kind(code: str) -> Kind:
    return "etf" if code.startswith(_ETF_PREFIXES) else "fund"


def fund_exchange(code: str) -> str | None:
    """Exchange of an exchange-traded fund; OTC funds have none."""
    if fund_kind(code) != "etf":
        return None
    return "SZ" if code.startswith("159") else "SH"
