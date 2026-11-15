# 第 5b 阶段（一）：基金尽调报告 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出基金尽调：公募基金和私募管理人 / 产品作为尽调对象，按固定的五部分 16 个检查点生成带出处的尽调报告（摘要在前，末尾两张由程序汇总的清单），保留历史版本、进归档区、可导出 Word / PDF。

**Architecture:** 新增后端包 `panel/dd/`。每个文件只管一件事：
- `framework.py`：框架定义。
- `repo.py`：存储。
- `nav_table.py`：私募净值表和托管估值表。
- `public.py`：公募取数与计算。
- `sources.py`：按检查点备好来源，含资料库检索。
- `template.py`：内置模板。
- `generate.py`：分五部分调用模型、核对、纠偏、复核、摘要、清单。
- `render.py`：整份文字版。
- `service.py`：后台生成、额度估算、保存、归档。

接口放在 `api/dd.py`。新表与资料库关联列都在迁移 `013_dd.sql`。生成链路照搬午报 / 复盘的写法（`briefing/report_service.py`、`briefing/ai_parts.py`、`briefing/clean.py`）。前端新增左侧"尽调"模块，基金档案页加"尽调"按钮。

**Tech Stack:** Python 3.12 + FastAPI + SQLite；Excel 用已打包的 `openpyxl`（资料库已在用），不加依赖；React + antd + TanStack Query（已有）。

**Spec:** `docs/superpowers/specs/2026-11-15-phase5b-fund-dd-design.md`（下称"设计"，用户 2026-11-15 定稿）。上位文档：
- `2026-11-10-dd-industry-design.md` §3；
- `2026-10-29-research-panel-design.md` §8.1、§8.2。

## Global Constraints

- **Python 与测试命令**
  - 只用 `.venv/Scripts/python.exe`。
  - 全量测试：`.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`。要在沙箱外跑；`test_industry_*` 只在沙箱内失败。
  - 前端在 `frontend` 目录跑 `npx vitest run`、`npm run build`。`BriefingPage` 首个用例和 `SettingsRemount` 偶发失败，单独重跑通过即可。
- **时间、网络与锁**
  - 时间一律用 `panel/clock.py`。
  - 外部数据只经 `panel/data/` 的适配函数，并走 `archive.service.refresh_block`（自带超时与缓存）。
  - 网络请求、向量计算、模型调用都**不在 `ctx.lock` 内**。
  - 写库前核对工作空间（`guarded_put` / `_finish` 模式）；切换工作空间时抛出 `WorkspaceChanged`，结果丢弃。
- **模型调用**
  - 只用 `deepseek-flash`；测试一律用假模型。
  - 场景名只有 `dd_part`、`dd_summary`、`dd_review` 三个，**都不以 `briefing` 开头**。
- **防幻觉**
  - 模型输出走现有清洗链（`facts.fill` → `drop_clauses_citing_missing` → `guard.verify` → `strip_unverified`，入口 `clean.clean_text`）。
  - 结构化数字作为带 `fields` 的 `guard.Source`，让模型用〔F编号〕引用。
- **清单文字**
  - 访谈问题与"建议补充的材料"**只来自设计附录 A 的固定文字**，模型不得生成。
- **日志**
  - 不写 API Key、提示词、资料原文、模型输出、净值数据（`panel/logsafe.py`）。
- **界面**
  - 界面文字简体中文。
  - 状态标签三种中性颜色：有依据 `blue`，待补充 `gold`，需要访谈 `purple`。**不用红绿**，红涨绿跌照旧。
- **改动范围**
  - 不改迁移 001–012，新表只在 `013_dd.sql`。
  - 不加依赖；只动各 Task Files 列出的文件。
- **提交与进度**
  - 每个 Task 单独提交，说明结尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
  - 完成后更新 `PROGRESS.md`。
  - 不推送，不合并 master。

## Review Focus

1. **名下没有产品的管理人；净值表读不出的产品。** 业绩类检查点标"待补充"并写明原因（"名下暂无产品，请先添加产品" / "净值表未能识别，请在尽调页选择列"）；报告照常保存，其他检查点不受影响。
   → Task 5 `test_manager_without_products_marks_performance_missing`、`test_unreadable_nav_marks_performance_missing`。
2. **模型返回的检查点不规范**：多出不属于本部分的编号、重复编号、漏掉编号、状态写成"有依据。"之类的非法值。多出的忽略，重复的取第一条，漏掉的和非法状态都按"待补充"处理，原因"模型未给出有效结论"。
   → Task 6 `test_part_result_with_bad_ids_and_status_is_normalised`。
3. **生成中途切换工作空间**：报告不写进新工作空间，也不进新工作空间的归档区；切回来后那条占位记录显示"上次生成被中断"。
   → Task 7 `test_workspace_switch_discards_dd_report`。
4. **真实净值表的样子**：标题行不在第一行（上面有合并的标题、空行）；日期是 Excel 日期、`2024/1/2`、`20240102` 或 Excel 序列数 `45293`；中间夹空行和"合计"行。都能识别出日期和单位净值两列，跳过读不出的行。
   → Task 3 `test_detects_columns_below_title_rows`、`test_parses_mixed_date_formats`。
5. **公募取数全部失败（断网）**：报告照常生成；依赖这些数据的检查点全部"待补充"，原因写"数据暂时取不到：<数据名>"；不报 500。
   → Task 4 `test_failed_dataset_reports_error_name`、Task 6 `test_fetch_error_blocks_grounded_status`。

