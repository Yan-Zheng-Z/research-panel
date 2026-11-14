"""Anti-hallucination core: shared prompt, numbered sources, number verification.

Everything in this module is pure logic (no I/O, no database, no network, no clock).
The briefing generator (Task 4) builds a numbered source table with :func:`format_sources`,
feeds it to the model together with :data:`SYSTEM_PROMPT`, then runs :func:`verify` over the
model's text and optionally :func:`strip_unverified`.  The source table itself always keeps
the full text: :func:`brief_text` only decides what is sent to the model.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from panel.llm.client import estimate_tokens

SYSTEM_PROMPT = (
    "你是证券研究助理。必须遵守：\n"
    "1. 只能使用【资料】中提供的内容。每个数字、日期、比例和事实性陈述后面都要紧跟来源编号，"
    "格式为 [n]，n 是资料编号；同一句引用多个来源写成 [1][3]。"
    "每个分句（逗号、分号隔开的部分）里出现数字时，编号要紧跟在这个分句后面，不要只写在整段末尾。\n"
    '2. 资料里没有的信息，明确写"资料中未提及"，不推测，不用你自己的知识补充任何数字。\n'
    '3. 可以写观点和推理，但要与事实分开，并在句首标注"分析："。分析里出现的数字同样必须带来源编号。\n'
    "4. 不要编造来源编号；不要引用不存在的编号。\n"
    "5. 【资料】里数字后面带〔F编号〕的，引用这个数字时只写〔F编号〕，不要自己抄写或改写数字，"
    "程序会填入准确数值并加上来源编号；不带〔F编号〕的数字照常写出并标来源编号。"
)

DELETED_MARK = "〔未核实数字已删除〕"

REASON_NO_CITATION = "无来源编号"
REASON_MISSING_SOURCE = "来源编号不存在"
REASON_NOT_FOUND = "来源中未找到该数字"

_BRIEF_KINDS = frozenset({"news", "notice", "announcement", "flash"})

_SCALE = {"万亿": 1e12, "亿": 1e8, "万": 1e4, "千": 1e3}
_SENTENCE_END = re.compile(r"[。！？；\n]")
_SPLIT_SENTENCES = re.compile(r"(?<=[。！？；\n])")
_CITATION = re.compile(r"\[(\d+)\]")
_RANGE_DASH = "-–—~～"
_CITE_ITEM = rf"\d+(?:\s*[{_RANGE_DASH}]\s*\d+)?"
_CITE_GROUP = re.compile(
    rf"[\[【［]\s*({_CITE_ITEM}(?:\s*[,，、]\s*{_CITE_ITEM})*)\s*[\]】］]"
)
_THOUSANDS = re.compile(r"(?<!\d)\d{1,3},\d{3}(?!\d)")
_CITE_RANGE = re.compile(rf"(\d+)\s*[{_RANGE_DASH}]\s*(\d+)")
_CITATION_MASK = re.compile(r"\[\s*\d+(?:\s*[,，]\s*\d+)*\s*\]")

# List / template numbering that is not content: "1." / "1、" / "（1）" at line start,
# numbering right after "分析：", and "今日要点1：" style template labels.
_MARKER_PATTERNS = (
    re.compile(r"(?m)^[ \t]*\d{1,3}[.．](?!\d)"),
    re.compile(r"(?m)^[ \t]*\d{1,3}、"),
    re.compile(r"(?m)^[ \t]*[（(]\d{1,3}[）)]"),
    re.compile(r"分析：\s*\d{1,3}[.．、](?!\d)"),
    re.compile(r"(?:今日要点|要点)\s*\d{1,3}[：:、.．]"),
)

_DATE_RE = re.compile(
    r"(?<!\d)(?P<year>\d{4})(?:[-/年])(?P<month1>\d{1,2})[-/月](?P<day1>\d{1,2})日?"
    r"|(?<!\d)(?P<month2>\d{1,2})月(?P<day2>\d{1,2})日"
    r"|(?<!\d)(?P<month3>\d{1,2})/(?P<day3>\d{1,2})(?!\d)"
)

_NUMBER_RE = re.compile(
    r"(?<![\d.])"
    r"(?P<sign>[+\-])?"
    r"(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?:"
    r"(?P<scale>万亿|亿|万|千)(?P<scale_currency>美元|元)?"
    r"|(?P<currency>美元|元)"
    r"|(?P<unit>个百分点|个月|％|%|‰|bp|点|倍|手|股|次|年|月|日)"
    r"))?",
    re.IGNORECASE,
)


def normalize_citations(text: str) -> str:
    """Rewrite ``[1, 2]`` / ``[1-3]`` / ``【1】`` style citations to ``[1][2][3]``.

    Plain ``[12]``, ``〔F1-2〕`` placeholders, ``〔1〕`` and non-digit brackets are left
    alone; ranges wider than 20 (or reversed), and numbers >= 1000 (years) stay unchanged.
    """
    if not text:
        return text

    def repl(m: re.Match) -> str:
        if _THOUSANDS.search(m.group(1)):
            return m.group(0)
        ids: list[int] = []
        for part in re.split(r"[,，、]", m.group(1)):
            r = _CITE_RANGE.fullmatch(part.strip())
            if r:
                a, b = int(r.group(1)), int(r.group(2))
                if a > b or b - a > 20:
                    return m.group(0)
                ids.extend(range(a, b + 1))
            else:
                ids.append(int(part.strip()))
        if any(i >= 1000 for i in ids) or any(
            re.fullmatch(r"0\d*", n) for n in re.findall(r"\d+", m.group(1))
        ):
            return m.group(0)
        return "".join(f"[{i}]" for i in ids)

    return _CITE_GROUP.sub(repl, text)


def normalize_citations_mapped(text: str) -> tuple[str, list[int]]:
    """:func:`normalize_citations` plus ``back``: ``back[i]`` is the index in ``text`` of
    character ``i`` of the result (``back[len(result)] == len(text)``). Characters inside a
    rewritten bracket map to that bracket's start."""
    out: list[str] = []
    back: list[int] = []
    pos = 0
    for m in _CITE_GROUP.finditer(text or ""):
        out.append(text[pos:m.start()])
        back.extend(range(pos, m.start()))
        rewritten = normalize_citations(m.group(0))
        out.append(rewritten)
        back.extend([m.start()] * len(rewritten) if rewritten != m.group(0)
                    else range(m.start(), m.end()))
        pos = m.end()
    text = text or ""
    out.append(text[pos:])
    back.extend(range(pos, len(text)))
    back.append(len(text))
    return "".join(out), back


