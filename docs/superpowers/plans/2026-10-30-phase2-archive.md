# 投研面板 · 第 2 阶段「标的档案（含盘中行情）」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 点击标的后，主区域打开档案：股票有行情头部、K 线（叠加沪深 300）、估值与 5 年财务、财务指标、新闻公告、研报、我的持仓、我的笔记；基金/ETF 有净值走势、收益与风险指标、同类排名、费率、折溢价、基金经理、持仓穿透、公告、我的持仓、我的笔记。交易时间内持仓和关注里的股票、ETF 每 30 秒刷新最新价、五档盘口和分时图，场外基金显示"估算净值"。每个交易日收盘后自动更新一次。

**Architecture:** 所有外部数据经适配函数（`panel/data/*.py`）取回，经 `call_source` 限速、重试、记状态后，统一存进新表 `datasets`（每个 `(kind, code, dataset)` 一行 JSON + 取数时间）。界面只读本地数据：某块没有缓存时，接口立即返回 `status="loading"` 并在后台取数，前端轮询直到就绪。后台任务由 `panel/jobs/runner.py` 的单线程调度器驱动（盘中刷新、收盘后更新、启动补跑），只在桌面启动器里启动，测试里不启动。派生指标（收益、回撤、波动率、夏普、周/月 K 线、ETF 折溢价、5 年财务）在后端用纯函数计算并有单测。

**Tech Stack:** 沿用第 1 阶段（Python 3.12、FastAPI、SQLite、AKShare 1.20.2、httpx、pywebview；React 19、antd 6、TanStack Query、Vite、Vitest）。新增：后端 `python-multipart`（文件上传）；前端 `echarts`（图表）、`@tiptap/react` + `@tiptap/starter-kit` + `@tiptap/pm`（富文本笔记）。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md`（本计划覆盖第 9 节第 2 步：第 6.2 节标的档案、盘中行情、数据更新；以及第 7.1 节的适配层与接口自检要求）。

## Global Constraints

- 沿用第 1 阶段全部约束（见 `docs/superpowers/plans/2026-10-30-phase1-skeleton.md` 的 Global Constraints 与 `docs/superpowers/phase1-decisions.md` 的 R1–R12），特别是：错误体 `{message, field?}` 用 `ApiError`；**所有访问 `ctx.conn` 的代码都在 `with ctx.lock:` 内**；**网络请求永远不在锁内**；金额和份额用 `Decimal`；界面文字简体中文；AKShare 固定 `==1.20.2`，不要升级。
- 应用其他部分不直接调用 AKShare 或外部网址：只有 `panel/data/` 下的适配函数可以，且必须经 `call_source(conn, source, fn, settings=..., lock=...)` 调用（限速、重试、`source_status` 记账、"联网取数"开关）。
- 界面只读本地数据（spec §7.1）。没有缓存时接口返回 `status="loading"` 并触发后台取数；有缓存时直接返回缓存，过期的在后台刷新。
- 一个数据块失败只影响该块：返回 `status="error"`、`error`、`last_success_at`，其他块照常（spec §7.1）。
- 时间：交易时段按北京时间 `timezone(timedelta(hours=8))` 计算（不依赖 `zoneinfo`/`tzdata`）。连续竞价时段 09:30–11:30、13:00–15:00；收盘后任务时间 15:30。
- 盘中刷新间隔取设置 `refresh.intraday_seconds`（默认 30，最小 15）；场外基金估算净值每 300 秒刷新一次（全市场接口，成本高）。只刷新持仓（数量 > 0）和关注里的标的。
- 数据集按 `(kind, code)` 区分，`000001` 的股票和基金互不干扰。
- 派生指标口径（写在界面提示里）：日收益用相邻两个交易日；年化波动率 = 日收益标准差（样本）× √250；夏普 = (年化收益 − 1.5%) / 年化波动率；最大回撤基于基金累计净值或股票前复权收盘价。常量 `RISK_FREE = 0.015`、`TRADING_DAYS = 250`。
- 每个数据块在界面上显示"更新于 MM-DD HH:mm"。场外基金盘中价一律标注"估算"。

## Review Focus

1. **某个数据源被封或改版**（本机实测：东方财富的实时行情、个股 K 线、分时、个股信息接口被拒绝连接；雪球需要登录）：档案仍能打开，只有对应块显示"数据暂不可用 + 上次成功时间 + 重试"；有备用源的块自动切到备用源。→ Task 5 `test_one_dataset_error_does_not_break_archive`、Task 3 `test_kline_falls_back_to_tencent`
2. **安装路径或用户名含中文**：AKShare 部分接口用 curl_cffi 发 HTTPS，curl 读不了含中文路径的证书文件（本机实测 `stock_news_em` 报 `curl: (77) error adding trust anchors`）。启动时要把证书放到纯 ASCII 路径并设置 `CURL_CA_BUNDLE`。→ Task 1 `test_ca_bundle_moved_to_ascii_path`
3. **交易日边界**：工作日节假日、午休 11:30–13:00、15:00 整点、交易日历取不到时退回"周一到周五"规则。节假日和午休不发请求。→ Task 2 `test_session_states`、`test_calendar_unavailable_falls_back_to_weekdays`
4. **价格缺失**：场外基金没有估算值、停牌、新录入的标的还没有行情、持仓已清零。持仓块显示"—"，不报错，不出现除以零；价格来源要标明（实时 / 收盘 / 净值 / 估算）。→ Task 6 `test_holding_metrics_without_price`、`test_holding_uses_estimate_label_for_fund`
5. **后台刷新期间切换工作空间**：取数在锁外进行，回来写库时如果工作空间已经变了，结果必须丢弃，不能写进另一个空间的库。→ Task 5 `test_refresh_dropped_after_workspace_switch`

---

## 已实测的数据源（2026-10-30，本机，AKShare 1.20.2）

| 数据集 | 主源（函数，参数） | 列名（原样） | 备用源 |
|---|---|---|---|
| 股票 K 线 | `stock_zh_a_daily(symbol="sh600519", start_date, end_date, adjust="qfq")`（新浪） | `date, open, high, low, close, volume, amount, outstanding_share, turnover` | `stock_zh_a_hist_tx(symbol="sh600519", start_date, end_date, adjust="qfq")`：`date, open, close, high, low, amount` |
| 公司资料 | `stock_profile_cninfo(symbol="600519")` | 取 `公司名称, 所属行业, 所属市场, 上市日期, 主营业务, 入选指数` | 无 |
| 估值历史 | `stock_value_em(symbol="600519")` | `数据日期, 当日收盘价, 当日涨跌幅, 总市值, 流通市值, 总股本, 流通股本, PE(TTM), PE(静), 市净率, PEG值, 市现率, 市销率` | 无 |
| 财务摘要 | `stock_financial_abstract(symbol="600519")`（新浪） | `选项, 指标, <YYYYMMDD>...`（宽表，每列一个报告期） | 无 |
| 个股新闻 | `stock_news_em(symbol="600519")` | `关键词, 新闻标题, 新闻内容, 发布时间, 文章来源, 新闻链接` | 无 |
| 公告 | `stock_individual_notice_report(security="600519", symbol="全部", begin_date, end_date)` | `代码, 名称, 公告标题, 公告类型, 公告日期, 网址` | 无 |
| 研报 | `stock_research_report_em(symbol="600519")`（约 40 秒） | 取 `报告名称, 东财评级, 机构, 日期, 报告PDF链接, 行业` | 无 |
| 沪深 300 | `stock_zh_index_daily(symbol="sh000300")`（新浪） | `date, open, high, low, close, volume` | `stock_zh_index_daily_tx(symbol="sh000300", start_date, end_date)` |
| ETF K 线 | `fund_etf_hist_em(symbol="510300", period="daily", start_date, end_date, adjust="qfq")` | `日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率` | `fund_etf_hist_sina(symbol="sh510300")`：`date, open, high, low, close, volume, amount` |
| ETF 净值 | `fund_etf_fund_info_em(fund="510300", start_date, end_date)` | `净值日期, 单位净值, 累计净值, 日增长率, 申购状态, 赎回状态` | 无 |
| 基金净值 | `fund_open_fund_info_em(symbol, indicator="单位净值走势")` + `indicator="累计净值走势"` | `净值日期, 单位净值, 日增长率` / `净值日期, 累计净值` | 无 |
| 基金概况 | `fund_overview_em(symbol)` | `基金全称, 基金简称, 基金代码, 基金类型, 发行日期, 成立日期/规模, 净资产规模, 份额规模, 基金管理人, 基金托管人, 基金经理人, 成立来分红, 管理费率, 托管费率, 销售服务费率, 最高认购费率, 业绩比较基准, 跟踪标的` | 无 |
| 同类排名 | `fund_individual_achievement_xq(symbol)`（雪球，匿名可用） | `业绩类型, 周期, 本产品区间收益, 本产品最大回撒, 周期收益同类排名` | 无 |
| 前十大持仓 | `fund_portfolio_hold_em(symbol, date="<年份>")` | `序号, 股票代码, 股票名称, 占净值比例, 持股数, 持仓市值, 季度` | 无 |
| 行业分布 | `fund_portfolio_industry_allocation_em(symbol, date="<年份>")` | `序号, 行业类别, 占净值比例, 市值, 截止时间` | 无 |
| 基金经理（全市场） | `fund_manager_em()`（约 20 秒，3.6 万行） | `序号, 姓名, 所属公司, 现任基金代码, 现任基金, 累计从业时间, 现任基金资产总规模, 现任基金最佳回报` | 无 |
| 基金公告 | `fund_announcement_report_em(symbol)`、`fund_announcement_personnel_em(symbol)` | `基金代码, 公告标题, 基金名称, 公告日期, 报告ID` | 无 |
| 估算净值（全市场） | `fund_value_estimation_em(symbol="全部")` | `序号, 基金代码, 基金名称, <日期>-估算数据-估算值, <日期>-估算数据-估算增长率, <日期>-公布数据-单位净值, <日期>-公布数据-日增长率, 估算偏差, <前一日>-单位净值`（列名带日期，按后缀匹配） | 无 |
| 交易日历 | `tool_trade_date_hist_sina()` | `trade_date` | 退回周一到周五 |
| 实时行情 + 五档 | 腾讯 `https://qt.gtimg.cn/q=sh600519,sh510300`（GBK，`~` 分隔） | 见 Task 6 字段表 | 无 |
| 当日分时 | 腾讯 `https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh600519` | `data.<code>.data.data`: `"HHMM 价格 累计成交量 累计成交额"` | 新浪 `stock_zh_a_minute(symbol, period="1")` 取当日 |

