# 投研面板 · 第 3 阶段「每日晨报 + DeepSeek 调用层 + 防幻觉 + K 线 MACD」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每个交易日 08:30（或之后第一次打开应用时）自动生成晨报：今日要点（AI）、持仓与关注的隔夜新闻（AI 标重要 / 一般 + 一句话影响）、宏观数据日历、隔夜市场、市场要闻前 10 条；所有 AI 文字里的数字都经程序核对，没有出处或对不上的标红，可一键删除；今日要点做自一致性复核。同时完成 K 线 MACD 副图与 5 / 15 / 30 / 60 分钟周期。

**Architecture:** 新增通用的 DeepSeek 调用层 `panel/llm/client.py`（OpenAI 兼容、流式、重试、token 计数、明确的错误文案）和防幻觉核心 `panel/ai/guard.py`（共用系统提示、编号来源表、数字抽取与核对、删除未核实数字、自一致性复核）。晨报由 `panel/briefing/` 组装：先在锁外取数（复用第 2 阶段适配函数与数据块机制，新增隔夜市场 / 宏观日历 / 快讯适配函数），把所有原始材料编成带编号的来源表，再分步调用模型、逐段核对数字，最后整份存入新表 `briefings`（原始材料、AI 输出、核对结果一起保存）。后台由第 2 阶段的 `JobRunner` 新增 `briefing` 任务触发。前端新增 📰 晨报模块页。

**Tech Stack:** 沿用第 2 阶段。不新增 Python 依赖（DeepSeek 用 `httpx` 直接调用，不引入 openai SDK）；前端不新增依赖。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md` —— §6.3 晨报、§8 DeepSeek 接入、§8.1 防幻觉规则、§9 第 3 步（"同时建好 DeepSeek 调用层、模板机制，以及第 8.1 节的防幻觉规则：提示词约束、来源编号、生成后数字校验"）、§4.1（关闭 DeepSeek 时 AI 部分置灰并说明原因）。另含用户 2026-10-30 追加的 MACD 与分钟周期需求，原计划 `docs/superpowers/plans/2026-10-30-phase2b-macd-minute-kline.md` 作为本计划 Task 9、Task 10 的需求来源。

## Global Constraints

- 沿用第 1、2 阶段全部约束（`docs/superpowers/plans/2026-10-30-phase2-archive.md` Global Constraints，`docs/superpowers/phase1-decisions.md`、`docs/superpowers/phase2-decisions.md`）：`ApiError` 错误体；`ctx.conn` 只在 `ctx.lock` 内访问；网络不在锁内；写库经工作空间守卫（第 2 阶段 `guarded_put` / `guarded_error` 模式）；外部数据只经 `panel/data/` 适配函数 + `fetch_frame` / `call_source`；**所有时间用 `panel/clock.py`（北京时间）**；界面文字简体中文；红涨绿跌；AKShare 固定 `==1.20.2`。
- DeepSeek（实测 2026-10-30 官方文档）：OpenAI 兼容，`POST {base_url}/chat/completions`，`base_url` 默认 `https://api.deepseek.com`；当前模型 id 为 `deepseek-flash`（文档注明目前由 DeepSeek-V4.1-Flash-1017 提供服务；文档没有可固定版本的模型 id）与 `deepseek-v4-pro`；`deepseek-chat` / `deepseek-reasoner` 已不在文档中。**用户决定（2026-10-30）：现阶段只用 `deepseek-flash`，不使用 `deepseek-v4-pro`。** 设置默认值 `llm.default_model` 改为 `deepseek-flash`，设置页与模板的候选项只有 `deepseek-flash`（仍允许手填，以便将来更换）。每次调用把响应里的 `model` 字段（服务端实际使用的模型名）记入用量表，若服务端换了版本可以看出来。模型名和 base_url 都可配置，调用层不得写死 DeepSeek 专有字段。不依赖 `response_format`（文档未说明支持），需要 JSON 时用提示词要求 + 程序解析 + 解析失败重试一次。
- 日志、错误信息、`source_status` 里不得出现 API Key、提示词原文、新闻正文或模型输出原文（第 1 阶段 logsafe 规则）。
- "外部大模型"开关关闭、未设置 Key、Key 无效（401）、余额不足（402）、超时：晨报**照常生成**数据部分（隔夜新闻列表、宏观日历、隔夜市场、市场要闻），所有 AI 部分显示原因（例如"外部大模型已在设置中关闭"），不报错。
- 防幻觉共用系统提示（`guard.SYSTEM_PROMPT`，所有调用都带，模板不能关）全文：

  ```
  你是证券研究助理。必须遵守：
  1. 只能使用【资料】中提供的内容。每个数字、日期、比例和事实性陈述后面都要紧跟来源编号，格式为 [n]，n 是资料编号；同一句引用多个来源写成 [1][3]。
  2. 资料里没有的信息，明确写"资料中未提及"，不推测，不用你自己的知识补充任何数字。
  3. 可以写观点和推理，但要与事实分开，并在句首标注"分析："。分析里出现的数字同样必须带来源编号。
  4. 不要编造来源编号；不要引用不存在的编号。
  ```
- 来源编号：每份晨报一张来源表，编号从 1 起连续。每条来源 = `{id, kind: "news"|"notice"|"announcement"|"market"|"macro"|"flash", title, time, text, url|null, fields: dict|null}`。数据类来源（隔夜市场一行、宏观日历一条）以"字段: 值"表格形式交给模型（§8.1 规则 2），`text` 为该表格的文本形式。
- 数字核对规则（`guard.verify`，§8.1 规则 4，程序做）：见 Task 2，口径写死在那里；界面统计"共 X 个数字，已核实 Y 个，未核实 Z 个"。
- 自一致性（§8.1 规则 5）：只对"今日要点"做，且仅当设置 `consistency.scenes` 含 `briefing_highlights`（默认含）。方法：一次独立复核调用。结果写入晨报并在界面显示"已做 / 未做自一致性检查"。
- 晨报时间窗：从"上一交易日 15:00（北京时间）"到生成时刻。周一的窗口从上周五 15:00 开始；节假日后第一天从节前最后一个交易日 15:00 开始。
- **上下文与 token 控制（spec §8.2）**，本阶段落地以下几项，后续阶段沿用同一套设施：
  - token 估算 `estimate_tokens(text) = ceil(len(text) / 1.5)`（保守）。
  - 场景预算（输入上限 / `max_tokens` 输出上限）：`briefing.classify`（每批）12000 / 2000；`briefing.highlights` 24000 / 1500；`briefing.review` 16000 / 1000。超出时用 `guard.select_sources` 按优先级挑选，记录被舍弃条数。
  - 送给模型的新闻 / 快讯 / 公告只含标题 + 规则抽取的关键句（含数字或标的关键词的句子优先，合计 ≤ 300 字，见 Task 2 `brief_text`）；全文仍完整保存在来源表里，引用可点开原文。
  - 结果缓存：键 = sha256(模型 + 完整消息)，命中直接复用，不再调用、不计入当日用量。
  - 用量记账：每次真实调用写一条（场景、模型、输入 / 输出 token、是否命中缓存、时间）；设置 `llm.daily_token_cap` 默认 3000000（0 = 不限），当日累计输入 + 输出 token 达到上限后，新调用直接返回 `LlmError("quota")`，文案"已达今日 token 上限（可在设置中调整）"。
