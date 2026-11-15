# 第 5b 阶段（二）：行业研究 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出行业研究：行业页里对一个同花顺行业生成四框架分析；股票 / 基金档案页进入该标的的行业研究（股票落到"对这家公司意味着什么"，基金落到"行业押注"）。报告带出处、保留版本、进归档区、可导出。

**Architecture:** 新增后端包 `panel/industry_research/`，结构照抄 `panel/dd/`：
- `framework.py`：要点定义（附录 A）。
- `repo.py`：报告版本与股票→行业对应。
- `template.py`：内置模板。
- `market.py`：行业行情取数，生成带 `fields` 的来源。
- `resolve.py`：股票对应同花顺行业；基金重仓行业。
- `sources.py`：按要点备好来源，含资料库检索。
- `generate.py`：分部分调用模型、核对、纠偏、复核、摘要、清单。
- `render.py`：整份文字版。
- `service.py`：后台生成、额度估算、保存、归档。

接口放在 `api/industry_research.py`，新表在迁移 `014_industry_research.sql`。前端：行业详情加"AI 分析"卡片；股票 / 基金档案页加"行业研究"按钮，打开新的行业研究页。

**Tech Stack:** Python 3.12 + FastAPI + SQLite；React + antd + TanStack Query（已有）；不加依赖。

**Spec:** `docs/superpowers/specs/2026-11-15-phase5b-industry-design.md`（下称"设计"）。上位：`2026-11-10-dd-industry-design.md` §4；总设计 §8.1、§8.2。参考实现：`panel/dd/`（同一套生成链路，2026-11-15 已合并并经真实 Key 试用）。

## Global Constraints

- **Python 与测试命令**
  - 只用 `.venv/Scripts/python.exe`。全量：`.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`。
  - 前端在 `frontend` 目录跑 `npx vitest run`、`npm run build`。`BriefingPage` 计时用例偶发失败，单独重跑通过即可。
- **时间、网络与锁**
  - 时间一律用 `panel/clock.py`。外部数据只经 `panel/data/` 的适配函数 + `fetch_frame`，每次网络调用有超时。
  - 网络请求、向量计算、模型调用都**不在 `ctx.lock` 内**。写库前核对工作空间；切换时抛 `WorkspaceChanged`，结果丢弃。
- **模型调用**
  - 只用 `deepseek-flash`；测试一律用假模型（monkeypatch `panel.llm.service.call`）。
  - 场景名只有 `industry_part`、`industry_review`、`industry_summary`，**都不以 `briefing` 开头**。
  - 部分调用的提示里，JSON 示例的 id 写成具体编号（如 `"1-1"`），并写明"id 只写编号"；解析时用 `(?<![\d-])\d-\d(?![\d-])` 从 id 里取编号（真实模型会写成"检查点 1-1"，见 Q161）。
- **防幻觉**
  - 模型输出走 `clean.clean_text`（`facts.fill` → `drop_clauses_citing_missing` → `guard.verify` → `strip_unverified`）。
  - 结构化数字作为带 `fields` 的 `guard.Source`；**单位写在数值里**（`"近1个月涨跌幅": "3.21%"`、`"成交额": "512.3亿元"`），不写在字段名里（Q160）。
  - "建议去找的资料"只来自设计附录 A 的固定文字。
- **日志**：不写 API Key、提示词、资料原文、模型输出（`panel/logsafe.py`）。
- **界面**：简体中文；状态标签两色：有依据 `blue`，资料不足 `gold`，**不用红绿**；数据块显示"更新于"。
- **改动范围**：不改迁移 001–013；不加依赖；只动各 Task Files 列出的文件。
- **提交**：每个 Task 单独提交，说明结尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；不推送，不合并 master。

## Review Focus

