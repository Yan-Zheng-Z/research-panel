# 一日三报（晨报改版、午报、复盘）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 晨报改成"结论在前、每条重要数据和要闻附一到两句分析"的简洁版式，并新增交易日 12:10 的午报和 15:30 的六角度复盘。

**Architecture:** 晨报继续用 `briefings` 表和 `panel/briefing/` 现有流程，只加字段；午报和复盘用一张新表 `market_reports`（主键 `day, kind`）和新的生成/服务模块，复用晨报的取数、分类、数字核对、清理、归档机制。新增的盘面数据（涨跌家数、行业、资金流、涨停池、两融、沪深港通）走 `panel/data/market_sources.py` 适配函数，每次取到的原始盘面另存 `market_snapshots`（只追加），用来做"与上一交易日同时段比"和"连续上榜天数"。前端晨报页顶部加"晨报 / 午报 / 复盘"切换。

**Tech Stack:** Python 3.12 + FastAPI + SQLite（`.venv/Scripts/python.exe`），AKShare `==1.20.2`，React + antd + TanStack Query + Vitest。不新增任何依赖。

**Spec:** `docs/superpowers/specs/2026-11-04-daily-reports-design.md`（下称"设计"），上位文档 `docs/superpowers/specs/2026-10-29-research-panel-design.md` §6.3、§8.1、§8.2。

## Global Constraints

- 只用 `.venv/Scripts/python.exe`；全量测试 `.venv/Scripts/python.exe -m pytest -q`；前端在 `frontend` 目录跑 `npx vitest run` 与 `npm run build`。
- 时间一律用 `backend/panel/clock.py`（北京时间）；不要用 `datetime.now()`。
- 外部数据只经 `panel/data/` 适配函数 + `fetch_frame`；每次网络调用有超时；网络请求不在 `ctx.lock` 内。
- 写库前核对工作空间（`ctx.workspace_id == expected_ws and ctx.conn is not None`），同晨报 `service._finish`。
- 接口错误统一 `ApiError`；界面文字简体中文；**红涨绿跌**；每块显示"更新于"。
- 只用 `deepseek-flash`；测试一律用假模型 / fixture，不调用真实 DeepSeek。
- **报告里只留已核实数字**（设计 §1、总设计 §6.3）：所有 AI 文字保存前、读取时、归档时都经过 `clean`。
- 归档区与 AI 检索隔离（总设计 §6.5），不新增任何把归档内容送给模型的路径。
- 不改已有迁移 001–008；新表只在 `009_market_reports.sql`。
- 不在日志、错误、测试快照里写 API Key、提示词原文、新闻正文、模型输出原文（`panel/logsafe.py`）。
- 同花顺函数（`stock_board_industry_summary_ths`、`stock_fund_flow_industry`）**必须串行**：多线程并发会让整个进程崩溃（2026-11-04 本机实测）。
- 不新增依赖，不改前端依赖版本号。
- 每个 Task 单独提交，说明结尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；完成后更新 `PROGRESS.md` 第 2、4 节。

## Review Focus

1. **第一天没有任何快照**：成交额比较、连续上榜天数取不到时，字段直接不出现（不能写 0 或"+0%"），报告照常生成。→ Task 5 `test_market_no_previous_snapshot_omits_comparisons`。
2. **旧晨报记录没有新字段**（`signal`、`headline`、`focus`、`watch`）：后端清理和前端渲染都不能报错，前端照旧显示。→ Task 7 `test_clean_old_record_without_new_keys`、Task 11 `渲染没有新字段的旧晨报`。
3. **模型给出名单外的板块名、或分析里有没来源编号的数字**：板块名丢弃，数字删除。→ Task 6 `test_focus_drops_unknown_sectors`、`test_focus_strips_uncited_numbers`（经 Task 7/8 的清理）。
4. **15:00 后才打开面板 / 非交易日打开**：不补午报；非交易日不生成午报复盘；复盘只补当天。→ Task 10 `test_midday_not_caught_up_after_1500`、`test_reports_skip_non_trading_day`、`test_close_not_caught_up_next_day`。
5. **两个同花顺取数同时被调用**（例如手动生成午报与后台任务撞车）：第二个等第一个结束。→ Task 3 `test_ths_calls_are_serialized`。

## 本计划替用户做的决定（执行时写进 `docs/superpowers/phase3-decisions.md`，接着 Q36 编号）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q37 | 午报 / 复盘存新表 `market_reports`，晨报留在 `briefings` | 给旧表加列会让旧 INSERT 出错（第 3 阶段教训）；晨报代码不用大改 | 以后想三报统一列表要多写一个合并查询 |
| Q38 | 晨报要点默认改 3 条，模板仍允许 3–5 | 设计 D3 要简洁；保留模板是总设计 §6.3 的既有规则 | 用户改回 4–5 条时第一屏会长一点 |
| Q39 | 隔夜信号：三大指数涨跌幅绝对值都 < 0.3% → 隔夜平稳；否则多数上涨 → 隔夜偏强，多数下跌 → 隔夜偏弱 | 设计只写了"多数决"，小波动不该叫偏强偏弱 | 阈值不合口味只需改一个常数 |
| Q40 | 午报的新闻窗口 = 当天晨报的 `window_end` 到现在（没有晨报则当天 00:00 起）；复盘 = 当天 00:00 到现在 | 设计 §10 留给开发者；午报只写晨报后的新消息 | 复盘可能漏掉前一晚的消息（晨报已覆盖） |
| Q41 | 指数成交额用腾讯行情第 37 段（万元），两市合计 = 上证指数 + 深证成指，显示为亿元 | 现有行情源，已有 fixture | 单位若错会整体差 1 万倍——Task 3 用 fixture 钉死 |
| Q42 | "值得关注"在调用模型前按优先级先挑最多 8 条，不让模型挑 | 省 token，结果可预期 | 第 9 条以后的重要消息只出现在"更多"里 |
| Q43 | 21:30 起每 30 分钟检查一次场外基金当天净值，全部拿到后标 `nav_updated` 不再检查 | 设计 D6；净值公布时间不固定 | 晚于 24:00 公布的净值当天补不上 |

