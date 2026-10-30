# 投研面板 · 第 2b 阶段「K 线 MACD 与分钟周期」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 股票和 ETF 档案的 K 线图下方增加 MACD 副图；周期在现有"日 / 周 / 月"之外增加"60 分 / 30 分 / 15 分 / 5 分"。

**Architecture:** 分钟 K 线由新适配函数经新浪 `stock_zh_a_minute` 取回，作为四个新数据集（`kline_60m`、`kline_30m`、`kline_15m`、`kline_5m`）走第 2 阶段已有的数据块机制（缓存、后台刷新、工作空间守卫、"更新于"）。MACD 在后端 `archive/metrics.py` 里用纯函数从收盘价计算，随 K 线行一起返回（每行多 `dif`、`dea`、`macd` 三个字段），所以任何周期都自动有 MACD，不需要额外数据源。

**Tech Stack:** 沿用第 2 阶段（FastAPI、SQLite、AKShare 1.20.2、React 19、antd 6、ECharts 5.6.0）。不新增依赖。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md` §6.2（原文为"K 线（日、周、月）"，本计划按用户 2026-10-30 的新要求扩展分钟周期与 MACD）。前置：第 2 阶段已合并（`docs/superpowers/plans/2026-10-30-phase2-archive.md`、`docs/superpowers/phase2-decisions.md`）。

## Global Constraints

- 沿用第 2 阶段全部约束：外部数据只经 `panel/data/` 适配函数 + `fetch_frame`/`call_source`；网络不在 `ctx.lock` 内；写库经 `guarded_put`/`guarded_error`；所有时间用 `panel/clock.py`（北京时间）；界面文字简体中文；红涨绿跌。
- 只有股票和 ETF 有 K 线与 MACD；场外基金不变。
- MACD 参数固定为 (12, 26, 9)。公式：`EMA_n(t) = EMA_n(t-1) + 2/(n+1) × (close_t − EMA_n(t-1))`，首个 EMA 取第一根 K 线收盘价；`DIF = EMA12 − EMA26`；`DEA = EMA9(DIF)`（首值取第一个 DIF）；`MACD 柱 = 2 × (DIF − DEA)`（国内行情软件口径）。在该周期**全部**已取回的 K 线上连续计算后再按显示区间截取，不在截取后的片段上重新起算。
- 分钟周期：`60m`、`30m`、`15m`、`5m`，新浪 `stock_zh_a_minute(symbol="sh600519", period="60"|"30"|"15"|"5", adjust=...)`：股票 `adjust="qfq"`，ETF `adjust=""`。返回列 `day, open, high, low, close, volume, amount`（`day` 形如 `2026-10-30 15:00:00`），每次最多 1970 根（实测约：5 分 2 个月、15 分半年、30 分 1 年、60 分 2 年）。输出统一为第 2 阶段 K 线行格式，`date` 字段为 `YYYY-MM-DD HH:MM`。
- 分钟数据集刷新：交易时段内 `max_age = 5 分钟`（盘中打开时过期就后台刷新）；非交易时段 `max_age = 1 天`，收盘后任务一并刷新。
- 分钟周期不提供"叠加沪深 300"（开关置灰并提示"仅日 / 周 / 月可叠加"）。

## Review Focus

1. **MACD 在截取片段上重新起算会和行情软件对不上** → 必须先在全序列上算再截取。→ Task 1 `test_macd_computed_on_full_series_before_slice`
2. **K 线有空值（停牌、腾讯备用源缺列）**：`close` 为空的行跳过、不让 EMA 变成 NaN 往后传染；返回的 `dif/dea/macd` 对该行为 `None`。→ Task 1 `test_macd_skips_missing_close`
3. **K 线太短**（新股、分钟数据不足 26 根）：不报错，前面不足的部分照常按公式算（首值即收盘价），界面正常显示。→ Task 1 `test_macd_short_series`
4. **分钟数据源失败**：只影响分钟周期的图，日 / 周 / 月照常；切到失败的周期显示"数据暂不可用 + 重试"。→ Task 1 `test_minute_dataset_error_isolated`
5. **周期切换时 MACD 副图和主图的时间轴必须对齐**（同一组横坐标、联动缩放）。→ Task 2 `MACD 副图与 K 线共用横轴并联动缩放`

---

### Task 1: 后端：分钟 K 线数据集与 MACD

**Files:**
- Modify: `backend/panel/data/akshare_stock.py`（新增 `fetch_minute_kline`）、`backend/panel/archive/metrics.py`（新增 `macd`）、`backend/panel/archive/datasets.py`（新增 4 个数据集，stock 与 etf 都有）、`backend/panel/api/archive.py`（`period` 参数扩展 + 附带 MACD）、`backend/panel/jobs/runner.py`（收盘后刷新包含分钟数据集——若 `daily=True` 已自动包含则不改）、`backend/panel/data/selfcheck.py`（注册 `minute_kline`，样例 `600519`、`period="60"`）
- Test: `backend/tests/test_metrics.py`、`backend/tests/test_akshare_stock.py`、`backend/tests/test_archive_api.py`；新 fixture `backend/tests/fixtures/akshare/stock_minute_60.csv`、`etf_minute_5.csv`（录制，各取 300 行）

**Interfaces:**
- Produces:
  - `akshare_stock.fetch_minute_kline(code: str, kind: Literal["stock","etf"], period: Literal["60","30","15","5"]) -> pd.DataFrame`，列 `date, open, high, low, close, volume, amount, turnover`（`turnover` 恒为 `None`；`date` 为 `YYYY-MM-DD HH:MM`），`attrs["source"] = "sina"`。ETF 的前缀用 `classify.fund_exchange`。
  - `metrics.macd(rows: list[dict], fast=12, slow=26, signal=9) -> list[dict]`：返回与输入等长的新列表，每行在原字段上加 `dif`、`dea`、`macd`（`close` 为空的行三者为 `None`，且不参与 EMA 递推）；数值保留 4 位小数。
  - 数据集：`kline_60m`、`kline_30m`、`kline_15m`、`kline_5m`（stock 与 etf），`max_age` 由一个函数按交易时段返回（盘中 5 分钟，否则 1 天），`daily=True`。
  - API：`GET /api/archive/{id}/blocks/kline?period=day|week|month|60m|30m|15m|5m`。`60m/30m/15m/5m` 读对应分钟数据集；所有周期返回的行都经 `metrics.macd` 附带 `dif/dea/macd`（周 / 月在重采样**之后**算 MACD）。未知 period 仍是 422。

- [ ] **Step 1: 录制样例**（规则同第 2 阶段：证书路径变通、每次调用加超时、脚本不入库）。
- [ ] **Step 2: 写失败测试**

```python
def test_macd_known_values():
    rows = [{"date": f"d{i}", "close": c} for i, c in enumerate([10, 11, 12, 11, 13])]
    out = metrics.macd(rows)
    assert out[0]["dif"] == 0 and out[0]["dea"] == 0 and out[0]["macd"] == 0
    # 手算：EMA12_1 = 10 + 2/13*(11-10) = 10.153846；EMA26_1 = 10 + 2/27*1 = 10.074074
    assert out[1]["dif"] == pytest.approx(0.0798, abs=1e-4)