1. **资料库里没有该行业的资料**：除 4-3 外全部"资料不足"，原因"资料库中暂无该行业资料"，不调用模型写这些要点；摘要写固定文字；报告照常保存。→ Task 5 `test_no_library_items_marks_points_missing`、Task 6 `test_no_grounded_summary_without_model_call`。
2. **股票对应不上同花顺行业**：研报没有行业、公司资料的行业也对不上时，`resolve` 返回 `industry=None` 和候选列表；生成接口返回 409"请先选择所属行业"。用户手选后记住，自动对应不覆盖。→ Task 4 `test_stock_unmatched_returns_none`、`test_user_choice_not_overwritten`；Task 8 `test_generate_stock_without_industry_409`。
3. **行情取数全部失败（断网）**：4-3 不能"有依据"，原因"数据暂时取不到：<数据名>"；其余要点照常。→ Task 3 `test_failed_market_fetch_reports_error_names`、Task 6 `test_fetch_error_blocks_grounded_status`。
4. **基金前十大里多数股票对不上行业**：对不上的归"未识别"单独列出；一个行业都识别不出时整份报告 error，原因"前十大持仓都没有对应到同花顺行业"。→ Task 4 `test_fund_industries_groups_and_unmatched`、Task 7 `test_fund_without_industries_fails`。
5. **行业名带"/"或空格**：接口用查询参数传行业名，不放路径里。→ Task 8 `test_industry_name_with_slash`。

## 本计划替用户做的决定（执行时写进 `phase3-decisions.md`，接 Q163）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q163 | 新包 `panel/industry_research/` 照抄 `panel/dd/` 的生成链路，不把尽调的 `generate.py` 抽成通用框架 | 尽调刚上线，改它有回归风险；两者状态、清单、分节不同 | 两处有相似代码，以后改防幻觉链要改两处（共用部分已在 `briefing/clean.py`、`ai/facts.py`） |
| Q164 | 报告版本表 `industry_reports`：`target_kind` ∈ `industry|stock|fund`，`target` 为行业名或标的 id 的文字；每次生成一行 | 与 `dd_reports` 一致 | 无 |
| Q165 | 股票→行业对应表按 6 位股票代码存（基金持仓里的股票不一定在标的表里）；`origin` ∈ `report|profile|user` | 设计 I6 | 无 |
| Q166 | 行情来源三条：板块表现（指数近 1 月 / 3 月 / 1 年涨跌幅、近 1 年最大回撤）、当日行情（行业板块表一行）、研报热度（近 30 天篇数、机构数）；都只挂在 4-3 | 设计 §4.1；其他要点靠研报 | 无 |
| Q167 | 每个要点检索资料库前 3 段；部分调用输入 14000 / 输出 2500；摘要 8000 / 800；复核 16000 / 1000。预估：行业 / 股票 4×16500+8800+17000=**91800**，基金 3×16500+8800+17000=**75300** | 与尽调同量级 | 资料很多时裁掉一些段落 |
| Q168 | 股票行业对应：研报取 `fetch_research`（已有）第一条非空"行业"；公司资料取 `fetch_profile` 的 `industry`；都用 `industry.service.best_matches` 在同花顺列表里找，多个结果取第一个（按名称排序） | 设计 U4 | 极少数行业对错，用户可改选 |
| Q169 | 基金重仓行业并发对应持仓股票，最多 4 个线程，每只股票 30 秒超时；超时的归"未识别" | 研报接口约 26 秒一只 | 第一次生成基金报告较慢（之后走记住的对应） |
| Q170 | 归档 kind `industry`（"行业研究"），ref `<target_kind>:<target>:<报告id>`；只读，不支持恢复 | 与尽调 Q139 一致 | 无 |
| Q171 | 行业页"把最近 5 篇研报加入资料库"在前端逐篇调用现有 `POST /api/library/research`，跳过已入库的（按 `source_url` 比对资料库列表） | 不加新接口 | 逐篇入库稍慢 |

---

### Task 1: 迁移 014、报告与行业对应存储、框架、模板、归档类别

**Files:**
- Create: `backend/panel/migrations/014_industry_research.sql`、`backend/panel/industry_research/__init__.py`、`framework.py`、`repo.py`、`template.py`
- Modify: `backend/panel/briefing/archive.py`（`KINDS` 加 `"industry": "行业研究"`）、`pyproject.toml`（包列表加 `panel.industry_research`）、`backend/tests/test_db.py`、`backend/tests/test_workspaces.py`（迁移数 13 → 14）、`backend/tests/test_archive_service.py`（KINDS 断言，如有）
- Test: `backend/tests/test_industry_research_repo.py`、`backend/tests/test_industry_research_framework.py`