不可用（不要使用）：`stock_bid_ask_em`、`stock_zh_a_hist`、`stock_zh_a_hist_min_em`、`stock_intraday_em`、`stock_individual_info_em`、`fund_etf_hist_min_em`、`fund_etf_spot_em`、`index_zh_a_hist`（东方财富 push2 系列被拒绝连接），以及全部 `*_xq` 行情/公司接口（需要登录），`stock_*_sheet_by_report_em`（可用但每只约 40 秒以上，本阶段不用）。

复测：同日用 AKShare 1.20.6（当时最新）在纯 ASCII 路径的临时环境里重跑上述失败接口，结果相同（东方财富拒绝连接 / 雪球要求登录），因此保持 `akshare==1.20.2`。该环境里 `stock_news_em` 成功，印证 Review Focus 2 的证书路径原因。

---

## 本计划替用户做的决定（交付时向用户说明）

- **D1 实时行情和分时图用腾讯接口**，不走 AKShare：AKShare 里能取单只实时行情和五档的接口（东方财富、雪球）在本机都不可用。腾讯接口同样包一层适配函数、走 `call_source`。代价：腾讯改版时这块失效，只影响行情块。
- **D2 "三大报表摘要"用新浪财务摘要**（营业总收入、净利润、经营现金流净额、股东权益、商誉、资产负债率等关键行）。完整三大报表接口每只要 40 秒以上，本阶段不做。
- **D3 基金收益、最大回撤、波动率、夏普在本地用累计净值计算**；只有"同类排名"取自雪球。
- **D4 基金的"新闻"页显示基金公告**（定期报告 + 人事公告）。AKShare 没有按基金取新闻的接口。
- **D5 ETF 折溢价按"最近一个交易日收盘价 / 当日单位净值 − 1"计算**，不是盘中 IOPV。
- **D6 基金经理页显示现任经理及其现任管理的全部基金**（任职起始日、离任产品的历史业绩接口不可用）。
- **D7 研报 PDF 和笔记附件存进工作空间的 `files/`，登记在 `documents` 表**；第 5 阶段资料库再为它们建索引。每个标的一篇富文本笔记。
- **D8 场外基金估算净值每 5 分钟刷新一次**（全市场接口，每次约 9 秒）。
- **D9 净值走势只和沪深 300 画对比曲线，业绩比较基准以文字显示**：基准多为"沪深 300 × 80% + 债券指数 × 20%"之类的组合，没有现成的基准净值序列。
- **D10 本阶段不做半年报/年报的全部持仓**，持仓穿透只显示最新一期披露（季报为前十大）。

---

## 文件结构

```
backend/panel/
  migrations/003_archive.sql        # datasets, documents, notes
  net.py                            # + ensure_ascii_ca_bundle()
  data/
    store.py                        # datasets 表读写：get_block / put_block / block_meta
    http_quotes.py                  # 腾讯实时行情、分时（httpx + net 代理）
    akshare_stock.py                # 股票：profile, kline, valuation, financials, news, notices, research, index_kline
    akshare_fund.py                 # 基金/ETF：nav, etf_kline, overview, ranking, holdings, industry, managers, announcements, estimates
    selfcheck.py                    # REGISTRY 增加新适配函数
  market/calendar.py                # 交易日历、交易时段
  archive/
    datasets.py                     # 每种 kind 有哪些数据集、刷新周期、对应适配函数
    service.py                      # refresh_block / refresh_in_background / read_block（单飞、工作空间守卫）
    metrics.py                      # 纯函数：收益、回撤、波动、夏普、重采样、折溢价、5 年财务
    holding.py                      # 持仓浮盈、持有天数、价格来源
  quotes/service.py                 # 盘中行情刷新、估算净值
  docs/repo.py                      # documents、notes、文件保存
  jobs/runner.py                    # JobRunner.tick()：盘中刷新、收盘后更新、启动补跑
  api/archive.py  api/quotes.py  api/market.py  api/docs.py
backend/tests/
  fixtures/akshare/*.csv  fixtures/tencent/*.txt   # 录制的样例数据
  test_ca_bundle.py test_calendar.py test_akshare_stock.py test_akshare_fund.py test_http_quotes.py
  test_store.py test_metrics.py test_archive_service.py test_archive_api.py test_holding.py
  test_quotes_service.py test_docs.py test_jobs.py
desktop/launcher.py                 # 启动 JobRunner；启动时调用 ensure_ascii_ca_bundle
frontend/src/
  charts/Chart.tsx                  # ECharts 封装（主题、自适应、销毁）
  archive/
    ArchivePage.tsx                 # 头部 + 标签页（按 kind 选择）
    ArchiveHeader.tsx               # 名称、代码、实时价、涨跌、"估算"/"更新于"
    DataBlock.tsx                   # loading / error+重试 / 更新于
    useBlock.ts                     # 读数据集的 hook（loading 时轮询）
    useMarket.ts                    # 市场状态 + 行情轮询
    stock/{OverviewTab,FinanceTab,NewsTab,ResearchTab}.tsx
    fund/{OverviewTab,ManagerTab,HoldingsTab,AnnouncementsTab}.tsx
    HoldingTab.tsx                  # 浮盈、持有天数 + 原 PositionPanel（流水）
    NotesTab.tsx                    # TipTap 富文本 + 附件
    IntradayPanel.tsx               # 分时图 + 五档
```

---

### Task 1: 证书路径修复、迁移 003、数据集存储