- 晨报只在交易日生成（交易日历来自第 2 阶段 `market/calendar.py`）；每个工作空间每天自动生成最多一次；手动"重新生成"会覆盖当天那份（旧的整份保留在 `briefing_versions` 历史里，不删除原始数据）。

## Review Focus

1. **编造或改动的数字必须被拦下**：已知答案样例集里，正确数字核实通过，改了一位的数字、没有来源编号的数字、引用了不存在编号的数字都标为未核实；单位换算（"1.2 亿" 对来源 "120000000"）、四舍五入（"3.14%" 对 "3.1415%"）、百分数与小数（"25%" 对 "0.25"）判为核实。→ Task 2 `test_verify_known_answer_set`
2. **大模型不可用**（开关关闭 / 无 Key / 401 / 402 / 超时 / 返回非 JSON）：晨报仍生成数据部分，AI 部分写明原因，不崩溃、不卡在"生成中"。→ Task 4 `test_briefing_without_llm_still_has_data_sections`、`test_briefing_llm_error_reason_shown`
3. **节假日与周末**：不生成；节后第一天的新闻窗口从节前最后交易日 15:00 开始。→ Task 4 `test_window_after_holiday`、Task 5 `test_no_briefing_on_non_trading_day`
4. **08:30 时应用没开**：当天第一次打开时补生成；同一天同一工作空间不会生成两次（含两个触发同时到达）。→ Task 5 `test_catch_up_once_per_day`、`test_single_flight_generation`
5. **生成过程中切换工作空间**：生成结果不能写进另一个空间；新空间照常按自己的规则生成。→ Task 4 `test_generation_dropped_after_workspace_switch`
6. **资料太多（持仓多、新闻多）**：任何一次请求的估算输入都不超过该场景预算；被舍弃的资料条数在界面注明；重新生成同一天晨报时，已处理过的新闻命中缓存、不重复计费；达到每日上限后 AI 部分暂停并说明原因。→ Task 1 `test_daily_cap_blocks_calls`、`test_cache_hit_not_billed`，Task 4 `test_every_request_within_budget`、`test_regenerate_reuses_cache`

---

## 本计划替用户做的决定（交付时向用户说明）

- **E1 默认模型改为 `deepseek-flash`**：官方文档已改名，原默认 `deepseek-chat` 不再出现在文档中。按用户要求不使用 `deepseek-v4-pro`。
- **E2 "市场要闻"相关性排序用规则做，不调用模型**：按标的名称、代码、所属行业（股票取 `profile.industry`，基金 / ETF 取 `overview.fund_type` 与持仓穿透的行业）在标题和正文里的命中次数打分，同分按时间新的在前，取前 10 条。省 token，结果可解释。
- **E3 隔夜新闻的"重要 / 一般"和"一句话影响"由模型做**（spec 原文），每条影响句同样要带来源编号并经数字核对。
- **E4 自一致性用"复核调用"实现**（spec 允许的"让模型用不同提示复核一遍"），不做 2–3 次重复生成，省一半以上 token。
- **E5 "一键删除所有未核实数字"的做法**：把每个未核实数字（连同紧跟的单位）替换为"〔未核实数字已删除〕"，保留句子其余部分；原始输出仍保存在数据库里，可"恢复原文"。
- **E6 晨报导出（Word / PDF）和存入资料库检索放到第 5 阶段**：spec 写的是"格式同 6.5"，导出模块和资料库都属于第 5 阶段。本阶段晨报完整保存在本地数据库（原始材料 + AI 输出 + 核对结果），第 5 阶段直接为它建索引和导出。
- **E7 "结构化抽取"（§8.1 规则 3）放到第 5 阶段**：规则 3 针对上传文件和长文资料；晨报的来源是短新闻和数据表，本阶段直接按编号引用原文并核对。
- **E8 晨报模板只做"晨报"一个内置模板**，在晨报页的"模板设置"里修改（要点条数 3–5、口吻、关注重点、补充要求、使用的模型），可恢复默认。通用的模板管理界面（📝）在第 5 阶段。
- **E9 美元兑人民币用腾讯外汇行情**（`qt.gtimg.cn/q=fxUSDCNY`，与第 2 阶段 D1 同一个接口家族）：AKShare 的 `fx_spot_quote` 只有买卖价、没有涨跌。
- **E11 每日 token 上限默认 300 万**（可在设置中改为任意值或 0 = 不限）。按本阶段预算估算，一份晨报约 5–10 万 token，默认上限远高于日常用量，只防意外失控。
- **E10 MACD 与分钟周期按 `2026-10-30-phase2b-macd-minute-kline.md` 原样实施**（用户决定与第 3 阶段一起做）。

---

## 已实测的数据源（2026-10-30，本机）