**Interfaces:**
- `014_industry_research.sql`：
  - `industry_reports(id INTEGER PRIMARY KEY, target_kind TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, template_json TEXT NOT NULL, sources_json TEXT NOT NULL, content_json TEXT NOT NULL, error TEXT)`，索引 `(target_kind, target)`。
  - `stock_industries(code TEXT PRIMARY KEY, industry TEXT NOT NULL, origin TEXT NOT NULL, source_name TEXT, updated_at TEXT NOT NULL)`。
- `framework.py`：
  - `STATUSES = ("grounded", "missing")`；`STATUS_LABELS = {"grounded": "有依据", "missing": "资料不足"}`
  - `PARTS = [("1","产业链"),("2","供需"),("3","竞争格局"),("4","景气度")]`
  - `@dataclass(frozen=True) Point(id: str, part: str, title: str, question: str, materials: str, query: str, scope: str)`；`scope` ∈ `industry|company|market`（1-4 为 `company`，4-3 为 `market`，其余 `industry`）。
  - `POINTS: list[Point]`：附录 A 的 11 条，`title` / `question` / `materials` 与附录 A **逐字一致**（4-3 的 materials 为 `"无（程序数据取不到时稍后重试）"`）；`query` 由实现者写一句中文检索语句（非空）。
  - `points_for(kind: str) -> list[Point]`：`industry` 不含 1-4；`stock` 含全部 11 条。
  - `fund_points(section: int) -> list[Point]`：4 条，id `f"{section}-1"`…`f"{section}-4"`，title 依次 `产业链`、`供需`、`竞争格局`、`景气度`；question 为对应要点 question 的合并（用"；"连接）；materials 为对应要点 materials 的并集（去重，"、"连接，不含 4-3 的那句）；第 4 条 `scope="market"`。
  - `point(pid: str) -> Point`（只查 `POINTS`）。
- `repo.py`：`insert_report(conn, target_kind, target, record) -> int`、`save_report(conn, rid, record)`、`get_report(conn, rid) -> dict | None`、`list_reports(conn, target_kind, target) -> list[dict]`（`id, status, created_at, error`，新的在前）、`latest_running(conn, target_kind, target) -> dict | None`；`record` 结构同 `dd.repo`。
  - `get_stock_industry(conn, code) -> dict | None`；`set_stock_industry(conn, code, industry, origin, source_name=None) -> None`：`origin != "user"` 且已有 `user` 记录时不覆盖；`stocks_for_industry(conn, industry) -> list[dict]`：返回标的表里代码对应到该行业的股票 `{instrument_id, code, name}`。
- `template.py`：`TEMPLATE_ID = "industry.default"`、`TEMPLATE_KIND = "industry"`、`TEMPLATE_NAME = "行业研究"`、`DEFAULT_PARAMS = {"writing": "", "tone": "", "max_chars": 150, "include_market": True, "include_report_heat": True}`、`get_template(conn) -> dict`（照 `dd/template.py`：首次读写入 `templates` 表，非法值回落默认）。

