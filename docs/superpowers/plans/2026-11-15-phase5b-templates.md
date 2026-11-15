# 第 5b 阶段（三）：模板管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** 左侧"📝 模板"模块，集中查看、修改、恢复默认三个内置报告模板（晨报、基金尽调、行业研究）。

**Architecture:** 三个模板模块（`briefing/repo.py`、`dd/template.py`、`industry_research/template.py`）各自提供字段定义 `FIELDS`、`save_template`、`reset_template`；新的 `api/templates.py` 汇总成统一接口；前端新增 `src/templates/TemplatesPage.tsx`。

**Spec:** `docs/superpowers/specs/2026-11-15-phase5b-templates-design.md`。

## Global Constraints

- 只用 `.venv/Scripts/python.exe`；全量 `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`；前端 `npx vitest run`、`npm run build`（已知偶发：`test_industry_detail_bounded_when_source_hangs`、BriefingPage 计时、SettingsRemount）。
- `ctx.conn` 只在 `ctx.lock` 内；写库前核对工作空间（`ctx.workspace_id` 在请求开始时取一次，写时不同就 409"工作空间已切换"）。
- 错误用 `ApiError`；全部接口要 `X-Panel-Token`。
- 不加依赖；不新增迁移（`templates` 表已存在）；只动 Files 列出的文件。
- 界面简体中文；提交说明结尾 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；不推送、不合并。

## Review Focus

1. 保存非法值（字数上限 0、要点条数 6、文本超 500 字、开关传字符串）→ 422，`field` 指向该项，原值不变。→ Task 1 `test_save_rejects_invalid_values`。
2. 恢复默认后再读取等于默认值且"已修改"为 false。→ Task 1 `test_reset_restores_defaults`。
3. 只改一项时其他项保留原值（合并保存）。→ Task 1 `test_save_merges_partial_params`。
4. 晨报原有接口与模板抽屉行为不变。→ Task 2 `test_briefing_template_endpoints_unchanged`。
5. 保存时切换了工作空间 → 409，不写入任何一边。→ Task 2 `test_save_workspace_switch_409`。

## 本计划替用户做的决定（写进 `phase3-decisions.md`，接 Q182）

| 编号 | 决定 | 原因 | 如果错了的代价 |
|---|---|---|---|
| Q182 | 字段定义 `FIELDS` 是 `list[dict]`：`{"key", "label", "type": "text"|"textarea"|"int"|"bool", "min"?, "max"?, "max_len"?, "help"?}`，写在各模板模块里 | 校验和表单用同一份定义 | 无 |
| Q183 | 统一保存函数签名 `save_template(conn, params: dict) -> dict`，非法值抛 `briefing.repo.TemplateError(field, message)`；`reset_template(conn) -> dict` | 晨报已有这个错误类型，接口层统一转 422 | 无 |
| Q184 | 尽调 / 行业研究字数上限范围 50–400，文本上限 500 字 | 设计 T2 | 无 |
| Q185 | 列表顺序固定：晨报、基金尽调、行业研究；`used_by` 文字分别为"晨报、午报、复盘、周报、月报""基金尽调报告""行业页分析、股票 / 基金的行业研究" | 设计 §1 | 无 |

---

### Task 1: 三个模板模块的字段定义、保存与恢复默认

**Files:**
- Modify: `backend/panel/briefing/repo.py`（加 `FIELDS`；`save_template` / `reset_template` 保持现有签名与行为）、`backend/panel/dd/template.py`、`backend/panel/industry_research/template.py`
- Test: `backend/tests/test_templates_modules.py`（新建）

**Interfaces:**
- 每个模块：`FIELDS: list[dict]`（按设计 §1 的可改项，顺序即表单顺序；晨报不含 `model`）；`DEFAULTS`（晨报用 `BUILTIN_PARAMS`，其他用 `DEFAULT_PARAMS`）；`get_template(conn)`（已有）；`save_template(conn, params) -> dict`：在当前值上合并 `params` 里属于 `FIELDS` 的键（其他键忽略），校验，写 `templates` 表（`builtin=1`，`updated_at=clock.stamp()`），返回与 `get_template` 同结构；`reset_template(conn) -> dict`：删行，返回默认。
- 校验规则：`int` 在 `[min, max]`（尽调、行业研究字数 50–400；晨报要点条数 3–5，沿用）；`text` / `textarea` 必须是字符串、去空格后长度 ≤ 500；尽调 `writing`、`tone` 不能为空（沿用 `_valid`），行业研究可以为空；`bool` 必须是布尔值。
- 晨报的 `get_template` 只在表里没有行时返回默认，已有行为不改。