---

### Task 1: 迁移 009 与午报 / 复盘的存储

**Files:**
- Create: `backend/panel/migrations/009_market_reports.sql`
- Create: `backend/panel/briefing/reports_repo.py`
- Modify: `backend/tests/test_db.py`、`backend/tests/test_workspaces.py`（迁移数 8 → 9）
- Test: `backend/tests/test_reports_repo.py`

**Interfaces:**
- Produces:
  - 表 `market_reports`：列同 `briefings`（`status, created_at, window_start, window_end, model, prompt_tokens, completion_tokens, template_json, sources_json, content_json, error`）外加 `kind TEXT NOT NULL`，主键 `(day, kind)`。
  - 表 `market_report_versions(id INTEGER PRIMARY KEY, day, kind, archived_at, payload_json)`。
  - 表 `market_snapshots(id INTEGER PRIMARY KEY, day TEXT NOT NULL, slot TEXT NOT NULL, captured_at TEXT NOT NULL, payload_json TEXT NOT NULL)`，索引 `(slot, day)`。
  - `reports_repo.KINDS = ("midday", "close")`，`reports_repo.NAMES = {"midday": "午报", "close": "复盘"}`
  - `get(conn, day, kind) -> dict | None`（记录 dict 同 `repo._row_to_record` 外加 `"kind"`）
  - `list_days(conn, kind, limit=60) -> list[dict]`
  - `save(conn, day, kind, record, *, archive=True) -> dict`（已有非 running 记录先进 versions，规则同 `repo.save`）
  - `delete(conn, day, kind, *, versions=True) -> bool`
  - `add_snapshot(conn, day, slot, payload: dict) -> None`（只追加）
  - `latest_snapshot(conn, slot, before_day: str) -> tuple[str, dict] | None`（`day < before_day` 中最新一条，返回 `(day, payload)`）
  - `snapshots_since(conn, slot, since_day: str) -> list[tuple[str, dict]]`（按 day 降序，每天取最新一条）

- [ ] **Step 1: 写失败测试** `test_reports_repo.py`：
  - `test_save_get_roundtrip`：`save(conn, "2026-11-04", "midday", rec)` 后 `get(...)["kind"] == "midday"`，`get(conn, "2026-11-04", "close") is None`。
  - `test_resave_archives_previous_version`：done 记录再 save → `market_report_versions` 1 行；running 占位被覆盖不产生版本。
  - `test_delete_removes_versions`。
  - `test_latest_snapshot_before_day`：存 11-02、11-03、11-04 三天 `"midday"` 快照 → `latest_snapshot(conn, "midday", "2026-11-04")[0] == "2026-11-03"`；同一天存两次取后存的那条。
  - `test_snapshots_append_only`：同 `(day, slot)` 存两次 → 表里 2 行。
- [ ] **Step 2:** 运行 `.venv/Scripts/python.exe -m pytest backend/tests/test_reports_repo.py -q`，确认失败（模块不存在）。
- [ ] **Step 3:** 写迁移与 `reports_repo.py`；把 `test_db.py`、`test_workspaces.py` 中的迁移数改为 9。
- [ ] **Step 4:** 跑该文件测试通过，再跑全量。
- [ ] **Step 5:** 提交 `feat(reports): market_reports, versions and append-only market snapshots (migration 009)`。

### Task 2: 设置项

**Files:**
- Modify: `backend/panel/settings_store.py`
- Test: `backend/tests/test_settings.py`

**Interfaces:**
- Produces: 设置键 `report.midday.time`（默认 `"12:10"`）、`report.close.time`（默认 `"15:30"`）、`report.midday.enabled`（默认 `True`）、`report.close.enabled`（默认 `True`）。两个时间与 `briefing.time` 用同一个 `_TIME_RE` 校验，错误信息同现有。