**Files:**
- Modify: `backend/panel/net.py`、`desktop/launcher.py`（`main()` 和 `--smoke` 开头调用）
- Create: `backend/panel/migrations/003_archive.sql`、`backend/panel/data/store.py`
- Test: `backend/tests/test_ca_bundle.py`、`backend/tests/test_store.py`

**Interfaces:**
- Produces: `net.ensure_ascii_ca_bundle(src: Path | None = None, candidates: list[Path] | None = None) -> Path | None`；`store.put_block(conn, kind, code, dataset, data, source) -> str`（返回 fetched_at）、`store.get_block(conn, kind, code, dataset) -> Block | None`、`Block(data: Any, fetched_at: str, source: str)`。市场级数据集用 `kind="market"`。

- [ ] **Step 1: 写失败测试**

```python
def test_ca_bundle_moved_to_ascii_path(tmp_path):
    src = tmp_path / "操作面板" / "cacert.pem"; src.parent.mkdir(); src.write_text("PEM")
    target_dir = tmp_path / "ascii"
    p = net.ensure_ascii_ca_bundle(src=src, candidates=[target_dir])
    assert p == target_dir / "cacert.pem" and p.read_text() == "PEM"
    assert str(p).isascii() and os.environ["CURL_CA_BUNDLE"] == str(p)

def test_ca_bundle_ascii_source_used_in_place(tmp_path):
    src = tmp_path / "cacert.pem"; src.write_text("PEM")
    assert net.ensure_ascii_ca_bundle(src=src, candidates=[]) == src

def test_ca_bundle_no_ascii_candidate_returns_none(tmp_path):
    src = tmp_path / "操作面板" / "c.pem"; src.parent.mkdir(); src.write_text("PEM")
    assert net.ensure_ascii_ca_bundle(src=src, candidates=[tmp_path / "中文"]) is None

def test_put_and_get_block_roundtrip(ctx):
    ctx.ensure_connection()
    at = store.put_block(ctx.conn, "stock", "000001", "kline", [{"date": "2026-10-30", "close": 1.0}], "sina")
    b = store.get_block(ctx.conn, "stock", "000001", "kline")
    assert b.data[0]["close"] == 1.0 and b.fetched_at == at and b.source == "sina"
    assert store.get_block(ctx.conn, "fund", "000001", "kline") is None  # (kind, code) 区分
```

- [ ] **Step 2: 运行测试，确认失败**：`.venv/Scripts/python.exe -m pytest backend/tests/test_ca_bundle.py backend/tests/test_store.py -q`，预期 ImportError / AttributeError。

- [ ] **Step 3: 实现**
  - `ensure_ascii_ca_bundle`：`src` 默认 `certifi.where()`；源路径是 ASCII 就直接用；否则依次试 `candidates`（默认：`%ProgramData%\ResearchPanel`、`%PUBLIC%\ResearchPanel`、`tempfile.gettempdir()/ResearchPanel`），选第一个 ASCII 且可写的目录复制成 `cacert.pem`。找到后设置 `CURL_CA_BUNDLE` 和 `SSL_CERT_FILE`；都不行返回 `None` 并记一条 warning（不含路径以外的内容）。
  - `003_archive.sql`：
    ```sql
    CREATE TABLE datasets (kind TEXT NOT NULL, code TEXT NOT NULL, dataset TEXT NOT NULL,
      payload_json TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT NOT NULL,
      PRIMARY KEY (kind, code, dataset));
    CREATE TABLE documents (id INTEGER PRIMARY KEY, instrument_id INTEGER REFERENCES instruments(id),
      category TEXT NOT NULL, title TEXT NOT NULL, filename TEXT NOT NULL, rel_path TEXT NOT NULL,
      size INTEGER NOT NULL, sha256 TEXT NOT NULL, source_url TEXT, created_at TEXT NOT NULL);
    CREATE INDEX idx_documents_instrument ON documents (instrument_id);
    CREATE TABLE notes (instrument_id INTEGER PRIMARY KEY REFERENCES instruments(id),
      html TEXT NOT NULL, updated_at TEXT NOT NULL);
    ```
  - `store.put_block` 用 `json.dumps(data, ensure_ascii=False, default=str)`，`INSERT ... ON CONFLICT DO UPDATE`，`fetched_at` 为本地时间 `isoformat(timespec="seconds")`。
  - `launcher.py`：`main()` 和 `_smoke()` 在 import akshare 之前调用 `net.ensure_ascii_ca_bundle()`。

- [ ] **Step 4: 运行测试，确认通过**（同上命令）；再跑全量 `pytest -q` 确认迁移不破坏旧测试。
- [ ] **Step 5: 提交** `git commit -m "feat(data): ascii CA bundle, archive tables, dataset store"`

---

### Task 2: 交易日历与交易时段

**Files:**
- Create: `backend/panel/market/__init__.py`、`backend/panel/market/calendar.py`、`backend/panel/api/market.py`
- Modify: `backend/panel/main.py`（挂路由）、`backend/panel/data/selfcheck.py`（注册 `trade_calendar`）
- Test: `backend/tests/test_calendar.py`、`backend/tests/fixtures/akshare/trade_calendar.csv`（录制，保留 2025-01-01 之后的行）

**Interfaces:**
- Consumes: `store.put_block/get_block`、`call_source`
- Produces: `CN_TZ = timezone(timedelta(hours=8))`；`fetch_trade_calendar() -> pd.DataFrame`（列 `trade_date` 字符串 `YYYY-MM-DD`）；`Calendar(days: set[date] | None)` 带方法 `is_trading_day(d) -> bool`、`session(now: datetime) -> Literal["pre","open","lunch","post","closed"]`、`last_trading_day(on_or_before: date) -> date`、`next_open(now) -> datetime`；`load_calendar(conn, lock) -> Calendar`（读缓存，没有就 `Calendar(None)`）；`refresh_calendar(conn, settings, lock)`（月度刷新，存为 `("market","","trade_calendar")`）。`GET /api/market/status` → `{"trading_day": bool, "session": str, "now": iso, "next_open": iso, "calendar": "ok"|"fallback"}`。

- [ ] **Step 1: 写失败测试**

```python
CAL = Calendar({date(2026, 10, 30), date(2026, 11, 2)})  # 10-31/11-01 周末；假设 10-29 是节假日不在集合里
def at(s): return datetime.fromisoformat(s).replace(tzinfo=CN_TZ)

@pytest.mark.parametrize("ts,state", [
    ("2026-10-30T09:00", "pre"), ("2026-10-30T09:30", "open"), ("2026-10-30T11:30", "lunch"),
    ("2026-10-30T12:59", "lunch"), ("2026-10-30T13:00", "open"), ("2026-10-30T14:59", "open"),
    ("2026-10-30T15:00", "post"), ("2026-10-29T10:00", "closed"), ("2026-10-31T10:00", "closed")])
def test_session_states(ts, state):
    assert CAL.session(at(ts)) == state

def test_calendar_unavailable_falls_back_to_weekdays():
    c = Calendar(None)
    assert c.is_trading_day(date(2026, 10, 30)) and not c.is_trading_day(date(2026, 10, 31))

def test_last_trading_day_skips_weekend_and_holiday():
    assert CAL.last_trading_day(date(2026, 11, 1)) == date(2026, 10, 30)

def test_fetch_trade_calendar_normalizes(monkeypatch):  # 用 fixture CSV 替换 ak.tool_trade_date_hist_sina
    ...
    assert df["trade_date"].iloc[0] == "2025-01-02"

def test_market_status_endpoint(client):
    r = client.get("/api/market/status").json()
    assert r["calendar"] == "fallback" and r["session"] in {"pre", "open", "lunch", "post", "closed"}
```

- [ ] **Step 2: 运行，确认失败**：`pytest backend/tests/test_calendar.py -q`
- [ ] **Step 3: 实现**。`session` 边界：`[09:30, 11:30)` 和 `[13:00, 15:00)` 为 open，`[11:30, 13:00)` lunch，`< 09:30` pre，`>= 15:00` post，非交易日 closed。传入的 naive datetime 视为北京时间。`refresh_calendar` 只在缓存不存在或 `fetched_at` 超过 30 天时调用网络。
- [ ] **Step 4: 运行，确认通过**
- [ ] **Step 5: 提交** `git commit -m "feat(market): trading calendar and session clock"`