## 本计划替用户做的决定（执行时写进 `phase3-decisions.md`，接 Q128；文件名沿用）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q128 | 公募规模历史不接新接口，用 `snapshots` 表里该基金历次 `overview` 的"净资产规模"（文字里带截止日期，按截止日期去重）。这与 Q66 是同一来源。少于三段时"按规模分段超额"不出数，检查点 2-3 按"待补充"处理 | 不加未验证的接口；akshare 1.20.2 没有确认可用的单只基金规模历史 | 没持有过的基金这一项基本都是"待补充" |
| Q129 | 风格回归沿用 Q69 的 4 只指数：`sh000300`、`sh000852`、`sz399370`、`sz399371`。`archive/datasets.py` 的 market 下新增数据集 `style_index`，代码就是完整的新浪指数代码 | 复用缓存、超时与重试；现有 `index_kline` 只支持上交所 `sh` 前缀 | 无 |
| Q130 | 每生成一次就是 `dd_reports` 里新的一行，"版本"就是这些行，不另建版本表 | 设计 §8 只要求"尽调对象、报告版本"两张表 | 无 |
| Q131 | 资料与尽调对象的关联：`library_items` 新增两列 `dd_subject_id`、`dd_role`（`nav` / `custody` / 空） | 设计 §8 要求能按对象筛选和检索；加列比关联表简单 | 一份资料只能归一个尽调对象 |
| Q132 | 检索范围：公募按 `instrument_id`；私募产品按本产品和所属管理人；私募管理人按自己和名下所有产品 | U8 | 无 |
| Q133 | 预算：每部分输入 14000、输出 2500；摘要输入 8000、输出 800；复核沿用 16000 / 1000；每个检查点取资料库前 3 段。额度预估值 = 5×(14000+2500) + (8000+800) + (16000+1000) = **108300** | 一部分最多 4 个检查点，放得下；与晨报同量级 | 资料很多时会被裁掉一些段落 |
| Q134 | 没有 Key 或外部大模型已关闭时，不开始生成，接口返回 409 和原因。生成途中遇到 quota / auth / balance 错误时，剩下的部分按"本部分生成失败"处理，原因写该错误 | 全是"待补充"的报告没有意义；中途失败要保住已生成的部分 | 没有 Key 时看不到程序算出的数据表（档案页里有） |
| Q135 | 一个"有依据"的检查点都没有时，不调用摘要，摘要写固定文字"公开资料不足，本报告主要列出待补充材料和访谈问题。" | 没有可总结的已核实结论，避免模型硬写 | 无 |
| Q136 | 净值表 v1 只支持 `.xlsx` 和 `.csv`。一只产品有多份净值表时用最近加入的那份；用户手选的列存在对象上，按资料编号区分 | `.xls` 需要另外的库，资料库也不支持 | 老格式要先另存为 xlsx |
| Q137 | 托管估值表与管理人净值逐日核对：两边四舍五入到 4 位小数后，差的绝对值 ≥ 0.0002 记为"不一致" | 净值通常 4 位小数，排除最后一位的舍入差 | 个别产品净值只到 3 位小数时偏严 |
| Q138 | 删除尽调对象：名下还有产品的管理人拒绝删除（409）。其他对象删除时一并删掉它的报告行；归档区里的副本保留；资料库条目只解除关联，不删除 | 设计 §5.3；不删原始资料 | 删除后在尽调页看不到旧版本，只能去归档区看 |
| Q139 | 归档用 `library_archive`，kind 为 `dd`，ref 为 `<对象id>:<报告id>`，payload 为整份文字版与出处。在归档区只读，不支持"恢复"（现有 `restore` 对未知 kind 返回 422） | 版本本来就留在尽调页 | 无 |
| Q140 | 检查点依赖的任一项公开数据取数失败，该检查点就不能标"有依据"，即使其他数据在 | 按设计 B9 严格执行 | 偶尔一项接口抖动会让整条结论变成"待补充"，需重新生成 |
| Q141 | 检查点 1-2 的人事公告取近 3 年、`category` 含"人事"的公告；1-1 和 1-4 从经理大表按基金代码和现任经理姓名过滤（照 `api/archive._managers` 的过滤逻辑） | 与设计 §5.2 一致 | 无 |
| Q142 | 复核调用用场景名 `dd_review`（设计 §7 只列了 `dd_part`、`dd_summary`）；为此 `consistency.review_highlights` 加 `scene` 参数，默认值保持 `briefing.review` | 场景名写死成 `briefing.review` 时，尽调复核会用晨报的思考强度，违反设计 §7 | 无 |

---

### Task 1: 迁移 013、尽调对象与报告存储、框架定义

**Files:**
- Create: `backend/panel/migrations/013_dd.sql`、`backend/panel/dd/__init__.py`、`backend/panel/dd/framework.py`、`backend/panel/dd/repo.py`
- Modify: `backend/tests/test_db.py`、`backend/tests/test_workspaces.py`（迁移数 12 → 13）
- Test: `backend/tests/test_dd_repo.py`、`backend/tests/test_dd_framework.py`

**Interfaces:**
- Produces（`013_dd.sql`）：
  - `dd_subjects(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, instrument_id INTEGER REFERENCES instruments(id), parent_id INTEGER REFERENCES dd_subjects(id), benchmark TEXT, note TEXT, nav_columns_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)`
    - `kind` ∈ `public|manager|product`。
    - `public` 必有 `instrument_id`，加 `CREATE UNIQUE INDEX idx_dd_subjects_instrument ON dd_subjects(instrument_id) WHERE instrument_id IS NOT NULL`。
    - `product` 必有 `parent_id`，指向一个 `manager`。
  - `dd_reports(id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES dd_subjects(id), status TEXT NOT NULL, created_at TEXT NOT NULL, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, template_json TEXT NOT NULL, sources_json TEXT NOT NULL, content_json TEXT NOT NULL, error TEXT)`
    - `status` ∈ `running|done|error`。
  - `ALTER TABLE library_items ADD COLUMN dd_subject_id INTEGER REFERENCES dd_subjects(id)`
  - `ALTER TABLE library_items ADD COLUMN dd_role TEXT`