- [ ] **Step 1: 写失败测试** `test_report_settings_defaults`（四个默认值）、`test_report_time_rejects_bad_format`（`"25:00"`、`"1210"` → 422 同 `briefing.time`）。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(settings): midday and close report times and switches`。

### Task 3: 盘面数据适配函数

**Files:**
- Create: `backend/panel/data/market_sources.py`
- Create fixtures（录制真实返回的前若干行，`dtype=str` 读）：`backend/tests/fixtures/akshare/market_activity_legu.csv`、`market_ths_industry.csv`、`market_ths_fund_flow.csv`、`market_sina_concept.csv`、`market_zt_pool.csv`、`market_margin_sse.csv`、`market_hsgt_summary.csv`；`backend/tests/fixtures/tencent/index_quotes.txt`
- Test: `backend/tests/test_market_sources.py`

**Interfaces:**
- Produces（全部返回固定英文列的 DataFrame，数值列为数值类型，失败直接抛出，风格同 `briefing_sources.py`）：
  - `INDICES = (("sh000001","上证指数"),("sz399001","深证成指"),("sz399006","创业板指"),("sh000688","科创50"),("sh000300","沪深300"),("sh000852","中证1000"),("sh000016","上证50"))`
  - `fetch_index_quotes(client: httpx.Client) -> DataFrame[symbol, name, price, change, pct, amount_yi, time]`：用 `http_quotes.fetch_quotes`，`amount_yi = amount(万元) / 10000`，保留 2 位。
  - `fetch_breadth() -> DataFrame[up, down, flat, limit_up, limit_down, real_limit_up, real_limit_down, suspended, activity_pct, as_of]`（一行；`ak.stock_market_activity_legu`，"活跃度"去掉 `%` 转数值）。
  - `fetch_ths_industries() -> DataFrame[name, pct, amount_yi, net_inflow_yi, up, down, leader, leader_pct]`（`ak.stock_board_industry_summary_ths`）。
  - `fetch_ths_fund_flow() -> DataFrame[name, pct, inflow_yi, outflow_yi, net_yi]`（`ak.stock_fund_flow_industry(symbol="即时")`）。
  - `fetch_sina_concepts() -> DataFrame[name, pct, count]`（`ak.stock_sector_spot(indicator="概念")`）。
  - `fetch_zt_pool(day: date) -> DataFrame[code, name, pct, boards]`（`ak.stock_zt_pool_em(date=YYYYMMDD)`，`boards` 取"连板数"）。
  - `fetch_margin_sse(day: date) -> DataFrame[date, margin_balance_yi]`（`ak.stock_margin_sse`，取 `day` 往前 10 天到 `day`，按日期升序）。
  - `fetch_hsgt_summary() -> DataFrame[market, direction, amount_yi, status]`（`ak.stock_hsgt_fund_flow_summary_em`；只用成交额，不用净买入）。
  - 模块级 `_THS_LOCK = threading.Lock()`：两个同花顺函数的 AKShare 调用都在锁内。

- [ ] **Step 1: 写失败测试**（用 monkeypatch 把 `akshare` 对应函数换成读 fixture，同 `test_briefing_sources.py`）：
  - `test_index_quotes_amount_in_yi`：`index_quotes.txt` 是手写的腾讯格式（每个指数一行），上证第 37 段写 `65432100`（万元）→ `amount_yi == 6543.21`。手写前先用一次真实返回核对第 37 段确实是"万元"（核对结果写进 Q41）。
  - `test_breadth_parses_activity`：`activity_pct == 82.91`，`up == 4331`。
  - `test_ths_industries_columns`、`test_fund_flow_columns`、`test_concepts_columns`：列名与行数等于 fixture。
  - `test_zt_pool_boards`：`boards.max()` 等于 fixture 最大连板数。
  - `test_margin_sse_sorted`：日期升序，最后一行日期 ≤ `day`。
  - `test_ths_calls_are_serialized`：把两个同花顺函数换成"进入时计数 +1、`time.sleep(0.2)`、离开 -1，并记录最大并发数"的假函数，两个线程同时调用 `fetch_ths_industries` 和 `fetch_ths_fund_flow` → 最大并发 == 1。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。录制 fixture 时用 scratchpad 里的临时脚本，每次调用加超时；脚本不入库。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(data): market breadth, THS industries and fund flow, concepts, limit-up pool, margin, HSGT adapters`。

### Task 4: 规则计算（不经 AI 的盘面结论）

**Files:**
- Create: `backend/panel/briefing/signal.py`
- Test: `backend/tests/test_briefing_signal.py`

**Interfaces:**
- Produces（纯函数，无 IO）：
  - `market_signal(up: int | None, down: int | None) -> str | None`：`up/(up+down) >= 0.6` → `"偏暖"`，`<= 0.4` → `"偏冷"`，其余 `"中性"`；任一为 None 或和为 0 → None。
  - `overnight_signal(pcts: list[float]) -> str | None`：规则见 Q39；返回 `"隔夜偏强" | "隔夜偏弱" | "隔夜平稳"`；空列表 → None。
  - `turnover_change(today_yi: float | None, previous_yi: float | None) -> float | None`：百分比，保留 1 位；任一缺失或 previous 为 0 → None。
  - `style_spreads(pct_by_name: dict[str, float]) -> dict[str, float]`：`{"中证1000减沪深300": a, "创业板指减上证50": b}`，保留 2 位；缺任一指数则不出该键。
  - `streaks(today_top: list[str], history: list[list[str]]) -> dict[str, int]`：`history` 为按日期降序的前几个交易日的前 5 名列表；对 today_top 每个名字数"今天起连续出现几天"（今天算 1）。