---

### Task 3: 股票适配函数

**Files:**
- Create: `backend/panel/data/akshare_stock.py`、`backend/tests/test_akshare_stock.py`、`backend/tests/fixtures/akshare/stock_*.csv`
- Modify: `backend/panel/data/selfcheck.py`

**Interfaces:**
- Produces（全部返回 `pd.DataFrame`，列名为英文，输入代码是 6 位，内部按 `classify.stock_exchange` 加 `sh`/`sz` 前缀）：
  - `fetch_profile(code)` → 1 行：`company, industry, market, listed_date, main_business, indices`
  - `fetch_kline(code, start: str, end: str)` → `date, open, high, low, close, volume, amount, turnover`（`YYYY-MM-DD`；前复权；新浪失败时用腾讯，腾讯缺的列填 `None`）；`df.attrs["source"]` 为 `"sina"` 或 `"tencent"`
  - `fetch_valuation(code)` → `date, close, pct, total_mv, float_mv, pe_ttm, pe_static, pb`
  - `fetch_financials(code)` → 长表 `category, indicator, period, value`（`period` 为 `YYYY-MM-DD`；`value` 为 float，NaN 行丢弃）
  - `fetch_news(code)` → `title, content, published_at, source, url`（按时间倒序）
  - `fetch_notices(code, begin: str, end: str)` → `title, type, date, url`
  - `fetch_research(code)` → `title, rating, org, date, pdf_url, industry`（倒序，最多 50 行）
  - `fetch_index_kline(symbol="sh000300")` → `date, close`（新浪失败用腾讯）
- 不要在模块顶层 `import akshare`（启动慢），在函数内导入，与 `akshare_universe.py` 一致。

- [ ] **Step 1: 录制样例数据**。对 `600519` 逐个调用上面"已实测的数据源"表中的主源和备用源各一次，每个结果取前 30 行（财务摘要取全部 80 行、前 8 个报告期列），存成 `backend/tests/fixtures/akshare/stock_<name>.csv`（UTF-8）。录制脚本不入库。
- [ ] **Step 2: 写失败测试**（用 `monkeypatch.setattr(akshare, "<func>", lambda **kw: pd.read_csv(fixture, dtype=str))` 替换；数值列在适配函数里转换）

```python
def test_kline_normalizes_sina(patch_ak):
    df = akshare_stock.fetch_kline("600519", "20261020", "20261030")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
    assert df.attrs["source"] == "sina" and df["date"].iloc[0].count("-") == 2

def test_kline_falls_back_to_tencent(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "stock_zh_a_daily", _raise(ConnectionError("blocked")))
    df = akshare_stock.fetch_kline("600519", "20261020", "20261030")
    assert df.attrs["source"] == "tencent" and df["volume"].isna().all()

def test_kline_uses_sz_prefix_for_shenzhen(patch_ak, calls):
    akshare_stock.fetch_kline("000001", "20261020", "20261030")
    assert calls["stock_zh_a_daily"]["symbol"] == "sz000001"

def test_financials_long_format(patch_ak):
    df = akshare_stock.fetch_financials("600519")
    row = df[(df.indicator == "营业总收入") & (df.period == "2025-12-31")]
    assert len(row) >= 1 and row["value"].iloc[0] > 0

def test_profile_fields(patch_ak):
    assert akshare_stock.fetch_profile("600519").iloc[0]["industry"] == "酒、饮料和精制茶制造业"

def test_research_limited_and_sorted(patch_ak):
    df = akshare_stock.fetch_research("600519")
    assert len(df) <= 50 and list(df["date"]) == sorted(df["date"], reverse=True)
```

再为 `valuation`、`news`、`notices`、`index_kline` 各写一个列名断言测试。

- [ ] **Step 3: 运行，确认失败**：`pytest backend/tests/test_akshare_stock.py -q`
- [ ] **Step 4: 实现**；`selfcheck.REGISTRY` 加入 `stock_kline`、`stock_profile`、`stock_valuation`、`stock_financials`、`stock_news`、`stock_notices`、`stock_research`、`index_kline`（样例代码 `600519`，用 `functools.partial`）。
- [ ] **Step 5: 运行，确认通过**；提交 `git commit -m "feat(data): stock adapters with sina/tencent fallback"`

---

### Task 4: 基金 / ETF 适配函数

**Files:**
- Create: `backend/panel/data/akshare_fund.py`、`backend/tests/test_akshare_fund.py`、`backend/tests/fixtures/akshare/fund_*.csv`
- Modify: `backend/panel/data/selfcheck.py`

**Interfaces:**
- Produces（均返回 `pd.DataFrame`）：
  - `fetch_fund_nav(code)` → `date, unit, acc, daily_pct`（两次调用按日期外连接合并）
  - `fetch_etf_nav(code)` → `date, unit, acc, daily_pct`（`fund_etf_fund_info_em`，近 5 年）
  - `fetch_etf_kline(code, start, end)` → 同 `fetch_kline` 的列；东方财富失败时用新浪（新浪返回全历史，按日期截取）；`attrs["source"]`
  - `fetch_overview(code)` → 1 行：`full_name, fund_type, issue_date, inception, net_assets, shares, company, custodian, managers, dividends, mgmt_fee, custody_fee, sales_fee, max_subscribe_fee, benchmark, tracking`
  - `fetch_ranking(code)` → `kind, period, return_pct, max_drawdown_pct, rank`（`rank` 原样字符串，如 `"123/4567"`）
  - `fetch_holdings(code, today: date)` → `stock_code, stock_name, weight_pct, shares, market_value, quarter`：先试 `date=str(today.year)`，空或失败再试上一年；只保留最新 `季度` 的行
  - `fetch_industry(code, today)` → `industry, weight_pct, market_value, as_of`：同上取最新 `截止时间`
  - `fetch_manager_table()` → `name, company, fund_code, fund_name, tenure, aum, best_return`
  - `fetch_announcements(code)` → `title, date, report_id, category`（`category` 为 `"定期报告"` 或 `"人事公告"`，合并后按日期倒序，最多 100 行）
  - `fetch_estimates()` → `code, estimate, estimate_pct, as_of`：列名按后缀 `"估算数据-估算值"`、`"估算数据-估算增长率"` 匹配，`as_of` 取列名里的日期前缀
- 公告原文链接在前端拼：`https://fund.eastmoney.com/gonggao/{code},{report_id}.html`。

- [ ] **Step 1: 录制样例数据**（`110022` 基金、`510300` ETF；`fund_manager_em` 只保留 `现任基金代码 in {"110022","510300"}` 及同名经理的行；`fund_value_estimation_em` 保留前 50 行并确保含一只样例基金或在测试里改用 fixture 中存在的代码）。
- [ ] **Step 2: 写失败测试**

```python
def test_fund_nav_merges_unit_and_acc(patch_ak):
    df = akshare_fund.fetch_fund_nav("110022")
    assert list(df.columns) == ["date", "unit", "acc", "daily_pct"] and df["acc"].notna().any()

def test_holdings_falls_back_to_previous_year_and_keeps_latest_quarter(patch_ak, monkeypatch):
    # 当年返回空表，上一年返回两个季度
    df = akshare_fund.fetch_holdings("110022", date(2026, 1, 5))
    assert df["quarter"].nunique() == 1

def test_estimates_match_columns_by_suffix(patch_ak):
    df = akshare_fund.fetch_estimates()
    assert {"code", "estimate", "estimate_pct", "as_of"} <= set(df.columns) and df["as_of"].iloc[0].count("-") == 2

def test_etf_kline_falls_back_to_sina(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_etf_hist_em", _raise(ConnectionError()))
    df = akshare_fund.fetch_etf_kline("510300", "20261020", "20261030")
    assert df.attrs["source"] == "sina" and df["date"].min() >= "2026-10-20"

def test_announcements_merged_and_categorized(patch_ak):
    df = akshare_fund.fetch_announcements("110022")
    assert set(df["category"]) <= {"定期报告", "人事公告"} and list(df["date"]) == sorted(df["date"], reverse=True)
```