- Produces（`dd/framework.py`）：
  - `STATUSES = ("grounded", "missing", "interview")`
  - `STATUS_LABELS = {"grounded": "有依据", "missing": "待补充", "interview": "需要访谈"}`
  - `PARTS: list[tuple[str, str]]` = `[("1","团队与治理"),("2","投资策略"),("3","风险控制"),("4","业绩真实性与归因"),("5","运营与合规")]`
  - `@dataclass(frozen=True) Checkpoint(id: str, part: str, title: str, default_public: str, default_private: str, question: str, materials: str, ask_when_missing: bool, query: str, performance: bool)`
    - `performance=True` 只给 2-2、2-3、3-3、4-1、4-2、4-3。
  - `CHECKPOINTS: list[Checkpoint]`：16 条。`title` / `question` / `materials` / `ask_when_missing` 与设计附录 A **逐字一致**。默认状态把附录 A 的"公募：…；私募：…"拆开，只写一种状态时两边相同。`query` 由实现者为每条写一句中文检索语句（非空）。
  - `checkpoint(cid: str) -> Checkpoint`
- Produces（`dd/repo.py`）：
  - `create_subject(conn, *, kind, name, instrument_id=None, parent_id=None, benchmark=None, note=None) -> dict`
    - `kind` 非法、`product` 没有 manager 父对象、`public` 没有 `instrument_id` 时抛 `ValueError`（中文消息）。
    - `public` 已存在时返回已有的那条。
  - `get_subject(conn, sid) -> dict | None`
  - `list_subjects(conn) -> list[dict]`：每条带 `last_report_at`。
  - `update_subject(conn, sid, **fields) -> dict`：只允许改 `name` / `note` / `benchmark` / `nav_columns`。
  - `children(conn, sid) -> list[dict]`
  - `delete_subject(conn, sid) -> None`：有子产品时抛 `SubjectInUse`。删报告行；把 `library_items.dd_subject_id` 置空。按 Q138。
  - `scope_ids(conn, sid) -> list[int]`：按 Q132。
  - `insert_report(conn, sid, record) -> int`、`save_report(conn, rid, record)`、`get_report(conn, rid) -> dict | None`、`list_reports(conn, sid) -> list[dict]`（只含 `id, status, created_at, error`，新的在前）、`latest_running(conn, sid) -> dict | None`。
  - 这里的 `record` 与 `reports_repo.save` 的 record 同结构，但没有 `window_*`。

- [ ] **Step 1: 写失败测试**
  - `test_migration_013_tables_and_columns`
  - `test_public_subject_is_unique_per_instrument`
  - `test_product_requires_manager_parent`
  - `test_delete_manager_with_products_is_refused`
  - `test_delete_subject_unlinks_library_items_and_drops_reports`
  - `test_scope_ids_manager_and_product`
  - `test_report_versions_newest_first`
  - `test_framework_has_16_checkpoints_matching_appendix_a`：断言 `checkpoint("1-2").question == "近三年核心人员有没有离职？投研人员流失率是多少？"`；4-1、5-1、5-2 的 `ask_when_missing is False`，其余为 True；`checkpoint("1-1").default_public == "grounded"` 且 `default_private == "interview"`。
  - 迁移数断言改为 13。
- [ ] **Step 2: 运行确认失败**：`.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider backend/tests/test_dd_repo.py backend/tests/test_dd_framework.py`，预期 FAIL（模块不存在）。
- [ ] **Step 3: 实现迁移、`framework.py`、`repo.py`。**
- [ ] **Step 4: 运行该两文件和全量测试，通过。**
- [ ] **Step 5: 提交** `feat(dd): migration 013, due-diligence subjects, reports and framework`。

### Task 2: 资料库关联尽调对象

**Files:**
- Modify: `backend/panel/library/repo.py`（`list_items` 加 `dd_subject_ids` 过滤；`_ITEM_COLS` 加两列）
- Modify: `backend/panel/library/search.py`（`_filters` / `search` / `search_ctx` 加 `dd_subject_ids`）
- Modify: `backend/panel/library/ingest.py`（`add_file`、`add_url` 加 `dd_subject_id=None, dd_role=None`，写进条目；同一文件已存在时补上关联，不改已有的其他关联）
- Modify: `backend/panel/api/library.py`（上传 Form 加 `dd_subject_id`、`dd_role`；`UrlBody` 加 `dd_subject_id`；列表加查询参数 `dd_subject_id`；`dd_role` 只允许 `nav|custody|空`；对象不存在时 404）
- Test: `backend/tests/test_library_repo.py`、`backend/tests/test_library_search.py`、`backend/tests/test_api_library.py`（追加用例）

**Interfaces:**
- Consumes：Task 1 的 `dd_subjects`、`repo.get_subject`。
- Produces：
  - `library.search.search_ctx(ctx, query, *, dd_subject_ids: list[int] | None = None, ...)`：非空时加 `i.dd_subject_id IN (...)`。
  - `library.repo.list_items(conn, *, dd_subject_ids=None, dd_role=None, ...)`。
  - 条目字典新增 `dd_subject_id`、`dd_role`。

