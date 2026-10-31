"""Rule-based ranking for the "market news" section (plan decision E2).

No model call: score each item by how often instrument names, codes and industry terms
appear in its title and body, then break ties by the newer timestamp.
"""


def _time_key(item: dict) -> str:
    return str(item.get("time") or "")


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
