"""事实占位符：结构化数据里的数字由程序填写，不让大模型抄写（用户 2026-11-04）。

带 ``fields`` 的来源（程序取的行情、板块、资金、宏观等）在送给模型的【资料】里，每个数字后面
标一个占位符 ``〔F<来源编号>-<序号>〕``（序号按字段顺序、字段内数字顺序从 1 起）。模型引用时只写
占位符，保存前 :func:`fill` 把它换成来源里的原始写法加来源编号，之后照常核对（必然核实）。
新闻、公告正文里的数字不走占位符（Q52）。
"""

import re

from panel.ai import guard

PLACEHOLDER = re.compile(r"〔F(\d+)-(\d+)〕")
_BRACKET_CITATION = re.compile(r"〔(\d+)〕")

# 紧跟这些词时去掉同方向的多余符号：“涨〔F〕”→“涨10.55%”，“跌〔F〕”→“跌1.68%”（Q54）
_UP_WORDS = ("涨", "上涨", "升", "上升", "增", "增长", "流入", "净流入")
_DOWN_WORDS = ("跌", "下跌", "降", "下降", "减", "减少", "流出", "净流出", "下滑", "回落")


# 这些字段是描述，不是数值：不加占位符（时间会被拆成两段、事件名里的“10月”不是数据，Q55）
_NON_VALUE_KEYS = frozenset({"时间", "日期", "地区", "事件", "重要性", "统计日期"})
_NEUTRAL_ENDINGS = ("涨跌", "止跌", "止涨")
# 紧跟这些词的〔F编号〕是要填的数值，不是句末重复的出处（真实试用 2026-11-15："同为〔F〕，"）
_VALUE_LEAD = ("为", "是", "达", "至", "约", "到", "于", "：", ":")


def _field_numbers(source: guard.Source):
    """Yield ``(key, value_text, [(start, end, raw)])`` for each value field, numbering in order."""
    for key, value in (source.fields or {}).items():
        if value is None:
            continue
        text = str(value)
        if key in _NON_VALUE_KEYS:
            yield key, text, []
            continue
        numbers = [
            (start, end, raw)
            for start, end, raw, _v, unit in guard.extract_numbers(text)
            if unit != "date"
        ]
        yield key, text, numbers


def facts_of(source: guard.Source) -> list[tuple[str, str]]:
    """``[(placeholder, raw number text)]`` for a structured source; [] for sources without fields."""
    out = []
    k = 0
    for _key, _text, numbers in _field_numbers(source):
        for _start, _end, raw in numbers:
            k += 1
            out.append((f"〔F{source.id}-{k}〕", raw))
    return out


def annotate_fields(source: guard.Source) -> dict[str, str]:
    """The source's fields with each number followed by its placeholder (for the prompt)."""
    out = {}
    k = 0
    for key, text, numbers in _field_numbers(source):
        pieces, last = [], 0
        for _start, end, _raw in numbers:
            k += 1
            pieces.append(text[last:end])
            pieces.append(f"〔F{source.id}-{k}〕")
            last = end
        pieces.append(text[last:])
        out[key] = "".join(pieces)
    return out


def _unsign(raw: str, before: str) -> str:
    if before.endswith(_NEUTRAL_ENDINGS):
        return raw
    if raw.startswith("+") and before.endswith(_UP_WORDS):
        return raw[1:]
    if raw.startswith("-") and before.endswith(_DOWN_WORDS):
        return raw[1:]
    return raw


def fill(text: str, sources: list[guard.Source]) -> tuple[str, int]:
    """Replace every placeholder with ``raw[sid]``; drop unknown ones. Returns ``(text, removed)``.

    Also normalizes citations first: ``〔7〕`` / ``【7】`` / ``[1, 2]`` / ``[1-3]`` become ``[7]`` / ``[1][2]`` / ``[1][2][3]``.
    """
    if not text:
        return text, 0
    text = guard.normalize_citations(text)
    text = _BRACKET_CITATION.sub(r"[\1]", text)
    if "〔F" not in text:
        return text, 0
    table = {}
    for source in sources or []:
        for placeholder, raw in facts_of(source):
            table[placeholder] = (raw, source.id)

    acc, last, removed = "", 0, 0
    filled_end = -1  # end of the last placeholder that was filled with a number
    for match in PLACEHOLDER.finditer(text):
        adjacent = match.start() == filled_end
        acc += text[last : match.start()]
        last = match.end()
        found = table.get(match.group(0))
        if found is None:
            removed += 1
            continue
        raw, sid = found
        citation = f"[{sid}]"
        if adjacent:
            # “〔F1〕〔F2〕”连写：两个数字之间补顿号，避免读成“0.15[15]-0.04[15]”
            acc += "、"
            acc += _unsign(raw, acc) + ("" if text.startswith(citation, last) else citation)
            filled_end = last
            continue
        trimmed = _drop_trailing_number(acc)
        if (trimmed == acc and not acc.rstrip().endswith(_VALUE_LEAD)
                and (raw + citation in acc or raw.lstrip("+-") + citation in acc)):
            # 模型把〔F编号〕当句末出处又写一遍：这个数值和出处前文已有，不再重复填数
            continue
        acc = trimmed
        already = text.startswith(citation, last)
        acc += _unsign(raw, acc) + ("" if already else citation)
        filled_end = last
    return acc + text[last:], removed


def _drop_trailing_number(before: str) -> str:
    """模型常照抄“数值〔F编号〕”：占位符前紧挨着的那个数字（抄对抄错都一样）由程序数值取代。"""
    stripped = before.rstrip()
    window = stripped[-40:]
    numbers = guard.extract_numbers(window)
    if numbers and numbers[-1][1] == len(window) and numbers[-1][4] != "date":
        return stripped[: len(stripped) - len(window) + numbers[-1][0]]
    return before