- [ ] **Step 1: 写失败测试**：
  - `test_market_signal_thresholds`：`(60,40)→"偏暖"`，`(40,60)→"偏冷"`，`(50,50)→"中性"`，`(None,1)→None`，`(0,0)→None`。
  - `test_overnight_signal`：`[0.1,-0.2,0.25]→"隔夜平稳"`，`[0.8,0.5,-0.4]→"隔夜偏强"`，`[-1,-0.5,0.4]→"隔夜偏弱"`。
  - `test_turnover_change`：`(16200, 14464.29) == 12.0`；`(1, None) is None`。
  - `test_style_spreads`：`{"中证1000":2.31,"沪深300":1.11,"创业板指":2.03,"上证50":0.8}` → `{"中证1000减沪深300":1.2,"创业板指减上证50":1.23}`。
  - `test_streaks`：`streaks(["半导体","银行"], [["半导体","煤炭"],["半导体"],["银行"]]) == {"半导体":3,"银行":1}`。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(briefing): rule-based market signal, overnight signal, style spreads and streaks`。

### Task 5: 盘面取数与来源编号

**Files:**
- Create: `backend/panel/briefing/market.py`
- Modify: `backend/panel/briefing/collect.py`（`gather` 加可选参数）
- Test: `backend/tests/test_briefing_market.py`、`backend/tests/test_briefing_e2e.py`（确认晨报默认行为不变）

**Interfaces:**
- Consumes: Task 1 `reports_repo.add_snapshot / latest_snapshot / snapshots_since`；Task 3 全部 `fetch_*`；Task 4 全部函数。
- Produces:
  - `collect.gather(ctx, now, *, window: tuple[datetime, datetime] | None = None, include: frozenset[str] = frozenset({"macro","overnight","flash"}), macro_day: date | None = None) -> Collected`：不传参数时与现在完全一致；`window` 覆盖新闻窗口；`include` 控制取哪些块；`macro_day` 默认 `now.date()`。
  - `@dataclass MarketData`：`sources: list[Source]`（`id=0`，由调用方统一编号）、`by_key: dict[str, Source]`、`signal: dict`（`{"label","basis"}`，`basis` 形如 `"上涨 4331 · 下跌 764 · 涨停 121 / 跌停 11"`）、`industries: list[dict]`、`concepts: list[dict]`、`flows: list[dict]`、`sector_names: list[str]`、`errors: dict[str, str]`、`snapshot: dict`（要写进快照的原始数据）。
  - `market.gather_market(ctx, now, slot: Literal["midday","close"]) -> MarketData`：
    - 锁内只读快照历史（`latest_snapshot(conn, slot, today)`、`snapshots_since`）；锁外取数。
    - `by_key` 的键与 Source 标题：`"indices"`（每个指数一个 Source，键 `index:<symbol>`）、`"turnover"`（两市成交额，字段 `成交额(亿元)`，有上一交易日同时段快照时加 `比上一交易日同时段`）、`"breadth"`、`"industry_top"`（前 5 / 后 5，字段值如 `"半导体 +4.10%"`）、`"flow_top"`、`"style"`（`style_spreads`）、仅 close：`"concept_top"`、`"limit_up"`（涨停数、最高连板）、`"margin"`（最新融资余额与较前一日变化）、`"hsgt"`（成交额）、`"streaks"`（行业前 5 的连续上榜天数）。
    - 每块独立 `fetch_frame`，失败只记 `errors[<键>]`。
    - `snapshot = {"indices": [...], "turnover_yi": x, "industry_top5": [...], "concept_top5": [...]}`。
  - `market.overnight_signal_of(collected: Collected) -> dict`：从晨报 `overnight` 里三大美股指数的涨跌幅算 `{"label","basis"}`（basis 如 `"美股三大指数 2 涨 1 跌"`）。
  - `market.sector_whitelist(settings) -> tuple[list[str], str | None]`：同花顺行业名单，晨报用。

- [ ] **Step 1: 写失败测试**（`fetch_*` 全部 monkeypatch 成 fixture 结果）：
  - `test_gather_market_midday_keys`：`slot="midday"` 时 `by_key` 含 `turnover, breadth, industry_top, flow_top, style`，不含 `concept_top, margin`。
  - `test_gather_market_close_keys`：含全部键。
  - `test_market_no_previous_snapshot_omits_comparisons`：快照表为空 → `turnover` 字段没有 `比上一交易日同时段`，`streaks` 里每个值为 1，`errors` 为空。
  - `test_market_turnover_compares_previous_slot`：存一条前一交易日 `midday` 快照 `turnover_yi=14464.29`，今天 16200 → 字段 `比上一交易日同时段 == "+12.0%"`。
  - `test_market_one_source_failing_keeps_others`：`fetch_breadth` 抛错 → `errors["breadth"]` 有中文原因，`signal["label"] is None`，其余键都在。
  - `test_gather_default_unchanged`：`collect.gather(ctx, now)` 结果与改动前相同（沿用 `test_briefing_e2e` 的数据）。
  - `test_gather_window_and_include`：`include=frozenset({"flash"})` → `macro == []`、`overnight == []`；`window` 覆盖后窗口外的快讯不出现。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。快照写入不在这里做（由 Task 9 的服务在生成完成后写）。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(briefing): market data gathering with numbered sources and snapshot comparisons`。

### Task 6: 共用的 AI 环节（值得关注、角度分析、汇总）

**Files:**
- Create: `backend/panel/briefing/ai_parts.py`
- Test: `backend/tests/test_briefing_ai_parts.py`

**Interfaces:**
- Consumes: `generate._json_call`、`generate._Usage`、`generate._messages`、`generate._verify_cited`、`generate.LlmError` 处理方式（同一个包内复用，不复制）。
- Produces:
  - 常量：`FOCUS_MAX = 8`，`FOCUS_BUDGET = 12000`，`FOCUS_MAX_TOKENS = 2000`，`ANGLE_BUDGET = 6000`，`ANGLE_MAX_TOKENS = 400`，`SUMMARY_BUDGET = 24000`，`SUMMARY_MAX_TOKENS = 1500`，`DIRECTIONS = ("利好","利空","中性")`，`VERDICTS = ("应验","未应验","无法判断")`。
  - `pick_focus(candidates: list[tuple[Source, tuple]], limit=FOCUS_MAX) -> list[Source]`：按优先级元组升序取前 `limit` 条。
  - `focus_section(ctx, sources: list[Source], sectors: list[str], *, model, usage, scene="briefing.focus", expected_ws=None) -> dict`：返回 `{"items": [FocusItem], "error": str | None}`。
    - `FocusItem = {"source": int, "kind": str, "title": str, "time": str|None, "url": str|None, "direction": "利好"|"利空"|"中性"|None, "sectors": list[str], "analysis": {"text": str, "checks": list} | None}`。
    - 提示词要求：每条一到两句、不超过 60 字、以"分析："开头、带来源编号；`sectors` 只能从给出的行业名单里选 1–3 个。
    - 名单外板块名丢弃；`direction` 不在 `DIRECTIONS` → None；模型没返回的条目保留标题，`analysis=None`。
    - 输出 JSON：`[{"source": n, "direction": "...", "sectors": ["..."], "analysis": "..."}]`。
  - `angle_analysis(ctx, key: str, question: str, sources: list[Source], *, model, usage, expected_ws=None) -> dict`：返回 `{"text": str, "checks": list} | None` 与错误；scene 为 `f"briefing.angle.{key}"`；输出 JSON `{"analysis": "..."}`；一到两句、≤ 60 字。
  - `summary_section(ctx, sources: list[Source], *, model, usage, count: int, want_watch: bool, review_items: list[str], extra_context: list[str], scene: str, expected_ws=None) -> dict`：返回 `{"headline": {"text","checks"}|None, "highlights": {"items":[{"text","checks","consistent":None,"consistency_reason":None}], "error", "consistency_done": False}, "watch": {"items":[{"text","checks"}], "error"}, "review": {"items":[{"text": 原待验证文字, "verdict", "reason": {"text","checks"}|None}], "error"}}`。
    - 输出 JSON：`{"headline": "≤40字", "highlights": ["..."]×count, "watch": ["..."]×2-3, "review": [{"index": 1, "verdict": "应验", "reason": "..."}]}`；`want_watch=False` 时提示词不要 watch、结果 `watch.items=[]`；`review_items` 为空时不要 review。
    - 也接受旧格式（纯数组 = 只有要点），方便缓存命中旧答案。
  - 所有错误不抛出：`LlmError` / `_OutputError` 写进对应块的 `error`。