- [ ] **Step 1: 写失败测试**
  - `test_list_items_filters_by_dd_subject`
  - `test_search_limits_to_dd_subject_ids`
  - `test_upload_with_dd_subject_and_role`
  - `test_upload_rejects_unknown_dd_role`（422）
  - `test_upload_to_missing_dd_subject_404`
  - `test_same_file_uploaded_again_gets_linked`
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该三文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(library): link library items to due-diligence subjects`。

### Task 3: 私募净值表与托管估值表

**Files:**
- Create: `backend/panel/dd/nav_table.py`
- Test: `backend/tests/test_dd_nav_table.py`；表格 fixture 在测试里用 openpyxl 现场生成，不提交二进制文件。

**Interfaces:**
- Produces（全部是纯函数，不碰数据库）：
  - `read_rows(data: bytes, ext: str) -> list[list[str]]`
    - `xlsx`：取第一个非空工作表，`openpyxl` `read_only`、`data_only`，日期单元格转成 `YYYY-MM-DD`。
    - `csv`：依次用 `utf-8-sig`、`gb18030` 解码。
    - 其他扩展名或解析失败时抛 `TableError("未能识别")`。
  - `detect_columns(rows) -> dict | None`
    - 在前 15 行找标题行：日期列的表头含"日期"或等于"date"；值列优先"单位净值"，其次"累计净值"、"复权净值"。
    - 返回 `{"header_row": int, "date": int, "value": int, "value_name": str}`。
  - `series(rows, cols: dict) -> list[dict]`
    - 返回 `[{"date": "YYYY-MM-DD", "value": float}]`，升序，同一日期保留最后一条。
    - 日期支持 `YYYY-MM-DD`、`YYYY/M/D`、`YYYYMMDD`、带 ` 00:00:00` 的、Excel 序列数（30000–60000 的整数，以 1899-12-30 为起点）。
    - 读不出的行跳过。
  - `custody_points(files: list[list[list[str]]]) -> list[dict]`
    - 每份文件先按净值序列表识别（形式①）。
    - 认不出时按逐日估值表识别（形式②）：找含"单位净值"的单元格，取同行右侧第一个能解析成数字的单元格；日期取含"估值日期"的单元格右侧，或前 10 行里第一个能解析的日期。
    - 合并后去重。
  - `compare(nav: list[dict], custody: list[dict], threshold: float = 0.0002) -> dict`
    - 返回 `{"matched": int, "differ": list[{"date","manager","custody","diff"}], "custody_only": int}`。
    - 只比较两边都有的日期；比较前先四舍五入到 4 位小数（Q137）。
  - `class TableError(Exception)`

- [ ] **Step 1: 写失败测试**
  - `test_detects_columns_below_title_rows`：前两行是合并标题和空行，第 3 行是"净值日期 | 单位净值 | 累计净值"。
  - `test_parses_mixed_date_formats`：同一列里有 Excel 日期、`2024/1/2`、`20240103`、`45295`、"合计"，结果 4 个点，日期正确。
  - `test_prefers_unit_nav_over_accumulated`
  - `test_csv_gb18030`
  - `test_unknown_layout_returns_none`
  - `test_custody_daily_valuation_sheets`：两份逐日估值表，各有"估值日期：2024-01-02"和"单位净值 | 1.0234"。
  - `test_compare_flags_diff_at_threshold`：0.0002 记为不一致，0.0001 不算。
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(dd): read private NAV and custody valuation tables`。

### Task 4: 公募取数与计算

**Files:**
- Modify: `backend/panel/archive/datasets.py`（market 下加 `Spec("style_index", lambda i: akshare_stock.fetch_index_kline(i["code"]), DAY, True)`，Q129）
- Create: `backend/panel/dd/public.py`
- Test: `backend/tests/test_dd_public.py`

**Interfaces:**
- Consumes：
  - `archive.service.refresh_block(ctx, inst, name) -> dict`（数据块格式 `{status, data, error, ...}`）、`archive.datasets.market_instrument(code)`。
  - `funds.metrics` 的 `drawdown_recovery`、`yearly_excess`、`style_exposure`、`crash_periods`、`period_performance`、`excess_by_scale`。
- Produces：
  - 常量：
    - `BENCHMARKS = {"沪深300": "sh000300", "中证500": "sh000905", "中证1000": "sh000852", "中证全指": "sh000985"}`
    - `STYLE_INDICES = {"沪深300": "sh000300", "中证1000": "sh000852", "国证成长": "sz399370", "国证价值": "sz399371"}`
  - `@dataclass Facts(by_checkpoint: dict[str, list[guard.Source]], errors: dict[str, list[str]], series: list[dict] | None)`
    - `errors` 的格式是 检查点 → 取不到的数据名。数据名用中文："净值"、"基金概况"、"持仓"、"行业配置"、"公告"、"基金经理"、"指数行情"。
    - `Source.id` 先填 0，由 Task 5 统一编号。
  - `index_series(ctx, symbol: str) -> tuple[list[dict] | None, str | None]`：用 `style_index` 数据集，返回 `[{"date","value"}]` 和错误。
  - `nav_facts(series, bench, style: dict, *, scale_points: list[dict] | None = None, label: str = "") -> dict[str, list[guard.Source]]`
    - `style` 为指数名 → 序列；`scale_points` 为 `[{"date","scale_yi"}]`。
    - 公募和私募共用的净值类计算，覆盖 2-2、2-3（规模点由调用方给）、3-3、4-2、4-3。
    - `label` 是产品名，加在来源标题前，供管理人报告分节。
    - 每个 `Source` 的 `kind="data"`、`fields` 是中文键的数字（百分数保留 2 位，如 `"最大回撤(%)": "-23.45"`）。
  - `gather_public(ctx, instrument: dict, template: dict, *, today) -> Facts`
    - 按设计 §5.2 和 Q128、Q141 组装各检查点来源。
    - 4-1 和 5-3 各加一条固定来源：标题"公募基金法定披露"，正文写"公募基金净值由基金管理人计算、托管人复核，按规定每个交易日公告"。
    - 模板 `include_personnel_notices=False` 时不取 1-2 的公告；`include_holdings=False` 时不取 2-1 的持仓和行业。
    - 所有网络调用都经 `refresh_block`，不在锁内。