- [ ] **Step 1: 写失败测试**：`test_migration_014_tables`、`test_report_versions_newest_first`、`test_user_choice_not_overwritten_by_auto`、`test_stocks_for_industry_lists_instruments`、`test_framework_points_match_appendix_a`（断言 `point("4-2").question` 以"量价齐升 / 以价换量 / 量价齐跌"开头；`[p.id for p in points_for("industry")]` 不含 `"1-4"`；`point("1-4").scope == "company"`、`point("4-3").scope == "market"`）、`test_fund_points_merge_materials`（`fund_points(2)[0].id == "2-1"`，materials 含"产业链结构图"和"各环节代表公司毛利率对比"）、`test_template_defaults`；迁移数断言改 14。
- [ ] **Step 2: 运行确认失败**。
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(industry): migration 014, report versions, stock-industry map, framework`。

### Task 2: 行业服务开放研报整表与行业名单

**Files:**
- Modify: `backend/panel/industry/service.py`
- Test: `backend/tests/test_industry_service.py`（新建）

**Interfaces:**
- Produces：`recent_reports(settings) -> list[dict]`（`_all_reports(settings)["rows"]` 的公开包装，失败抛 `DataUnavailable`）；`industry_names(ctx) -> list[str]`（`list_block(ctx)` 成功时返回 `name` 列，失败抛 `DataUnavailable("同花顺行业板块", 原因)`）；`board_row(ctx, name) -> dict | None`（`list_block` 里该行业那一行，按 `best_matches` 找）。不改现有函数行为。

- [ ] **Step 1: 写失败测试**：`test_recent_reports_reuses_cache`、`test_industry_names_raises_when_list_fails`、`test_board_row_matches_name`。
- [ ] **Step 2–4: 确认失败 → 实现 → 通过（含全量）。**
- [ ] **Step 5: 提交** `feat(industry): expose report table, industry names and board row`。

### Task 3: 行业行情来源

**Files:**
- Create: `backend/panel/industry_research/market.py`
- Test: `backend/tests/test_industry_research_market.py`

**Interfaces:**
- `market_sources(ctx, name: str, params: dict, *, today: date) -> tuple[list[guard.Source], list[str]]`：返回（来源列表，取数失败的数据名列表）。来源 `kind="data"`，`id=0`（编号由 `sources.gather` 统一分配）：
  1. "板块表现"（`include_market`）：`fields` = `近1个月涨跌幅`、`近3个月涨跌幅`、`近1年涨跌幅`、`近1年最大回撤`，值带 `%`，保留 2 位；指数用 `industry_sources.fetch_industry_index(name, today-365天, today)`；数据不足的项不写。
  2. "当日行情"（`include_market`）：来自 `industry.service.board_row`：`涨跌幅`（%）、`成交额`（亿元）、`净流入`（亿元）、`上涨家数`、`下跌家数`、`领涨股`（名称加涨跌幅，如"中芯国际 +5.20%"）。
  3. "研报热度"（`include_report_heat`）：近 30 天该行业研报 `研报篇数`、`发布机构数`（用 `recent_reports` + `best_matches` 筛该行业）。
  - 每项失败只记一个数据名（`板块表现` / `当日行情` / `研报热度`），不影响其他项。全部在锁外。

- [ ] **Step 1: 写失败测试**（monkeypatch 适配函数）：`test_market_sources_fields_carry_units`（断言 `"近1个月涨跌幅"` 的值以 `%` 结尾、`"成交额"` 以 `亿元` 结尾，字段名不含 `(`）、`test_failed_market_fetch_reports_error_names`（三项都抛异常 → 来源为空，错误名列表三项）、`test_switches_skip_sources`（两个开关关掉 → 不调用对应适配函数）。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): market data sources for industry research`。

### Task 4: 股票所属行业与基金重仓行业

**Files:**
- Create: `backend/panel/industry_research/resolve.py`
- Test: `backend/tests/test_industry_research_resolve.py`

**Interfaces:**
- `stock_industry(ctx, code: str, *, names: list[str]) -> dict`：返回 `{"industry": str | None, "origin": "report"|"profile"|"user"|None, "source_name": str | None, "candidates": list[str]}`。顺序：已记住（任何 origin）→ `akshare_stock.fetch_research(code)` 第一条非空 `industry` 用 `best_matches` 对 → `fetch_profile(code)` 的 `industry` 再对 → 都不行 `industry=None`、`candidates=names`。对上的结果用 `set_stock_industry` 记住（锁内写、写前核对工作空间；网络在锁外）。单个取数失败不抛，继续下一步。
- `choose(ctx, code: str, industry: str, *, names: list[str]) -> dict`：`industry` 不在 `names` 里抛 `ValueError("没有这个同花顺行业")`；否则以 `origin="user"` 记住。
- `fund_industries(ctx, fund_code: str, *, names: list[str], today: date) -> dict`：`akshare_fund.fetch_holdings(fund_code, today)` 取前十大（失败抛 `DataUnavailable`）；逐只 `stock_industry`（线程池 4，单只 30 秒超时，超时归未识别）；返回 `{"as_of": 季度, "industries": [{"name", "weight_pct", "stocks": [{"code","name","weight_pct"}]}]（按权重降序，最多 3 个）, "unmatched": [{"code","name","weight_pct"}]}`；权重保留 2 位。

- [ ] **Step 1: 写失败测试**（monkeypatch 适配函数，不联网）：`test_stock_matched_from_report_industry`、`test_stock_falls_back_to_profile`、`test_stock_unmatched_returns_none`、`test_user_choice_not_overwritten`（先 `choose`，再 `stock_industry` 不调用适配函数且 origin 仍是 user）、`test_choose_rejects_unknown_name`、`test_fund_industries_groups_and_unmatched`（5 只股票对到 4 个行业 + 1 只未识别 → 只返回权重前 3、未识别单列、权重求和正确）、`test_fund_stock_timeout_counts_as_unmatched`。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): resolve stock industry and fund heavy industries`。

### Task 5: 按要点备好来源

**Files:**
- Create: `backend/panel/industry_research/sources.py`
- Test: `backend/tests/test_industry_research_sources.py`

**Interfaces:**
- `@dataclass Gathered(subject: dict, sources: list[guard.Source], by_point: dict[str, list[int]], errors: dict[str, list[str]], notes: dict[str, str], sections: list[dict], summary_sources: list[int], library_refs: dict[int, dict], library_error: str | None)`
  - `subject`：`{"kind", "target", "name", "industry"?, "code"?}`；`sections`：基金时每节 `{"index": 1.., "industry": 名称, "weight_pct": ...}`，其他为空。
- `gather(ctx, kind: str, target: str, params: dict, *, today: date, resolved: dict | None = None) -> Gathered`
  - `industry`：`target` 是同花顺行业名；要点 `points_for("industry")`。
  - `stock`：`target` 是标的 id；`resolved` 是 `stock_industry` 的结果（必须有 industry，否则 `ValueError("请先选择所属行业")`）；要点 `points_for("stock")`；1-4 另加一条"公司资料"来源（`fetch_profile` 的公司名称、所属行业、主营业务，`kind="data"`，主营业务放 `text` 不放 `fields`），并检索 `instrument_id` 的资料。
  - `fund`：`resolved` 是 `fund_industries` 的结果（`industries` 为空时 `ValueError("前十大持仓都没有对应到同花顺行业")`）；每个行业 i 一节 `fund_points(i)`；另加一条"行业权重"来源（`fields`：`<行业>合计占比` 值带 `%`），编号放进 `summary_sources`。
  - `scope="market"` 的要点只挂 `market.market_sources` 的来源，取数失败名写进 `errors[pid]`；其他要点挂资料库检索结果：`search.search_ctx(ctx, point.query, limit=3, industry=<行业名>, exclude_dd_roles=["nav", "custody"])`（`company` 再加一次 `instrument_id=` 检索并合并去重）。检索异常 → `library_error = "资料库检索不可用"`，不再检索。某要点检索为空 → `notes[pid] = "资料库中暂无该行业资料"`。
  - 来源编号从 1 连续分配，`fields` 经 `dd.sources.units_into_values`；`library_refs` 结构同尽调。

- [ ] **Step 1: 写失败测试**（monkeypatch `market.market_sources`、`search.search_ctx`、`fetch_profile`）：`test_industry_points_get_library_hits_by_industry`（断言传给检索的 `industry=` 是行业名）、`test_no_library_items_marks_points_missing`（检索全空 → 除 4-3 外 `by_point` 为空且 notes 为固定文字）、`test_stock_company_point_searches_instrument`、`test_fund_sections_and_weight_source`、`test_stock_without_industry_raises`、`test_library_failure_is_recorded_not_raised`、`test_sources_numbered_from_one`。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): gather sources per point`。

