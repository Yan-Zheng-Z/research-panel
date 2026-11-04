# 第 3 阶段实施中的决定

计划：`docs/superpowers/plans/2026-10-30-phase3-briefing.md`。计划里已写明的替用户做的决定 E1–E11 见计划正文。下面是执行时计划没写清或写漏、由实施方自行决定的事项，每条附"如果错了的代价"。

| # | 决定 | 原因 | 如果错了的代价 |
|---|------|------|----------------|
| Q1 | 把新增的 `panel.ai`、`panel.briefing` 加入 `pyproject.toml` 的 `[tool.setuptools] packages` | 计划每个 Task 的 Files 清单都没列 `pyproject.toml`，但新包需要进安装/打包清单；`packaging/build.ps1` 用 PyInstaller 分析导入，暂不依赖它，但安装与将来打包都应包含 | 一处一行改动；漏了会导致安装版导入缺包 |
| Q2 | `fetch_macro_calendar(day)` 的 `time` 列返回完整 `"YYYY-MM-DD HH:MM"`，不是纯时钟；界面显示时取后 5 位 | 全局约束要求日期时间统一为北京时间完整格式，来源表也要能核对日期；计划里的 UI 表格只影响显示层 | 改一个适配函数的拼接与两条测试断言；Task 4 显示时截取 |
| Q3 | “空值为 None”只适用于数值列（`actual`/`forecast`/`previous`/`importance`）；文本列（`time`/`region`/`event`）允许空字符串 | 原句在宏观表语境里指数值缺失；文本空串在界面和来源表里都可直接显示 | 一个函数里的几行转换 |
| Q4 | 快讯同一标题同一时间时保留财联社那条（`url=None`），东方财富那条丢弃 | 财联社是计划里的主快讯源；要求只说按标题去重，没有规定优先级 | 改一行排序/去重优先级；界面少一个可点链接 |
| Q5 | 保留 `重要性` 的中文/星级映射（虽当前数据只出现数字） | 数据源字段将来可能改回中文；映射有合成测试，不影响现状 | 无用分支，约 10 行 |
| Q6 | Task 2 的 `select_sources` 遇到第一条超预算资料就停止（后续更小的资料也计入舍弃） | 计划原文“逐条加入，直到…将超过预算为止”按字面实现，行为可解释 | 若改为跳过继续，舍弃计数和预算语义变化 |
| Q7 | `ChatResult` 增加 `cached: bool = False`，`service.call` 命中缓存时置 True | Task 4 的 `usage.cached_calls` 需要知道每次调用是否命中缓存，而 Task 1 的接口没给这个信号；比事后查用量表可靠 | 一个字段和一行赋值；错的话改 Task 4 聚合逻辑 |
| Q8 | 模板校验失败抛 `TemplateError(ValueError)`，带 `.field` 和中文消息，由 Task 5 的 API 转成 422 | 计划把 `test_template_validation` 放在 Task 4，但 Task 4 没有 API 层；repo 层抛带字段的异常，API 层再映射，职责更清楚 | Task 5 多一层映射；错的话改异常类型 |
| Q9 | 新增 `005_briefing.sql` 后同步更新 `backend/tests/test_db.py`、`test_workspaces.py` 里的迁移数量断言 | 迁移数量断言是已有测试的硬编码，新迁移必须一起改，否则全量必红；不在 Task 4 的 Files 清单里但属于必要连带改动 | 两行断言；错的话测试红 |
| Q10 | `consistency.review_highlights(ctx, settings, api_key, sources, highlights, ...)` 以 `ctx` 开头，而不是计划写的 `(settings, api_key, sources, highlights)` | 它必须经 `llm.service.call` 调用，而该函数需要 `ctx`（预算、缓存、用量记账都在 ctx 上）；计划这个接口没写全 | Task 5 按真实签名调用；错的话改一个调用点 |
| Q11 | JobRunner 的 `briefing` 任务对同一 (工作空间, 日期) 最多每 10 分钟重试一次（沿用收盘后任务的重试冷却），即使当天晨报是 error 状态 | 计划只说“没有 running/done 就生成”；若取数失败留下 error，5 秒一次的 tick 会无限重试、重复计费；加冷却后行为可预期 | 失败后最多等 10 分钟再试；错的话改一个常量 |
| Q12 | “删除未核实数字”只作用于 AI 文本（要点 `text`、持仓新闻 `impact`）：每项另存 `stripped_text`，顶层 content 记 `stripped: true`；`restore` 只去掉 `stripped_text` 和标记，原文 `text`/`impact` 永不覆盖 | 计划要求原文保留、可恢复；覆盖原文会违反“原始数据只追加” | 字段结构小改；错的话前端读错字段 |
| Q13 | Task 7 允许修改 `frontend/src/briefing/BriefingPage.tsx`，把已有的“模板设置”按钮接到 `TemplateDrawer` | 计划 Task 7 的 Files 只列两个新文件，但抽屉必须由晨报页的按钮打开；否则功能不可达。改动只是挂载与开关状态 | 一处挂载；错的话按钮无反应 |
| Q14 | 分钟 K 线的 `max_age` 用 `panel/clock.py` 的北京时间按“工作日 + 交易时段（9:30–11:30 / 13:00–15:00）”判断：盘中 5 分钟，否则 1 天；节假日的工作日会按盘中处理 | `Spec.max_age` 是静态 `timedelta`，取数路径拿不到数据库连接；为了节假日也精确需要把日历注入数据集，改动远大于收益。节假日多刷新几次不影响正确性（有节流与缓存） | 节假日盘中会多几次后台刷新；错的话可改成可调用 max_age |
| Q15 | `Spec.max_age` 允许是可调用对象（返回 `timedelta`），由 `archive/service.py` 在读取/判断过期时解析成当前值 | 分钟数据集需要“盘中 5 分钟 / 盘后 1 天”的动态过期时间，2b 计划要求按交易时段计算，而 `Spec` 原本只有静态 `max_age`；在 service 层解析是改动最小、所有调用方自动受益的做法 | 一处类型扩展；错的话改回静态值，盘中刷新变慢 |
| Q16 | 新增 `minute_kline` 后同步更新 `test_archive_service.py`、`test_instruments.py`、`test_source.py` 的注册表断言 | 与 Q9 同理：已有测试硬编码注册表键集合，新增适配函数必须一起改，否则全量必红；这些文件不在 2b Task 1 的 Files 清单里，属必要连带改动 | 三处断言；错的话测试红 |
| Q17 | ETF 概览页增加 K 线段，复用从股票页抽出的 `KlineChart` 组件；允许修改 `frontend/src/archive/fund/OverviewTab.tsx` | 2b 计划 Task 2 写明“若 ETF 没有 K 线图则复用股票的 K 线组件”，而 ETF 页原来只有净值图；不添加则 ETF 永远看不到分钟周期与 MACD | 复用组件 + 一个板块；错的话 ETF 页多一块图 |
| Q18 | 新增 `006_snapshots.sql` 后把 `test_db.py`、`test_workspaces.py` 的迁移数量断言从 5 改成 6 | 与 Q9 同理，必要连带改动 | 两行断言 |
| Q19 | 快照遇到“缓存里的数据日期不等于目标交易日”时跳过而不是写入（已对 quote 的 `trade_date`、estimate 的 `as_of` 生效） | 收盘后补跑时 `refresh_quotes` 取的是今天、目标日可能是上一交易日；追加表写错就无法改，宁可留空；valuation/ranking/overview/managers 暂无日期可核对，仍按最新缓存写 | 补跑日可能缺 quote/estimate 快照；错的话改判定条件 |
| Q20 | Task 12 允许修改 `desktop/tests/test_launcher.py`（计划的 Files 只写了 launcher 与打包 spec） | smoke 新增两个探针后必须有确定性测试覆盖顺序、鉴权、超时和失败退出；否则只能靠真实打包验证 | 一个测试文件；错的话删掉新增测试 |
| Q21 | `research_panel.spec` 的 Anaconda DLL 清单显式加入 `libssl-3-x64.dll`、`libcrypto-3-x64.dll` | 实机打包后启动报 `ImportError: DLL load failed while importing _ssl`；venv 是 Anaconda Python，`_ssl.pyd` 的依赖在 `anaconda3\Library\bin`，PyInstaller 不会自动收集 | 两个 DLL；错的话打包版仍无法启动 |
| Q22 | `smoke()` 在打包版失败时把原因写到 exe 同目录的 `smoke-result.txt`；`smoke_test.ps1` 读取并打印它 | 打包版是 `console=False`，`print` 没有控制台，用户只看到 `SMOKE FAIL: exit code 1`，无法定位；写文件后一条命令就能看到具体原因 | 一个输出文件；错的话 smoke 更难诊断 |
| Q23 | CA 证书候选目录增加 `%USERPROFILE%\AppData\Local\Temp\ResearchPanel` 和 `%SystemRoot%\Temp\ResearchPanel`；smoke 失败信息带上 temp/profile | 实机 smoke 报 “no ASCII-safe CA bundle”：`ProgramData`/`Public` 普通用户不可写，而 `tempfile.gettempdir()` 在打包 exe 里会回退到中文项目目录；用户级 Temp 是确定可写且 ASCII 的位置 | 两个候选目录；错的话 smoke 仍卡在 CA |
| Q24 | `ensure_ascii_ca_bundle` 先用 `GetShortPathNameW` 取证书文件的 8.3 短路径（纯 ASCII），取不到再走复制候选目录 | 项目路径含中文，打包版 `tempfile` 又回退到中文目录，复制到用户目录在实机也失败；短路径指向同一个文件，无需写权限，实测 `SMOKE OK` | 一个 Win32 调用；8.3 被禁用时回退到复制逻辑 |