- [ ] **Step 1: 写失败测试**（假 `llm_service.call` 返回固定 JSON，沿用 `test_briefing_generate.py` 的 fake 写法）：
  - `test_pick_focus_limit_and_order`：10 条候选取 8 条，顺序按优先级。
  - `test_focus_drops_unknown_sectors`：模型给 `["半导体","火星矿业"]`、名单只有 `["半导体"]` → `sectors == ["半导体"]`。
  - `test_focus_bad_direction_is_none`。
  - `test_focus_missing_item_keeps_title`：模型漏掉一条 → 该条 `analysis is None`，标题仍在。
  - `test_focus_strips_uncited_numbers`：分析写"利好半导体，涨幅或达 5%"（无编号）→ 该条 `checks` 里这个数字是 `unverified`（清理在 Task 7/8 做，这里只断言核对结果）。
  - `test_angle_analysis_scene_name`：调用时 scene 为 `"briefing.angle.funds"`。
  - `test_summary_review_maps_index`：`review_items=["半导体涨幅居前","券商跟涨"]`，模型返回 `[{"index":2,"verdict":"未应验","reason":"..."}]` → `review.items[1]["verdict"] == "未应验"`、`review.items[0]["verdict"] == "无法判断"`。
  - `test_summary_without_watch`：`want_watch=False` → `watch.items == []`。
  - `test_summary_accepts_legacy_array`。
  - `test_llm_error_fills_section_error`：假模型抛 `LlmError(kind="quota")` → `highlights.error` 为其中文信息，函数不抛出。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(briefing): shared AI parts — focus list with sector analysis, per-angle analysis, summary with watch and review`。

### Task 7: 晨报改版（后端）

**Files:**
- Modify: `backend/panel/briefing/generate.py`（`run`）、`backend/panel/briefing/clean.py`、`backend/panel/briefing/repo.py`（`BUILTIN_PARAMS["highlight_count"] = 3`）、`backend/panel/briefing/service.py`（`_empty_content` 加新键）
- Test: `backend/tests/test_briefing_generate.py`、`backend/tests/test_briefing_clean.py`、`backend/tests/test_briefing_e2e.py`

**Interfaces:**
- Consumes: Task 5 `market.overnight_signal_of`、`market.sector_whitelist`；Task 6 `pick_focus`、`focus_section`、`summary_section`。
- Produces: 晨报 `content` 在现有键之外新增：
  - `"signal": {"label": "隔夜偏强"|"隔夜偏弱"|"隔夜平稳"|None, "basis": str}`
  - `"headline": {"text","checks"} | None`
  - `"focus": {"items": [FocusItem], "error"}`：候选 = 宏观（重要性 ≥ 2，优先级 0/1 按星级）、持仓里分类为"重要"的公告（优先级 2）、要闻（与持仓相关 3、宏观政策 4、其他 5），再按时间新的在前。
  - `"watch": {"items": [{"text","checks"}], "error"}`：非交易日 `items=[]`、`error=None`。
  - `"review": {"items": [ReviewItem], "error"}`：回看**上一交易日复盘**的 `watch`（设计 §5.3"第二天晨报开头回看"），`from == "close"`；上一交易日没有复盘时 `items=[]`、`error=None`。数据来自 Task 1 `reports_repo.get(conn, 上一交易日, "close")`（锁内读取）。由同一次 `summary_section` 调用产出（`review_items` 传那几条文字）。
  - `highlights` 改由 `summary_section` 产出（scene 仍为 `"briefing.highlights"`，自一致性检查照旧接在其后）。
  - `clean.clean_content` 新增清理路径：`headline.text`、`focus.items[].analysis.text`、`watch.items[].text`、`review.items[].reason.text`、`angles[].analysis.text`（后两个给 Task 8 用；缺键时跳过）。

- [ ] **Step 1: 写失败测试**：
  - `test_morning_content_has_new_sections`：假模型下 `content` 含 `signal, headline, focus, watch`，`len(highlights.items) == 3`。
  - `test_morning_focus_candidates_priority`：三星宏观排在要闻前面，总数 ≤ 8。
  - `test_morning_watch_empty_on_non_trading_day`。
  - `test_morning_reviews_previous_close_watch`：上一交易日复盘有 2 条 `watch` → 晨报 `review.items` 长度 2、`from == "close"`；没有复盘 → `review.items == []`。
  - `test_clean_strips_focus_and_headline_numbers`：未核实数字被替换为删除标记，`verification.removed` 计数正确。
  - `test_clean_old_record_without_new_keys`：只含旧键的记录清理后仍只含旧键 + `verification`，不报错。
  - 现有 `test_briefing_e2e` 的 `removed` 期望值按新内容更新（写明原因）。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(briefing): morning redesign — headline, overnight signal, focus list with analysis, watch items`。