- [ ] **Step 1: 写失败测试**：用 monkeypatch 把 `panel.dd.public.refresh_block` 换成按 `(code, name)` 返回 fixture 块的假函数。
  - `test_public_facts_cover_data_checkpoints`：1-1、1-2、1-4、2-1、2-2、3-3、4-1、4-2、4-3、5-1、5-3 都有来源。
  - `test_failed_dataset_reports_error_name`：净值块 `status="error"` 时，`errors["3-3"] == ["净值"]`，且 3-3 没有来源。
  - `test_scale_points_from_snapshots_dedupe_by_date`
  - `test_scale_segments_need_three`：只有 2 段时 2-3 没有分段超额来源。
  - `test_personnel_notices_last_three_years_only`
  - `test_template_switch_skips_holdings`
  - `test_label_prefixes_titles`
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(dd): public fund facts for due-diligence checkpoints`。

### Task 5: 按检查点备好来源（私募 + 资料库）

**Files:**
- Create: `backend/panel/dd/sources.py`
- Test: `backend/tests/test_dd_sources.py`

**Interfaces:**
- Consumes：Task 1 的 `repo`、`framework`；Task 2 的 `search_ctx(..., dd_subject_ids=)`、`list_items(..., dd_subject_ids=, dd_role=)`；Task 3 的 `nav_table`；Task 4 的 `gather_public`、`nav_facts`、`index_series`、`BENCHMARKS`、`STYLE_INDICES`。
- Produces：
  - `CHUNKS_PER_CHECKPOINT = 3`
  - `@dataclass Gathered(subject: dict, sources: list[guard.Source], by_checkpoint: dict[str, list[int]], errors: dict[str, list[str]], notes: dict[str, str], groups: dict[str, list[dict]], library_refs: dict[int, dict], library_error: str | None)`
    - `sources` 从 1 起连续编号。
    - `notes` 是检查点 → 程序原因，例如"名下暂无产品，请先添加产品"。
    - `groups` 是检查点 → `[{"name": 产品名 | None, "sources": [ids]}]`。
    - `library_refs` 是来源编号 → `{"item_id", "page"}`。
  - `gather(ctx, subject_id: int, template: dict, *, today) -> Gathered`
    - **`public`**：`gather_public` 加资料库检索（按 `instrument_id`）。
    - **`product`**：
      - 净值取本产品最近加入的 `dd_role="nav"` 资料的原始文件（`library.repo.raw_path`），列优先用 `nav_columns_json` 里该资料编号的设置。
      - 基准用 `benchmark`，默认 `"沪深300"`。
      - 4-1 加托管核对来源（`compare` 的结果，`differ` 最多列 20 条）。
      - 没有托管估值表时，4-1 的 note 为"尚未上传托管估值表"。
    - **`manager`**：每只产品各算一次 `nav_facts(label=产品名)`，按产品分到 `groups`；没有产品时，业绩类检查点的 note 为"名下暂无产品，请先添加产品"。
    - **资料库检索**：每个检查点用 `framework` 里的 `query`，在 `scope_ids` 范围内检索。来源 `kind="library"`，标题为"《资料标题》第 N 页"（没有页码时不写页）。模板 `include_library=False` 时跳过。
    - 检索抛异常（例如向量模型缺失）时，`library_error="资料库检索不可用"`，不中断。
    - 读文件、计算、检索都不在锁内。

- [ ] **Step 1: 写失败测试**：用 conftest 的假向量；用 Task 3 的方式现场生成 xlsx 并经 `ingest.add_file(..., dd_subject_id=, dd_role="nav")` 入库。
  - `test_product_nav_drives_performance_sources`
  - `test_unreadable_nav_marks_performance_missing`：note 为"净值表未能识别，请在尽调页选择列"。
  - `test_saved_columns_override_detection`
  - `test_manager_without_products_marks_performance_missing`
  - `test_manager_groups_by_product`
  - `test_custody_compare_source_for_4_1`
  - `test_library_hits_scoped_to_subject`：另一个对象的资料不出现。
  - `test_library_failure_is_recorded_not_raised`
  - `test_sources_numbered_from_one`
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(dd): gather per-checkpoint sources for public and private subjects`。

### Task 6: 尽调模板与报告生成

**Files:**
- Create: `backend/panel/dd/template.py`、`backend/panel/dd/generate.py`
- Modify: `backend/panel/briefing/clean.py`（加公开别名 `clean_text = _clean_text`，与 `_drop_clauses_citing_missing` 的做法相同）
- Modify: `backend/panel/ai/consistency.py`（`review_highlights` 加关键字参数 `scene: str = "briefing.review"`，两处 `llm_service.call` 都改用它；现有调用方不变，Q142）
- Test: `backend/tests/test_dd_generate.py`、`backend/tests/test_dd_template.py`

**Interfaces:**
- Consumes：
  - `briefing.generate` 的 `_json_call`、`_Usage`、`_messages`、`_ensure_workspace`、`_OutputError`、`FATAL_KINDS`、`WorkspaceChanged`。
  - `ai_parts._fit`（按预算裁来源）、`clean.clean_text(text, by_id) -> (text, checks, removed)`、`consistency.review_highlights`、`guard.format_sources`。
- Produces（`template.py`）：
  - `DD_TEMPLATE_ID = "dd.fund"`，kind 为 `"dd"`，name 为 `"基金尽调"`。
  - `DEFAULT_PARAMS = {"writing": "结论先行，只根据资料写，不评价好坏、不给买卖建议、不做业绩预测。", "max_chars": 150, "tone": "客观、简洁", "include_personnel_notices": True, "include_holdings": True, "include_library": True}`
  - `get_template(conn) -> dict`：形如 `{"id","kind","name","params","builtin"}`；没有行时用默认值；类型不对的参数回落到默认。本块不提供保存接口（设计 §9）。
- Produces（`generate.py`）：
  - 常量：`PART_BUDGET = 14000`、`PART_MAX_TOKENS = 2500`、`SUMMARY_BUDGET = 8000`、`SUMMARY_MAX_TOKENS = 800`、`ESTIMATE_TOKENS = 108300`（Q133）、`NO_GROUNDED_SUMMARY = "公开资料不足，本报告主要列出待补充材料和访谈问题。"`、`PART_FAILED = "本部分生成失败，可重新生成"`、`NO_RESULT = "模型未给出有效结论"`、`NO_CITATION = "没有可核对的出处"`。
  - `run(ctx, gathered: Gathered, template: dict, *, model=None, expected_ws=None, on_progress=None) -> dict`
    - 返回 content（结构见下）。`on_progress(str)` 收到"第 N 部分"、"复核"、"摘要"。
    - 场景名：`dd_part`、`dd_review`、`dd_summary`。
  - content 结构：