| 用途 | 来源（函数，参数） | 列名（原样） |
|---|---|---|
| 宏观数据日历 | `ak.news_economic_baidu(date="YYYYMMDD")` | `日期, 时间, 地区, 事件, 公布, 预期, 前值, 重要性` |
| 财联社电报 | `ak.stock_info_global_cls(symbol="全部")`（最新约 20 条） | `标题, 内容, 发布日期, 发布时间` |
| 东方财富快讯 | `ak.stock_info_global_em()`（最新约 200 条） | `标题, 摘要, 发布时间, 链接` |
| 美股三大指数 | `ak.index_us_stock_sina(symbol=".DJI" / ".IXIC" / ".INX")`（全历史日线） | `date, open, high, low, close, volume, amount` |
| 富时 A50 期货 | `ak.futures_foreign_hist(symbol="CHA50CFD")`（日线） | `date, open, high, low, close, volume, position, s` |
| 黄金、原油 | `ak.futures_foreign_commodity_realtime(symbol=["GC", "CL"])` | `名称, 最新价, 人民币报价, 涨跌额, 涨跌幅, 开盘价, 最高价, 最低价, 昨日结算价, 持仓量, 买价, 卖价, 行情时间, 日期` |
| 10 年期美债 | `ak.bond_zh_us_rate(start_date="YYYYMMDD")` | 取 `日期, 美国国债收益率10年`（取最后两个非空值算变化，单位：百分点） |
| 美元兑人民币 | 腾讯 `https://qt.gtimg.cn/q=fxUSDCNY`（GBK，`~` 分隔，样例：`v_fxUSDCNY="310~美元人民币~USDCNY~6.6526~0~20261030175055~…~-0.0084~-0.13~…"`；下标以录制样例为准，实施者在 fixture 上确认现价 / 时间 / 涨跌 / 涨跌幅的下标） | — |
| 个股新闻 | 第 2 阶段 `akshare_stock.fetch_news(code)` | `title, content, published_at, source, url` |
| 基金 / ETF 公告 | 第 2 阶段 `akshare_fund.fetch_announcements(code)` | `title, date, report_id, category` |

不可用：`index_global_spot_em`（东方财富 push2，被拒）、`index_global_hist_sina` 不认中文名（不用）。

---

## 文件结构

```
backend/panel/
  migrations/004_llm.sql            # llm_usage, llm_cache
  migrations/005_briefing.sql       # briefings, briefing_versions, templates
  llm/service.py                    # call(): 预算断言、缓存、每日上限、用量记账
  api/llm.py                        # GET /api/llm/usage
  settings_store.py                 # llm.default_model 默认值改为 deepseek-flash
  llm/client.py                     # chat(): 流式、重试、usage、错误文案
  ai/__init__.py
  ai/guard.py                       # SYSTEM_PROMPT、Source、format_sources、extract_numbers、verify、strip_unverified、parse_json
  ai/consistency.py                 # review_highlights()
  data/briefing_sources.py          # 隔夜市场、宏观日历、快讯适配函数
  briefing/__init__.py
  briefing/window.py                # 时间窗计算
  briefing/collect.py               # 取数 → 来源表
  briefing/rank.py                  # 市场要闻规则排序
  briefing/generate.py              # 分步调用模型、核对、组装
  briefing/repo.py                  # 读写 briefings / versions / templates
  briefing/service.py               # 单飞、工作空间守卫、后台生成、状态
  api/briefing.py
  jobs/runner.py                    # + "briefing" 任务
frontend/src/
  briefing/BriefingPage.tsx         # 左：历史日期；右：当天晨报
  briefing/BriefingView.tsx         # 五个板块 + 顶部状态条
  briefing/AiText.tsx               # 渲染带 [n] 引用与红 / 黄标记的 AI 文字
  briefing/TemplateDrawer.tsx
  settings/SettingsPage.tsx         # 模型候选项
  archive/KlineChart.tsx            # Task 10（若抽取）
```

---

### Task 1: DeepSeek 调用层、默认模型、token 预算 / 缓存 / 用量记账

**Files:**
- Create: `backend/panel/llm/client.py`、`backend/panel/llm/service.py`、`backend/panel/migrations/004_llm.sql`、`backend/panel/api/llm.py`、`backend/tests/test_llm_client.py`、`backend/tests/test_llm_service.py`
- Modify: `backend/panel/settings_store.py`（`llm.default_model` → `"deepseek-flash"`；新增 `llm.daily_token_cap` 默认 `3000000`，整数，≥ 0）、`backend/panel/main.py`（挂路由）、`frontend/src/settings/SettingsPage.tsx`（`MODEL_OPTIONS = [{value:'deepseek-flash'}]`；"大模型"卡片增加"每日 token 上限"输入框和"今日用量 / 本月用量"显示）、相关已有测试中的默认值断言

**Interfaces:**
- Produces:
  - `class LlmError(Exception)`：属性 `kind: Literal["disabled","no_key","auth","balance","rate","timeout","server","bad_response"]`、`message: str`（中文，可直接展示）。文案：disabled "外部大模型已在设置中关闭"；no_key "尚未设置 API Key"；auth "API Key 无效"；balance "账户余额不足"；rate "请求过于频繁，请稍后重试"；timeout "大模型响应超时"；server "大模型服务暂时不可用"；bad_response "大模型返回内容无法解析"。
  - `@dataclass ChatResult(text: str, model: str, prompt_tokens: int | None, completion_tokens: int | None)`
  - `chat(settings: dict, api_key: str | None, messages: list[dict], *, model: str | None = None, temperature: float = 0.3, timeout_s: float = 120.0, on_delta: Callable[[str], None] | None = None, client: httpx.Client | None = None) -> ChatResult`：
    - 先检查 `net.llm_allowed(settings)`（否则 `LlmError("disabled")`）和 Key（否则 `no_key`）。
    - `POST {settings["llm.base_url"].rstrip('/')}/chat/completions`，body `{model, messages, temperature, stream}`；`on_delta` 非空时 `stream=true`，按 SSE 逐行解析 `data: {...}`（`choices[0].delta.content`），遇到 `data: [DONE]` 结束；否则非流式取 `choices[0].message.content`。
    - usage：非流式取响应 `usage`；流式取最后一个带 `usage` 的分片（没有则 `None`）。
    - HTTP 401→auth，402→balance，429→rate（重试），5xx→server（重试），超时→timeout（重试），重试最多 2 次，退避 1s、2s；不重试 auth / balance。
    - 客户端默认用 `net.httpx_client(settings)`（走代理设置），调用方可注入。
    - 日志只记模型名、耗时、token 数、错误种类。
    - 新增参数 `max_tokens: int | None`（非空时放入请求体）。
    - 输出被截断：响应 `finish_reason == "length"`（流式取最后分片的 `finish_reason`）时，`ChatResult.truncated = True`。`llm/service.call` 遇到截断自动用 2 倍 `max_tokens` 重试一次（不超过 8000）；仍截断则返回结果并让调用方把该段标为"输出不完整"，界面提示，不当作完整结果使用。
    - `ChatResult` 增加 `truncated: bool` 与 `served_model: str`（响应里的 `model` 字段）。
  - `estimate_tokens(text: str) -> int`（`ceil(len(text) / 1.5)`）；`estimate_messages(messages) -> int`。
  - `004_llm.sql`：
    ```sql
    CREATE TABLE llm_usage (id INTEGER PRIMARY KEY, at TEXT NOT NULL, scene TEXT NOT NULL, model TEXT NOT NULL,
      prompt_tokens INTEGER, completion_tokens INTEGER, estimated INTEGER NOT NULL, cached INTEGER NOT NULL);
    CREATE TABLE llm_cache (key TEXT PRIMARY KEY, model TEXT NOT NULL, text TEXT NOT NULL,
      prompt_tokens INTEGER, completion_tokens INTEGER, created_at TEXT NOT NULL);
    ```
  - `llm/service.py`：`call(ctx, scene: str, messages: list[dict], *, model: str | None = None, max_tokens: int, input_budget: int, use_cache: bool = True, on_delta=None) -> ChatResult`：
    1. 锁内读设置与 Key（`secrets.get_api_key(workspace_id)`）、记下 workspace_id。
    2. `estimate_messages(messages) > input_budget` → `ValueError`（调用方必须先用 `guard.select_sources` 控制资料量，这里是兜底断言）。
    3. 缓存：键 `sha256(model + json.dumps(messages, ensure_ascii=False, sort_keys=True))`；命中 → 记一条 `cached=1`、token 记 0 的用量，直接返回。
    4. 当日（北京时间）`SUM(prompt_tokens + completion_tokens)`（缺失时用估算值）≥ `llm.daily_token_cap`（> 0 时）→ `LlmError("quota")`。
    5. 锁外调用 `client.chat`；成功后在锁内经工作空间守卫写 `llm_usage`（usage 缺失时用估算值并 `estimated=1`）和 `llm_cache`。
  - `GET /api/llm/usage` → `{"today": {"tokens", "calls", "cached_calls"}, "month": {...}, "cap": int}`。
  - `LlmError` 增加 `kind="quota"`。

