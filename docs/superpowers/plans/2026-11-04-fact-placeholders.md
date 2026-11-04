# 数字由程序填写（事实占位符）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 行情、板块、资金、宏观等结构化数据里的数字不再由大模型抄写，而是模型写占位符、程序填入准确数值，从根上避免抄错和误删。

**Architecture:** 带 `fields` 的来源（程序取的结构化数据）在送给模型的【资料】里，每个数字后面标一个占位符 `〔F<来源编号>-<序号>〕`。系统提示要求模型引用这些数字时只写占位符。模型输出在保存前统一经过 `clean`：先由新模块 `panel/ai/facts.py` 把占位符换成"数值 + 来源编号"（如 `+10.55%[103]`），再照常核对。新闻、公告等正文里的数字仍由模型写、带编号、按 Q51 的规则核对。前端不用改。

**Tech Stack:** Python 3.12（`.venv/Scripts/python.exe`），pytest。不新增依赖。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md` §8.1（防幻觉；第 3 条"先抽取、写报告时优先引用这些记录"），用户 2026-11-04 原话："应该先找需要的数字再让大模型分析"。

## Global Constraints

- 只用 `.venv/Scripts/python.exe`；测试用假模型，不调用真实 DeepSeek。
- 报告里只留已核实数字：占位符替换后的数字仍走 `guard.verify`（必然核实），不能绕过核对。
- 不改迁移、不加依赖；只动下面列出的文件。
- 每个 Task 单独提交，说明结尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

## Review Focus

1. 模型写了不存在的占位符（编号写错）→ 去掉占位符、计入"已删除"，句子里不留怪符号。→ Task 1 `test_fill_unknown_placeholder_removed`。
2. 占位符后面模型自己又写了编号（`〔F103-1〕[103]`）→ 不重复加编号。→ Task 1 `test_fill_no_duplicate_citation`。
3. 方向词后面的符号："涨〔F〕"填 `+10.55%` 读起来是"涨+10.55%"→ 方向词后去掉正号，"跌"后的负数去掉负号（"跌1.68%"），数值本身不变。→ Task 1 `test_fill_drops_sign_after_direction_word`。
4. 旧记录、旧缓存答案里没有占位符 → 行为与现在完全相同。→ Task 2 `test_clean_without_placeholders_unchanged`。
5. 加了占位符后提示词变长，不能超出各场景预算 → 预算估算基于最终渲染的文本（现有 `_fit` / `_classify_batches` 已按渲染文本估算）。→ Task 2 `test_format_sources_budget_counts_placeholders`。

## 本计划替用户做的决定（执行时写进 `phase3-decisions.md`，接 Q52）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q52 | 占位符只用于带 `fields` 的结构化来源；新闻、公告正文里的数字仍由模型写 + 核对 | 正文里的数字程序事先抽不全、也不知道哪个重要 | 新闻里的数字偶尔仍会被删 |
| Q53 | 占位符格式 `〔F<来源编号>-<序号>〕`，序号按该来源字段顺序、字段内数字顺序从 1 数起；由来源本身确定，不另存表 | 无状态、可重算，缓存答案也能再填 | 来源字段顺序变化会让旧缓存答案填错（缓存键含来源全文，不会命中） |
| Q54 | 填入的文本 = 来源里的原始写法（含正负号、单位）+ `[来源编号]`；紧跟方向词（涨/升/增/跌/降/减/流入/流出）时去掉多余的正负号 | 读起来通顺，数值不变 | 极少数句子读起来略生硬 |

---

### Task 1: `facts` 模块

**Files:**
- Create: `backend/panel/ai/facts.py`
- Test: `backend/tests/test_facts.py`

**Interfaces:**
- Produces:
  - `PLACEHOLDER = re.compile(r"〔F(\d+)-(\d+)〕")`
  - `facts_of(source: Source) -> list[tuple[str, str]]`：`[(placeholder_text, raw_number_text)]`，只对 `source.fields` 非空的来源；用 `guard.extract_numbers(str(value))` 逐个字段、逐个数字编号（字段名里的数字不算）。
  - `annotate_fields(source: Source) -> dict[str, str]`：同样顺序，把每个字段值里的每个数字后面插入它的占位符（`"半导体 +10.55%〔F103-1〕"`），供 `format_sources` 渲染。
  - `fill(text: str, sources: list[Source]) -> tuple[str, int]`：把 `text` 里的占位符换成 `raw + f"[{sid}]"`（占位符后已紧跟同一个 `[sid]` 则不再加）；方向词后去掉多余正负号（Q54）；找不到的占位符删掉；返回 `(新文本, 删掉的个数)`。没有占位符时原样返回 `(text, 0)`。

- [ ] **Step 1: 写失败测试**：`test_facts_of_numbers_in_field_order`（`{"领涨1": "半导体 +10.55%", "领涨2": "贵金属 +10.08%"}` → `[("〔F103-1〕","+10.55%"),("〔F103-2〕","+10.08%")]`）、`test_annotate_fields_inserts_placeholders`、`test_fill_replaces_with_value_and_citation`（`"半导体〔F103-1〕领涨"` → `"半导体+10.55%[103]领涨"`）、`test_fill_unknown_placeholder_removed`（`"〔F999-1〕"` → 去掉，返回 1）、`test_fill_no_duplicate_citation`、`test_fill_drops_sign_after_direction_word`（`"半导体涨〔F103-1〕"` → `"半导体涨10.55%[103]"`；字段 `"白酒 -1.68%"` 时 `"白酒跌〔F103-3〕"` → `"白酒跌1.68%[103]"`）、`test_fill_without_placeholders_is_identity`。
- [ ] **Step 2:** 运行确认失败（模块不存在）。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 该文件通过，全量通过。
- [ ] **Step 5:** 提交 `feat(ai): fact placeholders — number every structured value and fill model placeholders`。

### Task 2: 接入提示词与清理

**Files:**
- Modify: `backend/panel/ai/guard.py`（`format_sources` 对带 `fields` 的来源用 `facts.annotate_fields`；`SYSTEM_PROMPT` 加一条规则）、`backend/panel/briefing/clean.py`（`_clean_text` 开头先 `facts.fill`，删掉的个数计入 `removed`）
- Test: `backend/tests/test_guard.py`、`backend/tests/test_briefing_clean.py`、`backend/tests/test_report_generate.py`、`backend/tests/test_briefing_generate.py`

**Interfaces:**
- Consumes: Task 1 `annotate_fields`、`fill`。
- Produces: 系统提示新增规则原文："【资料】里数字后面带〔F编号〕的，引用这个数字时只写〔F编号〕，不要自己抄写或改写数字，程序会填入准确数值并加上来源编号；不带〔F编号〕的数字照常写出并标来源编号。"

- [ ] **Step 1: 写失败测试**：
  - `test_format_sources_marks_field_numbers`：带 `fields` 的来源渲染后含 `〔F103-1〕`；新闻来源不含。
  - `test_format_sources_budget_counts_placeholders`：`estimate_tokens(format_sources([s]))` 随占位符变长（证明预算基于渲染文本）。
  - `test_system_prompt_mentions_placeholders`。
  - `test_clean_fills_placeholders_then_verifies`：要点文字 `"半导体〔F103-1〕领涨，白酒〔F103-3〕领跌"` → 清理后 `"半导体+10.55%[103]领涨，白酒-1.68%[103]领跌"`，两个检查都是 verified，`removed == 0`。
  - `test_clean_unknown_placeholder_counts_removed`。
  - `test_clean_without_placeholders_unchanged`：现有清理测试的输入输出不变（直接复用一条现有用例断言）。
  - `test_close_report_with_placeholder_answers`（`test_report_generate.py`）：假模型的角度分析与要点用占位符作答 → 保存内容里数字带编号、全部核实。
  - `test_morning_highlights_with_placeholder_answers`（`test_briefing_generate.py`）。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现。
- [ ] **Step 4:** 相关文件通过；全量后端通过；`test_briefing_e2e` 的期望值若因提示词变化需改，写明原因。
- [ ] **Step 5:** 提交 `feat(ai): structured numbers are written by the program, not copied by the model`。

### Task 3: 收尾

- [ ] **Step 1:** 决定 Q52–Q54 写进 `phase3-decisions.md`；`PROGRESS.md` 记一行（说明以后新增的 AI 场景，结构化数据一律走占位符）。
- [ ] **Step 2:** 整体审查本计划的改动；全量后端 + 前端测试。
- [ ] **Step 3:** 打包冒烟，新版放 `%LOCALAPPDATA%\Programs\ResearchPanel-new`，等用户退出面板后再换。
- [ ] **Step 4:** 提交 `docs: progress (fact placeholders)`，向用户汇报。
