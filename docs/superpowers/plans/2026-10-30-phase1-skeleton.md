# 投研面板 · 第 1 阶段「骨架」实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出一个能在 Windows 上安装和运行的桌面应用骨架，包括：C 布局、工作空间、设置（DeepSeek Key、代理、功能开关）、标的搜索、持仓流水和关注列表、AKShare 适配层、本地存储，以及安装包和免安装版。

**Architecture:** Python 后端（FastAPI，只监听 127.0.0.1 的随机端口，每次启动生成一个访问令牌）由 `desktop/launcher.py` 在后台线程里启动，pywebview 打开窗口加载 React 前端。前端打包后由 FastAPI 以静态文件方式提供。每个工作空间是一个独立目录（`app.db` + `files/` + `index/` + `logs/`），密钥存在 Windows 凭据管理器里。所有 AKShare 调用都经过 `panel/data/source.py`，统一做限速、重试和错误包装。

**Tech Stack:** Python 3.12、FastAPI、uvicorn、SQLite（标准库 sqlite3）、AKShare（固定版本）、keyring、httpx、pywebview、pystray、PyInstaller、Inno Setup 6；React 18 + TypeScript + Vite、Ant Design 5、TanStack Query、Vitest。

**Spec:** `docs/superpowers/specs/2026-10-29-research-panel-design.md`

本计划只覆盖设计文档第 9 节的第 1 步，以及第 6 步"从第 1 步起就要保证打包能通过"。第 2–5 步各自另写计划。

## Global Constraints

- 操作系统：Windows 11；安装时**不需要管理员权限**（按用户安装，不写系统目录，不写 HKLM）。另外提供免安装 zip 版。
- Python 用 `py -3.12` 建虚拟环境（本机默认的 `python` 是 VeighNa 自带的 3.13，不要用它）。
- 后端只监听 `127.0.0.1`。每个请求都要带 `X-Panel-Token`，否则返回 401。
- 应用名：界面显示"投研面板"，内部标识 `ResearchPanel`。
- 数据根目录默认是 `%LOCALAPPDATA%\ResearchPanel\workspaces\`。数据根目录的位置记录在 `%APPDATA%\ResearchPanel\bootstrap.json` 里。
- 工作空间之间完全隔离，包括 API Key：keyring 的 service 是 `ResearchPanel`，username 是 `{workspace_id}:llm_api_key`。
- 日志里不能出现 API Key、文件内容或提示词原文。
- 设置的默认值：`llm.base_url=https://api.deepseek.com`、`llm.default_model=deepseek-chat`、`refresh.intraday_seconds=30`（最小值 15）、`briefing.time=08:30`、`network.akshare_enabled=true`、`network.llm_enabled=true`、`network.proxy_mode=system`（可选 system / manual / none）、`network.proxy_url=""`、`alerts.enabled=true`、`alerts.daily_move_pct=5`、`alerts.drawdown_pct=15`、`startup.autostart=false`、`startup.minimize_to_tray=true`、`consistency.scenes=["deep_report","fund_dd","briefing_highlights"]`。
- 只支持沪深 A 股、ETF、场外公募基金。北交所和私募不支持。
- AKShare 在 `pyproject.toml` 里用 `==` 固定为实施当天的最新版本。
- 金额和份额一律用 `Decimal`，在 SQLite 里以 TEXT 存储。
- 界面文字全部用简体中文。

## Review Focus

1. **代码撞号**：`000001` 既是平安银行（深市股票），也是华夏成长（场外基金）。搜索要同时返回两条并标明类型，添加时由用户选择。标的以 `(kind, code)` 作为唯一键。→ Task 4 `test_search_returns_both_for_colliding_code`
2. **卖出数量超过持有数量 / 持仓清零**：要返回 422 和中文提示。清零后数量为 0、单位成本为 `None`，不能出现除以零。→ Task 5 `test_sell_more_than_held_rejected`、`test_closed_position_has_no_unit_cost`
3. **首次启动时 AKShare 不可用（断网、被关闭、没有缓存）**：搜索返回 `source_status="unavailable"`，界面提供手动录入，应用不能崩溃。→ Task 4 `test_search_offline_without_cache_allows_manual`
4. **路径包含中文和空格**（用户的项目文件夹就叫"操作面板"）：数据根目录在这种路径下要能正常建库、读写和备份。→ Task 2 `test_workspace_in_non_ascii_path`
5. **应用已缩在托盘时，用户又双击启动**：只能保留一个实例，第二次启动只是把已有窗口唤出来。否则以后会有两套定时任务，晨报跑两次。→ Task 10 `test_second_instance_signals_first`

---

## 文件结构

```
操作面板/
  .gitignore
  pyproject.toml                    # 后端依赖与 pytest 配置（仓库根目录）
  backend/panel/
    __init__.py
    main.py                         # create_app(ctx) -> FastAPI，挂路由、令牌中间件、静态文件
    context.py                      # AppContext：当前工作空间、数据根目录、令牌
    paths.py                        # bootstrap.json、数据根目录、工作空间目录
    workspaces.py                   # 工作空间的增删改查与切换
    db.py                           # connect(path)、run_migrations(conn)
    migrations/001_init.sql
    settings_store.py               # 默认值、校验、读写
    secrets.py                      # keyring 封装
    net.py                          # 代理与功能开关的生效逻辑
    logsafe.py                      # 日志脱敏过滤器
    llm/probe.py                    # test_connection
    data/source.py                  # call_source、DataUnavailable、限速与重试
    data/akshare_universe.py        # 拉取股票、基金代码名称表
    data/selfcheck.py
    instruments/classify.py
    instruments/repo.py             # 标的、证券代码表缓存、关注列表
    ledger/positions.py             # 由流水计算持仓（纯函数）
    ledger/repo.py
    system/backup.py
    system/autostart.py
    api/workspaces.py  api/settings.py  api/instruments.py  api/ledger.py  api/system.py
  backend/tests/ ...                # 与上面的模块一一对应；fixtures/ 放录制的样例数据
  frontend/                         # Vite + React + TS
    src/api/client.ts
    src/shell/{Shell,IconRail,WorkspaceSwitcher,AiSidebar,Placeholder}.tsx
    src/instruments/{InstrumentList,AddInstrumentDialog}.tsx
    src/ledger/{TransactionDialog,PositionPanel}.tsx
    src/settings/SettingsPage.tsx
  desktop/
    launcher.py                     # 启动入口：单实例、WebView2 检测、后端线程、窗口、托盘
    single_instance.py
    webview2.py
  packaging/
    research_panel.spec             # PyInstaller
    installer.iss                   # Inno Setup（PrivilegesRequired=lowest）
    build.ps1
```

