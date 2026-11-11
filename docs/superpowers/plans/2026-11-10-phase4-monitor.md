# 第 4 阶段：组合监控、基金筛选、行业页（数据） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出"监控"模块的两个标签页（我的组合、基金筛选）、基金指标计算（筛选与第 5 阶段尽调共用）和行业页的数据部分。

**Architecture:** 新增后端包 `panel/monitor/`（组合估值与穿透、提醒、组合周报月报）、`panel/funds/`（基金指标、全市场基金统计、筛选与对比）、`panel/industry/`（行业页数据），都沿用现有模式：外部数据经 `panel/data/` 适配函数 + `fetch_frame`，按工作空间存库，后台任务挂在 `jobs/runner.py`。组合周报月报复用一日三报的报告表和生成机制（新增 kind）。前端在 `monitor` 模块做两个标签页，新增 `industry` 模块。

**Tech Stack:** Python 3.12（`.venv/Scripts/python.exe`）+ FastAPI + SQLite；pandas（已有）做回归和序列计算；React + antd + ECharts（已有）。不新增任何依赖。Windows 通知用已有的 `pystray`（`Icon.notify`）。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md` §6.4（用户确认）；`docs/superpowers/specs/2026-11-10-dd-industry-design.md` §3.3（基金指标）、§4.3 第一条（行业页数据）、§7（阶段安排）。

## Global Constraints

- 只用 `.venv/Scripts/python.exe`；全量 `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`；前端在 `frontend` 跑 `npx vitest run`、`npm run build`。
- 时间一律 `panel/clock.py`；外部数据只经 `panel/data/` 适配函数 + `fetch_frame`，网络不在 `ctx.lock` 内；写库前核对工作空间。
- **测试不联网**：新数据源在 conftest 的"测试中禁止联网"守卫里登记（同 `market_sources`），测试一律用 fixture。同花顺函数仍须串行（`_THS_LOCK`）。
- 界面简体中文、**红涨绿跌**、每个数据块显示"更新于"；数据块统一 `{status, data, fetched_at, source, error, last_success_at, stale}`，一块失败只影响一块。
- AI 输出：只留核实过的数字、结构化数据走 `panel/ai/facts.py` 占位符、保存前经 `briefing/clean.py`；只用 `deepseek-flash`；测试用假模型。
- 不改迁移 001–009；新表只在 `010_monitor.sql`。不新增依赖。
- 每个 Task 单独提交，说明结尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；完成后更新 `PROGRESS.md`。

## Review Focus

1. **持仓里有标的缺价格历史**（新买的场外基金净值还没取到、退市股）：组合曲线照常算，缺价的标的按成本计并在界面注明"N 个标的缺少价格，按成本计"，不能整条曲线报错。→ Task 2 `test_missing_price_history_uses_cost_and_flags`。
2. **全市场 2 万只基金拉净值**：只对初筛后的候选拉净值（上限 200 只/次），有进度、可中断、按天增量；一只失败不影响其他。→ Task 6 `test_detail_refresh_caps_candidates_and_survives_failures`。
3. **基金持仓接口很慢或超时**（2026-11-10 实测 `fund_portfolio_hold_em` 超过 2 分钟没返回）：行业穿透只用已缓存的持仓 / 行业配置，缺的基金单独列"持仓暂缺"，不阻塞页面。→ Task 3 `test_exposure_lists_funds_without_holdings`。
4. **同一提醒反复弹**：同一规则、同一标的、同一天只提醒一次；程序重启不重复弹已提醒过的。→ Task 8 `test_alert_deduped_per_rule_instrument_day`。
5. **筛选方案每周重跑时数据源失败**：不能把"取不到"当成"全部掉出"发提醒。→ Task 7 `test_scheme_rerun_failure_sends_no_dropout_alert`。

## 本计划替用户做的决定（执行时写进 `phase3-decisions.md`，接 Q63；文件名沿用）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q63 | 组合曲线由交易流水 + 已缓存的价格历史（股票 / ETF 日 K、基金净值）**倒推**，不存每日快照表；交易没填日期的用录入时间 | 设计 §6.4"填了买入日期的从买入日算，没填的从录入日记录"；倒推能立即看到历史 | 价格历史缺失的区间曲线不准（已按成本计并注明） |
| Q64 | 全市场初筛数据：东财开放式基金排行 + 场内 ETF 排行（收益）、新浪开放式基金规模表（份额 × 净值 → 规模、成立日、经理）、`fund_manager_em`（任职年限）、已有 `fund_types`（类型）；回撤 / 夏普只对候选拉净值算 | 2026-11-10 实测：排行 2.07 万只 9 s、ETF 1712 只 3 s、规模表股票型 7192 只 16 s | 规模是"最近份额 × 最新净值"的近似 |
| Q65 | 候选上限 200 只 / 次；净值详算按天缓存，一周内不重复拉 | 控制首次耗时（设计 §6.4"第一次需要几分钟"） | 条件太宽时只算前 200 只（按近 1 年收益排序取） |
| Q66 | 按规模分段的超额：历史规模暂无现成接口，用 `snapshots` 表从现在起逐日积累的规模；不足三段时显示"待补充" | 不编数据 | 刚开始用的几个月此项多为"待补充" |
| Q67 | 组合周报 / 月报复用一日三报的报告表与生成流程，新增 kind `weekly` / `monthly`；场景名 `briefing.portfolio.*`（沿用"晨报思考强度"） | 都是定时生成的报告，机制相同；不新建表 | 想单独调周报的思考强度时要再拆设置 |
| Q68 | 提醒的 Windows 通知用托盘图标气泡（`pystray` 的 `notify`）；后台检测到提醒先入库，再通过启动器注册的回调弹出 | 不加依赖；后台与托盘在同一进程 | 系统关闭通知时只在面板提醒列表里能看到 |
| Q69 | 风格回归用 4 只指数：沪深 300（大盘）、中证 1000（小盘）、国证成长 399370、国证价值 399371，周频收益，最近 3 年 | 代表性够、数据源已有（新浪指数日线） | 回归解释力有限，界面注明"近似" |
| Q70 | 大跌区间：沪深 300 自高点回撤超过 10% 的区间（最近 5 年） | 简单、可解释 | 阈值可在代码常数里改 |

---

### Task 1: 迁移 010 与存储

**Files:**
- Create: `backend/panel/migrations/010_monitor.sql`、`backend/panel/monitor/__init__.py`、`backend/panel/monitor/repo.py`
- Modify: `backend/panel/briefing/reports_repo.py`（`KINDS` 加 `"weekly"`, `"monthly"`；`NAMES` 加 `"周报"`, `"月报"`）、`backend/tests/test_db.py`、`backend/tests/test_workspaces.py`（迁移数 9 → 10）
- Test: `backend/tests/test_monitor_repo.py`、`backend/tests/test_reports_repo.py`

**Interfaces:**
- Produces（表）：
  - `alerts(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, rule TEXT NOT NULL, instrument_id INTEGER, day TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, notified_at TEXT, read_at TEXT, UNIQUE(rule, instrument_id, day))`
  - `fund_stats(code TEXT PRIMARY KEY, name TEXT, fund_type TEXT, scale_yi REAL, inception TEXT, managers TEXT, tenure_years REAL, ret_1w REAL, ret_1m REAL, ret_3m REAL, ret_6m REAL, ret_1y REAL, ret_3y REAL, updated_at TEXT NOT NULL, max_dd REAL, sharpe REAL, ann_ret_3y REAL, detail_at TEXT)`
  - `screen_schemes(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, criteria_json TEXT NOT NULL, created_at TEXT NOT NULL, last_run_at TEXT, last_codes_json TEXT)`
- Produces（`monitor/repo.py`）：`add_alert(conn, rule, instrument_id, day, title, body) -> int | None`（重复返回 None）、`pending_notifications(conn) -> list[dict]`、`mark_notified(conn, ids)`、`list_alerts(conn, limit=100) -> list[dict]`、`mark_read(conn, ids)`；`upsert_fund_stats(conn, rows: list[dict])`、`update_fund_detail(conn, code, max_dd, sharpe, ann_ret_3y)`、`query_fund_stats(conn, criteria: dict, limit: int) -> list[dict]`；`save_scheme / list_schemes / get_scheme / delete_scheme / set_scheme_result(conn, id, codes, at)`。

- [ ] **Step 1: 写失败测试**：`test_alert_unique_per_rule_instrument_day`（同键第二次 `add_alert` 返回 None）、`test_pending_and_mark_notified`、`test_fund_stats_upsert_keeps_detail`（再次 upsert 初筛字段不清空已算好的 `max_dd`）、`test_query_fund_stats_criteria`（类型、规模区间、成立年限、近 1 年收益下限、回撤上限、夏普下限、任职年限下限）、`test_schemes_crud`、`test_reports_kinds_include_weekly_monthly`。
- [ ] **Step 2–4:** 跑失败 → 实现 → 通过 + 全量。
- [ ] **Step 5:** 提交 `feat(monitor): migration 010 — alerts, fund stats, screening schemes; weekly/monthly report kinds`。

### Task 2: 组合估值与曲线

**Files:**
- Create: `backend/panel/monitor/portfolio.py`
- Test: `backend/tests/test_portfolio.py`

**Interfaces:**
- Consumes: `ledger.repo.positions / list_tx`、`ledger.positions.compute_position`、`data.store.get_block`（`kline` / `nav` / `quote` / `estimate` 缓存）、指数日线缓存（`datasets.market_instrument("000300")` 的 `index_kline`）。
- Produces:
  - `daily_series(conn, today: date) -> dict`：`{"points": [{"date","value","cost","pnl"}], "benchmark": [{"date","value"}], "missing": [instrument_name], "start": date}`；每个交易日：持有份额 × 当日收盘价 / 净值；交易日期为空时用交易录入时间的日期（Q63，读 `transactions` 表实际列名确认）；缺价格的标的按持仓成本计，名字进 `missing`。基准沪深 300 归一到组合起点市值。
  - `summary(conn, today) -> dict`：`{"total_value","today_pnl","today_pct","total_pnl","total_pct","max_drawdown","as_of"}`（今日盈亏用实时行情 / 估值缓存；最大回撤用 `archive.metrics.max_drawdown` 于 `points.value`）。
  - `allocation(conn, today) -> {"by_kind": [{"name","value","pct"}], "by_account": [...]}`。
- [ ] **Step 1: 写失败测试**（内存库 + 造数据）：`test_series_from_buy_date`、`test_series_without_trade_date_uses_entry_date`、`test_sell_reduces_holding`、`test_missing_price_history_uses_cost_and_flags`、`test_benchmark_normalized_to_start_value`、`test_summary_values`（手算一组数）、`test_allocation_by_kind_and_account`。
- [ ] **Step 2–4、Step 5:** 提交 `feat(monitor): portfolio value series, summary and allocation from ledger and cached prices`。

### Task 3: 穿透后的行业暴露

**Files:**
- Create: `backend/panel/monitor/exposure.py`、`backend/panel/api/monitor.py`（`GET /api/monitor/portfolio` → Task 2 的 `summary` + `daily_series` + `allocation`；`GET /api/monitor/exposure` → 本 Task；数据块格式）
- Modify: `backend/panel/main.py`（注册路由）
- Test: `backend/tests/test_exposure.py`、`backend/tests/test_monitor_api.py`（`test_portfolio_endpoint_block_format`、`test_exposure_endpoint`）

**Interfaces:**
- Consumes: Task 2 每个持仓的当前市值；缓存的基金 / ETF `industry`（行业配置）、`holdings`（前十大）；股票 `profile` 的行业字段。
- Produces: `industry_exposure(conn, today) -> {"rows": [{"industry","value","pct"}], "unknown_value": float, "no_data": [instrument_name], "as_of": str}`：股票按自身行业计；基金 / ETF 按披露的行业配置比例分摊市值，比例合计不足 100% 的部分计入"其他 / 未披露"；没有缓存配置的基金整只进 `no_data`，市值计入 `unknown_value`（Review Focus 3）。行业名称原样使用来源的叫法（不同来源不强行合并，界面注明"行业口径来自基金披露"）。
- [ ] **Step 1: 写失败测试**：`test_stock_counts_own_industry`、`test_fund_split_by_disclosed_weights`、`test_undisclosed_remainder_goes_to_other`、`test_exposure_lists_funds_without_holdings`、`test_merge_same_industry_from_stock_and_fund`。
- [ ] **Step 2–5:** 提交 `feat(monitor): look-through industry exposure across stocks, ETFs and funds`。

### Task 4: 基金指标（筛选与尽调共用）

**Files:**
- Create: `backend/panel/funds/__init__.py`、`backend/panel/funds/metrics.py`
- Test: `backend/tests/test_fund_metrics.py`

**Interfaces:**
- Consumes: `archive.metrics` 已有的 `max_drawdown`、`annual_volatility`、`sharpe`、`returns`（复用，不复制）。
- Produces（纯函数，输入 `[{"date","value"}]` 序列）：
  - `drawdown_recovery(series) -> {"max_dd","peak_date","trough_date","recover_date","recover_days"}`（未修复 `recover_date=None`）。
  - `annualized(series, years=3) -> float | None`。
  - `yearly_excess(series, benchmark) -> list[{"year","fund","bench","excess"}]`。
  - `style_exposure(series, indices: dict[str, series]) -> {"betas": {name: beta}, "alpha_ann", "r2", "weeks"}`（周频收益 OLS，Q69；样本少于 26 周返回 None）。
  - `crash_periods(benchmark, threshold=0.10, years=5) -> list[{"start","trough","end"}]` 与 `period_performance(series, periods) -> list[{"start","trough","fund_ret","bench_ret"}]`（Q70）。
  - `excess_by_scale(series, benchmark, scale_points: list[{"date","scale_yi"}]) -> list[{"segment","excess_ann"}] | None`（不足三段返回 None，Q66）。
  - `holding_overlap(a: list[{"code","weight"}], b) -> float`（Σ min(权重)）。
- [ ] **Step 1: 写失败测试**（构造序列，手算期望值）：`test_drawdown_recovery_days`、`test_drawdown_not_recovered`、`test_annualized`、`test_yearly_excess`、`test_style_exposure_recovers_known_betas`（用已知系数合成序列，回归误差 < 0.05）、`test_style_exposure_needs_26_weeks`、`test_crash_periods_threshold`、`test_excess_by_scale_needs_three_segments`、`test_holding_overlap`。
- [ ] **Step 2–5:** 提交 `feat(funds): fund metrics — drawdown recovery, yearly excess, style exposure, crash periods, scale segments, overlap`。

### Task 5: 全市场基金数据适配

**Files:**
- Create: `backend/panel/data/fund_universe_sources.py`；fixtures `backend/tests/fixtures/akshare/fund_open_rank.csv`、`fund_exchange_rank.csv`、`fund_scale_sina.csv`、`fund_manager_table.csv`（各录 20 行左右）
- Modify: `backend/tests/conftest.py`（禁止联网守卫登记本模块的 `fetch_*`）
- Test: `backend/tests/test_fund_universe_sources.py`

**Interfaces:**
- Produces（同 `briefing_sources.py` 风格：固定英文列、数值列为数值、失败抛出）：
  - `fetch_open_rank() -> DataFrame[code, name, date, nav, ret_1w, ret_1m, ret_3m, ret_6m, ret_1y, ret_3y]`（`ak.fund_open_fund_rank_em(symbol="全部")`；百分比列转数值）。
  - `fetch_exchange_rank() -> DataFrame[同上]`（`ak.fund_exchange_rank_em()`）。
  - `fetch_scale() -> DataFrame[code, name, nav, shares, scale_yi, inception, managers]`（`ak.fund_scale_open_sina`，对 `股票型基金`、`混合型基金`、`债券型基金`、`货币型基金`、`QDII基金` 逐类调用合并；`scale_yi = shares × nav / 1e8`；代码补足 6 位）。
  - `fetch_manager_tenure() -> DataFrame[name, fund_code, tenure_days]`（`ak.fund_manager_em()`，"累计从业时间"转天数）。
- [ ] **Step 1: 写失败测试**：每个函数列名与行数、百分比转数值、`scale_yi` 计算（手算一行）、代码补零（`510300` 与 `009341`）。
- [ ] **Step 2–5:** 提交 `feat(data): fund universe adapters — open and exchange ranking, sina scale table, manager tenure`。

### Task 6: 全市场统计构建与候选详算

**Files:**
- Create: `backend/panel/funds/universe.py`
- Test: `backend/tests/test_fund_universe.py`

**Interfaces:**
- Consumes: Task 1 `upsert_fund_stats / update_fund_detail / query_fund_stats`；Task 4 指标；Task 5 适配函数；已有 `akshare_fund.fetch_fund_nav / fetch_etf_nav`、`fund_types` 表。
- Produces:
  - `refresh_universe(ctx) -> dict`：拉 Task 5 的四个源（锁外），合并成 `fund_stats` 初筛字段（类型取 `fund_types`，任职年限取该基金现任经理中最长的），锁内 upsert；任一源失败只缺对应字段，结果里报告各源状态。
  - `refresh_details(ctx, codes: list[str], *, max_count=200, progress=None) -> dict`：对候选拉净值，算 `max_dd`、`sharpe`、`ann_ret_3y`；`detail_at` 在 7 天内的跳过（Q65）；单只失败计入 `failed` 继续；`progress(done, total)` 回调；可被 `ctx` 的停止信号中断。
  - 后台：`start_refresh(ctx, codes) -> bool`（单飞）、`refresh_status(ctx) -> {"state","done","total","failed","started_at"}`。
- [ ] **Step 1: 写失败测试**：`test_universe_merges_sources`、`test_universe_one_source_failing_keeps_others`、`test_detail_refresh_caps_candidates_and_survives_failures`、`test_detail_skips_recent`、`test_refresh_single_flight_and_status`。
- [ ] **Step 2–5:** 提交 `feat(funds): build market-wide fund stats and compute candidate details incrementally`。

### Task 7: 筛选、方案、对比接口

**Files:**
- Create: `backend/panel/funds/screen.py`、`backend/panel/api/funds.py`
- Modify: `backend/panel/main.py`（注册路由）
- Test: `backend/tests/test_fund_screen.py`、`backend/tests/test_funds_api.py`

**Interfaces:**
- Produces:
  - 条件字段（`criteria`）：`types: list[str]`、`scale_min / scale_max`（亿）、`inception_years_min`、`ret_1y_min`、`ann_ret_3y_min`、`max_dd_max`（正数，%）、`sharpe_min`、`tenure_years_min`；只用初筛字段时直接出结果，含 `max_dd / sharpe / ann_ret_3y` 条件时：先按其余条件初筛 → 候选按近 1 年收益取前 200 → 启动详算 → 结果标"计算中"直到完成。
  - `run_scheme(ctx, scheme_id) -> {"codes","added","removed","ok"}`；数据源失败时 `ok=False` 且不比较（Review Focus 5）。
  - 接口：`POST /api/funds/screen`（条件 → 结果 + 是否需要详算）、`GET /api/funds/refresh/status`、`POST /api/funds/refresh`（重拉全市场）、`GET/POST/DELETE /api/funds/schemes`、`POST /api/funds/schemes/{id}/run`、`POST /api/funds/compare`（≤ 6 只代码 → 归一净值曲线、指标并排、两两持仓重合度）。
- [ ] **Step 1: 写失败测试**：`test_screen_basic_fields_only`、`test_screen_detail_fields_trigger_refresh`、`test_scheme_rerun_reports_added_removed`、`test_scheme_rerun_failure_sends_no_dropout_alert`、`test_compare_metrics_and_overlap`、`test_compare_rejects_more_than_six`。
- [ ] **Step 2–5:** 提交 `feat(funds): screening with saved schemes, weekly rerun diff and comparison API`。

### Task 8: 提醒

**Files:**
- Create: `backend/panel/monitor/alerts.py`
- Modify: `backend/panel/api/monitor.py`（加提醒接口）、`backend/panel/settings_store.py`（提醒设置）、`backend/panel/jobs/runner.py`（检查任务）、`desktop/launcher.py`（注册通知回调）
- Test: `backend/tests/test_alerts.py`、`backend/tests/test_settings.py`、`backend/tests/test_jobs.py`

**Interfaces:**
- 设置键：`alert.daily_move.enabled` True / `alert.daily_move.pct` 5、`alert.drawdown.enabled` True / `alert.drawdown.pct` 15、`alert.notice.enabled` True、`alert.manager_change.enabled` True、`alert.scheme.enabled` True。
- Produces:
  - `check(ctx, today) -> list[int]`：单日涨跌超阈值（持仓标的，盘中行情 / 估值）、组合回撤超阈值（Task 2）、持仓重大公告（已缓存公告里当天的、标题含"重大""停牌""退市""问询""处罚"等关键词，关键词表放常数）、基金经理变更（`managers` 快照与前一日不同）；入库去重（Review Focus 4）。
  - `set_notifier(fn: Callable[[str, str], None])`、`flush(ctx)`：把未通知的逐条交给通知回调、标记已通知；回调为空时只入库。
  - 定时：开盘时段每次行情刷新后 `check`；收盘后任务后 `check`；方案周跑（周五收盘后）结果有增减时入库一条 `scheme` 提醒。
  - 启动器：`alerts.set_notifier(lambda title, body: icon.notify(body, title))`（Q68）。
  - 接口：`GET /api/monitor/alerts`、`POST /api/monitor/alerts/read`。
- [ ] **Step 1: 写失败测试**：`test_daily_move_alert_threshold`、`test_drawdown_alert`、`test_notice_keyword_alert`、`test_manager_change_alert`、`test_alert_deduped_per_rule_instrument_day`、`test_flush_calls_notifier_once`、`test_disabled_rule_no_alert`、`test_alert_settings_defaults_and_validation`。
- [ ] **Step 2–5:** 提交 `feat(monitor): alert rules, dedup, tray notifications and scheduling`。

### Task 9: 组合周报 / 月报

**Files:**
- Create: `backend/panel/monitor/portfolio_report.py`
- Modify: `backend/panel/briefing/report_service.py`（`kind` 为 `weekly` / `monthly` 时走本模块生成）、`backend/panel/jobs/runner.py`（周五收盘后、每月最后一个交易日收盘后生成；时间 `report.weekly.time` 默认 `"16:00"`）、`backend/panel/settings_store.py`
- Test: `backend/tests/test_portfolio_report.py`、`backend/tests/test_jobs.py`

**Interfaces:**
- Consumes: Task 2 序列与摘要；一日三报的 `ai_parts.summary_section`、`angle_analysis`（复用）；持仓新闻 / 公告（`collect.gather` 的持仓部分，窗口 = 本周 / 本月）。
- Produces: `run(ctx, kind, period_start, period_end, ...) -> content`：
  - `signal`：本期组合收益 vs 沪深 300 的程序结论（跑赢 / 跑输 / 持平，±0.5 个百分点内算持平）；
  - `bubbles`：本期组合收益、沪深 300、最大回撤、期末市值（程序）；
  - `movers`：本期涨跌幅前 3 / 后 3 的持仓（程序）+ 每只"异常波动原因"（AI，只用该标的本期新闻 / 公告，没有资料就写"资料中未提及"）；
  - `highlights`（3 条）、`watch`（下期关注）；
  - 场景名 `briefing.portfolio.summary`、`briefing.portfolio.mover`（Q67）。
- [ ] **Step 1: 写失败测试**：`test_weekly_content_shape`、`test_signal_rule_flat_within_half_point`、`test_movers_top_bottom_three`、`test_mover_without_news_says_not_mentioned`、`test_weekly_scheduled_friday_after_close`、`test_monthly_scheduled_last_trading_day`。
- [ ] **Step 2–5:** 提交 `feat(monitor): weekly and monthly portfolio reports`。

### Task 10: 行业页数据

**Files:**
- Create: `backend/panel/data/industry_sources.py`、`backend/panel/industry/__init__.py`、`backend/panel/industry/service.py`、`backend/panel/api/industry.py`；fixtures `ths_industry_index.csv`、`em_industry_reports.json`
- Modify: `backend/panel/main.py`、`backend/tests/conftest.py`（守卫登记）
- Test: `backend/tests/test_industry_sources.py`、`backend/tests/test_industry_api.py`

**Interfaces:**
- Produces:
  - `fetch_industry_index(name, start, end) -> DataFrame[date, open, high, low, close, volume, amount]`（`ak.stock_board_industry_index_ths`，走 `_THS_LOCK`）。
  - `fetch_industry_reports(begin: date, end: date, page_size=50) -> DataFrame[date, title, industry, org, rating, info_code, pdf_url]`（`reportapi.eastmoney.com/report/list`，`qType=1`；`pdf_url = f"https://pdf.dfcfw.com/pdf/H3_{info_code}_1.pdf"`；httpx 带超时）。
  - 接口：`GET /api/industry`（列表：复用 `market_sources.fetch_ths_industries`：名称、涨跌幅、成交额、净流入、涨跌家数、领涨股；数据块格式）、`GET /api/industry/{name}`（指数近一年日线、当日资金流行、近 30 天研报列表——行业名按"同名优先、包含关系其次"与研报的 `industry` 对应，对不上的研报不显示）。
- [ ] **Step 1: 写失败测试**：`test_industry_index_columns`、`test_industry_reports_pdf_url`、`test_industry_list_block_format`、`test_industry_detail_reports_matched_by_name`、`test_industry_detail_one_block_failing`。
- [ ] **Step 2–5:** 提交 `feat(industry): industry list and detail data (THS index, flows, East Money research reports)`。

### Task 11: 前端——我的组合

**Files:**
- Create: `frontend/src/monitor/MonitorPage.tsx`、`frontend/src/monitor/PortfolioTab.tsx`、`frontend/src/monitor/AlertsPanel.tsx`
- Modify: `frontend/src/App.tsx` 或模块路由处（`monitor` 不再是占位）、`frontend/src/api/types.ts`、`frontend/src/settings/SettingsPage.tsx`（提醒设置）
- Test: `frontend/src/monitor/PortfolioTab.test.tsx`、`frontend/src/monitor/AlertsPanel.test.tsx`

**Interfaces:**
- Consumes: Task 3 的 `/api/monitor/portfolio`、`/api/monitor/exposure`；Task 8 的提醒接口；周报月报用 `/api/reports?kind=weekly|monthly` 与 `ReportView`。
- Produces: 顶部四个指标卡（红涨绿跌）→ 收益曲线 vs 沪深 300（ECharts）→ 资产分布两个饼图 → 行业暴露条形图（附"持仓暂缺"名单）→ 提醒列表（未读加粗，可标为已读）→ 周报 / 月报（复用 `ReportView`）。缺价格标的提示"N 个标的缺少价格，按成本计"。
- [ ] **Step 1: 写失败测试**：`显示四个指标且红涨绿跌`、`曲线含组合与沪深300两条线`、`缺价格时显示提示`、`行业暴露列出持仓暂缺的基金`、`提醒可标为已读`、`设置页保存提醒阈值`。
- [ ] **Step 2–4:** `npx vitest run`、`npm run build` 通过。
- [ ] **Step 5:** 提交 `feat(ui): monitor — my portfolio tab with curve, allocation, exposure, alerts and reports`。

### Task 12: 前端——基金筛选与对比

**Files:**
- Create: `frontend/src/monitor/ScreenTab.tsx`、`frontend/src/monitor/CompareView.tsx`
- Test: `frontend/src/monitor/ScreenTab.test.tsx`、`frontend/src/monitor/CompareView.test.tsx`

**Interfaces:**
- Produces: 条件表单（Task 7 的字段）→ 结果表（可排序，详算中的行显示"计算中"与进度条）→ 保存为方案 / 方案列表（运行、删除、上次结果的新增 / 掉出）→ 勾选 ≤ 6 只 → 对比视图（净值曲线叠加、指标并排表、持仓重合度矩阵）→ 一键加入关注（复用现有关注接口）。首次进入且 `fund_stats` 为空时提示"首次需要几分钟拉取全市场数据"并显示进度。
- [ ] **Step 1: 写失败测试**：`按条件筛选显示结果`、`详算中显示进度`、`保存方案后出现在列表`、`方案重跑显示新增和掉出`、`勾选超过6只时禁止对比`、`对比视图显示重合度`、`一键加入关注`。
- [ ] **Step 2–5:** 提交 `feat(ui): fund screening, saved schemes and comparison view`。

### Task 13: 前端——行业页

**Files:**
- Create: `frontend/src/industry/IndustryPage.tsx`、`frontend/src/industry/IndustryDetail.tsx`
- Modify: `frontend/src/shell/modules.ts`（新增 `{ id: 'industry', icon: '🏭', label: '行业' }`，放在"监控"之后）、对应路由
- Test: `frontend/src/industry/IndustryPage.test.tsx`

**Interfaces:**
- Produces: 行业列表（可按涨跌幅 / 净流入排序，红涨绿跌）→ 点击进详情：指数走势图、当日资金与涨跌家数、近 30 天研报列表（标题、机构、日期、评级，点击在外部浏览器 / 内置查看器打开 PDF——沿用档案页研报的打开方式）。页面注明"AI 行业分析将在第 5 阶段提供"。
- [ ] **Step 1: 写失败测试**：`行业列表按涨跌幅排序`、`点击行业显示详情和研报`、`研报对不上时显示暂无`、`一块数据失败其余照常`。
- [ ] **Step 2–5:** 提交 `feat(ui): industry page with list, index chart and research reports`。

### Task 14: 收尾

- [ ] **Step 1:** 决定 Q63–Q70 及执行中新增的写进 `phase3-decisions.md`；`PROGRESS.md` 更新第 2、4 节（第 4 阶段完成情况、第 5 阶段待办）。
- [ ] **Step 2:** 全量后端 + 前端测试与构建。
- [ ] **Step 3:** 整分支审查（最强模型），修完问题。
- [ ] **Step 4:** 打包冒烟，新版放 `%LOCALAPPDATA%\Programs\ResearchPanel-new`，等用户退出面板后再换。
- [ ] **Step 5:** 提交 `docs: progress (phase 4)`，向用户汇报（含 Q63–Q70、没验证的部分），**问用户**是否合并。