再为 `overview`、`ranking`、`industry`、`manager_table`、`etf_nav` 各写一个列名断言测试。

- [ ] **Step 3–5:** 运行确认失败 → 实现（并注册到 `selfcheck.REGISTRY`，样例 `110022` / `510300`）→ 运行确认通过 → 提交 `git commit -m "feat(data): fund and etf adapters"`

---

### Task 5: 档案服务、派生指标与 API

**Files:**
- Create: `backend/panel/archive/{__init__,datasets,service,metrics}.py`、`backend/panel/api/archive.py`
- Modify: `backend/panel/main.py`
- Test: `backend/tests/test_metrics.py`、`backend/tests/test_archive_service.py`、`backend/tests/test_archive_api.py`

**Interfaces:**
- Consumes: Task 1 `store`、Task 3/4 适配函数、`call_source`、`settings_store.get_all`
- Produces:
  - `datasets.SPECS: dict[str, list[Spec]]`，键为 `"stock" | "etf" | "fund" | "market"`；`Spec(name: str, fetch: Callable[[Instrument], pd.DataFrame], max_age: timedelta, daily: bool)`。`daily=True` 的在收盘后任务里刷新。清单（名称 → 适配函数 → `max_age`）：
    - stock：`profile`→`fetch_profile` 7 天；`kline`→`fetch_kline(近 5 年)` 1 天 daily；`valuation`→`fetch_valuation` 1 天 daily；`financials`→`fetch_financials` 7 天；`news`→`fetch_news` 1 天 daily；`notices`→`fetch_notices(近 180 天)` 1 天 daily；`research`→`fetch_research` 7 天
    - etf：`kline`→`fetch_etf_kline(近 5 年)` daily；`nav`→`fetch_etf_nav` daily；`overview` 7 天；`holdings`、`industry` 7 天；`announcements` daily；`ranking` 7 天
    - fund：`nav`→`fetch_fund_nav` daily；`overview`、`ranking`、`holdings`、`industry` 7 天；`announcements` daily
    - market：`index_kline`（code `"000300"`）daily；`managers`→`fetch_manager_table` daily；`trade_calendar`（Task 2）30 天
  - `service.read_block(ctx, inst, name) -> dict`：`{"status": "ok"|"loading"|"error", "data", "fetched_at", "source", "error", "last_success_at", "stale": bool}`。有缓存→`ok`（过期则 `stale=True` 并触发后台刷新）；无缓存→触发后台刷新并返回 `loading`；最近一次刷新失败且无缓存→`error`。
  - `service.refresh_block(ctx, inst, name) -> dict`：同步刷新（锁外取数），返回 `read_block` 的结果。
  - `service.refresh_in_background(ctx, inst, name) -> None`：同一个 `(workspace_id, kind, code, name)` 同时只跑一个（单飞，用 `threading.Lock` + 进行中集合）。
  - **工作空间守卫**：刷新开始时记下 `ctx.workspace_id`，写库前在锁内比较，不同则丢弃结果、不写 `source_status`。
  - `source_status` 的键：`f"archive:{name}:{kind}:{code}"`。
  - `metrics.py`（纯函数，输入 `list[dict]`）：`returns(series, as_of) -> {"1m","3m","1y","3y","since_inception"}`（按自然月/年回看，找不到起点为 `None`）；`max_drawdown(values) -> float | None`；`annual_volatility(values) -> float | None`；`sharpe(values) -> float | None`（少于 20 个点返回 `None`）；`resample(kline, "week"|"month") -> list[dict]`（开=首日开、收=末日收、高/低=极值、量额求和，日期取周期最后一个交易日）；`etf_premium(kline, nav) -> {"date","close","nav","premium_pct"} | None`（取两者都有的最近日期）；`financial_summary(rows, years=5) -> {"annual": [{"year","revenue","net_profit"}], "latest": {"period","roe","gross_margin","debt_ratio"}}`（年度取 `period` 以 `-12-31` 结尾的；指标名分别为 `营业总收入`、`归母净利润`、`净资产收益率(ROE)`、`毛利率`、`资产负债率`，取 `category=="常用指标"` 的行）。
  - API：
    - `GET /api/archive/{instrument_id}` → `{"instrument", "blocks": {name: {"status","fetched_at","stale","error"}}}`
    - `GET /api/archive/{instrument_id}/blocks/{name}?period=day|week|month` → `read_block` 结果；`name=="kline"` 时按 `period` 重采样；另有派生块：`metrics`（基金/ETF：基于 `nav.acc`；股票：基于 `kline.close`；返回 `returns`、`max_drawdown`、`volatility`、`sharpe`、`based_on`）、`premium`（仅 ETF）、`fin_summary`（仅股票）、`managers`（基金/ETF：从市场级 `managers` 中筛出现任本基金的经理，再附上每位经理现任的全部基金）、`index`（沪深 300，`kind="market"`）
    - `POST /api/archive/{instrument_id}/blocks/{name}/refresh` → `refresh_block` 结果
    - `POST /api/archive/{instrument_id}/refresh` → 对该标的所有数据集触发后台刷新，返回 `{"ok": true}`
    - 未知标的 404 `"标的不存在"`；该 kind 没有的数据集 404 `"该标的没有此数据"`

- [ ] **Step 1: 写失败测试**

```python
# test_metrics.py
def test_max_drawdown():          assert metrics.max_drawdown([1, 1.2, 0.9, 1.1]) == pytest.approx(-0.25)
def test_drawdown_too_short():    assert metrics.max_drawdown([1]) is None
def test_volatility_flat_is_zero(): assert metrics.annual_volatility([1.0] * 30) == 0
def test_sharpe_needs_20_points(): assert metrics.sharpe([1 + i / 100 for i in range(10)]) is None
def test_resample_week():
    days = [{"date": "2026-10-26", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10, "amount": 100},
            {"date": "2026-10-30", "open": 1.5, "high": 3, "low": 1, "close": 2, "volume": 5, "amount": 50}]
    assert metrics.resample(days, "week") == [{"date": "2026-10-30", "open": 1, "high": 3, "low": 0.5, "close": 2, "volume": 15, "amount": 150}]
def test_returns_missing_start_is_none():
    s = [{"date": "2026-10-01", "value": 1.0}, {"date": "2026-10-30", "value": 1.1}]
    r = metrics.returns(s, date(2026, 10, 30))
    assert r["1m"] == pytest.approx(0.1) and r["1y"] is None
def test_etf_premium():
    p = metrics.etf_premium([{"date": "2026-10-29", "close": 4.11}], [{"date": "2026-10-29", "unit": 4.10}])
    assert p["premium_pct"] == pytest.approx(0.2439, abs=1e-3)
def test_financial_summary_annual_only(): ...  # 用 Task 3 fixture 转换后的长表，断言 annual 只含 12-31、最多 5 年、按年份升序

# test_archive_service.py（适配函数用 monkeypatch 替换成假函数）
def test_first_read_returns_loading_then_ok(ctx, fake_fetch): ...
def test_one_dataset_error_does_not_break_archive(ctx, client, fake_fetch):
    # news 抛异常，kline 正常
    r = client.get(f"/api/archive/{iid}").json()
    assert r["blocks"]["kline"]["status"] == "ok" and r["blocks"]["news"]["status"] == "error"
def test_stale_block_returned_and_refreshed_in_background(ctx, fake_fetch, clock): ...
def test_single_flight(ctx, slow_fetch):  # 两个并发 refresh_in_background 只调用一次适配函数
def test_refresh_dropped_after_workspace_switch(ctx, gated_fetch):
    # 取数阻塞时切换到 work 空间，放行后：personal 和 work 的 datasets 表都没有这行
def test_akshare_disabled_returns_error_with_last_success(ctx, client): ...
def test_kind_without_dataset_404(client): ...   # 基金请求 research → 404
```

- [ ] **Step 2: 运行确认失败** → **Step 3: 实现** → **Step 4: 运行确认通过**（`pytest backend/tests/test_metrics.py backend/tests/test_archive_service.py backend/tests/test_archive_api.py -q`，再跑全量）
- [ ] **Step 5: 提交** `git commit -m "feat(archive): dataset service, derived metrics, archive api"`