### Task 6: 报告生成

**Files:**
- Create: `backend/panel/industry_research/generate.py`
- Test: `backend/tests/test_industry_research_generate.py`

**Interfaces:**
- 常量：`PART_BUDGET = 14000`、`PART_MAX_TOKENS = 2500`、`SUMMARY_BUDGET = 8000`、`SUMMARY_MAX_TOKENS = 800`、`ESTIMATE = {"industry": 91800, "stock": 91800, "fund": 75300}`、`NO_GROUNDED_SUMMARY = "资料库中该行业的资料不足，本报告主要列出建议去找的资料。"`、`PART_FAILED = "本部分生成失败，可重新生成"`、`NO_RESULT = "模型未给出有效结论"`、`NO_CITATION = "没有可核对的出处"`、`FETCH_ERROR = "数据暂时取不到："`、`SUMMARY_TITLES = {"industry": "摘要", "stock": "对这家公司意味着什么", "fund": "这只基金的行业押注"}`。
- `run(ctx, gathered, template: dict, *, model=None, expected_ws=None, on_progress=None) -> dict`，返回：
  - `{"summary": {"title", "text", "checks"} | None, "summary_error", "parts": [{"key", "title", "error", "points": [...]}], "checklists": {"materials": [{"point", "text", "note"}]}, "consistency_done", "library_error", "library_refs", "verification", "usage"}`
  - 每个 point：`{"id", "title", "status", "text", "checks", "sources", "missing", "reason", "consistency"}`。
  - 分部分：`industry` / `stock` 按 `PARTS` 四次；`fund` 每节一次，节标题为行业名（加权重，如"电子（合计占比 23.45%）"）。没有来源的要点不送模型，直接 `missing`，`reason` 取 `notes`。
  - 纠偏照 `dd/generate.py`：非法状态 / 缺失 → `missing` + `NO_RESULT`；`grounded` 无本要点有效出处 → `missing` + `NO_CITATION`，文字不保留；有取数错误 → 不能 `grounded`，reason `FETCH_ERROR + "、".join(errors)`。
  - 复核：`consistency.review_highlights(..., scene="industry_review")`；摘要：只用复核未标"不一致"的 grounded 结论，`fund` 时另附 `summary_sources` 的来源；没有可用结论时不调用，写 `NO_GROUNDED_SUMMARY`；提示按 `kind` 写明要写的是 `SUMMARY_TITLES[kind]`，且不给买卖建议、不引入新数字和新来源。
  - 清单：每个 `missing` 要点一条，`text` = 固定 materials（4-3 除外），`note` = `missing or reason`。
  - quota / auth / balance（`FATAL_KINDS`）错误后剩余部分按 `PART_FAILED` + 该错误处理；部分调用两次失败该部分全部 `missing` + `PART_FAILED`。