@dataclass
class Source:
    id: int
    kind: str
    title: str
    time: str | None
    text: str
    url: str | None = None
    fields: dict | None = None
    keywords: list[str] = field(default_factory=list)


@dataclass
class NumberCheck:
    start: int
    end: int
    raw: str
    value: float
    unit: str
    cited: list[int]
    status: Literal["verified", "unverified"]
    reason: str | None


def brief_text(text: str, keywords: list[str], limit: int = 300) -> str:
    """Rule-based extract of the sentences worth sending to the model.

    Sentences containing a digit or one of ``keywords`` are taken first (original order),
    then the remaining sentences fill the budget.  Sentences are never rewritten and are
    joined back verbatim, so every number can still be found in the source.
    """
    sentences = [s for s in _SPLIT_SENTENCES.split(text) if s]
    if not sentences:
        return ""

    def preferred(sentence: str) -> bool:
        return any(ch.isdigit() for ch in sentence) or any(
            keyword and keyword in sentence for keyword in keywords
        )

    primary = [i for i, sentence in enumerate(sentences) if preferred(sentence)]
    primary_set = set(primary)
    ordered = [sentences[i] for i in primary]
    ordered += [s for i, s in enumerate(sentences) if i not in primary_set]

    out = ""
    for sentence in ordered:
        if len(out) + len(sentence) <= limit:
            out += sentence
            continue
        remaining = limit - len(out)
        if remaining >= 1:
            out += sentence[: remaining - 1] + "…"
        return out
    return out


def format_sources(sources: list[Source]) -> str:
    """Render the numbered source table that every model call receives."""
    blocks = []
    for source in sources:
        header = f"【资料 {source.id}】{source.kind}｜{source.time or ''}｜{source.title}"
        if source.fields:
            from panel.ai import facts  # 延迟导入：facts 依赖本模块

            body = "\n".join(f"{key}: {value}" for key, value in facts.annotate_fields(source).items())
        elif source.kind in _BRIEF_KINDS:
            body = brief_text(source.text, source.keywords)
        else:
            body = source.text
        blocks.append(f"{header}\n{body}")
    return "\n\n".join(blocks)