### Task 8: 午报与复盘的生成

**Files:**
- Create: `backend/panel/briefing/report_generate.py`
- Test: `backend/tests/test_report_generate.py`

**Interfaces:**
- Consumes: Task 5 `MarketData`、`collect.gather(window=, include=, macro_day=)`；Task 6 全部；`generate._classify`、`generate._holdings_content`。
- Produces:
  - `ANGLES = {"index": ("指数与量能", "放量还是缩量，涨跌是否有量配合"), "sentiment": ("情绪与赚钱效应", "赚钱效应强弱，追高风险"), "sectors": ("板块与题材", "主线是什么，是新题材还是延续"), "funds": ("资金", "资金往哪去，杠杆资金态度"), "style": ("风格", "今天是大盘还是小盘、成长还是价值占优"), "news": ("消息面", "哪些消息被市场反映了，哪些没有")}`；午报只用 `sectors`，标题改为 `"上午板块"`。
  - 每个角度用到的 `by_key`：index ← `indices, turnover`；sentiment ← `breadth, limit_up`；sectors ← `industry_top, concept_top, streaks`；funds ← `flow_top, margin, hsgt`；style ← `style, indices`；news ← 值得关注的来源。
  - `run(ctx, kind, collected, market: MarketData, template, settings, api_key, *, earlier: dict, expected_ws=None) -> dict`，`earlier = {"morning": 晨报记录或 None, "midday": 午报记录或 None}`。返回 `content`：
    - `signal`（来自 `market.signal`）、`headline`、`bubbles: [{"source","title","fields"}]`（指数 + 成交额）、`highlights`（3 条）、`angles: [{"key","title","line","sources","analysis","error"}]`（`line` 由程序从字段拼出，例如 `"两市 16200.00 亿元，比上一交易日同时段 +12.0%"`）、`focus`、`holdings`（同晨报结构，`quote` 为当天表现）、`review`（午报回看晨报 `watch`；复盘回看晨报 + 午报 `watch`，`item` 里多 `"from": "morning"|"midday"`）、`watch`（午报 = 午后待验证；复盘 = 明日关注）、复盘多 `tomorrow: {"macro": [section item]}`（下一交易日重要性 ≥ 2）、`more: {"industries","concepts","flows"}`、`verification`、`omitted`、`usage`、复盘多 `nav_updated: False`。
    - 午报"值得关注"只取 `collected` 窗口内的新消息（Q40），并去掉与晨报来源标题相同的条目。
    - scene 名：值得关注 `"briefing.<kind>.focus"`，汇总 `"briefing.<kind>.summary"`，角度 `"briefing.angle.<key>"`，持仓分类沿用 `"briefing.classify"`——全部以 `briefing` 开头，沿用"晨报思考强度"（设计 §7）。
    - 所有块独立失败；没有 API Key 时数据块照常、AI 块写"尚未设置 API Key"。
  - `section_sources(kind, collected, market) -> list[Source]`：统一编号（先 collected 的，再 market 的，从 1 起连续）。