```text
{"summary": {"text","checks"} | None, "summary_error": str | None,
 "parts": [{"key","title","error","checkpoints": [
     {"id","title","status","text","checks","sources","missing","reason",
      "questions": [str], "groups": [{"name","sources"}],
      "consistency": {"consistent": bool, "reason": str} | None}]}],
 "checklists": {"materials": [{"checkpoint","text","note"}], "questions": [{"checkpoint","text"}]},
 "consistency_done": bool, "library_error": str | None, "library_refs": {...},
 "verification": guard.summary(...), "usage": _Usage.as_dict()}
```

- 算法要点（签名与测试定不下来的部分）：
  1. **每部分一次调用。** 只把本部分"有来源"的检查点发给模型；一个都没有就不调用。
     - 提示里写明：检查点 id 与标题、该检查点的来源编号、模板的写作要求 / 口吻 / 每条字数上限。
     - 要求只输出 JSON 数组 `[{"id": "1-1", "status": "有依据|待补充|需要访谈", "text": "……[n]", "missing": "缺什么"}]`。
     - 中文状态映射到 `STATUSES`。
  2. **没有来源的检查点**，程序直接定状态：默认状态（按对象是公募还是私募）是 grounded 时改为 missing，否则用默认状态；text 为 None；reason 取 Task 5 的 note。
  3. **清洗与纠偏。**
     - text 和 missing 都过 `clean.clean_text`。
     - 结论清洗后不含任何本部分有效来源编号，却标了 grounded 的，改为 missing，reason 为 `NO_CITATION`。
     - 检查点在 `gathered.errors` 里有取数失败的，不能是 grounded：改为 missing，reason 为"数据暂时取不到：" + "、".join(数据名)（Q140）。
     - 多出的 id 忽略，重复 id 取第一条；漏掉的和状态非法的改为 missing，reason 为 `NO_RESULT`。
  4. **一部分失败**（`_OutputError` 或非致命 `LlmError` 重试后仍失败）：本部分所有检查点都改为 missing，reason 为 `PART_FAILED`，part 的 `error` 记原因。
     - 致命错误（`FATAL_KINDS`）时，本部分和其后所有部分都按失败处理，reason 为该错误的中文消息（Q134）。
     - `WorkspaceChanged` 照常抛出。
  5. **复核。** 所有 grounded 的结论一次交给 `review_highlights`（`highlights=[{"text": ...}]`），按 index 对回去，写进各检查点的 `consistency`。失败时 `consistency_done=False`，不改状态。
  6. **摘要。** 只用已核实的 grounded 结论，以及它们引用的来源（`by_id` 也只含这些来源）。一个 grounded 都没有时，不调用模型，摘要用 `NO_GROUNDED_SUMMARY`（Q135）。
  7. **清单。**
     - 每个 missing 检查点 → `materials` 加一条：`text` 为附录 A 的 `materials`，`note` 为清洗后的模型 missing 或程序 reason。
     - 每个 interview 检查点，以及 `ask_when_missing` 的 missing 检查点 → `questions` 加附录 A 的 `question`，并写进该检查点的 `questions`。

- [ ] **Step 1: 写失败测试**：假模型按场景和部分返回预设 JSON（照 `test_briefing_ai_parts.py` 的做法）。
  - `test_five_part_calls_and_one_summary`：用量 calls = 7，场景名正确。
  - `test_checkpoint_without_sources_uses_default_and_skips_model`
  - `test_grounded_without_valid_citation_becomes_missing`
  - `test_fetch_error_blocks_grounded_status`
  - `test_part_result_with_bad_ids_and_status_is_normalised`
  - `test_part_failure_marks_all_part_checkpoints`
  - `test_fatal_error_stops_remaining_parts`
  - `test_unverified_numbers_removed_from_conclusion`
  - `test_checklists_use_appendix_text_only`：模型在 missing 里写的问题不进 `questions`。
  - `test_no_grounded_summary_without_model_call`
  - `test_consistency_failure_keeps_status`
  - `test_manager_report_groups_kept`
  - `test_template_defaults_and_bad_params`
  - `test_review_uses_dd_review_scene`：并确认 `test_briefing_*` 里复核的场景名仍是 `briefing.review`。
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该两文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(dd): generate due-diligence reports in five checked parts`。

### Task 7: 后台生成、额度估算、文字版与归档

**Files:**
- Create: `backend/panel/dd/service.py`、`backend/panel/dd/render.py`
- Modify: `backend/panel/briefing/archive.py`（`KINDS` 加 `"dd": "尽调"`）
- Modify: `backend/tests/conftest.py`（关库前 join 尽调后台线程，照现有 report_service 的做法）
- Test: `backend/tests/test_dd_service.py`、`backend/tests/test_dd_render.py`

**Interfaces:**
- Consumes：Task 1 `repo`、Task 5 `sources.gather`、Task 6 `generate.run` / `template.get_template` / `ESTIMATE_TOKENS`、`llm.service.usage_totals`、`briefing.generate._unavailable`、`secrets.get_api_key`、`settings_store.get_all`、`clean.clean_record`（若字段不合用就在 render 里单独清洗，不改 `clean_record`）。
- Produces（`render.py`）：
  - `report_text(subject: dict, record: dict) -> tuple[str, list[dict]]`
    - 返回整份文字版和出处列表；出处格式与 `library.export.source_line` 的入参一致。
    - 顺序：标题"<对象名> 尽调报告（<日期>）"、摘要、五部分（每个检查点一行"【状态】标题：结论"，下面是访谈问题）、"待补充材料"、"访谈问题"。
    - 复核未通过的结论标"（复核未通过）"。
- Produces（`service.py`）：
  - `STALE_RUNNING = "上次生成被中断"`
  - `estimate(ctx, sid) -> dict`
    - 返回 `{"used": int, "estimate": 108300, "cap": int, "confirm": bool}`。
    - `confirm` 为 `cap > 0 and used + estimate >= cap / 2`。
  - `class Unavailable(Exception)`：带中文 message（Q134）。`class NeedsConfirm(Exception)`。
  - `generate_in_background(ctx, sid, *, confirmed: bool) -> int | None`
    - 先检查模型是否可用：不可用抛 `Unavailable`。
    - 再检查额度：需要确认而未确认时抛 `NeedsConfirm`。
    - 同一 `(工作空间, sid)` 已在跑时返回 None。
    - 否则先写一条 `running` 占位，启动守护线程，返回报告 id。
  - `status(ctx, sid) -> dict`
    - 返回 `{"state": "idle|running|done|error", "report_id", "progress", "message"}`。
    - 库里是 `running` 但内存里没有对应线程时，返回 `error` 和 `STALE_RUNNING`。
  - `join_all(timeout=10.0) -> int`
  - 线程完成时，在同一次加锁内：核对工作空间 → `save_report` 写 done/error、用量与模型 → 写 `library_archive`（Q139）；工作空间变了就都不写。
  - 取数或生成出现未预料的异常时：写 `status="error"`、`error="尽调报告生成失败"`，日志只记异常类型。

- [ ] **Step 1: 写失败测试**
  - `test_estimate_confirm_threshold`：cap 0 → False；cap 200000、used 0 → True（108300 ≥ 100000）；cap 300000、used 0 → False。
  - `test_generate_refused_without_key`
  - `test_generate_needs_confirm`
  - `test_single_flight_per_subject`
  - `test_done_report_saved_and_archived`
  - `test_workspace_switch_discards_dd_report`
  - `test_stale_running_reported_as_interrupted`
  - `test_old_versions_kept`
  - `test_report_text_order_and_questions`
  - `test_report_text_marks_failed_consistency`
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该两文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(dd): background generation, quota check, text version and archive`。

