"""Rule-based ranking for the "market news" section (plan decision E2).

No model call: score each item by how often instrument names, codes and industry terms
appear in its title and body, then break ties by the newer timestamp.
"""


import re
from datetime import datetime

# 改版（计划 2026-11-03）：同一事件多来源合并（R2）、分组（R3）
SIMILAR = 0.5
MAX_GAP_HOURS = 6
GROUP_HOLDING = "与持仓相关"
GROUP_MACRO = "宏观政策"
GROUP_OTHER = "其他要闻"
MACRO_KEYS = (
    "央行", "人民银行", "国务院", "财政部", "发改委", "证监会", "统计局", "美联储",
    "降准", "降息", "利率", "通胀", "CPI", "PPI", "GDP", "PMI", "就业", "非农", "关税",
)
_BRACKET = re.compile(r"^【[^】]*】")
_NON_WORD = re.compile(r"[\W_]+")


def _time_key(item: dict) -> str:
    return str(item.get("time") or "")


def _norm(title: str) -> str:
    return _NON_WORD.sub("", _BRACKET.sub("", title or "")).casefold()


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1)} or ({text} if text else set())


def _similar(a: set[str], b: set[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= SIMILAR


def _moment(item: dict) -> datetime | None:
    raw = str(item.get("time") or "")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _close(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return True
    return abs((a - b).total_seconds()) <= MAX_GAP_HOURS * 3600


def cluster(items: list[dict]) -> list[dict]:
    """Merge reports of the same event (similar titles, published within 6 hours).

    Each result keeps the newest member's title/time/url and adds ``outlets`` (newest
    first, de-duplicated). A merged item's ``content`` lists every member's original
    text as ``【来源 HH:MM】正文``; a single item keeps its own text.
    """
    groups: list[list[dict]] = []
    keys: list[list[set[str]]] = []
    for item in sorted(items, key=_time_key, reverse=True):
        grams = _bigrams(_norm(str(item.get("title") or "")))
        moment = _moment(item)
        for members, member_keys in zip(groups, keys):
            if any(
                _similar(grams, k) and _close(moment, _moment(m))
                for m, k in zip(members, member_keys)
            ):
                members.append(item)
                member_keys.append(grams)
                break
        else:
            groups.append([item])
            keys.append([grams])
    out = []
    for members in groups:
        head = members[0]
        outlets = list(dict.fromkeys(str(m.get("source") or "") for m in members if m.get("source")))
        if len(members) == 1:
            content = head.get("content") or head.get("title")
        else:
            content = "\n".join(
                f"【{m.get('source') or '未知来源'} {str(m.get('time') or '')[11:16]}】"
                f"{m.get('content') or m.get('title') or ''}"
                for m in members
            )
        out.append(
            {
                **head,
                "content": content,
                "url": next((m.get("url") for m in members if m.get("url")), None),
                "outlets": outlets,
            }
        )
    return out


def group_of(item: dict, terms: list[str]) -> str:
    """与持仓相关 / 宏观政策 / 其他要闻。"""
    text = (str(item.get("title") or "") + " " + str(item.get("content") or "")).casefold()
    if any(str(t).strip() and str(t).strip().casefold() in text for t in terms):
        return GROUP_HOLDING
    if any(k.casefold() in text for k in MACRO_KEYS):
        return GROUP_MACRO
    return GROUP_OTHER


def _score(item: dict, terms: list[str]) -> int:
    title = str(item.get("title") or "").casefold()
    text = str(item.get("text") or item.get("content") or "").casefold()
    return sum(title.count(term) + text.count(term) for term in terms)


def top_market_news(
    items: list[dict], keywords: dict[str, list[str]], n: int = 10
) -> list[dict]:
    """Return at most ``n`` news items: keyword hits descending, then time descending.

    ``keywords`` maps an instrument key (for example ``"stock:600519"``) to its name,
    code and industry words. Duplicate terms are counted once.
    """
    terms = sorted(
        {str(term).strip().casefold() for values in keywords.values() for term in values if str(term).strip()}
    )
    if not terms:
        return sorted(items, key=_time_key, reverse=True)[:n]
    return sorted(
        items,
        key=lambda item: (_score(item, terms), _time_key(item)),
        reverse=True,
    )[:n]