## 第 3 阶段之后的修正（2026-11-01，用户实机试用后提出）

| # | 决定 | 原因 | 如果错了的代价 |
|---|------|------|----------------|
| Q25 | 晨报改为“每个工作空间打开后的第一轮就生成当天晨报”，不再限交易日、不再等 08:30；程序一直开着跨天时仍在设定时间生成；手动“立即生成”也不再限交易日。新闻窗口不变（上一交易日 15:00 起） | 用户要求“启动程序时自动跑一次”，并选择“不限交易日” | 周末多一次取数和模型调用；改回只需恢复 runner 的交易日条件 |
| Q26 | 左侧持仓行加“移除”（二次确认），调用新接口 `DELETE /api/positions/{instrument_id}?account_id=` 删除该标的在该账户下的全部流水 | 用户找不到删除持仓的入口；持仓由流水推算，删光流水即从持仓消失 | 删除不可恢复（有二次确认）；错的话去掉按钮 |
| Q27 | 场外基金的买入/卖出改为按“金额 + 份额”录入：后端在没填价格、填了金额时换算成交价（买入：(金额 − 手续费) ÷ 份额；卖出：(到账金额 + 手续费) ÷ 份额，保留 8 位小数），每笔单独换算，支持多次分批买卖；股票、ETF 不变 | 用户把买入金额 2000 填进了“价格”，成本被算成 175 万；支付宝基金交易本来就是金额 + 份额 | 旧的错误流水不会自动修正，需用户删除重录 |
| Q28 | 持仓 / 关注 / 档案头部显示交易规则标签：股票 T+1；ETF 中跨境 / QDII、债券、商品（含黄金）、货币类 T+0（金色），其余 T+1，类型未知显示 T+?；场外基金标“场外·T+1 确认”，QDII 为 T+2。基金类型存新表 `fund_types`（迁移 007，不改 `universe` 的列），取不到时退回档案缓存的基金概况；ETF 名称含恒生 / 港股 / 纳指 / 标普 / 日经 / 德国 / 法国 / 中概 / 黄金 / 债 / 货币 时也判 T+0 | 用户 2026-11-03 要求并确认规则；东方财富可能把港股 ETF 标成“指数型-股票”，名称兜底 | 个别 ETF 判错时调整关键词；迁移会让代码表在下次搜索时重新下载一次 |
| Q29 | 晨报改版（计划 `plans/2026-11-03-briefing-redesign.md`，决定 R1–R6）：关键数字气泡、今日要点 [n] 页内跳转、持仓卡片（交易规则、涨跌、一句话结论 + 倾向、新闻 / 公告分开、页内原文）、无消息标的合并一行、宏观紧凑列表、要闻合并 / 分组 / 标新。一句话结论放进原有 classify 调用，不增加模型调用；旧晨报（无新字段）仍能显示 | 用户确认示意图后要求实现 | 页面结构变化较大；错了可回退 `BriefingView.tsx` |
| Q30 | 宏观数据默认只显示两星及以上，其余收起为“另有 N 项低重要性数据（展开）”；事件名已含地区时不再重复地区；气泡显示“重要宏观数据 N 项” | 实机数据有 75 项，多为一星的国债竞拍等，挤占整页 | 想看全部需多点一次 |
| Q31 | 调用层默认发送 `reasoning_effort: "none"`（新设置 `llm.reasoning_effort`，可选 none / low / high / max / 留空 = 不发送） | 实机排查：DeepSeek 不传参数时默认开启思考模式，推理 token 计入输出上限，晨报要点与复核每次都顶满上限被判“输出不完整”，加倍重试仍截断；一次调用拖到 344 秒。`reasoning_effort` 是 OpenAI 兼容标准字段，不算写死 DeepSeek 专有参数 | 关闭思考后推理深度下降；晨报是基于给定资料的归纳，影响小；需要时改设置即可 |
| Q32 | 思考强度按区域分别可调（取代 Q31 的单一设置）：`llm.reasoning_effort.briefing` 与 `llm.reasoning_effort.workspace`，默认都是 none；设置页“大模型”卡片两个下拉框（关闭（推荐）/ 低 / 高 / 最高）。场景名以 `briefing` 开头用晨报设置，其余（第 5 阶段 AI 工作区等）用工作区设置。开启思考时自动在输出上限之外加思考额度（低 4000 / 高 16000 / 最高 32000）并放宽超时（180 / 300 / 600 秒）；不同强度的答案分开缓存 | 用户 2026-11-04 要求可调，且 AI 工作区也要有 | 开启后 token 用量和耗时明显上升，设置页已注明；第 5 阶段新场景名不能以 briefing 开头 |
| Q33 | 晨报删除与归档（计划 `plans/2026-11-04-briefing-delete-archive.md`，A1–A7）：删除 = 彻底删除（连同历史版本）；归档 = 移入资料库归档区（通用表 `library_archive`，迁移 008），归档前把所有 AI 文字里的未核实数字替换为删除标记、去掉复核理由，归档内容不含任何未核实数字；归档区可只读查看、恢复（恢复的是清理后的版本）、彻底删除；今天的晨报归档后当天不再自动生成，删除后本次运行不再自动生成 | 用户 2026-11-04 要求，且“归档不能有未核实数字”为硬性要求 | 恢复后拿不回被删的数字原文；错了可只回退前端入口 |
| Q34 | 晨报只保留已核实数字（取代第 3 阶段“未核实标红 + 一键删除 / 恢复原文”）：新模块 `briefing/clean.py` 用来源对所有 AI 文字（要点、复核理由、新闻影响、持仓一句话）重新核对，未核实的替换为删除标记；生成时保存前清理，读取旧晨报时也清理（库里原记录不改，留作追溯），归档复用同一清理。复核理由没标来源时按它所复核的要点的引用核对。去掉 `strip-unverified` / `restore` 接口与界面按钮；状态栏显示“全部已核实，已删除 N 个” | 用户 2026-11-04：“所有的晨报必须只使用已经核实的数字” | 删掉的数字找不回（旧晨报的原文仍在库里）；删除标记偶尔让句子不通顺 |
| Q35 | 归档区与 AI 检索隔离：不进语义 / 关键词检索、不自动带入上下文，只能在 AI 工作区手动加入对话；不设“标记为可检索”开关。写进设计文档 §6.3、§6.5 | 用户 2026-11-04 | 第 5 阶段实现检索时必须排除 `library_archive` |