- [ ] **Step 1: 写失败测试**（用 `httpx.MockTransport`）

```python
def test_chat_non_stream_returns_text_and_usage(): ...
def test_chat_stream_concatenates_deltas_and_calls_on_delta(): ...   # 3 个 SSE 分片 + [DONE]
@pytest.mark.parametrize("status,kind", [(401,"auth"),(402,"balance")])
def test_chat_maps_errors_without_retry(status, kind): ...           # 只请求 1 次
def test_chat_retries_429_and_5xx_then_succeeds(): ...               # 第 3 次成功，共 3 次请求
def test_chat_disabled_and_no_key(): ...
def test_chat_never_logs_prompt(caplog): ...                         # 日志里没有消息原文
def test_default_model_is_deepseek_flash(): ...
def test_max_tokens_sent_when_given(): ...
def test_truncated_output_retried_with_larger_limit(ctx): ...  # finish_reason=length → 用 2 倍上限重试一次；仍截断 → truncated=True
# test_llm_service.py
def test_usage_recorded_per_call(ctx): ...
def test_cache_hit_not_billed(ctx): ...              # 第二次相同请求不发 HTTP，today.tokens 不增加
def test_daily_cap_blocks_calls(ctx): ...            # 累计达到上限 → LlmError("quota")，不发 HTTP
def test_cap_zero_means_unlimited(ctx): ...
def test_over_input_budget_raises(ctx): ...
def test_usage_written_to_original_workspace_only(ctx): ...
def test_usage_api(client): ...
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过（`pytest backend/tests/test_llm_client.py -q`，再全量）；前端 `npx vitest run` 通过
- [ ] **Step 5: 提交** `git commit -m "feat(llm): deepseek client, token budget, cache and usage ledger"`

---

### Task 2: 防幻觉核心：系统提示、来源表、数字核对

**Files:**
- Create: `backend/panel/ai/__init__.py`、`backend/panel/ai/guard.py`、`backend/tests/test_guard.py`、`backend/tests/fixtures/guard/known_answer.json`（样例集）

**Interfaces:**
- Produces:
  - `SYSTEM_PROMPT: str`（Global Constraints 全文）
  - `@dataclass Source(id: int, kind: str, title: str, time: str | None, text: str, url: str | None = None, fields: dict | None = None, keywords: list[str] = field(default_factory=list))`（`keywords` 由 Task 4 `collect` 填入相关标的的名称、代码、行业词，供 `brief_text` 使用）
  - `format_sources(sources: list[Source]) -> str`：每条输出为 `【资料 n】类型｜时间｜标题\n正文或"字段: 值"逐行`；数据类（`fields` 非空）只输出字段表。
  - `@dataclass NumberCheck(start: int, end: int, raw: str, value: float, unit: str, cited: list[int], status: Literal["verified","unverified"], reason: str | None)`；reason 取值：`"无来源编号"`、`"来源编号不存在"`、`"来源中未找到该数字"`。
  - `extract_numbers(text: str) -> list[tuple[int, int, str, float, str]]`：识别阿拉伯数字（含千分位逗号、小数、正负号）及紧随单位 `% ‰ 个百分点 bp 亿 万亿 万 千 元 美元 点 倍 手 股 次 年 月 日`。**排除**：引用标记 `[n]` 里的数字、行首列表序号（`1.`、`1、`、`（1）`）、"今日要点"等模板编号、紧接"分析："后的编号。日期 `2026-10-30`、`10月30日`、`10/30` 作为一个整体数字项，`unit="date"`。
  - `verify(text: str, sources: list[Source]) -> list[NumberCheck]`：
    - 引用归属：一个数字归属于它**所在句子**（以 `。！？；\n` 分句）里位于它之后的所有 `[n]`；句中只有在它之前的引用时也归属它们；句中没有引用 → `无来源编号`。
    - 引用了不存在的编号 → `来源编号不存在`。
    - 在被引用来源的 `text`（含 fields 文本）里抽出全部数字，换算成统一量纲后比较：`万亿=1e12, 亿=1e8, 万=1e4, 千=1e3`；百分数 `x%` 与小数 `x/100` 互相匹配，`个百分点`/`bp`（`1bp=0.01 个百分点`）互相匹配；容差为输出数字显示精度的半个单位（输出 "3.14" → 允许 ±0.005；输出 "3" → ±0.5），并且至少允许相对误差 1e-9。日期按年月日匹配（缺年份时只比月日）。
    - 任一被引用来源中找到匹配 → `verified`，否则 `来源中未找到该数字`。
  - `summary(checks) -> {"total","verified","unverified"}`
  - `strip_unverified(text: str, checks: list[NumberCheck]) -> str`：按 E5 把每个未核实数字（含单位）替换为 `〔未核实数字已删除〕`（从后往前替换，保持偏移正确）。
  - `parse_json(text: str) -> Any`：从模型输出中提取第一个 JSON 对象或数组（容忍 ```json 代码块和前后说明文字），失败抛 `ValueError`。
  - `brief_text(text: str, keywords: list[str], limit: int = 300) -> str`：送给模型用的规则抽取摘要（spec §8.2 第 10 条，短资料不调用模型抽取）：把正文按 `。！？；
` 分句，先选含数字或含 `keywords`（标的名称、代码、行业词）的句子，按原顺序拼接到 `limit` 字为止；不足时再按原顺序补其余句子；超出处加"…"。不改写句子内容，保证数字仍能在来源原文里找到。`format_sources` 对 `kind in ("news","notice","announcement","flash")` 的来源使用它；来源表本身保存全文。
  - `select_sources(sources: list[Source], budget_tokens: int, priority: Callable[[Source], tuple]) -> tuple[list[Source], int]`：按 `priority` 升序（越小越优先）逐条加入，直到 `estimate_tokens(format_sources(已选))` 将超过预算为止；返回（已选，舍弃条数）。保持已选来源原有编号不变（编号是整份晨报的全局编号）。