- [ ] **Step 1: 写失败测试**：
  - `test_midday_content_shape`：键齐全，`angles` 只有一个 `key == "sectors"`、`title == "上午板块"`。
  - `test_close_has_six_angles_in_order`：`[a["key"] for a in angles] == ["index","sentiment","sectors","funds","style","news"]`。
  - `test_close_angle_failure_isolated`：`funds` 那次假模型抛错 → 只有该角度 `error` 非空。
  - `test_angle_line_is_program_text`：`line` 里的数字都能在对应来源字段里找到。
  - `test_midday_reviews_morning_watch`：`earlier["morning"]` 有 2 条 watch → `review.items` 长度 2，`from == "morning"`。
  - `test_midday_focus_excludes_morning_titles`。
  - `test_close_tomorrow_macro_next_trading_day`。
  - `test_no_api_key_keeps_data_blocks`：`bubbles`、`angles[].line` 有值，`highlights.error == "尚未设置 API Key"`。
  - `test_sources_numbered_contiguously`。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(reports): midday report and six-angle close review generation`。

### Task 9: 后台服务、归档与接口

**Files:**
- Create: `backend/panel/briefing/report_service.py`
- Create: `backend/panel/api/reports.py`
- Modify: `backend/panel/briefing/archive.py`（支持 `midday` / `close`）、`backend/panel/api/briefing.py`（归档区接口改为调用通用的 `archive.restore / remove`）、`backend/panel/main.py`（`app.include_router(reports_api.router)`，紧跟 `briefing_api`）
- Modify: `backend/tests/conftest.py`（autouse 清空 `report_service` 的 deleted 集合）
- Test: `backend/tests/test_report_service.py`、`backend/tests/test_reports_api.py`、`backend/tests/test_briefing_api.py`（归档区跨类型）

**Interfaces:**
- Consumes: Task 1 repo；Task 5 `gather_market`、`collect.gather`；Task 8 `run`。
- Produces:
  - `report_service.generate_in_background(ctx, day, kind, reason) -> bool`、`status(ctx, day, kind) -> dict`、`is_running(ws, day, kind)`、`mark_deleted / is_deleted / clear_deleted`（键含 kind）。结构照抄 `briefing/service.py`：single-flight、running 占位、工作空间守卫、`clean.clean_record` 后保存。
  - 生成成功后**另外**写一次 `reports_repo.add_snapshot(conn, day, kind, market.snapshot)`（同样经工作空间守卫）。
  - `report_service.update_nav(ctx, day) -> bool`：只更新复盘 `holdings[].quote` 中场外基金一栏（从本地缓存 `_quote_of` 重读），全部为当天净值时置 `nav_updated=True`；AI 文字不动；不产生新版本（`save(..., archive=False)`）。
  - `archive.KINDS = {"briefing": "晨报", "midday": "午报", "close": "复盘"}`；新增 `archive_report(conn, day, kind)`（清理后进 `library_archive`，`ref = day`，标题 `"午报 2026-11-04"`）；`restore` / `remove` 按 kind 分派到对应表；`list_items(conn, kind=None)` 不变。
  - 接口（`kind` 只能是 `midday` / `close`，否则 404 `"没有这类报告"`）：
    - `GET /api/reports?kind=` → `{"days": [{"day","status","created_at","verification"}]}`
    - `GET /api/reports/{kind}/{day}`（读取时经 `clean.clean_record`）
    - `POST /api/reports/{kind}/{day}/generate`（202；只能今天，422 `"只能生成今天的报告"`；非交易日 422 `"今天休市"`；联网关闭 422 同晨报）
    - `GET /api/reports/{kind}/{day}/status`
    - `DELETE /api/reports/{kind}/{day}`（彻底删除；生成中 409）
    - `POST /api/reports/{kind}/{day}/archive`
- [ ] **Step 1: 写失败测试**：
  - `test_report_single_flight`、`test_report_workspace_switch_discards_write`、`test_report_saved_cleaned`（同晨报服务测试的写法）。
  - `test_snapshot_written_after_success`、`test_snapshot_not_written_on_workspace_switch`。
  - `test_update_nav_only_touches_fund_quote`：AI 文字前后相同，`nav_updated` 为 True，`market_report_versions` 行数不变。
  - `test_reports_api_unknown_kind_404`、`test_generate_rejects_non_trading_day`、`test_generate_rejects_other_day`、`test_delete_then_get_404`。
  - `test_archive_restore_midday`：归档 → 午报列表里没有、归档区有 `kind == "midday"`；恢复 → 回到午报。
  - `test_archive_area_lists_all_kinds`。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(reports): background generation, snapshots, nav update, archive and API for midday and close`。

### Task 10: 定时生成

**Files:**
- Modify: `backend/panel/jobs/runner.py`
- Test: `backend/tests/test_jobs.py`

**Interfaces:**
- Consumes: Task 2 设置键；Task 9 `report_service.*`、`archive.is_archived`。
- Produces: `tick()` 里新增三项（都要求交易日、联网允许）：
  - 午报：`report.midday.enabled` 且 `午报时间 <= 北京时间 < 15:00` 且 `_report_due(ws, today, "midday", now)` → `generate_in_background(ctx, day, "midday", "auto")`。
  - 复盘：`report.close.enabled` 且 `北京时间 >= 复盘时间` 且 due → 同上 `"close"`。只看当天，不补前一天。
  - 净值补更新：`北京时间 >= 21:30`、当天复盘 done 且 `nav_updated` 为假、有场外基金持仓 → 先 `archive_service.refresh_block(ctx, inst, "nav")` 刷新这些基金净值，再 `report_service.update_nav`；同一 (ws, day) 每 30 分钟最多一次（常量 `NAV_UPDATE_AT = time(21, 30)`、`NAV_RETRY = timedelta(minutes=30)`）。
  - `_report_due` 规则同 `_briefing_due`（10 分钟冷却、删除过不再生成、已归档不再生成、done 不再生成、崩溃的 running 可重试）。
- [ ] **Step 1: 写失败测试**（用现有 `test_jobs.py` 的假时钟）：
  - `test_midday_generated_at_1210_on_trading_day`。
  - `test_midday_not_caught_up_after_1500`：15:01 首次 tick → 不生成午报。
  - `test_close_generated_after_1530`、`test_close_not_caught_up_next_day`：第二天 09:00 → 不为前一天生成。
  - `test_reports_skip_non_trading_day`。
  - `test_report_disabled_switch`。
  - `test_report_deleted_not_regenerated`、`test_report_archived_not_regenerated`。
  - `test_nav_update_after_2130_once_per_30min`。
  - `test_custom_report_time_respected`：设置 `report.midday.time="11:45"` → 11:45 生成。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 测试通过 + 全量。
- [ ] **Step 5:** 提交 `feat(jobs): schedule midday and close reports, evening fund nav update`。

### Task 11: 前端共用部件与晨报新版式

**Files:**
- Create: `frontend/src/briefing/sections.tsx`
- Modify: `frontend/src/briefing/BriefingView.tsx`、`frontend/src/api/types.ts`
- Test: `frontend/src/briefing/sections.test.tsx`、`frontend/src/briefing/BriefingPage.test.tsx`