---

### Task 6: 盘中行情、估算净值、持仓指标

**Files:**
- Create: `backend/panel/data/http_quotes.py`、`backend/panel/quotes/{__init__,service}.py`、`backend/panel/archive/holding.py`、`backend/panel/api/quotes.py`
- Modify: `backend/panel/main.py`、`backend/panel/data/selfcheck.py`
- Test: `backend/tests/test_http_quotes.py`、`backend/tests/test_quotes_service.py`、`backend/tests/test_holding.py`、`backend/tests/fixtures/tencent/{quote.txt,minute.json}`（录制）

**Interfaces:**
- Produces:
  - `http_quotes.fetch_quotes(symbols: list[str], client: httpx.Client) -> pd.DataFrame`（`symbols` 形如 `"sh600519"`；一次请求最多 50 个，超出分批）列：`symbol, name, price, prev_close, open, high, low, change, pct, volume, amount, turnover_pct, pe_ttm, total_mv, pb, time, bids, asks`。字段下标（按 `~` 切分后）：1 名称、3 现价、4 昨收、5 今开、33 最高、34 最低、31 涨跌额、32 涨跌幅、36 成交量（手）、37 成交额（万元）、38 换手率、39 市盈率 TTM、45 总市值（亿元）、46 市净率、30 时间 `YYYYMMDDHHMMSS`；买一至买五 = (9,10)(11,12)(13,14)(15,16)(17,18)，卖一至卖五 = (19,20)…(27,28)，每对为（价格, 量/手）。`bids`/`asks` 为 `[[price, volume], ...]`。响应按 GBK 解码；价格为 0 或空的行视为停牌，`price=None`。
  - `http_quotes.fetch_minutes(symbol, client) -> pd.DataFrame` 列 `time("HH:MM"), price, volume, amount`（由累计量/额差分得到每分钟量/额）。
  - `quotes.service.refresh_quotes(ctx) -> int`：取持仓（数量>0）和关注里的 stock/etf，经 `call_source(source="tencent_quote")` 拉行情，逐只写 `datasets` 的 `quote` 块；再逐只拉分时写 `intraday` 块（`source="tencent_minute"`，失败时用 `akshare.stock_zh_a_minute` 取当日）。返回刷新的只数。网络在锁外，写库带工作空间守卫（复用 Task 5 的守卫函数）。
  - `quotes.service.refresh_estimates(ctx) -> int`：有场外基金时调用 `fetch_estimates()`，逐只写 `estimate` 块（`{"estimate","estimate_pct","as_of"}`）。
  - `holding.compute(conn, instrument_id, today: date) -> list[dict]`（每个账户一行）：`account, quantity, diluted_unit, avg_unit, price, price_kind ("realtime"|"close"|"nav"|"estimate"|None), price_as_of, market_value, floating_pnl, floating_pnl_pct, holding_days`。价格优先级：股票/ETF = 当日 `quote` → `kline` 最后收盘；基金 = 当日 `estimate`（`price_kind="estimate"`）→ `nav` 最后单位净值。浮盈 = 市值 − 摊薄总成本；持有天数 = `today - first_date`（`first_date` 为空则 `None`）；数量为 0 或价格缺失时市值、浮盈为 `None`。金额用 `Decimal(str(price))`，输出字符串。
  - API：`GET /api/quotes` → `[{instrument_id, kind, code, price, pct, change, time, fetched_at, price_kind}]`；`GET /api/quotes/{instrument_id}` → 完整 `quote` 块（含五档）；`GET /api/quotes/{instrument_id}/intraday` → `intraday` 块；`GET /api/archive/{instrument_id}/holding` → `holding.compute` 结果。

- [ ] **Step 1: 录制样例**：`qt.gtimg.cn/q=sh600519,sh510300,sz000001` 的原始响应存成 `quote.txt`（保持 GBK 字节）；分时接口 JSON 存成 `minute.json`。
- [ ] **Step 2: 写失败测试**

```python
def test_parse_quote_fields(fake_http):
    df = http_quotes.fetch_quotes(["sh600519"], client=fake_http("quote.txt"))
    r = df.iloc[0]
    assert r["name"] == "贵州茅台" and r["price"] > 0 and len(r["bids"]) == 5 and len(r["asks"]) == 5

def test_suspended_quote_has_no_price(fake_http): ...      # 构造现价 0.00 的行
def test_quotes_batched_by_50(fake_http_counter): ...      # 120 个代码 → 3 次请求
def test_minutes_diff_cumulative_volume(fake_http):
    df = http_quotes.fetch_minutes("sh600519", client=fake_http("minute.json"))
    assert df["time"].iloc[0] == "09:30" and (df["volume"] >= 0).all()

def test_refresh_quotes_only_held_and_watched(ctx, fake_quotes): ...  # 已清仓且不在关注的标的不请求
def test_holding_metrics_with_realtime_price(ctx): ...
def test_holding_metrics_without_price(ctx):
    rows = holding.compute(ctx.conn, iid, date(2026, 10, 30))
    assert rows[0]["price"] is None and rows[0]["floating_pnl"] is None
def test_holding_uses_estimate_label_for_fund(ctx):
    assert holding.compute(ctx.conn, fund_id, date(2026, 10, 30))[0]["price_kind"] == "estimate"
def test_closed_position_no_market_value(ctx): ...
def test_holding_days(ctx): ...   # first_date=2026-10-08, today=2026-10-30 → 22
```

- [ ] **Step 3–5:** 确认失败 → 实现 → 确认通过 → 提交 `git commit -m "feat(quotes): tencent realtime quotes, fund estimates, holding metrics"`

---

### Task 7: 后台任务调度

**Files:**
- Create: `backend/panel/jobs/{__init__,runner}.py`
- Modify: `desktop/launcher.py`（后端启动后 `runner.start()`，退出时 `runner.stop()`）
- Test: `backend/tests/test_jobs.py`

**Interfaces:**
- Consumes: `calendar.load_calendar/refresh_calendar`、`quotes.service.refresh_quotes/refresh_estimates`、`archive.service.refresh_block`、`datasets.SPECS`
- Produces: `JobRunner(ctx, now: Callable[[], datetime] = <北京时间 now>)`，方法 `tick() -> list[str]`（返回本次执行的任务名，便于测试）、`start()`（守护线程每 5 秒 `tick()`，异常只记日志不退出）、`stop()`。任务：
  - `"quotes"`：`session == "open"` 且距上次 ≥ `refresh.intraday_seconds` 秒。
  - `"estimates"`：`session == "open"`、有场外基金持仓或关注、距上次 ≥ 300 秒。
  - `"post_close"`：今天是交易日、当前 ≥ 15:30、今天还没成功跑过；或者启动后发现上次成功日期早于 `last_trading_day(今天)`（补跑；补跑在 15:30 前也执行，刷新到上一交易日的数据）。内容：刷新所有持仓+关注标的的 `daily=True` 数据集、市场级 `index_kline` 和 `managers`；`max_age` 已过的非 daily 数据集也一起刷新；最后用一次收盘后的 `refresh_quotes` 固定收盘价。成功后 `mark_success(conn, "job:post_close")`。
  - `"calendar"`：每次启动和每天第一次 `tick` 时调用 `refresh_calendar`（内部自己判断是否需要联网）。
  - "联网取数"关闭时所有任务跳过。任务之间串行（同一个线程），不并发。

- [ ] **Step 1: 写失败测试**（用可控时钟和假的刷新函数）