### Task 8: 尽调接口

**Files:**
- Create: `backend/panel/api/dd.py`
- Modify: `backend/panel/main.py`（`include_router`）
- Test: `backend/tests/test_api_dd.py`

**Interfaces:**
- Consumes：Task 1、3、5、7。
- Produces（错误一律用 `ApiError`，中文 message）：
  - `GET /api/dd/subjects` → `[subject]`；`subject` 含 `id, kind, name, instrument_id, parent_id, benchmark, note, last_report_at`。
  - `POST /api/dd/subjects` → body `{kind, name?, instrument_id?, parent_id?, benchmark?, note?}`。
    - `public` 的 `name` 取自标的名；标的不是基金时返回 422。
    - `benchmark` 只能是 `BENCHMARKS` 的键。
  - `PATCH /api/dd/subjects/{sid}` → body `{name?, note?, benchmark?}`。
  - `DELETE /api/dd/subjects/{sid}` → `SubjectInUse` 映射为 409"请先删除或移走名下的产品"。
  - `GET /api/dd/subjects/{sid}` → `{subject, children, materials, reports, status}`。
    - `materials` 来自 `list_items(dd_subject_ids=[sid])`；公募另加同 `instrument_id` 的资料。
  - `GET /api/dd/subjects/{sid}/estimate` → Task 7 `estimate`。
  - `POST /api/dd/subjects/{sid}/generate` → body `{confirmed: bool}` → `{report_id}`。
    - `Unavailable` → 409 原因；`NeedsConfirm` → 409"本次预计用量超过每日上限的一半，请确认"，`field="confirmed"`；已在跑 → 409"正在生成"。
  - `GET /api/dd/subjects/{sid}/status` → Task 7 `status`。
  - `GET /api/dd/reports/{rid}` → 完整 record，加 `subject_id`。
  - `GET /api/dd/subjects/{sid}/nav-preview` → `{item_id, rows: 前 15 行, detected: cols | None, saved: cols | None}`。没有净值表时返回 404"尚未上传净值表"。
  - `PUT /api/dd/subjects/{sid}/nav-columns` → body `{item_id, header_row, date, value}`，越界时返回 422。
  - `POST /api/dd/reports/{rid}/export` → body `{format, dest, overwrite}`。
    - 校验与写文件照 `api/chat.export_message` 原样（扩展名、网络路径、已存在 409、`.part` 后 `os.replace`）。
    - 内容来自 `render.report_text`；状态不是 done 时返回 409。

