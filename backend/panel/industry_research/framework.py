"""Fixed industry-research framework (design appendix A). Texts are verbatim."""

from dataclasses import dataclass

STATUSES = ("grounded", "missing")
STATUS_LABELS = {"grounded": "有依据", "missing": "资料不足"}
PARTS: list[tuple[str, str]] = [
    ("1", "产业链"),
    ("2", "供需"),
    ("3", "竞争格局"),
    ("4", "景气度"),
]


@dataclass(frozen=True)
class Point:
    id: str
    part: str
    title: str
    question: str
    materials: str
    query: str
    scope: str  # industry | company | market


POINTS: list[Point] = [
    Point("1-1", "1", "产业链结构",
          "上中下游各是什么，各环节有哪些代表公司",
          "产业链结构图、各环节代表公司名单",
          "行业产业链上中下游的构成和各环节的代表公司", "industry"),
    Point("1-2", "1", "成本与价格传导",
          "上游成本压力多大、下游需求如何、中间环节能否把成本转嫁出去",
          "主要原材料价格走势、产品出厂价走势",
          "上游原材料成本压力、下游需求和成本价格传导", "industry"),
    Point("1-3", "1", "利润分布与议价能力",
          "利润往哪一环集中、哪一环议价能力强",
          "各环节代表公司毛利率对比",
          "产业链各环节的利润分布、毛利率和议价能力", "industry"),
    Point("1-4", "1", "公司在产业链哪一环",
          "这家公司处在哪一环、上下游是谁",
          "公司年报中的主营业务与上下游说明",
          "公司的主营业务、所处产业链环节及上下游客户供应商", "company"),
    Point("2-1", "2", "需求驱动",
          "需求由什么驱动（政策、技术、宏观、消费周期），边际在变好还是变差",
          "下游需求数据、相关政策文件",
          "行业需求的驱动因素和边际变化，包括政策、技术、宏观与消费周期", "industry"),
    Point("2-2", "2", "供给驱动",
          "新增产能何时投产、开工率、进入门槛、环保限产，边际变化",
          "行业产能与在建产能统计、开工率数据",
          "行业新增产能、投产时间、开工率、进入门槛和限产政策", "industry"),
    Point("3-1", "3", "集中度",
          "行业集中度（CR4 等）高不高、在变高还是变低",
          "行业内主要公司营收或市场份额",
          "行业集中度、前几大公司的市场份额及其变化", "industry"),
    Point("3-2", "3", "竞争态势",
          "现有竞争、新进入者、替代品、供应商与客户的议价能力",
          "行业竞争格局分析、主要公司市场份额变化",
          "行业的竞争态势、新进入者、替代品以及上下游议价能力", "industry"),
    Point("4-1", "4", "量价库存",
          "价格、销量 / 产量、库存、开工率、订单的最新变化",
          "该行业月度价格、产量、库存、开工率数据",
          "行业价格、销量产量、库存、开工率和订单的最新变化", "industry"),
    Point("4-2", "4", "量价库存组合判断",
          "量价齐升 / 以价换量 / 量价齐跌；量跌价涨要分清减产还是需求；"
          "库存升价格涨警惕囤货炒作；库存降价格跌可能是去库存、接近底部",
          "同 4-1，需要连续几期数据才能判断",
          "行业量价库存的组合变化和景气度判断", "industry"),
    Point("4-3", "4", "市场表现",
          "板块指数、成交、资金流、涨跌家数、研报热度",
          "无（程序数据取不到时稍后重试）",
          "行业板块指数、成交、资金流和研报热度", "market"),
]

_BY_ID = {p.id: p for p in POINTS}


def points_for(kind: str) -> list[Point]:
    """Industry reports skip the stock-only point 1-4; stock reports use all 11."""
    if kind == "industry":
        return [p for p in POINTS if p.id != "1-4"]
    return list(POINTS)


def point(pid: str) -> Point:
    return _BY_ID[pid]


def _union(texts: list[str]) -> str:
    seen: list[str] = []
    for text in texts:
        for piece in text.split("、"):
            if piece and not piece.startswith("同 ") and piece not in seen:
                seen.append(piece)
    return "、".join(seen)


def fund_points(section: int) -> list[Point]:
    """Four condensed points for one fund industry section (design appendix A)."""
    groups = [
        ("产业链", ["1-1", "1-2", "1-3"], "industry"),
        ("供需", ["2-1", "2-2"], "industry"),
        ("竞争格局", ["3-1", "3-2"], "industry"),
        ("景气度", ["4-1", "4-2", "4-3"], "market"),
    ]
    out = []
    for n, (title, ids, scope) in enumerate(groups, start=1):
        members = [_BY_ID[i] for i in ids]
        materials = _union([m.materials for m in members if m.scope != "market"])
        out.append(Point(
            id=f"{section}-{n}", part=str(n), title=title,
            question="；".join(m.question for m in members),
            materials=materials,
            query="；".join(m.query for m in members),
            scope=scope,
        ))
    return out