```python
def test_quotes_run_only_in_session(runner_at):
    assert "quotes" in runner_at("2026-10-30T10:00").tick()
    assert "quotes" not in runner_at("2026-10-30T12:00").tick()      # 午休
    assert "quotes" not in runner_at("2026-10-31T10:00").tick()      # 周末

def test_quotes_respect_interval(runner_at): ...                    # 10 秒后再 tick 不跑，30 秒后跑
def test_estimates_every_300s_only_with_funds(runner_at): ...
def test_post_close_runs_once_after_1530(runner_at): ...
def test_post_close_catch_up_on_startup(runner_at):
    # 上次成功是 10-28，10-30 早上 08:00 启动 → 补跑
def test_all_jobs_skipped_when_akshare_disabled(runner_at): ...
def test_tick_survives_job_exception(runner_at): ...
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过（`pytest backend/tests/test_jobs.py desktop/tests -q`）
- [ ] **Step 5: 提交** `git commit -m "feat(jobs): intraday refresh, post-close update, catch-up runner"`

---

### Task 8: 笔记、附件、研报 PDF 下载

**Files:**
- Create: `backend/panel/docs/{__init__,repo}.py`、`backend/panel/api/docs.py`
- Modify: `backend/panel/main.py`、`pyproject.toml`（依赖加 `python-multipart`，`packages` 加 `panel.archive`、`panel.market`、`panel.quotes`、`panel.docs`、`panel.jobs`）、`packaging/research_panel.spec`（如需 hiddenimports）
- Test: `backend/tests/test_docs.py`

**Interfaces:**
- Produces:
  - `docs.repo.get_note(conn, iid) -> dict | None`、`save_note(conn, iid, html) -> dict`（`{"html","updated_at"}`；`html` 上限 2 MB，超出 422 `"笔记过长"`）
  - `docs.repo.save_file(conn, files_dir: Path, iid, category, title, filename, data: bytes, source_url=None) -> dict`：保存到 `files/instruments/{kind}_{code}/{uuid4().hex[:8]}_{安全文件名}`（去掉 `\/:*?"<>|` 和控制字符，保留中文，最长 120 字符），记录 `size`、`sha256`。同一标的下 `sha256` 相同的文件不重复保存，返回已有记录。单个文件上限 200 MB。
  - `list_files(conn, iid)`、`get_file(conn, doc_id)`、`delete_file(conn, files_dir, doc_id) -> bool`（同时删磁盘文件）
  - API：`GET/PUT /api/instruments/{id}/note`；`GET /api/instruments/{id}/files`；`POST /api/instruments/{id}/files`（multipart，字段 `file`，category=`attachment`）；`GET /api/files/{doc_id}`（`FileResponse`，`Content-Disposition` 用 RFC 5987 编码中文名）；`DELETE /api/files/{doc_id}`；`POST /api/archive/{id}/research/download`，body `{"url","title","date"}`：仅允许 `https://` 且主机以 `.eastmoney.com` 结尾，经 `net.httpx_client(settings)` 下载（"联网取数"关闭时 422），校验内容以 `%PDF` 开头，category=`research`，`title` 为 `f"{date} {title}"`。
  - 文件目录：`workspace_dir(ctx.data_root, ctx.workspace_id) / "files"`。

- [ ] **Step 1: 写失败测试**

```python
def test_note_roundtrip(client, iid): ...
def test_note_too_long_rejected(client, iid): ...
def test_upload_chinese_filename_and_download(client, iid):
    r = client.post(f"/api/instruments/{iid}/files", files={"file": ("三季报 摘要.pdf", b"%PDF-1.4 x", "application/pdf")})
    doc = r.json(); assert doc["filename"].endswith("三季报 摘要.pdf")
    assert client.get(f"/api/files/{doc['id']}").content == b"%PDF-1.4 x"
def test_unsafe_filename_sanitized(client, iid): ...       # "..\\..\\evil:.pdf" 落在该标的目录内
def test_duplicate_upload_returns_existing(client, iid): ...
def test_delete_removes_disk_file(client, iid): ...
def test_research_download_rejects_foreign_host(client, iid): ...   # https://example.com/x.pdf → 422
def test_research_download_rejects_non_pdf(client, iid, fake_httpx): ...
def test_research_download_saves_pdf(client, iid, fake_httpx): ...
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过
- [ ] **Step 5: 提交** `git commit -m "feat(docs): notes, attachments, research pdf download"`

---

### Task 9: 前端基础：图表组件、数据块、档案页框架、持仓页

**Files:**
- Modify: `frontend/package.json`（加 `echarts`、`@tiptap/react`、`@tiptap/starter-kit`、`@tiptap/pm`）、`frontend/src/shell/Shell.tsx`（档案模块选中标的时渲染 `ArchivePage`）、`frontend/src/shell/modules.ts`（档案的 `phase` 改为本阶段已完成）、`frontend/src/api/types.ts`
- Create: `frontend/src/charts/Chart.tsx`、`frontend/src/archive/{ArchivePage,ArchiveHeader,DataBlock,HoldingTab,IntradayPanel}.tsx`、`frontend/src/archive/{useBlock,useMarket}.ts`
- Move: `frontend/src/ledger/PositionPanel.tsx` 的流水表与"录入流水"并入 `HoldingTab.tsx`（`TransactionDialog` 不动）
- Test: `frontend/src/archive/DataBlock.test.tsx`、`ArchivePage.test.tsx`、`HoldingTab.test.tsx`；`frontend/src/test-setup.ts` 里 `vi.mock('echarts', ...)`（返回带 `setOption/resize/dispose` 的假实例）

**Interfaces:**
- Consumes: Task 5/6 API
- Produces:
  - `type Block<T> = { status: 'ok'|'loading'|'error'; data: T | null; fetched_at: string | null; source: string | null; error: string | null; last_success_at: string | null; stale: boolean }`
  - `useBlock<T>(instrumentId: number, name: string, params?: Record<string,string>)`：TanStack Query，key `['block', instrumentId, name, params]`；`status==='loading'` 时 `refetchInterval: 2000`，否则不轮询；返回 `{block, refresh}`（`refresh` 调用 POST `.../refresh` 后写回缓存）。
  - `<DataBlock<T> block={...} title="..." onRetry={...}>{(data) => ReactNode}</DataBlock>`：`loading` → 骨架屏 + "正在获取数据…"；`error` 且无数据 → "数据暂不可用" + 原因 + "上次成功：MM-DD HH:mm"（或"从未成功"）+ 重试按钮；有数据 → 标题右侧显示"更新于 MM-DD HH:mm"，`stale` 时加"（正在更新）"。
  - `<Chart option={EChartsOption} height={number} />`：`echarts.init(el, dark ? 'dark' : undefined, {renderer: 'canvas'})`，背景透明以显示玻璃；`ResizeObserver` 自适应；卸载时 `dispose`；暗色跟随 `<html data-theme>`。
  - `useMarket()`：每 60 秒拉 `/api/market/status`；`useQuote(instrumentId)`：`session==='open'` 时每 `refresh.intraday_seconds` 秒拉 `/api/quotes/{id}`，否则不轮询。
  - `ArchivePage`：头部 `ArchiveHeader`（通用：名称、代码、类型标签、最新价、涨跌额、涨跌幅（红涨绿跌）、"估算"标签、"更新于"、"刷新全部"按钮；股票另显示行业（`profile`）和总市值（`quote.total_mv`，没有则用最新 `valuation.total_mv`）；基金和 ETF 另显示基金类型、规模、成立日、基金公司（`overview`），spec §6.2 头部要求）+ antd `Tabs`。股票标签：概览 / 财务 / 新闻公告 / 研报 / 我的持仓 / 我的笔记；基金和 ETF：概览 / 基金经理 / 持仓穿透 / 公告 / 我的持仓 / 我的笔记。本任务里尚未实现的标签先渲染 `Placeholder`。
  - `HoldingTab`：每个账户一张卡片：数量、摊薄成本 (?)、持仓均价、现价（带来源标签：实时 / 收盘 / 净值 / 估算 + 时间）、市值、浮动盈亏（金额 + 百分比，红涨绿跌）、持有天数；下面是原流水表。
  - `IntradayPanel`（股票和 ETF 的概览页顶部）：左侧分时图（价格线 + 昨收虚线 + 成交量柱），右侧五档表；非交易时段显示最近一次的数据和"已收盘"。

- [ ] **Step 1: 安装依赖** `npm --prefix frontend i echarts @tiptap/react @tiptap/starter-kit @tiptap/pm`
- [ ] **Step 2: 写失败测试**

```tsx
it('DataBlock 显示加载中', ...)                       // status=loading → "正在获取数据…"
it('DataBlock 出错时显示上次成功时间和重试', ...)       // 点击重试调用 onRetry
it('DataBlock 有数据时显示更新于', ...)                 // "更新于 10-30 15:31"
it('股票档案显示股票的标签页', ...)                     // 有 "研报"、无 "基金经理"
it('基金档案显示基金的标签页', ...)                     // 有 "持仓穿透"、无 "研报"
it('持仓页对场外基金显示估算标签', ...)                 // price_kind=estimate → "估算"
it('持仓页价格缺失显示 —', ...)
```

- [ ] **Step 3–4:** 确认失败 → 实现 → `npx vitest run` 全部通过，`npm --prefix frontend run build` 通过
- [ ] **Step 5: 提交** `git commit -m "feat(ui): archive page shell, data blocks, charts, holding tab"`

---

### Task 10: 前端股票档案各标签页

**Files:**
- Create: `frontend/src/archive/stock/{OverviewTab,FinanceTab,NewsTab,ResearchTab}.tsx`
- Test: `frontend/src/archive/stock/StockTabs.test.tsx`

**Interfaces:**
- Consumes: `useBlock`、`DataBlock`、`Chart`、`IntradayPanel`；块名 `kline`（`period`）、`index`、`valuation`、`fin_summary`、`financials`、`news`、`notices`、`research`、`profile`；POST `/api/archive/{id}/research/download`
- 内容：
  - **概览**：`IntradayPanel`；K 线（日/周/月切换；蜡烛 + 成交量；"叠加沪深 300"开关，叠加时两条线都换算成区间起点 = 100 的相对走势）；指标卡：PE(TTM)、PB、总市值、换手率、成交额（取最新 `valuation` 和 `kline`；盘中优先用 `quote`，标注来源）；近 5 年营收与归母净利润柱状图（`fin_summary.annual`）；ROE、毛利率、资产负债率（`fin_summary.latest`，标注报告期）；公司资料（行业、上市日期、主营业务）。
  - **财务**：按 `category` 分组的表格，列为最近 8 个报告期，数字按量级显示（亿 / 万 / %）。
  - **新闻公告**：两个列表（新闻：标题、来源、时间，点开展开 `content` 并给原文链接；公告：类型标签、标题、日期、原文链接）。外链用 `window.pywebview?.api` 不可用时 `window.open(url, '_blank')`。
  - **研报**：表格（日期、标题、机构、评级、PDF）；"保存到资料"按钮调用下载接口，成功提示"已保存"，失败显示接口返回的 `message`；已保存的（按 `title` 匹配 `files` 列表）显示"已保存"。不显示盈利预测列（spec §3 不做盈利预测）。

- [ ] **Step 1: 写失败测试**

```tsx
it('K 线可以切换周期并请求对应 period', ...)
it('叠加沪深 300 时请求 index 块', ...)
it('5 年财务图使用 fin_summary 数据', ...)               // 断言 setOption 收到 5 个年份
it('研报保存成功后显示已保存', ...)
it('研报不显示盈利预测', ...)                            // 页面上没有 "盈利预测"
```

- [ ] **Step 2–4:** 确认失败 → 实现 → vitest 通过、build 通过
- [ ] **Step 5: 提交** `git commit -m "feat(ui): stock archive tabs"`

---

### Task 11: 前端基金 / ETF 档案各标签页

**Files:**
- Create: `frontend/src/archive/fund/{OverviewTab,ManagerTab,HoldingsTab,AnnouncementsTab}.tsx`
- Test: `frontend/src/archive/fund/FundTabs.test.tsx`

**Interfaces:**
- Consumes: 块名 `nav`、`kline`（ETF）、`index`、`metrics`、`ranking`、`overview`、`premium`（ETF）、`managers`、`holdings`、`industry`、`announcements`、`estimate`（经 `/api/quotes/{id}`）
- 内容：
  - **概览**：ETF 顶部 `IntradayPanel`；净值走势（累计净值，起点 = 100，可叠加沪深 300；区间：近 1 年 / 3 年 / 成立来）；收益卡片（近 1 月、3 月、1 年、3 年、成立来，来自 `metrics.returns`）；风险卡片（最大回撤、年化波动率、夏普，tooltip 写口径："基于累计净值；无风险利率 1.5%；年化按 250 个交易日"）；同类排名表（`ranking`）；费率（管理费、托管费、销售服务费、最高认购费）、规模、成立日、基金公司、业绩比较基准；ETF 另有折溢价卡片（日期、收盘价、单位净值、折溢价率，注明"按收盘价与当日净值计算"）。场外基金盘中在头部显示估算净值和估算涨跌，带"估算"标签和 `as_of`。
  - **基金经理**：每位现任经理一张卡片（姓名、所属公司、累计从业时间、现任管理规模、现任最佳回报），下面列出其现任管理的全部基金（代码、名称），可一键"加入关注"（调用已有 `POST /api/watchlist`，kind 由代码 + 现有搜索接口确定；搜索不到时按钮置灰）。注明"仅显示现任信息"。
  - **持仓穿透**：前十大持仓表（代码、名称、占净值比例、持仓市值）+ 行业分布饼图/条形图；标注报告期（`quarter` / `as_of`）和"按季度披露，季报仅前十大"。
  - **公告**：列表（类别标签、标题、日期、原文链接 `https://fund.eastmoney.com/gonggao/{code},{report_id}.html`）。