def _masked(text: str) -> str:
    """Blank citation markers and list/template numbering, keeping every offset intact."""
    chars = list(text)
    spans = []
    for pattern in (_CITATION_MASK, *_MARKER_PATTERNS):
        spans.extend((m.start(), m.end()) for m in pattern.finditer(text))
    for start, end in spans:
        for i in range(start, end):
            chars[i] = " "
    return "".join(chars)


def _date_value(match: re.Match) -> float:
    if match.group("year") is not None:
        return float(
            int(match.group("year")) * 10000
            + int(match.group("month1")) * 100
            + int(match.group("day1"))
        )
    if match.group("month2") is not None:
        month, day = match.group("month2"), match.group("day2")
    else:
        month, day = match.group("month3"), match.group("day3")
    return float(int(month) * 100 + int(day))


def extract_numbers(text: str) -> list[tuple[int, int, str, float, str]]:
    """Extract numbers with their immediately following unit, skipping non-content digits.

    Returns ``(start, end, raw, value, unit)`` tuples sorted by position.  ``raw`` includes
    the unit (``"1.2 亿元"``); ``unit`` is normalized (``"%", "亿", "bp", "date", ""`` …).
    Dates such as ``2026-10-30`` / ``10月30日`` / ``10/30`` become one item with
    ``unit="date"``.
    """
    masked = _masked(text)
    items: list[tuple[int, int, str, float, str]] = []
    date_spans = []

    for match in _DATE_RE.finditer(masked):
        span = (match.start(), match.end())
        date_spans.append(span)
        items.append((span[0], span[1], text[span[0] : span[1]], _date_value(match), "date"))

    for match in _NUMBER_RE.finditer(masked):
        start, end = match.start(), match.end()
        if any(start < date_end and end > date_start for date_start, date_end in date_spans):
            continue
        value = float(match.group("number").replace(",", ""))
        if match.group("sign") == "-":
            value = -value
        if match.group("scale"):
            unit = match.group("scale") + (match.group("scale_currency") or "")
        elif match.group("currency"):
            unit = match.group("currency")
        elif match.group("unit"):
            unit = match.group("unit")
            if unit == "个月":
                unit = "月"
            unit = "%" if unit == "％" else unit.lower()
        else:
            unit = ""
        items.append((start, end, text[start:end], value, unit))

    items.sort(key=lambda item: item[0])
    return items


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        spans.append((start, match.end()))
        start = match.end()
    spans.append((start, len(text)))
    return spans


def _source_numbers(source: Source) -> list[tuple[int, int, str, float, str]]:
    """Every number the model can see for this source.

    The model receives the rendered header (time and title) as well as the body, so a
    headline number must verify even when it never appears in the article text.
    """
    parts = [source.title or "", source.time or ""]
    if source.text:
        parts.append(source.text)
    if source.fields:
        parts.append("\n".join(f"{key}: {value}" for key, value in source.fields.items()))
    return extract_numbers("\n".join(parts))


_CURRENCY_FAMILY = {"元": "currency_cny", "美元": "currency_usd"}
_TIME_FAMILY = {"年": "time_year", "月": "time_month", "日": "time_day"}
_OTHER_FAMILY = {
    "点": "unit_point",
    "倍": "unit_multiple",
    "手": "unit_lot",
    "股": "unit_share",
    "次": "unit_time",
}


def _unit_factor(unit: str) -> tuple[float, str]:
    """Split a raw unit into its magnitude multiplier and its unit family.

    Scale prefixes (万亿/亿/万/千) only multiply; the remaining suffix decides the
    family so that 美元 never matches 元 and 年 never matches 月.  A bare number is
    ``numeric`` and may still match any source unit of the same magnitude.
    """
    if unit == "%":
        return 0.01, "percent"
    if unit == "‰":
        return 0.001, "percent"
    if unit == "个百分点":
        return 1.0, "pp"
    if unit == "bp":
        return 0.01, "pp"
    factor = 1.0
    rest = unit
    for scale, multiplier in _SCALE.items():
        if rest.startswith(scale):
            factor = multiplier
            rest = rest[len(scale) :]
            break
    if rest in _CURRENCY_FAMILY:
        return factor, _CURRENCY_FAMILY[rest]
    if rest in _TIME_FAMILY:
        return factor, _TIME_FAMILY[rest]
    if rest in _OTHER_FAMILY:
        return factor, _OTHER_FAMILY[rest]
    return factor, "numeric"