- [ ] **Step 1: 建样例集** `known_answer.json`：至少 20 条 `{text, sources, expect: [{raw, status, reason?}]}`，覆盖：正确引用、改一位数字、无引用、引用不存在编号、亿/万换算、百分数 vs 小数、四舍五入、"个百分点"与 bp、负数、日期、列表序号不计、`[n]` 内数字不计、同句多引用其中一个命中、分析句里的数字。
- [ ] **Step 2: 写失败测试**

```python
def test_verify_known_answer_set():          # 逐条比对 expect，全部一致
def test_extract_ignores_citation_and_list_markers():
    assert [n[2] for n in guard.extract_numbers("1. 茅台收涨 1.29%[2]")] == ["1.29%"]
def test_unit_conversion_yi_to_yuan(): ...   # "营收 1.2 亿元[1]" 对来源 "营业收入 120000000"
def test_strip_unverified_replaces_only_bad_numbers(): ...
def test_parse_json_tolerates_code_fence_and_prose(): ...
def test_system_prompt_contains_rules(): ... # 含 "[n]"、"资料中未提及"、"分析："
def test_select_sources_respects_budget_and_priority(): ...  # 预算内按优先级选，返回舍弃数，编号不变
def test_format_sources_briefs_long_news(): ...              # 新闻正文 ≤ 300 字，数据表不截
def test_brief_text_prefers_sentences_with_numbers_and_keywords(): ...  # 含数字 / 关键词的句子优先，且是原句
```

- [ ] **Step 3–5:** 确认失败 → 实现 → 确认通过 → 提交 `git commit -m "feat(ai): anti-hallucination guard: sources, number extraction and verification"`

---

### Task 3: 晨报数据适配函数

**Files:**
- Create: `backend/panel/data/briefing_sources.py`、`backend/tests/test_briefing_sources.py`、fixtures `backend/tests/fixtures/akshare/briefing_*.csv`、`backend/tests/fixtures/tencent/fx_usdcny.txt`
- Modify: `backend/panel/data/selfcheck.py`（注册以下全部，更新两个 key 集合测试）、`backend/panel/data/http_quotes.py`（加外汇解析，或在 briefing_sources 内复用其 GBK 解析）

**Interfaces:**
- Produces（均返回 `pd.DataFrame`，日期时间统一北京时间 `YYYY-MM-DD HH:MM` 或 `YYYY-MM-DD`）：
  - `fetch_us_indices()` → `name, symbol, date, close, change, pct`（3 行：道琼斯 / 纳斯达克 / 标普 500；用最后两行日线算涨跌）
  - `fetch_a50()` → 1 行 `name="富时中国A50期货", date, close, change, pct`
  - `fetch_commodities()` → 2 行 `name ("COMEX黄金"/"NYMEX原油"), price, change, pct, time`
  - `fetch_us10y()` → 1 行 `name="10年期美债收益率", date, value (百分数), change_bp`
  - `fetch_usdcny(client)` → 1 行 `name="美元兑人民币", price, change, pct, time`（腾讯，E9）
  - `fetch_macro_calendar(day: date)` → `time, region, event, actual, forecast, previous, importance`（`importance` 为整数；空值为 `None`）
  - `fetch_flash_news()` → `title, content, time, source ("财联社"/"东方财富"), url`（两个来源合并，按标题去重，时间倒序）
- 每个适配函数单独失败时抛异常（由 `call_source`/`fetch_frame` 记账），不影响其他。

- [ ] **Step 1: 录制样例**（第 2 阶段规则：证书路径变通、每次调用加超时、录制脚本不入库）
- [ ] **Step 2: 写失败测试**：每个函数一条列名 / 类型断言；另加
```python
def test_us_indices_change_from_last_two_rows(patch_ak): ...
def test_flash_news_dedup_by_title_and_sorted(patch_ak): ...
def test_usdcny_parse_fields(fake_http): ...     # 现价、涨跌、涨跌幅、时间
def test_macro_calendar_importance_int(patch_ak): ...
```
- [ ] **Step 3–5:** 确认失败 → 实现 → 确认通过 → 提交 `git commit -m "feat(data): overnight market, macro calendar and flash news adapters"`

---

### Task 4: 晨报组装与生成

**Files:**
- Create: `backend/panel/migrations/005_briefing.sql`、`backend/panel/briefing/{__init__,window,collect,rank,generate,repo,service}.py`、`backend/panel/ai/consistency.py`
- Test: `backend/tests/test_briefing_window.py`、`test_briefing_rank.py`、`test_briefing_generate.py`、`test_briefing_service.py`

**Interfaces:**
- `005_briefing.sql`（`004` 已被 Task 1 的 `004_llm.sql` 使用）：
  ```sql
  CREATE TABLE briefings (day TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL,
    window_start TEXT NOT NULL, window_end TEXT NOT NULL, model TEXT, prompt_tokens INTEGER,
    completion_tokens INTEGER, template_json TEXT NOT NULL, sources_json TEXT NOT NULL,
    content_json TEXT NOT NULL, error TEXT);
  CREATE TABLE briefing_versions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, archived_at TEXT NOT NULL,
    payload_json TEXT NOT NULL);
  CREATE TABLE templates (id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
    params_json TEXT NOT NULL, builtin INTEGER NOT NULL, updated_at TEXT NOT NULL);
  ```
  内置模板 `id="briefing"`, `params = {"highlight_count": 4, "tone": "简洁、客观，面向证券研究员", "focus": "持仓标的的风险与机会", "extra": "", "model": null}`（`model` 为空表示用设置里的默认模型）；`highlight_count` 只允许 3–5。