def test_macd_computed_on_full_series_before_slice(client, ...):
    # 同一份 kline，API 返回的最后 30 行的 dif，必须等于对全序列算 macd 后的最后 30 行
def test_macd_skips_missing_close():
    rows = [{"close": 10}, {"close": None}, {"close": 11}]
    out = metrics.macd(rows)
    assert out[1]["dif"] is None and out[2]["dif"] is not None
def test_macd_short_series():   # 3 根 K 线不报错，长度一致
def test_fetch_minute_kline_normalizes(patch_ak): ...   # 列名、date 格式、stock 用 qfq、etf 用 ""
def test_minute_dataset_error_isolated(client, fake_fetch):
    # 60m 适配函数抛错 → period=60m 返回 status="error"；period=day 仍 ok
def test_week_macd_after_resample(client, ...): ...      # 周 K 的 dif 基于周收盘价
def test_kline_period_unknown_422(client): ...           # period=1m → 422
```

- [ ] **Step 3: 运行确认失败**：`.venv/Scripts/python.exe -m pytest backend/tests/test_metrics.py backend/tests/test_akshare_stock.py backend/tests/test_archive_api.py -q`
- [ ] **Step 4: 实现**
- [ ] **Step 5: 运行确认通过**，再跑全量 `pytest -q`
- [ ] **Step 6: 提交** `git commit -m "feat(archive): minute kline datasets and MACD"`

---

### Task 2: 前端：周期选择与 MACD 副图

**Files:**
- Modify: `frontend/src/archive/stock/OverviewTab.tsx`（股票）、`frontend/src/archive/fund/OverviewTab.tsx`（ETF 的 K 线部分，若 ETF 没有 K 线图则复用股票的 K 线组件）；如两处 K 线逻辑重复，抽成 `frontend/src/archive/KlineChart.tsx` 共用
- Test: `frontend/src/archive/stock/StockTabs.test.tsx`（及 ETF 对应测试）

**Interfaces:**
- Consumes: Task 1 的 `kline?period=...`（每行带 `dif/dea/macd`）
- 内容：
  - 周期按钮依次为：`5 分 / 15 分 / 30 分 / 60 分 / 日 / 周 / 月`，默认"日"；记住用户上次选的周期（`localStorage`，键 `rp.klinePeriod`，读写包 try/catch）。
  - 图分三栏，共用横轴：上为 K 线（蜡烛），中为成交量，下为 MACD 副图（DIF 线、DEA 线、MACD 柱：柱 ≥ 0 红、< 0 绿），图例写"MACD(12,26,9)"；`dataZoom` 同时作用于三栏，默认显示最近约 120 根。
  - 分钟周期横轴标签显示 `MM-DD HH:mm`，日 / 周 / 月显示日期。
  - 分钟周期时"叠加沪深 300"开关置灰，提示"仅日 / 周 / 月可叠加"；从分钟切回日线时恢复用户之前的开关状态。
  - 数据块照常经 `DataBlock`（加载中 / 出错重试 / 更新于）；分钟周期出错只影响图本身。

- [ ] **Step 1: 写失败测试**

```tsx
it('周期按钮包含 5/15/30/60 分与日周月，点击请求对应 period', ...)
it('MACD 副图使用 dif/dea/macd，柱子红涨绿跌', ...)          // 断言 setOption 的 series
it('MACD 副图与 K 线共用横轴并联动缩放', ...)                 // 断言 dataZoom.xAxisIndex 覆盖三栏
it('分钟周期禁用沪深 300 叠加并提示', ...)
it('记住上次选择的周期', ...)
```

- [ ] **Step 2–4:** 确认失败 → 实现 → `npx vitest run` 与 `npm --prefix frontend run build` 通过
- [ ] **Step 5: 实机检查（控制器做）**：临时数据目录 + 真实数据源，打开一只股票和一只 ETF，逐个切换 7 个周期，确认 K 线、成交量、MACD 都有数据且横轴对齐；随机挑一个时点，和常用行情软件的 MACD 数值对比，误差应只在小数点后两位以内（早期数据因 EMA 起点不同可能略有差异）。
- [ ] **Step 6: 提交** `git commit -m "feat(ui): kline period selector and MACD panel"`