- [ ] **Step 1: 写失败测试**（假模型照 `test_dd_generate.py` 的 `FakeModel` 写法）：`test_four_part_calls_and_one_summary`、`test_point_without_sources_skips_model`、`test_grounded_without_valid_citation_becomes_missing`、`test_fetch_error_blocks_grounded_status`、`test_prefixed_point_ids_are_accepted`（返回 `"检查点 1-1"` 照样识别）、`test_part_failure_marks_all_part_points`、`test_fatal_error_stops_remaining_parts`、`test_no_grounded_summary_without_model_call`、`test_summary_skips_review_flagged_conclusions`、`test_fund_sections_titled_by_industry`、`test_summary_title_by_kind`、`test_materials_use_appendix_text_only`、`test_review_uses_industry_review_scene`。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): generate industry research reports`。

### Task 7: 后台生成、额度估算、文字版与归档

**Files:**
- Create: `backend/panel/industry_research/service.py`、`render.py`
- Modify: `backend/tests/conftest.py`（测试结束时 `service.join_all()`，照尽调）
- Test: `backend/tests/test_industry_research_service.py`、`backend/tests/test_industry_research_render.py`

**Interfaces:**
- `service.py`（照 `dd/service.py`）：`Unavailable`、`NeedsConfirm`；`estimate(ctx, kind, target) -> dict`（`{"used","cap","estimate","needs_confirm"}`）；`status(ctx, kind, target) -> dict`（`{"state": idle|running|done|error, "report_id", "progress", "error"}`；占位行 running 但没有活动线程时显示 `"上次生成被中断"`）；`generate_in_background(ctx, kind, target, *, confirmed: bool) -> int | None`：
  - 没有 Key 或外部大模型关闭 → `Unavailable`；同一 `(kind,target)` 已在生成 → `None`；超额一半未确认 → `NeedsConfirm`。
  - 后台线程：`stock` 先 `resolve.stock_industry`（无行业 → 报告 error "请先选择所属行业"），`fund` 先 `resolve.fund_industries`；然后 `sources.gather` → `generate.run` → 锁内核对工作空间后保存、归档（kind `industry`，标题 `"{名称} 行业研究"`，ref 按 Q170）。
  - `join_all(timeout=10.0) -> int`。
- `render.py`：`report_text(subject: dict, record: dict) -> tuple[str, list[dict]]`：标题、摘要（带小标题 `SUMMARY_TITLES[kind]`）、各部分各要点（`【有依据】` / `【资料不足】` + 结论或原因；复核未通过的结论后加"（复核未通过）"）、末尾"建议去找的资料"清单；出处列表格式同 `dd/render.py`。

- [ ] **Step 1: 写失败测试**：`test_generate_saves_version_and_archive`、`test_second_generate_while_running_returns_none`、`test_needs_confirm_over_half_cap`、`test_unavailable_without_key`、`test_stock_without_industry_fails_report`、`test_fund_without_industries_fails`、`test_workspace_switch_discards_report`、`test_stale_running_shows_interrupted`、`test_report_text_sections_and_checklist`。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): background generation, estimate, render and archive`。