- [ ] **Step 1: 写失败测试**：`test_fields_cover_editable_params`（三个模块 `FIELDS` 的 key 集合分别等于设计 §1 的项）、`test_save_merges_partial_params`、`test_save_rejects_invalid_values`（每个模块各一个非法值，断言 `TemplateError.field`，且库里原值不变）、`test_reset_restores_defaults`、`test_unknown_keys_ignored`。
- [ ] **Step 2–4：确认失败 → 实现 → 该文件与全量测试通过。**
- [ ] **Step 5: 提交** `feat(templates): field definitions, save and reset for built-in templates`。

### Task 2: 模板接口

**Files:**
- Create: `backend/panel/api/templates.py`
- Modify: `backend/panel/main.py`（挂路由，注意与 `/api/templates/briefing` 不冲突：通用路由用 `/api/templates`（列表）、`PUT /api/templates/{tid}`、`POST /api/templates/{tid}/reset`，`tid` 取 `briefing` / `dd.fund` / `industry.default`；晨报旧路由先注册，行为不变）、`desktop/launcher.py`（smoke 探测 `GET /api/templates` 返回 3 条）、`desktop/tests/test_launcher.py`
- Test: `backend/tests/test_api_templates.py`

**Interfaces:**
- `GET /api/templates` → `[{"id", "kind", "name", "used_by", "fields", "params", "defaults", "modified": bool, "updated_at": str | None, "model": "deepseek-flash"}]`，顺序按 Q185；`updated_at` 只在表里有行时给。
- `PUT /api/templates/{tid}` body：参数字典 → 返回该条（同列表项结构）；`TemplateError` → 422（`field`）；未知 `tid` → 404"模板不存在"；工作空间切换 → 409。
- `POST /api/templates/{tid}/reset` → 该条。

- [ ] **Step 1: 写失败测试**：`test_requires_token`、`test_list_three_templates_in_order`、`test_put_saves_and_marks_modified`、`test_put_invalid_422_with_field`、`test_reset_clears_modified`、`test_unknown_template_404`、`test_save_workspace_switch_409`、`test_briefing_template_endpoints_unchanged`（旧 GET/PUT/reset 仍返回原结构）。
- [ ] **Step 2–4（含 `desktop/tests`）。**
- [ ] **Step 5: 提交** `feat(templates): unified templates API`。

### Task 3: 前端模板模块

**Files:**
- Create: `frontend/src/templates/TemplatesPage.tsx`、`frontend/src/templates/TemplatesPage.test.tsx`
- Modify: `frontend/src/api/types.ts`、`frontend/src/shell/modules.ts`（"📝 模板"条目已存在、目前是占位：去掉 `phase`，让它渲染新页面）、`frontend/src/shell/Shell.tsx`（渲染模板页）及相关测试

**Interfaces:**
- 页面左侧列表：名称、"已修改"标签（`gold`）、用在哪里；右侧表单：按 `fields` 生成（`text` → Input，`textarea` → TextArea 带字数，`int` → InputNumber 带 min/max，`bool` → Switch），下方"模型：deepseek-flash"只读、"最后修改"时间；按钮"保存"（无改动时禁用）、"恢复默认"（`Modal.confirm`）。保存成功提示"已保存，之后生成的报告会使用新设置"；422 时在对应字段下显示错误。切换左侧模板时若有未保存改动先确认。

- [ ] **Step 1: 写失败测试**：`lists templates with modified tag`、`renders form from field definitions`、`saves changed values and shows success`、`shows field error on 422`、`reset asks for confirmation`、`warns before switching with unsaved changes`。
- [ ] **Step 2–4（`npx vitest run`、`npm run build`）。**
- [ ] **Step 5: 提交** `feat(templates): templates module page`。

### Task 4: 收尾

- [ ] 全量测试与构建；打包后直接运行 `dist/ResearchPanel/ResearchPanel.exe --smoke` 得到 `SMOKE OK`。
- [ ] Q182–Q185 及执行中新增的决定写进 `phase3-decisions.md`；更新 `PROGRESS.md`。
- [ ] 提交 `docs: progress after phase 5b part 3 (templates)`。