- `window.compute(cal: Calendar, now: datetime) -> tuple[datetime, datetime]`：起点为 `cal.last_trading_day(now.date() − 1 天)` 的 15:00，终点为 `now`（北京时间）。
- `collect.gather(ctx, now) -> Collected`：锁内快照持仓（数量 > 0，按账户顺序）与关注列表、设置、各标的行业信息（读第 2 阶段已缓存的 `profile` / `overview` / `industry` 块，不触发网络）；锁外调用：每只股票 `fetch_news`、每只基金 / ETF `fetch_announcements`（只保留时间窗内的条目）、`fetch_macro_calendar(今天)`（保留今天全部条目）、隔夜市场 5 个函数、`fetch_flash_news`（只保留时间窗内）。每个调用经 `fetch_frame`，失败记入 `Collected.errors[板块或标的]`（中文原因），不中断其他。产出带连续编号的 `sources: list[Source]` 和各板块原始条目（引用编号）。
- `rank.top_market_news(items, keywords: dict[str, list[str]], n=10) -> list[item]`：E2 规则；`keywords` 为每个标的的名称、代码、行业词。
- `generate.run(ctx, collected, template, settings, api_key) -> dict`（content），步骤：
  1. **持仓新闻分类**（有新闻的标的才调用；按 `briefing.classify` 预算动态分批，见下方"预算与精简"）：消息为 `SYSTEM_PROMPT` + 资料（该批新闻的来源）+ 指令"对每条新闻输出 JSON 数组 `[{"source": n, "importance": "重要"|"一般", "impact": "一句话说明对该持仓的影响，带来源编号"}]`"。`parse_json` 失败重试一次，仍失败则该批标为 AI 失败（原因 `大模型返回内容无法解析`），新闻照常列出。
  2. **今日要点**：资料 = 全部来源；指令按模板（条数、口吻、关注重点、补充要求）要求输出 JSON `[{"text": "..."}]`（每条带来源编号）。
  3. **自一致性复核**（`consistency.review_highlights(settings, api_key, sources, highlights) -> list[{"index", "consistent": bool, "reason": str}]`）：仅当 `briefing_highlights` 在 `consistency.scenes` 中；提示词要求逐条判断"该要点与所引资料是否一致、是否夸大或遗漏关键限定"，输出 JSON。
  4. 对每条 `impact` 和每条要点跑 `guard.verify`，结果随文字一起存。
  5. 任一步 `LlmError`：记录原因到对应板块，其余继续；模型完全不可用时跳过所有 AI 步骤。
  - **预算与精简（spec §8.2）**：所有模型调用都经 `llm.service.call`（场景名与预算见 Global Constraints）。新闻分类按批控制在 `briefing.classify` 预算内（批大小按估算 token 动态切分，而非固定 30 条）。今日要点**不送全部原文**，只送精简资料：被判为"重要"的持仓新闻（含其影响句与原编号）、市场要闻前 10、重要性 ≥ 2 的宏观事件、隔夜市场表；仍超预算时用 `guard.select_sources`，优先级：持仓"重要"新闻 < 隔夜市场 < 宏观 < 市场要闻 < 关注标的新闻（越前越优先），时间新的优先。复核调用只送要点所引用的来源。每次舍弃的条数写入 content（`omitted: {"classify": n, "highlights": n, "review": n}`）。`content` 另记 `usage: {"prompt_tokens","completion_tokens","calls","cached_calls"}`（本份晨报合计）。
  - `content` 结构：`{"highlights": {"items": [{"text","checks","consistent","consistency_reason"}], "error": str|null, "consistency_done": bool}, "holdings": [{"instrument", "group": "持仓"|"关注", "news": [{"source", "title","time","url","importance","impact","checks"}], "error": str|null}], "macro": {"items": [...], "error"}, "overnight": {"items": [...], "error"}, "market_news": {"items": [...], "error"}, "verification": {"total","verified","unverified"}}`；`holdings` 先持仓（按账户分组顺序）后关注；没有新闻的标的 `news=[]`（界面显示"无新闻"）。
- `repo`：`get(conn, day)`、`list_days(conn, limit=60)`、`save(conn, day, record)`（已存在则先把旧记录整份写入 `briefing_versions`）、`get_template(conn, "briefing")`（无则返回内置默认）、`save_template(conn, params)`（校验 3 ≤ highlight_count ≤ 5，tone/focus/extra 各 ≤ 500 字）、`reset_template(conn)`。
- `service`：`generate_in_background(ctx, day, reason: "auto"|"manual") -> bool`（单飞键 `(workspace_id, day)`；已在生成中返回 False）、`status(ctx, day) -> {"state": "idle"|"running"|"done"|"error", "started_at", "message"}`、写库走工作空间守卫（开始时记下 workspace_id，写前在锁内比对，不同则丢弃）。状态 `running` 时 `briefings.status="running"` 先写一行占位，完成后覆盖为 `"done"`（AI 部分失败也是 done，原因在 content 里）或 `"error"`（取数全部失败）。

- [ ] **Step 1: 写失败测试**（模型调用全部用假 `chat`；取数用 fixture 假适配函数）