### Task 8: 行业研究接口

**Files:**
- Create: `backend/panel/api/industry_research.py`
- Modify: `backend/panel/main.py`（挂路由）、`desktop/launcher.py`（smoke 探测 `GET /api/industry-research/industry-stocks?industry=测试` 返回 200）、`desktop/tests/test_launcher.py`
- Test: `backend/tests/test_api_industry_research.py`

**Interfaces**（全部要 `X-Panel-Token`；错误用 `ApiError`；`kind` ∈ `industry|stock|fund`，非法 422；`stock` / `fund` 的 `target` 必须是对应类型的标的 id，否则 422）：
- `GET /api/industry-research/detail?kind=&target=` → `{"subject", "reports", "status", "library": {"items", "ready"}}`；`library` 只对 `industry` / `stock` 计数：`library_items` 里 `industry=<行业名>` 且 `dd_role IS NULL` 的条目数 `items`，其中 `status='indexed'` 的数量 `ready`（股票用已记住的行业；没有时为 null）。
- `GET /api/industry-research/estimate?kind=&target=`
- `POST /api/industry-research/generate` body `{kind, target, confirmed}` → `{"report_id"}`；`Unavailable` → 409 原因；`NeedsConfirm` → 409 + estimate；已在生成 → 409"正在生成中"；`stock` 且尚未对应行业 → 409"请先选择所属行业"（用已记住的对应判断，不联网）。
- `GET /api/industry-research/status?kind=&target=`
- `GET /api/industry-research/reports/{rid}` → 整条记录；404"行业研究报告不存在"。
- `POST /api/industry-research/reports/{rid}/export` body 同尽调导出；用 `library.export.check_dest` / `render` / `write_file`；未完成的报告 409。
- `GET /api/industry-research/stock-industry?instrument_id=` → `resolve.stock_industry` 结果 + `names`；`PUT /api/industry-research/stock-industry` body `{instrument_id, industry}` → `resolve.choose`，未知行业 422。
- `GET /api/industry-research/fund-industries?instrument_id=` → `resolve.fund_industries` 结果；持仓取不到 → 数据块错误体（200，`status: "error"`），不报 500。
- `GET /api/industry-research/industry-stocks?industry=` → `repo.stocks_for_industry`。

- [ ] **Step 1: 写失败测试**：`test_requires_token`（全部路由）、`test_bad_kind_422`、`test_detail_counts_library_items_for_industry`、`test_generate_needs_confirm_409`、`test_generate_stock_without_industry_409`、`test_generate_running_409`、`test_stock_industry_put_and_get`、`test_industry_name_with_slash`（`detail?kind=industry&target=电子/半导体` 原样回显）、`test_export_report_docx`、`test_fund_industries_error_block`。
- [ ] **Step 2–4（含 `desktop/tests`）。**
- [ ] **Step 5: 提交** `feat(industry): industry research API`。

### Task 9: 前端行业研究报告组件与行业页"AI 分析"

**Files:**
- Create: `frontend/src/industry/ResearchReport.tsx`、`frontend/src/industry/IndustryResearchCard.tsx`、`frontend/src/industry/ResearchReport.test.tsx`
- Modify: `frontend/src/api/types.ts`、`frontend/src/industry/IndustryDetail.tsx`（详情下方放 `IndustryResearchCard`）、`frontend/src/industry/IndustryPage.test.tsx`