- [ ] **Step 1: 写失败测试**

```tsx
it('收益卡片显示 metrics.returns 的五个区间，缺失显示 —', ...)
it('风险指标带口径说明', ...)
it('ETF 显示折溢价，场外基金不显示', ...)
it('场外基金头部显示估算净值和估算标签', ...)
it('持仓穿透显示报告期', ...)
it('公告链接拼接正确', ...)
```

- [ ] **Step 2–4:** 确认失败 → 实现 → vitest 通过、build 通过
- [ ] **Step 5: 提交** `git commit -m "feat(ui): fund and etf archive tabs"`

---

### Task 12: 笔记页、打包与冒烟

**Files:**
- Create: `frontend/src/archive/NotesTab.tsx`、`frontend/src/archive/NotesTab.test.tsx`
- Modify: `packaging/research_panel.spec`（如 PyInstaller 漏掉 `multipart`、`certifi` 数据文件则补上）、`desktop/launcher.py` 的 `_smoke()`（额外调用 `GET /api/market/status`，并断言 `net.ensure_ascii_ca_bundle()` 返回非 None）

**Interfaces:**
- Consumes: Task 8 API
- 内容：TipTap 编辑器（StarterKit：标题、粗体、斜体、列表、引用、代码；工具栏用 antd 按钮），停止输入 1 秒后自动保存（PUT），显示"已保存 HH:mm:ss"/"保存中…"/保存失败提示；切换标的时先保存未保存的修改。下方附件列表（文件名、大小、类别标签：附件 / 研报、上传时间、打开、删除（`Popconfirm`））+ antd `Upload.Dragger`（拖入文件上传到当前标的）。

- [ ] **Step 1: 写失败测试**

```tsx
it('编辑后 1 秒自动保存', ...)          // vi.useFakeTimers，断言 PUT 一次
it('切换标的前保存未保存内容', ...)
it('上传后列表出现新文件', ...)
it('删除需要确认', ...)
```

- [ ] **Step 2–4:** 确认失败 → 实现 → `npx vitest run`、`npm --prefix frontend run build`、`.venv/Scripts/python.exe -m pytest -q` 全部通过
- [ ] **Step 5: 打包与冒烟**：`powershell -ExecutionPolicy Bypass -File packaging/build.ps1`，然后 `powershell -ExecutionPolicy Bypass -File packaging/smoke_test.ps1`，预期输出 `SMOKE OK`。
- [ ] **Step 6: 实机检查（控制器做）**：用临时数据目录启动后端 + `vite`，在浏览器面板里打开一只股票、一只 ETF、一只场外基金的档案，逐个标签页截图确认有数据或显示"数据暂不可用"；明暗两种主题各看一次。
- [ ] **Step 7: 提交** `git commit -m "feat(ui): notes and attachments; package phase 2"`