```python
def test_window_regular_day(): ...                 # 周二 08:30 → 周一 15:00 起
def test_window_after_holiday(): ...               # 节后第一天 → 节前最后交易日 15:00 起
def test_rank_top10_by_keyword_hits_then_time(): ...
def test_holdings_order_and_no_news_listed(): ...  # 持仓在前、关注在后；无新闻的标的 news=[]
def test_sources_numbered_consecutively_and_referenced(): ...
def test_briefing_without_llm_still_has_data_sections(): ...   # 关闭大模型：macro/overnight/market_news 有数据，highlights.error="外部大模型已在设置中关闭"
def test_briefing_llm_error_reason_shown(): ...    # 402 → 各 AI 板块 error="账户余额不足"
def test_bad_json_retried_once_then_reported(): ...
def test_numbers_in_ai_text_verified(): ...        # 假模型输出一个对、一个错的数字 → checks 正确、verification 统计正确
def test_consistency_skipped_when_scene_disabled(): ...
def test_regenerate_archives_previous_version(): ...
def test_single_flight_generation(): ...           # 两次并发触发只生成一次
def test_generation_dropped_after_workspace_switch(): ...
def test_template_validation(): ...                # highlight_count=6 → 422 字段错误
def test_every_request_within_budget(): ...        # 构造 40 只持仓 × 50 条新闻：每次 call 的估算输入 ≤ 场景预算，omitted 正确
def test_highlights_receive_digest_not_raw_news(): ...  # 要点调用的资料里没有"一般"新闻原文
def test_regenerate_reuses_cache(): ...            # 同一天重新生成：未变化的新闻批次命中缓存，不发请求
def test_quota_reached_reason_shown(): ...         # LlmError("quota") → AI 板块 error 为上限文案，数据板块照常
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过（`pytest backend/tests/test_briefing_*.py -q`，再全量）
- [ ] **Step 5: 提交** `git commit -m "feat(briefing): collect sources, generate with verification and consistency review"`

---

### Task 5: 晨报 API 与定时任务

**Files:**
- Create: `backend/panel/api/briefing.py`、`backend/tests/test_briefing_api.py`
- Modify: `backend/panel/main.py`（挂路由）、`backend/panel/jobs/runner.py`（新增任务）、`backend/tests/test_jobs.py`

**Interfaces:**
- API：
  - `GET /api/briefings` → `{"days": [{"day","status","created_at","verification"}]}`（倒序，最多 60 天）
  - `GET /api/briefings/{day}` → 整份记录（`content`、`sources`、`template`、`model`、tokens、`window_start/end`、`status`、`error`）；不存在 404 "当天没有晨报"
  - `POST /api/briefings/{day}/generate` → 202 `{"started": bool}`；`day` 只能是今天（北京时间），否则 422；非交易日 422 "今天不是交易日"
  - `GET /api/briefings/{day}/status` → `service.status`
  - `POST /api/briefings/{day}/strip-unverified` → 返回更新后的记录（在 content 里保存 `stripped: true` 和每段的 `stripped_text`，原文保留）；`POST /api/briefings/{day}/restore` 撤销
  - `GET /api/templates/briefing`、`PUT /api/templates/briefing`、`POST /api/templates/briefing/reset`
- `JobRunner` 新任务 `"briefing"`：交易日、当前北京时间 ≥ 设置 `briefing.time`、当前工作空间当天没有 `status in ("running","done")` 的晨报 → `generate_in_background(reason="auto")`。启动后第一次 tick 也按这个规则补跑（应用 10:00 才打开也会生成当天晨报）。"联网取数"关闭时跳过（晨报的数据部分依赖联网）。

- [ ] **Step 1: 写失败测试**

```python
def test_list_and_get_briefing(client): ...
def test_generate_only_today_and_trading_day(client): ...
def test_strip_and_restore(client): ...
def test_template_get_put_reset(client): ...
def test_no_briefing_on_non_trading_day(runner_at): ...
def test_briefing_job_runs_after_configured_time(runner_at): ...    # 08:29 不跑，08:31 跑
def test_catch_up_once_per_day(runner_at): ...                      # 10:00 首次 tick 跑一次；之后 tick 不再跑
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过
- [ ] **Step 5: 提交** `git commit -m "feat(briefing): api endpoints and scheduled generation"`

---

### Task 6: 前端晨报页

**Files:**
- Create: `frontend/src/briefing/{BriefingPage,BriefingView,AiText}.tsx`、`frontend/src/briefing/BriefingPage.test.tsx`、`frontend/src/briefing/AiText.test.tsx`
- Modify: `frontend/src/shell/Shell.tsx`（📰 模块渲染 `BriefingPage`）、`frontend/src/shell/modules.ts`、`frontend/src/api/types.ts`

**Interfaces / 内容:**
- 页面布局：左侧历史日期列表（今天在最上，显示核实统计小标签），右侧当天晨报。没有今天的晨报时显示"今天的晨报尚未生成"+"立即生成"按钮（非交易日显示"今天不是交易日"）。
- 顶部状态条：生成时间、时间窗（"新闻范围：10-29 15:00 – 10-30 08:30"）、模型、本份晨报 token 数（含"缓存命中 N 次"）、有资料因篇幅未送给模型时显示"另有 N 条资料因篇幅未送给模型"、"共 X 个数字，已核实 Y 个，未核实 Z 个"、"已做 / 未做自一致性检查"、按钮"重新生成"（确认框）、"删除所有未核实数字" / "恢复原文"、"模板设置"。生成中显示进度提示并每 2 秒轮询 `status`，完成后刷新。
- 五个板块按 spec 顺序：今日要点 → 我的持仓 · 隔夜相关新闻（按"持仓 / 关注"分组，每个标的一个小节；无新闻显示"无新闻"；每条新闻：重要 / 一般标签、标题（可点开原文）、时间、AI 影响句）→ 今日 / 今晚宏观数据日历（表格：时间、地区、事件、公布、预期、前值、重要性星级）→ 隔夜市场（卡片：名称、价格 / 收益率、涨跌、涨跌幅，红涨绿跌；10 年美债显示 bp 变化）→ 市场要闻（10 条，标题、来源、时间，可展开正文与原文链接）。某板块 `error` 非空时显示原因（例如"外部大模型已在设置中关闭"），不影响其他板块。
- `AiText`：把 `[n]` 渲染成可点击上标，点击弹出来源卡（类型、标题、时间、正文片段 / 字段表、"打开原文"）；未核实数字加红色下划线背景，悬停显示原因；`consistent === false` 的要点整条加黄色底并显示复核理由；`stripped` 时显示 `stripped_text`。
- 外链打开方式沿用第 2 阶段（`window.open`）。

- [ ] **Step 1: 写失败测试**

```tsx
it('显示五个板块且顺序正确', ...)
it('引用编号可点开来源卡', ...)
it('未核实数字标红并显示原因', ...)
it('复核不一致的要点标黄', ...)
it('大模型关闭时 AI 板块显示原因，数据板块照常', ...)
it('删除未核实数字后显示替换文本，恢复后显示原文', ...)
it('生成中轮询状态，完成后刷新', ...)
it('无新闻的标的显示"无新闻"', ...)
```

- [ ] **Step 2–4:** 确认失败 → 实现 → `npx vitest run`、`npm --prefix frontend run build` 通过
- [ ] **Step 5: 提交** `git commit -m "feat(ui): morning briefing page with citations and verification marks"`

---

### Task 7: 前端模板设置

**Files:**
- Create: `frontend/src/briefing/TemplateDrawer.tsx`、`frontend/src/briefing/TemplateDrawer.test.tsx`