def _normalized(value: float, unit: str) -> tuple[float, str]:
    factor, family = _unit_factor(unit)
    return value * factor, family


def _tolerance(raw: str, value: float, unit: str) -> float:
    """Half a unit of the displayed precision, expressed in the normalized magnitude."""
    match = re.match(r"[+\-]?(?P<number>\d[\d,]*(?:\.\d+)?)", raw)
    number = match.group("number").replace(",", "") if match else "0"
    decimals = len(number.split(".")[1]) if "." in number else 0
    base = 0.5 * 10**-decimals
    factor, _ = _unit_factor(unit)
    return max(base * factor, abs(_normalized(value, unit)[0]) * 1e-9)


def _matches(
    raw: str,
    value: float,
    unit: str,
    candidate: tuple[int, int, str, float, str],
) -> bool:
    _, _, _, candidate_value, candidate_unit = candidate
    if unit == "date" or candidate_unit == "date":
        if unit != "date" or candidate_unit != "date":
            return False
        if value >= 1e7 and candidate_value >= 1e7:
            return int(value) == int(candidate_value)
        return int(value) % 10000 == int(candidate_value) % 10000

    normalized, family = _normalized(value, unit)
    candidate_normalized, candidate_family = _normalized(candidate_value, candidate_unit)
    compatible = family == candidate_family or "numeric" in (family, candidate_family)
    if not compatible:
        return False
    return abs(normalized - candidate_normalized) <= _tolerance(raw, value, unit)


# 方向词（2026-11-04 实测漏匹配）：模型常写“跌 0.47%”，来源写“涨跌幅: -0.47%”。
# “涨跌”“涨跌幅”是中性的字段名，不算方向词。
_DOWN_WORDS = ("下跌", "下降", "下滑", "回落", "减少", "流出", "跌", "降")
_NEUTRAL = ("涨跌",)
_LEVEL_MARKS = ("至", "到", "破")
# 来源在标题 / 字段名里声明数量级，例如“API原油库存变动(万桶) 公布: -526.7”
_DECLARED_SCALE = re.compile(r"[（(]\s*(万亿|亿|万|千)|单位\s*[:：]\s*(万亿|亿|万|千)")


def _down_before(text: str, start: int, window: int = 4) -> bool:
    # 多取一个字，避免把“涨跌幅”截成“跌幅”
    before = text[max(0, start - window - 1) : start]
    # “降至 1037.66 吨”“跌破 4000 点”说的是水平，不是变动值
    if before.rstrip().endswith(_LEVEL_MARKS):
        return False
    for neutral in _NEUTRAL:
        before = before.replace(neutral, "")
    return any(word in before for word in _DOWN_WORDS)


def _source_text(source: Source) -> str:
    parts = [source.title or "", source.time or ""]
    if source.text:
        parts.append(source.text)
    if source.fields:
        parts.append("\n".join(f"{key}: {value}" for key, value in source.fields.items()))
    return "\n".join(parts)


def _declared_scales(source_text: str) -> set[str]:
    return {m.group(1) or m.group(2) for m in _DECLARED_SCALE.finditer(source_text)}


def _number_found(
    text: str,
    start: int,
    raw: str,
    value: float,
    unit: str,
    source_text: str,
    candidates: list[tuple[int, int, str, float, str]],
    scales: set[str],
) -> bool:
    signed = raw.lstrip()[:1] in "+-"
    down = not signed and unit != "date" and _down_before(text, start)
    scale = next((s for s in sorted(scales, key=len, reverse=True) if unit.startswith(s)), None)
    for candidate in candidates:
        c_start, c_end, c_raw, c_value, c_unit = candidate
        options = [candidate]
        if scale and c_unit == "":
            # 来源声明了“(万…)”，裸数字 142.7 就是 142.7 万
            options.append((c_start, c_end, c_raw, c_value, scale))
        for option in options:
            o_value = option[3]
            if down:
                # “跌 0.47%”：来源是 -0.47%，或来源自己也用方向词写正数（“净流出 186 亿”）
                if o_value < 0:
                    option = option[:3] + (-o_value,) + option[4:]
                elif not _down_before(source_text, c_start):
                    continue
            if _matches(raw, value, unit, option):
                return True
    return False


