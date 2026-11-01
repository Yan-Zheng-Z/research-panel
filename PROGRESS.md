# 投研面板 · 交接进度（PROGRESS）

> 最后更新：2026-11-01。给接手的 Agent 看：先读本文件，再读 `AGENTS.md`（工作规则）。
> 本文件只记"现在到哪了、下一步做什么、有哪些坑"；需求细节以设计文档和计划为准，不在这里重复。

## 1. 项目是什么

Windows 桌面应用"投研面板"，给用户个人投资 + 券商研究员岗前练习用。后端 Python（FastAPI，仅监听 127.0.0.1），前端 React，pywebview 包成桌面窗口，PyInstaller 打包。

- 设计文档（唯一需求来源）：`docs/superpowers/specs/2026-10-29-research-panel-design.md`
- 用户最初的想法：`思考.txt`（只作背景，不作需求）

## 2. 阶段进度

| 阶段 | 内容 | 状态 | 计划 | 实施决定记录 |
|------|------|------|------|--------------|
| 1 | 骨架：工作空间、标的列表、持仓台账、设置、打包 | ✅ 已完成，已合并 master | `docs/superpowers/plans/2026-10-30-phase1-skeleton.md` | `docs/superpowers/phase1-decisions.md`（R1–R12） |
| 2 | 标的档案（股票 / 基金 / ETF，含盘中行情、分时、K 线、财务、新闻公告研报、笔记） | ✅ 已完成，已合并 master（合并提交 `37f412f`） | `docs/superpowers/plans/2026-10-30-phase2-archive.md` | `docs/superpowers/phase2-decisions.md`（P1–P14） |
| 2b | K 线 MACD + 5/15/30/60 分钟周期 | 📝 只有计划，**已并入第 3 阶段 Task 9–10**，不单独执行 | `docs/superpowers/plans/2026-10-30-phase2b-macd-minute-kline.md` | — |
| 3 | 每日晨报 + DeepSeek 调用层 + 防幻觉 + token 控制 + MACD + 数字快照历史 | ✅ **已完成并合并 master**（快进至 `dd81cd4`）；打包后 smoke 需在正常环境重跑 | `docs/superpowers/plans/2026-10-30-phase3-briefing.md`（12 个 Task） | `docs/superpowers/phase3-decisions.md`（Q1–Q20） |
| 4 | 监控 / 基金筛选 | 未开始 | — | — |
| 5 | AI 工作区、模板管理、资料库（RAG）、导出 | 未开始（设计规则已写进 spec §6.5） | — | — |

## 3. 当前 git 状态

- 本地仓库，**没有远程，没有推送过**。用户明确说"先不推送"。
- 分支：
  - `master`（当前分支）：第 1、2、3 阶段代码，测试全绿（打包 smoke 待正常环境验证）。
  - `phase3-briefing`：已快进合并进 master，可删除。
- 用户的 GitHub 账号是 **Yan-Zheng-Z**；本机 `gh` 登录的是另一个账号 `zyz122302-lang`，**不要用它给本项目建仓库或推送**。
- 测试基线：审查修复前 pytest 436 通过、vitest 102 通过；修复后 pytest 442 通过（+6 个后端回归测试）、vitest 105 通过（+3 个前端回归测试）。
- 打包冒烟：本机 DSH 沙箱下 **未验证**（frozen exe 的 `tempfile` 0700 ACL 限制），需在正常环境重跑 `packaging/build.ps1` 与 `packaging/smoke_test.ps1`，确认 `SMOKE OK`。
- 已知偶发失败：`test_search_returns_both_for_colliding_code`（约 2/20），原因见第 6 节，不是新改动导致。

## 4. 下一步（按顺序）

1. 第 3 阶段已合并 master（2026-11-01，快进到 `dd81cd4`）。
   - 待你在正常环境重跑 `packaging\build.ps1` 与 `packaging\smoke_test.ps1`，确认 `SMOKE OK`；本机沙箱的 `%TEMP%` ACL 与中文路径导致 frozen exe 启动失败。
   - 若要用真实 DeepSeek Key 验证晨报 AI 部分：在设置里填 Key、打开“外部大模型”，生成一次后抽查引用、红标和复核结果。
2. 下一阶段是第 4 阶段（组合监控 / 基金筛选），尚未开始。

## 5. 第 3 阶段已定的关键事项（执行时别改）