- [ ] **Step 1: 写失败测试**
  - `test_create_public_subject_from_fund_instrument`
  - `test_create_public_subject_rejects_stock`
  - `test_create_product_under_manager`
  - `test_bad_benchmark_422`
  - `test_delete_manager_with_products_409`
  - `test_subject_detail_lists_materials_and_versions`
  - `test_generate_needs_confirm_409`
  - `test_generate_without_key_409`
  - `test_nav_preview_and_save_columns`
  - `test_export_report_docx`
  - `test_export_running_report_409`
  - 所有接口都要求 `X-Panel-Token`，沿用现有测试客户端。
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(api): due-diligence endpoints`。

### Task 9: 前端尽调模块：对象列表与资料

**Files:**
- Modify: `frontend/src/shell/modules.ts`（在 `industry` 后加 `{ id: 'dd', icon: '🔍', label: '尽调' }`，`ModuleId` 加 `'dd'`）
- Modify: `frontend/src/shell/Shell.tsx`（渲染 `DdPage`；提供 `openDd(subjectId)`，供档案页跳转）
- Modify: `frontend/src/api/types.ts`（`DdSubject`、`DdSubjectDetail`、`DdReport`、`DdCheckpoint`、`DdStatus` 类型，字段与 Task 6、8 一致）
- Create: `frontend/src/dd/DdPage.tsx`、`frontend/src/dd/SubjectList.tsx`、`frontend/src/dd/Materials.tsx`、`frontend/src/dd/NavColumns.tsx`
- Test: `frontend/src/dd/DdPage.test.tsx`

**Interfaces:**
- Consumes：Task 8 的接口；资料库上传 `POST /api/library/upload`（Form 加 `dd_subject_id`、`dd_role`）和 `POST /api/library/url`。
- Produces：
  - `DdPage({ subjectId?: number })`：左边是对象列表，右边是对象页（报告区由 Task 10 的 `DdReportView` 填入，本 Task 先放占位）。
  - **`SubjectList`**：
    - 分"公募基金"和"私募"两组；产品缩进显示在所属管理人下面；每项显示最近报告时间，没有时显示"尚未生成"。
    - 按钮"新建私募管理人"；管理人行上有"添加产品"（填名称、比较指数下拉，默认沪深300、备注）。
    - 删除前用 `Modal.confirm` 确认，409 时提示返回的原因。
  - **`Materials`**：列出归到该对象的资料（标题、加入时间、状态）。
    - 产品对象有三个上传入口："上传资料"、"上传净值表"（`dd_role=nav`）、"上传托管估值表"（`dd_role=custody`，可多选）。
    - 另有"贴网址"（说明文字："例如基金业协会公示页"）。
    - 公募对象上传或贴网址时，同时带上该基金的 `instrument_id`，这样资料也出现在档案页的资料里。
  - **`NavColumns`**：产品有净值表、但 `detected` 和 `saved` 都为空时出现，显示前 15 行的表格，让用户选标题行、日期列、净值列，然后保存。

- [ ] **Step 1: 写失败测试**
  - `renders public and private groups with products nested`
  - `creates a product under a manager with default benchmark 沪深300`
  - `delete manager with products shows the server reason`
  - `uploads NAV table with dd_role nav`
  - `shows column picker when NAV table is not detected`
- [ ] **Step 2: 运行确认失败**：`npx vitest run src/dd`。
- [ ] **Step 3: 实现。**
- [ ] **Step 4: `npx vitest run` 与 `npm run build` 通过。**
- [ ] **Step 5: 提交** `feat(ui): due-diligence module with subjects and materials`。

### Task 10: 前端尽调报告、档案页入口、归档区与资料库筛选

**Files:**
- Create: `frontend/src/dd/DdReportView.tsx`
- Modify: `frontend/src/dd/DdPage.tsx`（接入报告区）
- Modify: `frontend/src/archive/ArchiveHeader.tsx`（基金标的显示"尽调"按钮：`POST /api/dd/subjects {kind:'public', instrument_id}` 后调用 `openDd`）
- Modify: `frontend/src/briefing/ArchiveArea.tsx`（`KIND_LABEL` 加 `dd: '尽调'`；`dd` 只读显示 payload 文字，不显示"恢复"）
- Modify: `frontend/src/library/LibraryPage.tsx`（筛选栏加"尽调对象"下拉，传 `dd_subject_id`）
- Test: `frontend/src/dd/DdReportView.test.tsx`、`frontend/src/archive/ArchivePage.test.tsx`、`frontend/src/library/LibraryPage.test.tsx`（追加用例）

**Interfaces:**
- Consumes：Task 8 接口；`briefing/AiText`（带核对标记显示文字）；`MessageView` 的导出交互（选择位置、回车导出、已存在时确认覆盖），照抄成 `DdReportView` 内的导出区。
- Produces：
  - **`DdReportView({ subjectId })`**：
    - 顶部："生成报告"或"重新生成"、版本下拉（时间，新的在前）、"导出 Word"、"导出 PDF"、本次用量。
    - 点生成时先请求 `estimate`：`confirm` 为真就 `Modal.confirm` 显示"今日已用 / 本次预计 / 每日上限"，确认后带 `confirmed: true` 提交。
    - 生成中每 2 秒轮询 `status`，显示进度文字（"正在生成：第 2 部分"），离开页面不影响生成。
    - 报告排版：
      - 摘要在最前。
      - 五部分用 `Collapse`，默认全部展开。
      - 每个检查点一行：状态 `Tag`（`blue` / `gold` / `purple`）、标题、结论（`AiText`）、出处；`reason` 灰字；"需要访谈"或带问题的检查点下面列问题。
      - 管理人报告按 `groups` 分小节列出程序数据来源的字段。
      - 复核未通过的结论折叠，标"复核未通过"。
      - 末尾"待补充材料"、"访谈问题"两张表。
    - 大多数检查点是"待补充 / 需要访谈"时，**不显示任何错误样式**。
    - 部分失败时，该部分标题旁灰字"本部分生成失败，可重新生成"。

- [ ] **Step 1: 写失败测试**
  - `renders summary first and three neutral status tags`：断言 Tag 颜色不是 red / green。
  - `asks for confirmation when estimate says so`
  - `shows progress while running`
  - `failed consistency is folded`
  - `checklists at the end`
  - `archive header shows 尽调 button for funds only`
  - `archive area shows dd items read-only`
  - `library filters by dd subject`
- [ ] **Step 2: 运行确认失败。**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: `npx vitest run` 与 `npm run build` 通过。**
- [ ] **Step 5: 提交** `feat(ui): due-diligence report view, archive entry and library filter`。

### Task 11: 打包冒烟与收尾

**Files:**
- Modify: `packaging/smoke_test.ps1`（加一步：`GET /api/dd/subjects` 返回 200 且是数组）
- Modify: `PROGRESS.md`、`docs/superpowers/phase3-decisions.md`（写入 Q128–Q142 和执行中新增的决定）

- [ ] **Step 1: 全量后端测试**（沙箱外）、`npx vitest run`、`npm run build`，全部通过。
- [ ] **Step 2: 打包到 `ResearchPanel-new`**，不动正在运行的安装：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging/build.ps1`；然后运行 `packaging/smoke_test.ps1`，通过。
- [ ] **Step 3: 用 UI 测试实例**（`.superpowers/scratch/uitest/`，假模型）在内置浏览器里走一遍：
  - 建管理人 → 加产品 → 上传 xlsx 净值表 → 生成 → 看到五部分、三色标签、两张清单 → 导出 Word。
  - 公募从档案页点"尽调" → 生成。
  - **不用真实 Key。**
- [ ] **Step 4: 更新 `PROGRESS.md`（第 2、4 节、最后更新日期）和决定记录；提交** `docs: progress and decisions after phase 5b part 1`。