---

### Task 1: 仓库与后端骨架

**Files:**
- Create: `.gitignore`、`pyproject.toml`、`backend/panel/__init__.py`、`backend/panel/main.py`、`backend/panel/context.py`
- Test: `backend/tests/test_main.py`

**Interfaces:**
- Produces: `AppContext(data_root: Path, workspace_id: str, token: str)`（dataclass，后续任务会扩展字段）；`create_app(ctx: AppContext, static_dir: Path | None = None) -> FastAPI`；`GET /api/health -> {"ok": true, "workspace": str}`。所有 `/api/*` 路由都要求带 `X-Panel-Token` 请求头。`static_dir` 挂载在 `/`。

- [ ] **Step 1: 初始化仓库**

```bash
git init
py -3.12 -m venv .venv
```

`.gitignore` 包含：`.venv/`、`node_modules/`、`frontend/dist/`、`build/`、`dist/`、`.superpowers/`、`__pycache__/`、`*.pyc`。
`pyproject.toml` 的依赖：fastapi、uvicorn、httpx、keyring、pandas、akshare==<当天最新版>、pywebview、pystray、pillow。开发依赖：pytest、pytest-asyncio、pyinstaller。pytest 的 `pythonpath = ["backend", "."]`，`testpaths = ["backend/tests", "desktop/tests"]`。
安装：`.venv\Scripts\python -m pip install -e .[dev]`

- [ ] **Step 2: 写失败的测试**

```python
def test_health_requires_token(client_no_token):
    assert client_no_token.get("/api/health").status_code == 401

def test_health_ok_with_token(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "workspace": "personal"}
```
（`conftest.py` 里用 `tmp_path` 建一个 `AppContext(workspace_id="personal", token="t")`。`client` 默认带 `X-Panel-Token: t`。）

- [ ] **Step 3: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_main.py -v` → 预期结果：FAIL（ImportError）
- [ ] **Step 4: 在 `main.py` 里实现 `create_app`**：令牌中间件只检查 `/api/` 开头的路径，用 `secrets.compare_digest` 比较令牌。
- [ ] **Step 5: 运行测试，确认通过**　同一条命令 → 预期结果：2 passed
- [ ] **Step 6: Commit**　`git commit -m "feat: backend skeleton with token-guarded health endpoint"`

### Task 2: 数据根目录、工作空间、数据库迁移

**Files:**
- Create: `backend/panel/paths.py`、`workspaces.py`、`db.py`、`migrations/001_init.sql`、`api/workspaces.py`
- Test: `backend/tests/test_workspaces.py`、`test_db.py`

**Interfaces:**
- Produces:
  - `paths.bootstrap_file() -> Path`（`%APPDATA%\ResearchPanel\bootstrap.json`；测试时可以用环境变量 `RESEARCH_PANEL_APPDATA` 覆盖）
  - `paths.load_data_root() -> Path`、`paths.save_data_root(p: Path) -> None`
  - `Workspace(id: str, name: str, created_at: str)`
  - `workspaces.list_workspaces(root) -> list[Workspace]`、`create_workspace(root, name) -> Workspace`、`get_current(root) -> Workspace`、`set_current(root, id) -> None`、`workspace_dir(root, id) -> Path`
  - 首次运行时自动创建两个工作空间："个人"（id `personal`，作为当前空间）和"工作"（id `work`）。
  - `db.connect(path: Path) -> sqlite3.Connection`（开启 WAL 和外键，`row_factory=sqlite3.Row`）；`db.run_migrations(conn) -> int`（返回当前版本号；记录在 `schema_version` 表里）
  - 工作空间目录结构：`<root>/<id>/app.db`、`files/`、`index/`、`logs/`。工作空间列表和当前空间记录在 `<root>/workspaces.json`。
  - API：`GET /api/workspaces`、`POST /api/workspaces {name}`、`POST /api/workspaces/{id}/activate`。切换后，`AppContext` 换成新空间的数据库连接，并重新应用该空间的网络设置（调用 Task 3 的 `net.apply`）。
- `001_init.sql` 建以下表：`settings(key PRIMARY KEY, value_json)`、`instruments(id, kind, code, name, exchange, UNIQUE(kind, code))`、`watchlist(instrument_id PRIMARY KEY, note, added_at)`、`accounts(id, name UNIQUE)`（预置"东兴证券""支付宝"）、`transactions(id, instrument_id, account_id, type, trade_date, quantity, price, amount, fee, ratio, note, created_at)`、`universe(kind, code, name, exchange, PRIMARY KEY(kind, code))`、`source_status(source PRIMARY KEY, last_success_at, last_error, last_error_at)`。

- [ ] **Step 1: 写失败的测试**

```python
def test_first_run_creates_personal_and_work(tmp_path):
    ws = list_workspaces(tmp_path)
    assert [w.id for w in ws] == ["personal", "work"]
    assert get_current(tmp_path).id == "personal"

def test_workspaces_isolated(tmp_path):
    a, b = workspace_dir(tmp_path, "personal"), workspace_dir(tmp_path, "work")
    assert (a / "app.db").exists() and (b / "app.db").exists() and a != b

def test_workspace_in_non_ascii_path(tmp_path):
    root = tmp_path / "操作面板 数据"
    w = create_workspace(root, "测试空间")
    conn = connect(workspace_dir(root, w.id) / "app.db")
    assert run_migrations(conn) == 1
    assert conn.execute("select name from accounts order by id").fetchall()[0][0] == "东兴证券"

