# 投研面板（Research Panel）

一个 Windows 桌面上的个人投研工具，用来管理自己的投资，也用来练习券商研究员的日常工作：看行情、记持仓、读研报、写晨报、做基金尽调和行业研究。

所有数据都存在本机。后端只监听 `127.0.0.1`，大模型只在设置里打开后才会调用。

## 主要功能

- **标的与持仓**：股票、基金、ETF 的标的列表和持仓台账，支持多账户、场外基金按金额或份额记账，显示 T+0 / T+1 / 场外确认日。
- **标的档案**：盘中行情、分时、K 线（日线和 5 / 15 / 30 / 60 分钟，含 MACD）、财务数据、新闻公告研报、个人笔记。
- **一日三报**：晨报、午报（12:10）、收盘复盘（15:30），以及周报、月报。可以删除，也可以归档。
- **监控**：组合净值曲线（时间加权，扣除资金进出）、回撤、行业敞口、提醒、基金筛选与对比、行业页。
- **资料库**：上传文件、抓取网页或研报入库，自动解析和本地 OCR，用本地向量和关键词混合检索，自动抽取关键数字。
- **AI 工作区**：侧栏对话，回答逐字显示，可以跳到出处原文；可导出 Word / PDF。
- **基金尽调**：公募和私募（管理人 / 产品），分五部分、共 16 个检查点，有版本和归档。
- **行业研究**：用四个分析框架研究行业，也可以从股票或基金出发做行业研究。
- **模板管理**：晨报、基金尽调、行业研究三个内置模板，可以修改，也可以恢复默认。

## 防幻觉设计

大模型（DeepSeek）写出的内容要经过程序检查后才保存：

- 给模型的每条来源都编号，模型写的每个数字都要标出出处，程序逐个对照原文核对。
- 核对不上的数字会被删掉，界面上标成“〔未核实数字已删除〕”。进入归档区的内容里不会有未核实数字。
- 行情、净值这类结构化数据里的数字，模型只写占位编号，保存前由程序换成真实数字。
- 有 token 预算、结果缓存和每日用量上限。

## 技术栈

| 部分 | 用的技术 |
|------|----------|
| 后端 | Python 3.12、FastAPI、SQLite、AKShare（固定 1.20.2） |
| 前端 | React 19、TypeScript、Vite、Ant Design、ECharts、TipTap |
| 桌面 | pywebview（WebView2）、pystray（托盘） |
| 资料库 | ONNX Runtime + bge-small-zh-v1.5（本地向量）、RapidOCR、pypdf |
| 大模型 | DeepSeek（OpenAI 兼容接口，用 httpx 直接调用） |
| 打包 | PyInstaller；Inno Setup 安装器（可选） |

## 目录结构

```
backend/panel/     后端：接口（api/）、数据源（data/）、大模型调用（llm/）、
                   防幻觉（ai/）、晨报（briefing/）、资料库（library/）、
                   尽调（dd/）、行业研究（industry_research/）等
backend/tests/     后端测试（pytest）
frontend/src/      前端页面和组件
desktop/           桌面启动器：单实例、WebView2 检查、窗口、托盘
packaging/         打包脚本、PyInstaller 配置、冒烟测试
docs/superpowers/  设计文档（specs/）、实施计划（plans/）、决定记录
```

## 从源码运行

需要：Windows 10 / 11、Python 3.12、Node.js、Microsoft Edge WebView2 运行时。

```bash
# 1. 安装后端依赖
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"

# 2. 安装前端依赖并构建
npm --prefix frontend ci
npm --prefix frontend run build

# 3. 启动桌面窗口
.venv/Scripts/python.exe desktop/launcher.py
```

开发时用 `--dev` 模式（后端固定在 8765 端口，前端热更新）：

```bash
npm --prefix frontend run dev                        # 前端，http://localhost:5173
.venv/Scripts/python.exe desktop/launcher.py --dev   # 另开一个终端
```

用户数据存在 `%LOCALAPPDATA%\ResearchPanel`。DeepSeek API Key 在设置页填写，保存在 Windows 凭据管理器里，不会写进数据库或日志。

## 测试

```bash
.venv/Scripts/python.exe -m pytest -q   # 后端
cd frontend && npx vitest run           # 前端
npm --prefix frontend run build         # 前端类型检查 + 构建
```

## 打包

```bash
powershell -ExecutionPolicy Bypass -File packaging/build.ps1
dist/ResearchPanel/ResearchPanel.exe --smoke   # 冒烟测试，成功时输出 SMOKE OK
```

产物是 `dist/ResearchPanel/`（免安装文件夹）和 `dist/ResearchPanel-portable.zip`。第一次打包会下载本地向量模型，并按固定的 sha256 校验。装了 Inno Setup 时还会生成安装程序。

## 文档

- 总体设计：[`docs/superpowers/specs/2026-10-29-research-panel-design.md`](docs/superpowers/specs/2026-10-29-research-panel-design.md)
- 当前进度和已知问题：[`PROGRESS.md`](PROGRESS.md)
- 开发规则：[`AGENTS.md`](AGENTS.md)

## 说明

本项目仅供个人学习和研究使用，不构成任何投资建议。行情和资讯来自公开数据源，可能延迟或出错。