**Interfaces:**
- Consumes: 后端 Task 7 的 `content` 新键（全部可选）。
- Produces:
  - `types.ts`：`Signal = { label: string | null; basis: string }`、`AiPiece = { text: string; checks: NumberCheck[] }`、`FocusItem`、`WatchItem`、`ReviewItem`、`Angle`、`ReportRecord`（= `BriefingRecord` + `kind`）；`BriefingContent` 的新键全部 `?:`。
  - `sections.tsx` 导出：`SignalLine({ signal, headline, sources })`、`FocusList({ focus, sources })`、`WatchList({ watch, sources, title })`、`ReviewList({ review, sources })`、`AngleCards({ angles, sources })`、`MoreFold({ children, label })`（antd `Collapse`，默认收起）。
  - 方向标签：利好红、利空绿（红涨绿跌），沿用 `STANCE_STYLE`；影响板块用灰色小标签。
  - `BriefingView` 顺序改为：状态栏 → `SignalLine` → 气泡（`KpiBar`）→ `ReviewList`（标题"回看昨日复盘"，没有条目不渲染）→ 今日要点 → `FocusList`（标题"值得关注"）→ 我的持仓 → `WatchList`（标题"盘中待验证"）→ `MoreFold`（宏观日历 + 市场要闻）。旧记录没有新键时，对应块不渲染，宏观和要闻直接平铺（不折叠，保持旧样子）。
  - 各块的 `data-section`：`signal`、`focus`、`watch`、`more`。
- [ ] **Step 1: 写失败测试**：
  - `sections.test.tsx`：`FocusList 显示方向、板块和分析`、`利好为红色标签`、`ReviewList 显示应验未应验`、`AngleCards 每个角度一行数据加分析`、`角度出错只显示该卡片的错误`、`MoreFold 默认收起`。
  - `BriefingPage.test.tsx`：`新版晨报的块顺序`（按 `data-section` 顺序断言）、`渲染没有新字段的旧晨报`。
- [ ] **Step 2:** `npx vitest run` 确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** `npx vitest run` 通过、`npm run build` 通过；后端全量不受影响。
- [ ] **Step 5:** 提交 `feat(ui): shared report sections and redesigned morning briefing layout`。

### Task 12: 前端午报 / 复盘页、切换、归档区、设置

**Files:**
- Create: `frontend/src/briefing/ReportView.tsx`
- Modify: `frontend/src/briefing/BriefingPage.tsx`、`frontend/src/briefing/ArchiveArea.tsx`、`frontend/src/settings/SettingsPage.tsx`
- Test: `frontend/src/briefing/BriefingPage.test.tsx`、`frontend/src/briefing/ReportView.test.tsx`、`frontend/src/settings/SettingsPage.test.tsx`

**Interfaces:**
- Consumes: Task 9 接口；Task 11 部件。
- Produces:
  - `BriefingPage`：主区顶部 antd `Segmented`，选项 `晨报 / 午报 / 复盘`；左侧历史列表随所选类型切换（晨报 `/api/briefings`，其余 `/api/reports?kind=`）；生成、状态轮询、删除、归档按类型走对应接口；状态查询的 query key 带 kind。
  - 默认类型（设计 §3）：读 `/api/settings` 的两个时间与 `/api/market/status` 的 `now`；`< 午报时间` → 晨报，`< 复盘时间` → 午报，否则复盘；所选类型当天没有记录时退回当天已有的最新一份。
  - 非交易日选午报 / 复盘：空状态 `"今天休市"`，不显示"立即生成"。
  - `ReportView({ record, ...与 BriefingView 相同的 props })`：状态栏 → `SignalLine` → 气泡 → `ReviewList`（标题"回看"）→ 今日要点 → `AngleCards` → `FocusList` → 我的持仓（午报 / 复盘卡片显示"上午 / 全天"）→ `WatchList`（午报"午后待验证"，复盘"明日关注"，复盘下面再列 `tomorrow.macro`）→ 风险提示固定文字 `"以上为基于公开数据的分析，不构成投资建议"` → `MoreFold`（行业、概念、资金流明细）。复盘 `nav_updated` 为真时持仓区标"净值已更新"，否则场外基金旁注"分析基于估算"。
  - `ArchiveArea`：列表请求改为 `/api/library/archive`（不带 kind），只显示 `briefing / midday / close` 三类；查看时按 `kind` 选 `BriefingView` 或 `ReportView`；`onRestored(day, kind)`。
  - 设置页"晨报"一栏改名"日报"，新增 `午报时间`、`复盘时间` 输入框和 `午报`、`复盘` 两个开关（`aria-label` 同文字）。
- [ ] **Step 1: 写失败测试**：
  - `切换到午报读取午报接口`、`复盘页按六个角度显示`、`非交易日午报显示今天休市`、`12:30 默认打开午报`、`当前时段没有报告时打开当天最新一份`、`归档区列出三类并能查看午报`、`设置页保存午报时间`、`复盘净值已更新标记`。
- [ ] **Step 2:** `npx vitest run` 确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** `npx vitest run`、`npm run build` 通过。
- [ ] **Step 5:** 提交 `feat(ui): midday and close report pages, report switcher, archive area for all kinds, report settings`。

### Task 13: 收尾：文档、整分支审查、打包冒烟

**Files:**
- Modify: `PROGRESS.md`、`docs/superpowers/phase3-decisions.md`（写入 Q37–Q43 及执行中新增的决定）、`docs/superpowers/specs/2026-10-29-research-panel-design.md` §6.3 指向说明（"待用户审阅"改为"已批准"）

- [ ] **Step 1:** 更新上述文档；PROGRESS 写明新增的数据源、同花顺必须串行、快照表用途。
- [ ] **Step 2:** 全量：后端 pytest、前端 vitest + build，记录通过数（已知的 2 个中文路径失败、1 个偶发前端失败照旧说明）。
- [ ] **Step 3:** 整分支审查（最强模型），修完问题。
- [ ] **Step 4:** `packaging/build.ps1` + `packaging/smoke_test.ps1`；新版放 `%LOCALAPPDATA%\Programs\ResearchPanel-new`，等用户退出面板后再换。
- [ ] **Step 5:** 提交 `docs: progress (daily reports)`，向用户汇报（含 Q37–Q43 和没验证的部分，例如"没用真实 Key 生成过午报 / 复盘"），**问用户**是否合并。