def test_migrations_idempotent(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert run_migrations(conn) == run_migrations(conn) == 1
```

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_workspaces.py backend/tests/test_db.py -v` → 预期结果：FAIL
- [ ] **Step 3: 实现上面列出的函数、SQL 和路由**。工作空间 id 用 `personal`、`work`，新建的空间用 `ws-<8 位十六进制>`，不要用中文名当目录名。
- [ ] **Step 4: 运行测试，确认通过**　同一条命令 → 预期结果：4 passed
- [ ] **Step 5: Commit**　`git commit -m "feat: workspaces, data root and sqlite migrations"`

### Task 3: 设置、密钥、代理与功能开关、日志脱敏、DeepSeek 连接测试

**Files:**
- Create: `backend/panel/settings_store.py`、`secrets.py`、`net.py`、`logsafe.py`、`llm/probe.py`、`api/settings.py`
- Test: `backend/tests/test_settings.py`、`test_net.py`、`test_logsafe.py`、`test_probe.py`

**Interfaces:**
- Produces:
  - `settings_store.DEFAULTS: dict[str, Any]`（取值见 Global Constraints）；`get_all(conn) -> dict`（默认值与已保存的值合并）；`set_many(conn, patch: dict) -> dict`（先校验，失败时抛 `SettingsError(field, message)`）
  - `secrets.get_api_key(workspace_id) -> str | None`、`set_api_key(workspace_id, key: str | None)`（传 None 表示删除）
  - `net.apply(settings: dict) -> None`：根据 `proxy_mode` 设置或清除进程的 `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY=127.0.0.1,localhost` 环境变量。`system` 模式下用 `urllib.request.getproxies()` 读取系统代理。
  - `net.akshare_allowed(settings) -> bool`、`net.llm_allowed(settings) -> bool`
  - `net.httpx_client(settings) -> httpx.Client`：使用同一套代理配置。
  - `logsafe.install(logger_root)`：脱敏过滤器，把 `sk-[A-Za-z0-9]{16,}`、`Bearer \S+`，以及当前工作空间的 API Key 原文替换成 `***`。
  - `llm.probe.test_connection(base_url, api_key, client) -> ProbeResult(ok: bool, message: str)`：调用 `GET {base_url}/models`。返回 200 时消息为"连接成功"；401 为"API Key 无效"；402 为"账户余额不足"；网络错误为"无法连接：{错误类型}"，消息里不能包含 Key。
  - API：`GET /api/settings`（返回 `has_api_key: bool`，不返回 Key 本身）、`PATCH /api/settings`（校验失败返回 422，内容为 `{field, message}`）、`PUT /api/settings/api-key {key}`、`DELETE /api/settings/api-key`、`POST /api/settings/test-llm`。当 `llm_allowed` 为 false 时，`test-llm` 返回 409，消息为"外部大模型已在设置中关闭"。

- [ ] **Step 1: 写失败的测试**

```python
def test_defaults(conn):
    s = get_all(conn)
    assert s["refresh.intraday_seconds"] == 30 and s["llm.base_url"] == "https://api.deepseek.com"

def test_refresh_floor(conn):
    with pytest.raises(SettingsError) as e:
        set_many(conn, {"refresh.intraday_seconds": 10})
    assert e.value.field == "refresh.intraday_seconds" and "15" in e.value.message

def test_manual_proxy_sets_env(monkeypatch):
    apply({**DEFAULTS, "network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.1:8080"})
    assert os.environ["HTTPS_PROXY"] == "http://10.0.0.1:8080" and "127.0.0.1" in os.environ["NO_PROXY"]

def test_none_proxy_clears_env(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "x"); apply({**DEFAULTS, "network.proxy_mode": "none"})
    assert "HTTPS_PROXY" not in os.environ

def test_log_redacts_key(caplog):
    logging.getLogger("panel").info("calling with sk-abcdefghijklmnop1234")
    assert "sk-abcdefghijklmnop1234" not in caplog.text and "***" in caplog.text

def test_probe_401(httpx_mock_401):
    r = test_connection("https://api.deepseek.com", "sk-bad", httpx_mock_401)
    assert r == ProbeResult(False, "API Key 无效")

def test_settings_api_never_returns_key(client, fake_keyring):
    client.put("/api/settings/api-key", json={"key": "sk-secret000000000000"})
    body = client.get("/api/settings").text
    assert "sk-secret" not in body and '"has_api_key":true' in body.replace(" ", "")
```
（测试里用 `keyring.backends.null` 或内存实现的 fake keyring，httpx 用 `MockTransport` 模拟。）

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_settings.py backend/tests/test_net.py backend/tests/test_logsafe.py backend/tests/test_probe.py -v` → 预期结果：FAIL
- [ ] **Step 3: 按上面的签名实现**。刷新间隔小于 15 时，错误消息固定为 `盘中刷新间隔不能小于 15 秒`（前端测试也依赖这句话）。另外校验：`briefing.time` 必须是 `HH:MM` 格式；`proxy_mode=manual` 时 `proxy_url` 必须以 http:// 或 https:// 开头。启动时和每次 `PATCH` 之后都调用 `net.apply`。
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：全部 passed
- [ ] **Step 5: Commit**　`git commit -m "feat: settings, keyring secrets, proxy/toggles, log redaction, llm probe"`

### Task 4: AKShare 适配层、证券代码表、标的搜索、关注列表、接口自检

**Files:**
- Create: `backend/panel/data/source.py`、`data/akshare_universe.py`、`data/selfcheck.py`、`instruments/classify.py`、`instruments/repo.py`、`api/instruments.py`
- Test: `backend/tests/test_source.py`、`test_classify.py`、`test_instruments.py`、`backend/tests/fixtures/stock_list.csv`、`fund_list.csv`

**Interfaces:**
- Consumes: `net.akshare_allowed`（Task 3）、`db.connect`（Task 2）
- Produces:
  - `class DataUnavailable(Exception)`，字段：`source: str`、`reason: str`、`last_success_at: str | None`
  - `call_source(conn, source: str, fn: Callable[[], pd.DataFrame], *, settings, retries=2, backoff_s=1.0) -> pd.DataFrame`：
    - 如果 `akshare_allowed` 为 false，直接抛出 `DataUnavailable(reason="联网取数已在设置中关闭")`；
    - 同一个 source 两次调用之间至少间隔 0.5 秒（模块级锁）；
    - 失败时按指数退避重试；
    - 成功或失败都写入 `source_status` 表；
    - 返回空 DataFrame 视为失败。
  - `akshare_universe.fetch_stocks() -> DataFrame[code,name]`（`ak.stock_info_a_code_name`）、`fetch_funds() -> DataFrame[code,name,fund_type]`（`ak.fund_name_em`，把中文列名映射成英文）
  - `classify.stock_exchange(code) -> "SH" | "SZ" | None`：6 开头为 SH，0 或 3 开头为 SZ，其他（北交所的 4、8、9 开头）返回 None
  - `classify.fund_kind(code) -> "etf" | "fund"`：以 `51`、`56`、`58`、`159` 开头的是 etf，其他都是 fund
  - `Kind = Literal["stock", "etf", "fund"]`
  - `repo.refresh_universe(conn, settings) -> None`：当天已经刷新过就跳过；失败时保留旧数据并重新抛出异常
  - `repo.search(conn, settings, q: str, limit=20) -> SearchResult(items: list[Hit], source_status: "ok" | "stale" | "unavailable", message: str | None)`。`Hit(kind, code, name, exchange)`。按代码前缀或名称子串匹配。
  - `repo.add_instrument(conn, kind, code, name, exchange=None) -> int`（已经存在就返回原来的 id）；`repo.add_watch(conn, instrument_id, note="")`、`repo.remove_watch`、`repo.list_watch(conn)`
  - `selfcheck.run(conn, settings) -> list[CheckResult(name, ok, rows, error, elapsed_ms)]`，逐个调用已注册的适配函数（本阶段只有 `stocks`、`funds` 两个；后续阶段往同一个注册表里加）
  - API：`GET /api/instruments/search?q=`、`POST /api/instruments {kind, code, name}`（手动录入时：kind 必填；code 必须是 6 位数字；如果是 stock，按 `stock_exchange` 推算交易所，推算不出来就返回 422，消息为"仅支持沪深 A 股"）、`GET/POST/DELETE /api/watchlist`、`POST /api/system/selfcheck`

- [ ] **Step 1: 写失败的测试**（用 fixtures 和注入的假 `fn`，不联网）

```python
def test_call_source_disabled_raises(conn):
    with pytest.raises(DataUnavailable) as e:
        call_source(conn, "stocks", lambda: df, settings={**DEFAULTS, "network.akshare_enabled": False})
    assert e.value.reason == "联网取数已在设置中关闭"

def test_call_source_retries_then_records_error(conn):
    calls = []
    def boom(): calls.append(1); raise ConnectionError("x")
    with pytest.raises(DataUnavailable): call_source(conn, "stocks", boom, settings=DEFAULTS, retries=2, backoff_s=0)
    assert len(calls) == 3
    assert conn.execute("select last_error from source_status where source='stocks'").fetchone()[0]

def test_classify():
    assert stock_exchange("600519") == "SH" and stock_exchange("300750") == "SZ" and stock_exchange("830799") is None
    assert fund_kind("510300") == "etf" and fund_kind("159915") == "etf" and fund_kind("000001") == "fund"

def test_search_returns_both_for_colliding_code(conn_with_fixture_universe):
    r = search(conn_with_fixture_universe, DEFAULTS, "000001")
    assert {(h.kind, h.code) for h in r.items} >= {("stock", "000001"), ("fund", "000001")}

def test_search_offline_without_cache_allows_manual(conn):
    r = search(conn, {**DEFAULTS, "network.akshare_enabled": False}, "600519")
    assert r.items == [] and r.source_status == "unavailable" and "手动" in r.message

def test_search_offline_with_cache_is_stale(conn_with_fixture_universe):
    r = search(conn_with_fixture_universe, {**DEFAULTS, "network.akshare_enabled": False}, "平安")
    assert r.items and r.source_status == "stale"

def test_manual_add_rejects_bse(client):
    r = client.post("/api/instruments", json={"kind": "stock", "code": "830799", "name": "x"})
    assert r.status_code == 422 and "沪深" in r.json()["message"]
```

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_source.py backend/tests/test_classify.py backend/tests/test_instruments.py -v` → 预期结果：FAIL
- [ ] **Step 3: 按签名实现**。`search` 先尝试 `refresh_universe`：失败时，如果有缓存，返回 `stale` 并附上"数据源暂不可用，显示的是 {日期} 的缓存"；如果没有缓存，返回 `unavailable`，消息为"数据源暂不可用，可以手动录入代码和名称"。
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：全部 passed
- [ ] **Step 5: 联网冒烟测试（手动，不放进 CI）**　`.venv\Scripts\python -c "from panel.data.akshare_universe import fetch_stocks, fetch_funds; print(len(fetch_stocks()), len(fetch_funds()))"` → 预期结果：两个数字都大于 5000。如果失败，说明当前 AKShare 版本的接口名或列名变了，按实际情况修改映射。
- [ ] **Step 6: Commit**　`git commit -m "feat: akshare source layer, universe cache, instrument search, watchlist, selfcheck"`

### Task 5: 持仓流水与持仓计算

**Files:**
- Create: `backend/panel/ledger/positions.py`、`ledger/repo.py`、`api/ledger.py`
- Test: `backend/tests/test_positions.py`、`test_ledger_api.py`

**Interfaces:**
- Consumes: `instruments` 表和 `accounts` 表（Task 2、4）
- Produces:
  - `TxType = Literal["INITIAL","BUY","SELL","DIVIDEND_CASH","DIVIDEND_REINVEST","SPLIT"]`
  - `Tx(type, trade_date: date | None, quantity: Decimal, price: Decimal, amount: Decimal, fee: Decimal, ratio: Decimal | None, is_dca: bool)`
  - `Position(quantity, diluted_total, diluted_unit: Decimal | None, avg_total, avg_unit: Decimal | None, realized_pnl, first_date: date | None)`
  - `compute_position(txs: list[Tx]) -> Position`：纯函数，按 `trade_date` 排序（日期为空的 INITIAL 排在最前面）。卖出数量超过持有数量时抛 `LedgerError("卖出数量超过持有数量")`。
  - `repo.add_tx(conn, instrument_id, account_id, tx) -> int`（写入前先用 `compute_position` 校验整条流水）、`repo.list_tx`、`repo.delete_tx`（删除后整条流水仍然要合法，否则拒绝删除）、`repo.positions(conn) -> list[PositionRow(instrument, account, position)]`
  - 账户 API：`GET/POST /api/accounts`
  - 流水 API：`GET/POST /api/transactions`、`DELETE /api/transactions/{id}`，`LedgerError` 转成 422 `{message}`
  - 持仓 API：`GET /api/positions`（本阶段没有行情，不返回市值和浮动盈亏）

计算规则（这部分规则测试本身推不出来，单独写明）：

| 类型 | quantity | diluted_total（摊薄） | avg_total（均价） | realized_pnl |
|---|---|---|---|---|
| INITIAL | +q | +q×price | +q×price | — |
| BUY | +q | +q×price+fee | +q×price+fee | — |
| SELL | −q | −(q×price−fee) | −avg_unit×q | +(q×price−fee) − avg_unit×q |
| DIVIDEND_CASH | — | −amount | — | +amount |
| DIVIDEND_REINVEST | +q | 不变 | +q×price | +q×price |
| SPLIT | ×ratio | 不变 | 不变 | — |

单位成本 = 总成本 / quantity；quantity 为 0 时单位成本为 `None`。

- [ ] **Step 1: 写失败的测试**

```python
D = Decimal
def test_initial_then_buy():
    p = compute_position([tx("INITIAL", q="1000", price="12.5"), tx("BUY", "2026-01-05", q="500", price="10", fee="5")])
    assert p.quantity == D("1500") and p.diluted_total == D("17505") and p.diluted_unit == D("11.67")  # 保留 2 位小数显示，比较时用 quantize

def test_sell_reduces_diluted_cost_and_realizes_avg():
    p = compute_position([tx("BUY", "2026-01-01", q="100", price="10"), tx("SELL", "2026-02-01", q="50", price="12")])
    assert p.quantity == D("50") and p.diluted_total == D("400") and p.avg_unit == D("10") and p.realized_pnl == D("100")

def test_cash_dividend_lowers_diluted_only():
    p = compute_position([tx("BUY", "2026-01-01", q="100", price="10"), tx("DIVIDEND_CASH", "2026-06-01", amount="20")])
    assert p.diluted_total == D("980") and p.avg_total == D("1000") and p.realized_pnl == D("20")

def test_split_scales_quantity():
    p = compute_position([tx("BUY", "2026-01-01", q="100", price="13"), tx("SPLIT", "2026-05-01", ratio="1.3")])
    assert p.quantity == D("130") and p.diluted_unit == D("10")

def test_sell_more_than_held_rejected():
    with pytest.raises(LedgerError, match="卖出数量超过持有数量"):
        compute_position([tx("BUY", "2026-01-01", q="10", price="1"), tx("SELL", "2026-01-02", q="11", price="1")])

def test_closed_position_has_no_unit_cost():
    p = compute_position([tx("BUY", "2026-01-01", q="10", price="1"), tx("SELL", "2026-01-02", q="10", price="2")])
    assert p.quantity == 0 and p.diluted_unit is None and p.avg_unit is None and p.realized_pnl == D("10")

def test_api_rejects_oversell_with_422(client, stock_id, account_id):
    client.post("/api/transactions", json={...BUY 10...})
    r = client.post("/api/transactions", json={...SELL 11...})
    assert r.status_code == 422 and r.json()["message"] == "卖出数量超过持有数量"

def test_delete_that_breaks_ledger_rejected(client, ...):
    # 先买 10，再卖 10；删除那笔买入应该返回 422
```

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_positions.py backend/tests/test_ledger_api.py -v` → 预期结果：FAIL
- [ ] **Step 3: 按上表实现**。比较前统一 `quantize` 到 4 位小数；API 返回字符串形式的 Decimal。
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：全部 passed
- [ ] **Step 5: Commit**　`git commit -m "feat: transaction ledger with diluted and average cost positions"`

### Task 6: 备份与恢复、开机自启

**Files:**
- Create: `backend/panel/system/backup.py`、`system/autostart.py`，并扩展 `api/system.py`
- Test: `backend/tests/test_backup.py`、`test_autostart.py`

**Interfaces:**
- Produces:
  - `backup.create_backup(ws_dir: Path, dest_zip: Path) -> Path`：打包 `app.db`（先用 sqlite 的 backup API 生成一致的快照）和 `files/`，跳过 `index/` 和 `logs/`。zip 内放一份 `manifest.json`，内容为 `{app:"ResearchPanel", schema_version, workspace_name, created_at}`。
  - `backup.restore_backup(root, zip_path, name: str) -> Workspace`：总是恢复成一个**新的**工作空间，不覆盖已有空间。manifest 不对时抛 `BackupError("不是投研面板的备份文件")`。
  - API Key 不在备份里（它存在 keyring 中）。恢复后，界面要提示"请重新填写 API Key"。
  - `autostart.set_enabled(enabled: bool, exe_path: str, reg=winreg)`：写入或删除 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下名为 `ResearchPanel` 的值，内容为 `"{exe}" --minimized`。`autostart.is_enabled(reg=winreg) -> bool`。`reg` 参数用于在测试里注入假实现。
  - `PATCH /api/settings` 改了 `startup.autostart` 后，要调用 `autostart.set_enabled`（只在打包后的 exe 里调用；开发模式下跳过并写一条日志）。
  - API：`POST /api/system/backup {dest}`、`POST /api/system/restore {path, name}`

- [ ] **Step 1: 写失败的测试**

```python
def test_backup_roundtrip_into_new_workspace(tmp_path, populated_ws):
    z = create_backup(populated_ws, tmp_path / "b.zip")
    names = zipfile.ZipFile(z).namelist()
    assert "manifest.json" in names and "app.db" in names and not any(n.startswith("index/") for n in names)
    w = restore_backup(tmp_path / "root", z, "恢复的空间")
    assert w.id not in ("personal",) and (workspace_dir(tmp_path / "root", w.id) / "files").exists()

def test_restore_rejects_foreign_zip(tmp_path):
    bad = tmp_path / "x.zip"; zipfile.ZipFile(bad, "w").writestr("a.txt", "x")
    with pytest.raises(BackupError, match="不是投研面板的备份文件"): restore_backup(tmp_path, bad, "x")

def test_autostart_writes_hkcu_run(fake_reg):
    set_enabled(True, r"C:\Users\u\AppData\Local\Programs\ResearchPanel\ResearchPanel.exe", reg=fake_reg)
    assert fake_reg.values[("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", "ResearchPanel")].endswith('" --minimized')
    set_enabled(False, "", reg=fake_reg); assert not is_enabled(reg=fake_reg)
```

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest backend/tests/test_backup.py backend/tests/test_autostart.py -v` → 预期结果：FAIL
- [ ] **Step 3: 实现**
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：全部 passed
- [ ] **Step 5: Commit**　`git commit -m "feat: workspace backup/restore and per-user autostart"`

### Task 7: 前端外壳（C 布局）

**Files:**
- Create: `frontend/`（用 `npm create vite@latest frontend -- --template react-ts` 生成），以及 `src/api/client.ts`、`src/shell/*.tsx`
- Test: `frontend/src/shell/Shell.test.tsx`

**Interfaces:**
- Consumes: `/api/health`、`/api/workspaces*`、`/api/settings`
- Produces:
  - `client.ts`：`api<T>(path, init?) -> Promise<T>`。令牌优先从 URL 的 `?token=` 读取，然后存进 `sessionStorage`。非 2xx 响应抛出 `ApiError(status, message)`，`message` 取后端返回的中文 `message` 字段。
  - `<Shell>`：最左边是 `IconRail`，模块 id 为 `archive`（🗂 档案）、`briefing`（📰 晨报）、`monitor`（📊 监控）、`templates`（📝 模板）、`library`（📚 资料库）、`settings`（⚙ 设置）。依次是标的列表栏（只在 archive 和 monitor 模块显示）、主区域、`AiSidebar`（可以收起，本阶段只显示"AI 工作区将在第 5 阶段提供"）。
  - 栏宽和侧栏的收起状态存进 `localStorage`，键名为 `rp.layout`（读写都要放在 try/catch 里）。
  - `WorkspaceSwitcher` 放在顶部标题栏，始终显示当前空间名称，下拉菜单里可以切换空间或"新建空间"（输入名称）。切换后清空 TanStack Query 的缓存。
  - 主题：跟随系统的浅色或深色模式，用 antd 的 `theme.darkAlgorithm` 或 `defaultAlgorithm`。
  - 还没做的模块用 `<Placeholder phase="第 2 阶段" />` 占位。
  - Vite 开发服务器把 `/api` 代理到 `http://127.0.0.1:8765`，开发模式下后端固定用这个端口。

- [ ] **Step 1: 安装依赖**　`cd frontend && npm i antd @tanstack/react-query && npm i -D vitest @testing-library/react @testing-library/user-event jsdom`
- [ ] **Step 2: 写失败的测试**

```tsx
test("icon rail switches module and hides instrument list on settings", async () => {
  render(<Shell />)  // 用 msw 或 vi.fn 模拟 api
  expect(screen.getByTestId("instrument-pane")).toBeVisible()
  await userEvent.click(screen.getByRole("button", { name: "设置" }))
  expect(screen.queryByTestId("instrument-pane")).toBeNull()
})
test("workspace name always shown", async () => {
  render(<Shell />)
  expect(await screen.findByText("个人")).toBeInTheDocument()
})
```

- [ ] **Step 3: 运行测试，确认失败**　`cd frontend && npx vitest run` → 预期结果：FAIL
- [ ] **Step 4: 实现**
- [ ] **Step 5: 运行测试，确认通过，并检查构建**　`npx vitest run && npm run build` → 预期结果：测试通过，生成 `frontend/dist/index.html`
- [ ] **Step 6: Commit**　`git commit -m "feat: frontend shell with layout C, workspace switcher, theming"`

### Task 8: 前端标的列表、添加标的、流水录入

**Files:**
- Create: `frontend/src/instruments/InstrumentList.tsx`、`AddInstrumentDialog.tsx`、`src/ledger/TransactionDialog.tsx`、`PositionPanel.tsx`
- Test: `frontend/src/instruments/AddInstrumentDialog.test.tsx`、`src/ledger/TransactionDialog.test.tsx`

**Interfaces:**
- Consumes: Task 4、5 的 API
- Produces:
  - `InstrumentList`：分成"持仓"和"关注"两组。持仓组下面按账户再分组（东兴证券、支付宝，以及用户新建的账户）。每一行显示名称、代码，以及类型标签（股票、ETF、基金）。点击某一行，会把选中的标的写入全局状态 `selectedInstrument`，供第 2 阶段的档案模块使用。
  - `AddInstrumentDialog`：
    - 输入代码或名称，防抖 300ms 后调用搜索接口。
    - 搜索结果里同一个代码对应多个类型时，每条都显示类型标签，由用户点选。
    - `source_status` 为 `stale` 或 `unavailable` 时，顶部显示 `message`。为 `unavailable` 时显示"手动录入"表单（类型、6 位代码、名称）。
    - 最后一步选择"加入关注"，或"录入持仓"（进入 `TransactionDialog`）。
  - `TransactionDialog`：
    - 类型下拉框：初始持仓、买入、卖出、现金分红、红利再投资、送转/拆分。按所选类型显示需要的字段；"买入"多一个"定投"勾选框。
    - "初始持仓"的提示文字：`填写东兴或支付宝 App 里显示的持有数量和成本价即可`。
    - 后端返回 422 时，把 `message` 显示在表单上。
  - `PositionPanel`（放在主区域 archive 模块里的临时位置，第 2 阶段会挪进档案）：
    - 显示数量、摊薄成本、持仓均价、已实现盈亏，以及这只标的的全部流水（可以删除）。
    - 摊薄成本旁边放一个问号提示：`摊薄成本：把卖出收回的钱和分红都算进成本，与券商 App 显示一致。持仓均价：只按买入价格平均。`

- [ ] **Step 1: 写失败的测试**

```tsx
test("colliding code shows both types for user to choose", async () => {
  mockSearch({ items: [{kind:"stock",code:"000001",name:"平安银行"},{kind:"fund",code:"000001",name:"华夏成长混合"}], source_status:"ok" })
  render(<AddInstrumentDialog open />); await userEvent.type(screen.getByRole("textbox"), "000001")
  expect(await screen.findByText("股票")).toBeVisible(); expect(screen.getByText("基金")).toBeVisible()
})
test("unavailable source shows manual entry", async () => {
  mockSearch({ items: [], source_status: "unavailable", message: "数据源暂不可用，可以手动录入代码和名称" })
  render(<AddInstrumentDialog open />); await userEvent.type(screen.getByRole("textbox"), "600519")
  expect(await screen.findByText("手动录入")).toBeVisible()
})
test("422 message shown on oversell", async () => {
  mockPostTx(422, { message: "卖出数量超过持有数量" })
  // 填写卖出表单并提交
  expect(await screen.findByText("卖出数量超过持有数量")).toBeVisible()
})
```

- [ ] **Step 2: 运行测试，确认失败**　`npx vitest run src/instruments src/ledger` → 预期结果：FAIL
- [ ] **Step 3: 实现**
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：PASS
- [ ] **Step 5: Commit**　`git commit -m "feat: instrument list, add-instrument search with manual fallback, transaction entry"`

### Task 9: 前端设置页

**Files:**
- Create: `frontend/src/settings/SettingsPage.tsx`
- Test: `frontend/src/settings/SettingsPage.test.tsx`

**Interfaces:**
- Consumes: Task 3、4、6 的 API
- Produces：设置页分为以下几组：
  - **大模型**：API Key（密码输入框；已保存时显示"已保存 ●●●●"，并提供"更换"和"删除"按钮）、Base URL、默认模型（`deepseek-chat` 或 `deepseek-reasoner`，下拉框，也可以手动输入）、"测试连接"按钮（显示 `ProbeResult.message`）。
  - **网络**：联网取数开关、外部大模型开关、代理模式（三个选项：系统、手动、不使用）、手动代理地址。
  - **刷新与晨报**：盘中刷新间隔（数字输入框，最小 15）、晨报时间。
  - **提醒**：总开关、单日涨跌阈值（%）、回撤阈值（%）。
  - **启动**：开机自启、关闭时缩到托盘。
  - **数据**：显示当前数据目录、"立即备份"（选择保存位置）、"从备份恢复"（恢复成新的工作空间；恢复后提示"请重新填写 API Key"）、"接口自检"（以表格显示每个接口的结果）。
  - 后端返回 422 时，把 `message` 显示在对应字段下方。

- [ ] **Step 1: 写失败的测试**

```tsx
test("refresh below 15 shows backend validation message", async () => {
  mockPatch(422, { field: "refresh.intraday_seconds", message: "盘中刷新间隔不能小于 15 秒" })
  render(<SettingsPage />); /* 输入 10，保存 */
  expect(await screen.findByText("盘中刷新间隔不能小于 15 秒")).toBeVisible()
})
test("api key never rendered back", async () => {
  mockGet({ has_api_key: true, ... }); render(<SettingsPage />)
  expect(await screen.findByText(/已保存/)).toBeVisible()
  expect(screen.queryByDisplayValue(/sk-/)).toBeNull()
})
test("llm toggle off disables test button", async () => {
  mockGet({ "network.llm_enabled": false, ... }); render(<SettingsPage />)
  expect(await screen.findByRole("button", { name: "测试连接" })).toBeDisabled()
})
```

- [ ] **Step 2: 运行测试，确认失败**　`npx vitest run src/settings` → 预期结果：FAIL
- [ ] **Step 3: 实现**。"选择保存位置"这类需要系统文件对话框的操作，由前端调用 `window.pywebview.api.pick_save_path()` 和 `pick_open_path()` 完成（由 Task 10 提供）。在普通浏览器里调试时，这两个函数不存在，就退回成一个文本输入框。
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：PASS
- [ ] **Step 5: Commit**　`git commit -m "feat: settings page"`

### Task 10: 桌面启动器（单实例、WebView2 检测、托盘）

**Files:**
- Create: `desktop/launcher.py`、`desktop/single_instance.py`、`desktop/webview2.py`
- Test: `desktop/tests/test_single_instance.py`、`test_webview2.py`、`test_launcher.py`

**Interfaces:**
- Consumes: `create_app`（Task 1）、`workspaces`（Task 2）、`settings_store` 和 `net.apply`（Task 3）
- Produces:
  - `single_instance.acquire(name: str = "ResearchPanel", on_show: Callable[[], None]) -> Guard | None`：用一个命名 Mutex 判断是否已有实例；第一个实例同时在 `127.0.0.1` 上监听一个端口，端口号写进 `%LOCALAPPDATA%\ResearchPanel\{name}.port`，收到 `SHOW` 时调用 `on_show`。`Guard.release()` 负责释放 Mutex 并关闭端口。`single_instance.signal_existing(name: str = "ResearchPanel") -> bool`：连接这个端口，发送 `SHOW`。
  - `launcher.start_backend(ctx: AppContext, port: int) -> BackendHandle`：`BackendHandle` 有 `port: int`（传 0 表示由系统分配，这里返回实际端口）、`token: str`、`stop() -> None` 三个成员。
  - `webview2.installed(reg=winreg) -> bool`：检查 HKLM 的 `SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}` 和 HKCU 的 `Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}`，只要其中一处存在且 `pv` 不是 `0.0.0.0` 就返回 True。
  - `launcher.main(argv)`，流程如下：
    1. 已有实例时，调用 `signal_existing()`，然后退出。
    2. 没有 WebView2 时，用 `ctypes.windll.user32.MessageBoxW` 弹出提示："缺少 Microsoft Edge WebView2 运行时，请从 https://go.microsoft.com/fwlink/p/?LinkId=2124703 下载安装后重新打开。"然后退出。
    3. 生成令牌，选一个空闲端口（`--dev` 模式下固定用 8765），在后台线程里运行 uvicorn。
    4. 打开 pywebview 窗口，标题为"投研面板"，地址为 `http://127.0.0.1:{port}/?token=…`（`--dev` 模式下改成 `http://localhost:5173/?token=…`）。通过 `js_api` 暴露 `pick_save_path()` 和 `pick_open_path()`。
    5. 托盘图标（pystray），菜单只有"打开"和"退出"两项。
    6. 当 `startup.minimize_to_tray` 为 true 时，点关闭按钮只隐藏窗口；只有托盘菜单的"退出"才真正退出，退出时先停止 uvicorn。
    7. 带 `--minimized` 参数启动时，不显示窗口，只显示托盘图标。
    8. 收到 `SHOW` 时，显示窗口并把它放到最前面。

- [ ] **Step 1: 写失败的测试**

```python
def test_second_instance_signals_first(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    shown = threading.Event()
    g = acquire("RP-test", on_show=shown.set)
    assert g is not None
    assert acquire("RP-test", on_show=lambda: None) is None
    assert signal_existing("RP-test") is True and shown.wait(2)
    g.release()

def test_webview2_detected_via_hkcu(fake_reg):
    fake_reg.set("HKCU", r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "pv", "130.0.2849.80")
    assert installed(reg=fake_reg)

def test_webview2_missing(fake_reg):
    assert not installed(reg=fake_reg)

def test_backend_thread_serves_health(tmp_path):
    srv = start_backend(ctx_for(tmp_path), port=0)
    assert httpx.get(f"http://127.0.0.1:{srv.port}/api/health", headers={"X-Panel-Token": srv.token}).status_code == 200
    srv.stop()
```

- [ ] **Step 2: 运行测试，确认失败**　`.venv\Scripts\python -m pytest desktop/tests -v` → 预期结果：FAIL
- [ ] **Step 3: 实现**。窗口和托盘部分不写自动化测试，用 Step 5 的手动检查来验证。
- [ ] **Step 4: 运行测试，确认通过** → 预期结果：全部 passed
- [ ] **Step 5: 手动检查**　先运行 `cd frontend && npm run build`，再运行 `.venv\Scripts\python desktop/launcher.py`。检查以下几点：
  - 窗口能正常打开，显示 C 布局，标题栏显示"个人"；
  - 能添加 `600519` 并录入一笔初始持仓；
  - 点关闭后，窗口缩到托盘；
  - 再运行一次 launcher，原来的窗口会被唤出来，而且进程管理器里只有一个后端进程；
  - 托盘菜单的"退出"能真正退出。
- [ ] **Step 6: Commit**　`git commit -m "feat: desktop launcher with single instance, webview2 check, tray"`

### Task 11: 打包（安装程序 + 免安装版）

**Files:**
- Create: `packaging/research_panel.spec`、`packaging/installer.iss`、`packaging/build.ps1`、`packaging/smoke_test.ps1`

**Interfaces:**
- Consumes: `desktop/launcher.py`、`frontend/dist`
- Produces:
  - `build.ps1` 依次执行：`npm --prefix frontend run build` → `pyinstaller packaging/research_panel.spec`（onedir 模式，输出到 `dist/ResearchPanel/ResearchPanel.exe`；用 `collect_data_files("akshare")` 带上 akshare 自带的数据文件，`frontend/dist` 打包到 `web/` 目录；关闭控制台窗口）→ 用 `Compress-Archive` 生成免安装版 `dist/ResearchPanel-portable.zip` → 用 `iscc packaging/installer.iss` 生成 `dist/ResearchPanel-Setup.exe`。
  - `installer.iss` 的关键配置：`PrivilegesRequired=lowest`、`DefaultDirName={localappdata}\Programs\ResearchPanel`、开始菜单快捷方式和可选的桌面快捷方式、`AppName=投研面板`。卸载时不删除 `%LOCALAPPDATA%\ResearchPanel\workspaces`。
  - `smoke_test.ps1`：带 `--smoke` 参数启动打包好的 exe。这个参数会让 launcher 只启动后端（不开窗口），请求一次 `/api/health`，然后退出；返回 200 时退出码为 0。这个参数需要在 Task 10 的 launcher 里加上。
- 依赖：如果本机没有 Inno Setup 6，先运行 `winget install JRSoftware.InnoSetup` 安装（按用户安装即可）。

- [ ] **Step 1: 在 launcher 里加上 `--smoke` 参数**，并补一个测试：`test_smoke_mode_exits_zero`（直接调用 `main(["--smoke"])`，断言返回 0）
- [ ] **Step 2: 运行测试，确认通过**　`.venv\Scripts\python -m pytest desktop/tests -v`
- [ ] **Step 3: 写好 spec、iss 和两个 ps1 脚本，然后构建**　`powershell -ExecutionPolicy Bypass -File packaging/build.ps1` → 预期结果：`dist/` 下生成 `ResearchPanel-Setup.exe` 和 `ResearchPanel-portable.zip`
- [ ] **Step 4: 冒烟测试**　`powershell -File packaging/smoke_test.ps1` → 预期输出：`SMOKE OK`
- [ ] **Step 5: 手动检查**：
  - 用普通用户身份双击 Setup.exe，安装过程中不应弹出 UAC 提权提示；
  - 能从开始菜单打开应用；
  - 解压免安装版的 zip 后，exe 也能运行；
  - 卸载后，`%LOCALAPPDATA%\ResearchPanel\workspaces` 仍然保留。
- [ ] **Step 6: Commit**　`git commit -m "build: pyinstaller + per-user inno setup installer and portable zip"`

---

## 推迟到后续阶段计划的内容（设计文档中有，但不属于本阶段）

- 关闭 AKShare 后手动导入行情、净值的 Excel/CSV → 第 2 阶段（档案的数据结构定下来之后再做）
- 定投计划自动生成流水（需要按日期取净值）→ 第 4 阶段
- 界面上的盘中刷新、晨报定时任务和"下次打开时补跑" → 第 2、3 阶段（本阶段只保存设置值）
- 重建向量索引 → 第 5 阶段
- 更改数据目录位置并迁移数据 → 第 2 阶段之前的小任务（本阶段已经能读取 `bootstrap.json`，但设置页只显示路径，不能修改）