**Interfaces:**
- `ResearchReport({kind, target, title})`：状态轮询（running 时每 2 秒查 `status`，完成后刷新）；"生成 / 重新生成"（先查 estimate，`needs_confirm` 时 `Modal.confirm` 显示已用 / 预估 / 上限）；版本下拉；导出 Word / PDF（同尽调的保存对话框写法）；报告：摘要卡片（标题用 `summary.title`），四部分（或基金各节）`Collapse`，每个要点一行：状态 `Tag`（有依据 `blue`、资料不足 `gold`）＋结论＋出处编号可点开；资料不足的要点下列 reason / missing；复核未通过的结论折叠在"复核未通过"里；末尾"建议去找的资料"列表；用量与核对统计一行。生成按钮防重复点击。
- `IndustryResearchCard({name})`：资料情况（`detail.library` 的 items / ready）；按钮"把最近 5 篇研报加入资料库"（从行业详情已拿到的研报列表里取有 `pdf_url` 的最新 5 篇，跳过资料库里 `source_url` 已有的，逐篇 `POST /api/library/research`，完成后提示加入了几篇、跳过几篇）；`ResearchReport kind="industry" target={name}`；"持仓 / 关注中属于该行业的股票"（`industry-stocks`），点击调用 Shell 的 `openIndustryResearch(instrument)`（Task 10 提供；本 Task 先通过 props 传入回调）。

- [ ] **Step 1: 写失败测试**：`renders points with neutral status tags`（断言没有 `red` / `green` 色 Tag）、`confirms before generating over half cap`、`polls while running then shows report`、`shows materials checklist`、`adds latest five reports skipping saved ones`。
- [ ] **Step 2–4（`npx vitest run`、`npm run build`）。**
- [ ] **Step 5: 提交** `feat(industry): research report view and industry page AI card`。

### Task 10: 前端档案页入口、标的行业研究页、归档区

**Files:**
- Create: `frontend/src/industry/InstrumentResearchPage.tsx`、`frontend/src/industry/InstrumentResearchPage.test.tsx`
- Modify: `frontend/src/archive/ArchiveHeader.tsx`（股票 / 基金显示"行业研究"按钮）、`frontend/src/archive/ArchivePage.tsx`、`frontend/src/shell/Shell.tsx`、`frontend/src/shell/modules.ts`（不加左侧图标，只加页面路由）、`frontend/src/briefing/ArchiveArea.tsx`（归档区 `industry` 条目显示"行业研究"并可打开）、相关测试

**Interfaces:**
- Shell 提供 `openIndustryResearch(instrument)`；切换工作空间时清空当前行业研究标的（照 `ddSubject`）。
- `InstrumentResearchPage({instrument})`：
  - 股票：查 `stock-industry`（加载中显示"正在确定所属行业"），显示"所属行业：X（来源：研报 / 公司资料 / 手选）"和"改选"（`Select` 列出 `names`，保存调用 PUT）；没有对应时只显示选择框和提示；有行业时下方 `ResearchReport kind="stock" target={id}`。
  - 基金：查 `fund-industries`，表格列出重仓行业（行业、合计权重、包含的股票）和未识别股票；错误块显示原因和"更新于"；下方 `ResearchReport kind="fund" target={id}`。

- [ ] **Step 1: 写失败测试**：`stock shows matched industry and can change it`、`stock without industry shows picker only`、`fund shows heavy industries table`、`archive header opens industry research`、`archive area lists industry items`。
- [ ] **Step 2–4。**
- [ ] **Step 5: 提交** `feat(industry): instrument industry research page and entries`。

### Task 11: 打包冒烟与收尾

- [ ] 全量后端、前端测试与构建通过。
- [ ] `packaging/build.ps1` 打包；直接运行 `dist/ResearchPanel/ResearchPanel.exe --smoke` 得到 `SMOKE OK`（`smoke_test.ps1` 在 Agent 环境会挂起，见 PROGRESS §6）。
- [ ] 把 Q163–Q171 及执行中新增的决定写进 `phase3-decisions.md`；更新 `PROGRESS.md`（§0、§2 表、§4）。
- [ ] 提交 `docs: progress after phase 5b part 2 (industry research)`。