**内容:** antd `Drawer`：要点条数（3 / 4 / 5）、口吻、关注重点、补充要求（多行，≤ 500 字）、模型（空 = 用设置默认；可选 `deepseek-flash` 或手填）；"保存"、"恢复默认"（确认框）；字段错误显示在对应输入框下（后端 422 的 `field`）。注明"防幻觉规则始终生效，不能在模板里关闭"。

- [ ] **Step 1: 写失败测试**：保存成功、422 字段错误显示、恢复默认需确认。
- [ ] **Step 2–4:** 确认失败 → 实现 → 通过
- [ ] **Step 5: 提交** `git commit -m "feat(ui): briefing template drawer"`

---

### Task 8: 防幻觉端到端验收

**Files:**
- Create: `backend/tests/test_briefing_e2e.py`

**内容:** 用 Task 3 的 fixture 作为全部数据源、用脚本化的假模型（按调用顺序返回预设输出，其中故意包含：1 个正确数字、1 个改过的数字、1 个无引用数字、1 个引用不存在编号的数字、1 个复核判为不一致的要点、1 次非 JSON 输出），跑一遍 `service` 完整生成，断言：最终记录的 `verification` 统计与预期完全一致；每个未核实数字的 `reason` 正确；不一致要点被标记；非 JSON 那一批按"重试一次后报告"处理；`strip-unverified` 后文本中不再出现被拦下的数字；日志里没有出现任何新闻正文或模型输出原文。（§8.1 规则 7）

- [ ] **Step 1: 写测试 → Step 2: 运行，若失败则修正前面任务的实现直至通过 → Step 3: 提交** `git commit -m "test(briefing): end-to-end anti-hallucination acceptance"`

---

### Task 9: 后端分钟 K 线数据集与 MACD

完整需求见 `docs/superpowers/plans/2026-10-30-phase2b-macd-minute-kline.md` 的 **Global Constraints、Review Focus 和 Task 1**（逐字执行，文件、接口、测试、提交信息都以该文件为准）。补充：分钟数据集的 `max_age` 按交易时段计算时使用 `panel/clock.py` 与 `market/calendar.py`。

- [ ] 按该文件 Task 1 的 Step 1–6 执行，提交 `git commit -m "feat(archive): minute kline datasets and MACD"`

---

### Task 10: 前端周期选择与 MACD 副图

完整需求见 `docs/superpowers/plans/2026-10-30-phase2b-macd-minute-kline.md` 的 **Task 2**（Step 1–4、6 由实施者做；Step 5 实机检查由控制器做）。

- [ ] 按该文件 Task 2 执行，提交 `git commit -m "feat(ui): kline period selector and MACD panel"`

---

### Task 11: 数字快照历史（spec §7.3）

**Files:**
- Create: `backend/panel/migrations/006_snapshots.sql`、`backend/panel/archive/snapshots.py`、`backend/tests/test_snapshots.py`
- Modify: `backend/panel/jobs/runner.py`（收盘后任务末尾调用）、`backend/panel/api/archive.py`（新增只读接口）

**Interfaces:**
- `006_snapshots.sql`：
  ```sql
  CREATE TABLE snapshots (kind TEXT NOT NULL, code TEXT NOT NULL, dataset TEXT NOT NULL, day TEXT NOT NULL,
    payload_json TEXT NOT NULL, source TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY (kind, code, dataset, day));
  ```
- 需要记快照的"只有当前值"数据集（其余为完整历史序列，不记）：股票 / ETF 的 `quote`（只记收盘后那一份）、股票 `valuation` 的最新一行、基金 / ETF 的 `ranking`、`overview`、`estimate`（当天最后一次估算值，附当天公布的实际单位净值以便日后算偏差）、市场级 `managers`（只记与持仓 / 关注相关的经理行）。
- `snapshots.record_daily(ctx, day: date) -> int`：对持仓（数量 > 0）与关注的每个标的，把上述数据集当前缓存的值写一行；`(kind, code, dataset, day)` 已存在则跳过（只增不改，重复运行无副作用）；写库经工作空间守卫；不触发任何网络请求（只读本地已缓存的块）。返回写入行数。
- `JobRunner` 收盘后任务（第 2 阶段 `post_close`）成功后调用 `record_daily(ctx, 当天)`；补跑时用补跑对应的交易日。
- `GET /api/archive/{id}/snapshots/{dataset}?limit=250` → `[{day, data, source}]`（倒序）。第 3 阶段不做界面，第 4 阶段的提醒与监控使用。

- [ ] **Step 1: 写失败测试**

```python
def test_record_daily_writes_current_only_datasets(ctx): ...   # kline/nav 不写；ranking/overview/estimate 写
def test_record_daily_is_append_only_and_idempotent(ctx): ...  # 同一天跑两次行数不变，旧值不被改
def test_record_daily_no_network(ctx, monkeypatch): ...        # 适配函数被调用即失败
def test_post_close_triggers_snapshot(runner_at): ...
def test_snapshot_written_to_original_workspace_only(ctx): ...
def test_snapshots_api(client): ...
```

- [ ] **Step 2–4:** 确认失败 → 实现 → 确认通过
- [ ] **Step 5: 提交** `git commit -m "feat(archive): append-only daily snapshots for current-value datasets"`

---

### Task 12: 打包、冒烟与实机检查

**Files:**
- Modify: `desktop/launcher.py` `_smoke()`（额外请求 `GET /api/briefings` 与 `GET /api/templates/briefing` 并断言 200）、`packaging/research_panel.spec`（如有遗漏模块）

- [ ] **Step 1:** `.venv/Scripts/python.exe -m pytest -q`、`cd frontend && npx vitest run`、`npm --prefix frontend run build` 全部通过
- [ ] **Step 2:** `powershell -ExecutionPolicy Bypass -File packaging/build.ps1`，再 `powershell -ExecutionPolicy Bypass -File packaging/smoke_test.ps1`，预期 `SMOKE OK`（构建前确认 `dist\ResearchPanel\ResearchPanel.exe` 没有在运行）
- [ ] **Step 3: 实机检查（控制器做）**：临时数据目录 + 真实数据源：(a) 关闭"外部大模型"生成一次晨报，确认四个数据板块有内容、AI 板块显示原因；(b) 若用户已在设置里填了 DeepSeek Key，则在用户同意后用真实模型生成一次，抽查 3 个已核实数字确实能在来源里找到、未核实数字确实标红；(c) MACD：按 2b 计划 Task 2 Step 5 检查 7 个周期。明暗主题各看一次。
- [ ] **Step 4: 提交** `git commit -m "chore: package phase 3"`