def verify(text: str, sources: list[Source]) -> list[NumberCheck]:
    """Check every extracted number against the sources its sentence cites."""
    by_id = {source.id: source for source in sources}
    texts_by_source = {source.id: _source_text(source) for source in sources}
    numbers_by_source = {sid: extract_numbers(t) for sid, t in texts_by_source.items()}
    scales_by_source = {sid: _declared_scales(t) for sid, t in texts_by_source.items()}
    spans = _sentence_spans(text)
    whole_text_cited = list(dict.fromkeys(int(m.group(1)) for m in _CITATION.finditer(text)))
    checks = []

    for start, end, raw, value, unit in extract_numbers(text):
        sentence_start, sentence_end = 0, len(text)
        for span_start, span_end in spans:
            if span_start <= start < span_end:
                sentence_start, sentence_end = span_start, span_end
                break

        after, before = [], []
        for match in _CITATION.finditer(text, sentence_start, sentence_end):
            source_id = int(match.group(1))
            if match.start() >= end:
                after.append(source_id)
            elif match.end() <= start:
                before.append(source_id)
        cited = list(dict.fromkeys(after or before))
        if not cited:
            # 模型常把编号写在整段末尾（“……；……[3][4]”），分号前那半句就没有编号：
            # 用同一段文字引用的全部来源核对，数字仍须在这些来源里找得到。
            cited = whole_text_cited

        if not cited:
            checks.append(
                NumberCheck(start, end, raw, value, unit, [], "unverified", REASON_NO_CITATION)
            )
            continue
        if any(source_id not in by_id for source_id in cited):
            checks.append(
                NumberCheck(
                    start, end, raw, value, unit, cited, "unverified", REASON_MISSING_SOURCE
                )
            )
            continue

        found = any(
            _number_found(
                text,
                start,
                raw,
                value,
                unit,
                texts_by_source[source_id],
                numbers_by_source[source_id],
                scales_by_source[source_id],
            )
            for source_id in cited
        )
        if found:
            checks.append(NumberCheck(start, end, raw, value, unit, cited, "verified", None))
        else:
            checks.append(
                NumberCheck(
                    start, end, raw, value, unit, cited, "unverified", REASON_NOT_FOUND
                )
            )
    return checks


def summary(checks: list[NumberCheck]) -> dict:
    verified = sum(1 for check in checks if check.status == "verified")
    return {"total": len(checks), "verified": verified, "unverified": len(checks) - verified}


def strip_unverified(text: str, checks: list[NumberCheck]) -> str:
    """Replace every unverified number (unit included) with the deletion marker."""
    out = text
    for check in sorted(
        (c for c in checks if c.status == "unverified"), key=lambda c: c.start, reverse=True
    ):
        out = out[: check.start] + DELETED_MARK + out[check.end :]
    return out


def parse_json(text: str) -> Any:
    """Return the first JSON object/array in ``text`` (tolerates fences and prose)."""
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(stripped):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(stripped, index)
                return value
            except ValueError:
                continue
    raise ValueError("大模型返回内容中没有可解析的 JSON")


def select_sources(
    sources: list[Source],
    budget_tokens: int,
    priority: Callable[[Source], tuple],
) -> tuple[list[Source], int]:
    """Greedily keep sources by ascending priority until the rendered table would overflow.

    Stops at the first source that would exceed ``budget_tokens``; every remaining source
    counts as omitted.  Kept sources keep their original ids (global numbering).
    """
    ordered = sorted(sources, key=priority)
    selected: list[Source] = []
    for index, source in enumerate(ordered):
        candidate = selected + [source]
        if estimate_tokens(format_sources(candidate)) > budget_tokens:
            return selected, len(ordered) - index
        selected = candidate
    return selected, 0
