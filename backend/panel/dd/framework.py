"""Fixed 16-checkpoint due-diligence framework (design appendix A). Texts are verbatim."""

from dataclasses import dataclass

STATUSES = ("grounded", "missing", "interview")
STATUS_LABELS = {"grounded": "有依据", "missing": "待补充", "interview": "需要访谈"}
PARTS: list[tuple[str, str]] = [
    ("1", "团队与治理"),
    ("2", "投资策略"),
    ("3", "风险控制"),
    ("4", "业绩真实性与归因"),
    ("5", "运营与合规"),
]

@dataclass(frozen=True)
class Checkpoint:
    id: str
    part: str
    title: str
    default_public: str
    default_private: str
    question: str
    materials: str
    ask_when_missing: bool
    query: str
    performance: bool

CHECKPOINTS: list[Checkpoint] = [
    Checkpoint(
        id="1-1",
        part="1",
        title="核心人员背景",
        default_public="grounded",
        default_private="interview",
        question="投资经理此前在哪些机构任职、做过什么策略？能否提供完整的历史业绩（含非公募 / 早期产品）？",
        materials="早期从业经历与非公募业绩证明",
        ask_when_missing=True,
        query="基金经理的任职经历、过往投资策略和历史业绩",
        performance=False,
    ),
    Checkpoint(
        id="1-2",
        part="1",
        title="团队稳定性",
        default_public="interview",
        default_private="interview",
        question="近三年核心人员有没有离职？投研人员流失率是多少？",
        materials="近三年投研人员名单与离职记录",
        ask_when_missing=True,
        query="核心投研人员的离职、变动和人员流失情况",
        performance=False,
    ),
    Checkpoint(
        id="1-3",
        part="1",
        title="股权结构与利益绑定",
        default_public="missing",
        default_private="missing",
        question="公司由谁控股？股权是否集中、近年有无变更？基金经理本人是否跟投、跟投比例多少？",
        materials="公司股权结构图、近年股权变更记录、基金经理跟投证明",
        ask_when_missing=True,
        query="公司股权结构、控股股东、股权变更和基金经理跟投",
        performance=False,
    ),
    Checkpoint(
        id="1-4",
        part="1",
        title="关键人风险",
        default_public="interview",
        default_private="interview",
        question="如果基金经理明天离职，产品能否正常运作？投资决策是平台化还是由一人主导？",
        materials="投资决策流程说明、投研团队分工",
        ask_when_missing=True,
        query="投资决策流程、投研团队分工和对基金经理个人的依赖",
        performance=False,
    ),
    Checkpoint(
        id="2-1",
        part="2",
        title="收益来源",
        default_public="interview",
        default_private="interview",
        question="收益主要来自哪里（选股、择时、行业轮动、因子）？持股数量和单票上限是多少？",
        materials="策略说明书、持仓集中度与单票上限说明",
        ask_when_missing=True,
        query="收益来源、持股数量、单票上限、选股与择时方式",
        performance=False,
    ),
    Checkpoint(
        id="2-2",
        part="2",
        title="策略与业绩一致性",
        default_public="grounded",
        default_private="missing",
        question="宣传的策略类型是什么？对主要指数和风格的暴露是否与宣传一致？",
        materials="产品宣传材料中的策略描述",
        ask_when_missing=True,
        query="产品宣传的策略类型与对指数和风格的暴露",
        performance=True,
    ),
    Checkpoint(
        id="2-3",
        part="2",
        title="策略可持续性",
        default_public="missing",
        default_private="missing",
        question="策略容量估计多大？近几年规模扩张有多快？规模变大后超额有没有下降？",
        materials="历年规模数据、管理人自报的策略容量",
        ask_when_missing=True,
        query="策略容量、规模变化与规模扩张后的超额表现",
        performance=True,
    ),
    Checkpoint(
        id="3-1",
        part="3",
        title="风控是硬约束还是软约束",
        default_public="interview",
        default_private="interview",
        question="哪些风控规则写进了交易系统（如单票、行业上限）？哪些靠基金经理判断？",
        materials="风控制度、交易系统风控参数截图",
        ask_when_missing=True,
        query="风控规则、交易系统风控参数、单票与行业上限",
        performance=False,
    ),
    Checkpoint(
        id="3-2",
        part="3",
        title="风控独立性",
        default_public="interview",
        default_private="interview",
        question="风控人员向谁汇报？是否独立于投资团队？",
        materials="组织架构图（含风控汇报线）",
        ask_when_missing=True,
        query="风控人员汇报线、风控独立性和组织架构",
        performance=False,
    ),
    Checkpoint(
        id="3-3",
        part="3",
        title="极端行情表现",
        default_public="grounded",
        default_private="missing",
        question="历史大跌时风控具体做了什么？是按规则执行还是临时决定？是否做过压力测试，结果如何？",
        materials="历次大跌期间的操作记录、压力测试报告",
        ask_when_missing=True,
        query="历史大跌期间的操作、风控执行与压力测试",
        performance=True,
    ),
    Checkpoint(
        id="4-1",
        part="4",
        title="业绩真实性",
        default_public="grounded",
        default_private="missing",
        question="能否提供托管行出具的估值表？业绩是否全部为实盘？展示的区间是否完整？",
        materials="托管行出具的估值表、基金业协会公示截图",
        ask_when_missing=False,
        query="托管行估值表、净值核对、业绩区间完整性",
        performance=True,
    ),
    Checkpoint(
        id="4-2",
        part="4",
        title="收益归因",
        default_public="grounded",
        default_private="missing",
        question="能否提供持仓明细用于归因？收益中有多少来自市场和风格？",
        materials="持仓明细（用于归因）",
        ask_when_missing=True,
        query="持仓明细、收益归因、市场与风格贡献",
        performance=True,
    ),
    Checkpoint(
        id="4-3",
        part="4",
        title="业绩稳定性",
        default_public="grounded",
        default_private="missing",
        question="每年都有超额，还是集中在个别年份？实盘与回测差距多大？",
        materials="分年度业绩、回测报告",
        ask_when_missing=True,
        query="分年度业绩、超额收益稳定性与回测差距",
        performance=True,
    ),
    Checkpoint(
        id="5-1",
        part="5",
        title="托管",
        default_public="grounded",
        default_private="missing",
        question="资产托管在哪家银行或券商？管理人能否直接动用资金？",
        materials="托管协议",
        ask_when_missing=False,
        query="资产托管机构、托管协议与资金动用权限",
        performance=False,
    ),
    Checkpoint(
        id="5-2",
        part="5",
        title="备案与资质",
        default_public="missing",
        default_private="missing",
        question="管理人和产品是否已在基金业协会备案？有无违规或处罚记录？",
        materials="基金业协会管理人与产品公示页（可贴网址抓取）",
        ask_when_missing=False,
        query="基金业协会备案、管理人资质与违规处罚记录",
        performance=False,
    ),
    Checkpoint(
        id="5-3",
        part="5",
        title="估值与信息披露",
        default_public="grounded",
        default_private="interview",
        question="净值由谁计算、多久公布一次？审计机构是哪家？",
        materials="基金合同中的估值与披露条款、审计报告",
        ask_when_missing=True,
        query="净值计算方、净值公布频率、审计机构与信息披露条款",
        performance=False,
    ),
]

_BY_ID = {c.id: c for c in CHECKPOINTS}


def checkpoint(cid: str) -> Checkpoint:
    return _BY_ID[cid]