- 模型：**只用 `deepseek-flash`**（服务端当前是 DeepSeek-V4.1-Flash-1017）。**不用 `deepseek-v4-pro`**。`deepseek-chat` / `deepseek-reasoner` 已从官方文档消失。
- DeepSeek 用 `httpx` 直调 `POST {base_url}/chat/completions`，不引入 openai SDK，不依赖 `response_format`。
- token 控制：场景预算、规则抽关键句（≤300 字）、sha256 结果缓存、用量记账、每日上限 300 万、截断时 2× 重试（最多 8000）。详见计划 Global Constraints 与 spec §8.2。
- 防幻觉：共用系统提示（全文在计划里，模板不能关）、编号来源表、程序核对数字、未核实数字替换为"〔未核实数字已删除〕"、今日要点做一次复核调用。
- 计划替用户做的决定 E1–E11 列在计划正文"本计划替用户做的决定"一节，交付时要向用户说明。
- 迁移编号：`004_llm`、`005_briefing`、`006_snapshots`（001–003 已存在）。

## 6. 环境与已知坑（踩过的，别再踩）

| 问题 | 处理办法 |
|------|----------|
| 本机有两个 Python：项目 venv 是 3.12，系统里还有 VeighNa 的 3.13 | **永远用 `.venv/Scripts/python.exe`**，不要用裸 `python` |
| 本机时区是澳大利亚东部（UTC+11），不是北京时间 | 所有存储时间和时间比较都用 `backend/panel/clock.py`（规则 P14），不要用 `datetime.now()` |
| 项目路径含中文（`操作面板`），curl_cffi 读不了非 ASCII 路径的 CA 证书 | `ensure_ascii_ca_bundle` 先用 Windows 8.3 短路径（纯 ASCII）指向同一证书文件，取不到才复制到用户临时目录（Q23/Q24）；新增数据源走 `panel/data/` 现有入口即可 |
| 东方财富 push2、雪球接口在本机被拦 | 已换源：K 线 / 指数 / 分钟线用新浪，行情与五档用腾讯 `qt.gtimg.cn`，公司资料用巨潮 |
| AKShare 版本 | 固定 `==1.20.2`（试过 1.20.6，东财照样被拦，没升级） |
| 研报 PDF 在 `pdf.dfcfw.com` | 下载白名单已含 `*.dfcfw.com`（P12） |
| 调外部数据的探测脚本会卡死 | 每次调用加超时（如 `timeout 60`），脚本放 scratchpad，不入库 |
| `python -` 加 heredoc 在本机会卡住 | 改用写临时脚本文件或用 Edit 工具 |
| 打包失败"文件被占用" | 用户开着 `dist/ResearchPanel/ResearchPanel.exe`，请用户关掉再打包 |
| 打包后启动报 `ImportError: DLL load failed while importing _ssl` | venv 是 Anaconda Python，`_ssl.pyd` 依赖 `anaconda3\Library\bin` 的 `libssl-3-x64.dll`、`libcrypto-3-x64.dll`；`packaging/research_panel.spec` 已显式收集（Q21） |
| 5173 端口上有一个旧 vite（没有代理配置） | 自己起的 vite 用 5174；旧进程没动过，不要擅自杀进程，需要时请用户处理 |
| 后台有 `C:\veighna_studio\python.exe -` 进程 | 来源不明，与本项目无关，不要碰 |
| Inno Setup 未安装 | 安装器那一步会自动跳过；安装它需要用户同意（许可证） |

暂缓未修的问题：
- 证券代码表后台刷新"先删后插"没加锁 → 上面那个偶发测试失败；刷新瞬间搜索可能短暂为空。第 1 阶段遗留。
- 第 2 阶段终审留下的小问题（K 线默认缩放、持仓页重复请求、Chart ref 等），见 `docs/superpowers/phase2-decisions.md`。

## 7. 常用命令（在项目根目录执行）

```bash
.venv/Scripts/python.exe -m pytest -q                 # 后端全量测试
cd frontend && npx vitest run && cd ..                # 前端测试
npm --prefix frontend run build                       # 前端构建（含 tsc 类型检查）
powershell -File packaging/build.ps1                  # 打包（前端 → PyInstaller → 便携 zip）
powershell -File packaging/smoke_test.ps1             # 打包后冒烟
```

## 8. 交接时要更新本文件

每完成一个 Task、每次合并、每个新发现的坑，都在本文件对应位置更新一行，并把"最后更新"日期改掉。
