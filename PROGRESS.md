# 投研面板 · 交接进度（PROGRESS）

> 最后更新：2026-12-12。给接手的 Agent 看：先读本文件，再读 `AGENTS.md`（工作规则）。
> 本文件只记“现在到哪了、下一步做什么、有哪些坑”；需求细节以设计文档和计划为准，不在这里重复。

## 0. 一句话状态

第 1–4 阶段和 5a（资料库 + AI 工作区 + 导出）已合并到本地 `master`（5a 用户 2026-11-15 同意合并）。5a 合并前做过：整分支审查与修复、坏文件重试上限、一次真实界面试用（独立测试实例 + 真实 Key）及其发现的两处修复、一轮小修。第 5b 阶段拆成三块：① 基金尽调 → ② 行业研究 → ③ 模板管理。**① 基金尽调已完成并合并 master**（用户 2026-11-15 试用新版后同意合并，合并提交 `3d2b867`）；新版程序已替换到 `%LOCALAPPDATA%\Programs\ResearchPanel`，上一版保留为 `ResearchPanel-old`，更早一版为 `ResearchPanel-old-1112`。② 行业研究已在分支 `phase5b-industry` 完成（设计 `docs/superpowers/specs/2026-11-15-phase5b-industry-design.md`、计划 `docs/superpowers/plans/2026-11-15-phase5b-industry.md`，用户 2026-11-15 说“全部继续”后由 Claude 细化并执行），已合并 master；分支里还包含 `phase5b-polish` 的小修（尽调导出共用、净值表头单位、真实 Key 试用发现的检查点编号与百分号问题）。③ 模板管理已在分支 `phase5b-templates`（基于 `phase5b-industry`）完成：左侧“📝 模板”集中修改晨报（午报 / 复盘 / 周报 / 月报共用）、基金尽调、行业研究三个内置模板，可恢复默认；用户 2026-11-15 定范围“只管现有报告模板”，不做对话模板。两个分支已于 2026-11-15 经用户同意合并 master（合并提交 `79a5964`），新版已替换安装，备份为 `ResearchPanel-old` / `-old-2` / `-old-1112`。2026-12-12 经用户同意，已推送到 GitHub 公开仓库 `Yan-Zheng-Z/research-panel`（只推 `master`）。

## 1. 项目是什么

Windows 桌面应用“投研面板”，给用户个人投资 + 券商研究员岗前练习用。后端 Python（FastAPI，仅监听 127.0.0.1），前端 React，pywebview 包成桌面窗口，PyInstaller 打包。

- 设计文档（唯一需求来源）：`docs/superpowers/specs/2026-10-29-research-panel-design.md`
- 用户最初的想法：`思考.txt`（只作背景，不作需求）

## 2. 阶段进度

| 阶段 | 内容 | 状态 | 计划 | 实施决定记录 |
|------|------|------|------|--------------|
| 1 | 骨架：工作空间、标的列表、持仓台账、设置、打包 | ✅ 已完成，已合并 master | `docs/superpowers/plans/2026-10-30-phase1-skeleton.md` | `docs/superpowers/phase1-decisions.md`（R1–R12） |
| 2 | 标的档案（股票 / 基金 / ETF，含盘中行情、分时、K 线、财务、新闻公告研报、笔记） | ✅ 已完成，已合并 master（合并提交 `bfe868e`） | `docs/superpowers/plans/2026-10-30-phase2-archive.md` | `docs/superpowers/phase2-decisions.md`（P1–P14） |
| 2b | K 线 MACD + 5/15/30/60 分钟周期 | ✅ 已并入第 3 阶段 Task 9–10 并完成，不单独执行 | `docs/superpowers/plans/2026-10-30-phase2b-macd-minute-kline.md` | — |
| 3 | 每日晨报 + DeepSeek 调用层 + 防幻觉 + token 控制 + MACD + 数字快照历史 | ✅ **已完成并合并 master**；整分支审查与修复完成；打包 smoke 已验证 `SMOKE OK` | `docs/superpowers/plans/2026-10-30-phase3-briefing.md`（12 个 Task） | `docs/superpowers/phase3-decisions.md`（Q1–Q24） |
| 4 | 监控（组合曲线、行业敞口、提醒、周报/月报）、基金筛选与对比、行业页 | ✅ 14 个 Task 完成，整分支审查修复 `a41cec2`；已合并 master | `docs/superpowers/plans/2026-11-10-phase4-monitor.md` | `docs/superpowers/phase3-decisions.md`（Q63–Q90） |
| 5a | 资料库（上传 / 网址 / 研报入库、解析、本地 OCR、切块、本地向量 + 关键词混合检索、关键数字抽取、检查与重建）、AI 侧栏对话（逐字显示、出处跳转、只留核实数字）、Word / PDF 导出 | ✅ 14 个 Task + 整分支审查修复 + 试用修复 + 小修完成，**已合并 master**（2026-11-15） | `docs/superpowers/plans/2026-11-11-phase5a-library-workspace.md` | `docs/superpowers/phase3-decisions.md`（Q91–Q127）；设计 `docs/superpowers/specs/2026-11-11-phase5a-library-workspace-design.md`（L1–L11） |
| 5b-① | 基金尽调（公募 + 私募管理人 / 产品，五部分 16 个检查点、三种状态、两张清单、版本、归档、导出） | ✅ 11 个 Task + 整分支审查修复 + 走查修复完成，已合并 master（`3d2b867`） | `docs/superpowers/plans/2026-11-15-phase5b-fund-dd.md` | `docs/superpowers/phase3-decisions.md`（Q128–Q156）；设计 `docs/superpowers/specs/2026-11-15-phase5b-fund-dd-design.md`（U1–U8、B1–B12） |
| 5b-② | 行业研究（行业页四框架分析、股票 / 基金的行业研究、版本、归档、导出） | ✅ 10 个 Task + 整分支审查修复 + 真实 Key 试用修复，已合并 master（`79a5964`） | `docs/superpowers/plans/2026-11-15-phase5b-industry.md` | `docs/superpowers/phase3-decisions.md`（Q157–Q181）；设计 `docs/superpowers/specs/2026-11-15-phase5b-industry-design.md`（U1–U8、I1–I10） |
| 5b-③ | 模板管理（三个内置报告模板的查看、修改、恢复默认） | ✅ 3 个 Task + 整分支审查修复，已合并 master（`79a5964`） | `docs/superpowers/plans/2026-11-15-phase5b-templates.md` | `docs/superpowers/phase3-decisions.md`（Q182–Q188）；设计 `docs/superpowers/specs/2026-11-15-phase5b-templates-design.md` |

## 3. 当前 git 状态

- 远程 `origin` = https://github.com/Yan-Zheng-Z/research-panel（公开，2026-12-12 用户同意后只推了 `master`）。推送前为不公开私人邮箱，所有本地分支的提交作者邮箱改成了 GitHub 匿名邮箱，提交号全部变化，本文件和决定记录里的提交号已同步换成新号。改写前的完整备份：`.superpowers/rewrite/backup-before-email-rewrite.bundle`（旧号 → 新号对照表 `map.txt`）。
- 当前分支 `master`，工作区干净；`phase3-briefing` 已快进合并后删除。
- 第 3 阶段的最终功能提交是 `8ac60d3`（整分支审查修复）；其后是打包修复：
  - `cbabe0a` 打包补 Anaconda 的 OpenSSL DLL（`_ssl`）
  - `0bf8933` 打包版 smoke 失败原因落盘
  - `dd53734` CA 证书用户临时目录回退
  - `3bfa36e` 用 Windows 8.3 短路径解决中文路径 CA（最终使 smoke 通过）
  - `c5059c4` 显式候选目录优先于短路径（测试语义）
  - 本文件更新为交接提交，具体哈希看 `git log --oneline -8`
- 用户的 GitHub 账号是 **Yan-Zheng-Z**；本机 `gh` 现在登录的是 Yan-Zheng-Z（另一个账号 `zyz122302-lang` 也在本机，**不要用它给本项目推送**）；本仓库 `user.email` 已设为 Yan-Zheng-Z 的匿名邮箱，否则 GitHub 会拒收推送。
- 测试基线（最新）：**pytest 442 passed、vitest 105 passed**，`npm --prefix frontend run build` 通过。
  - 说明：442 是整分支修复后、用 ASCII 临时目录跑出的记录。本机 DSH 沙箱直接用工作区临时目录跑时，`backend/tests/test_ca_bundle.py` 会有 2 个用例因 `tmp_path` 含中文失败（环境性）；排除该文件时 439 passed。
- 打包：`dist/ResearchPanel/ResearchPanel.exe` 与 `dist/ResearchPanel-portable.zip` 已用最新代码重建；打包 exe 以 `--smoke` 直接运行返回 **`SMOKE OK`**（2026-11-01）。`packaging/smoke_test.ps1` 已改成会打印失败原因，建议用户在正常 PowerShell 里再复跑一次确认。
- 已知偶发失败：`test_search_returns_both_for_colliding_code`（约 2/20），原因见第 6 节，不是新改动导致。
- 已知偶发失败（前端）：`BriefingPage.test.tsx` 的“生成中轮询状态，完成后刷新”约 1/5 失败（停止轮询的 40ms 时序断言），master 原代码上同样复现，未修。
- **分支 `fix-after-phase3`（2026-11-01，用户同意后已快进合并到 master 并删除分支）**：用户试用后提出的修正，决定记录见 `phase3-decisions.md` Q25–Q27：
  - `1d20e97` 修复档案“我的持仓”白屏（持仓接口的 account 是 `{id,name}` 对象，前端当文字渲染导致整页崩溃；第 2 阶段遗留）；基金单位成本显示 4 位小数
  - `ce55ed0` 晨报启动即生成，不限交易日（Q25）
  - `aa6dc04` 左侧持仓行“移除”（Q26，新接口 `DELETE /api/positions/{id}?account_id=`）
  - `e3b7824` 场外基金买卖按金额 + 份额录入（Q27）
  - 测试：pytest 449 passed（另 2 个 `test_ca_bundle` 为已知中文路径环境失败）；vitest 108 中 107 passed（1 个为上面的已知偶发）；前端构建通过。
  - 用户数据里有一笔录错的基金流水（南方半导体产业股票发起A，价格 2000、份额 878.77），需用户删除后按新表单重录，**不要替用户改数据库**。
- **分支 `feat-settle-tags`（2026-11-03，未合并）**：`581dad6` T+0 / T+1 / 场外确认日标签（Q28，迁移 `007_fund_types`）。pytest 465 passed（另 2 个 `test_ca_bundle` 已知环境失败）；vitest 110 passed。同一提交修了 `test_jobs` 里依赖真实日期的“收盘后任务”测试（到 11-03 才暴露）。
- **分支 `briefing-redesign`（2026-11-03，未合并）**：晨报改版，计划 `docs/superpowers/plans/2026-11-03-briefing-redesign.md`，决定 Q29、Q30。`46b4cd0` 后端（要闻合并 / 分组 / 标新、持仓涨跌与交易规则、一句话结论 + 倾向并入 classify 调用）；`0cf0b66` 前端新排版。pytest 475 passed（另 2 个已知环境失败）；vitest 115 passed；已在用户数据副本上实机看过。
- **事故记录（2026-11-03）**：用数据副本实机验证时触发了晨报生成，副本与用户共用工作空间 id，`secrets` 从系统钥匙串读到了用户真实的 DeepSeek Key，发生了一次真实调用（今日要点，失败未记账）。以后用副本验证时**不要触发生成**，或先在副本设置里关闭“外部大模型”。
- **已查明并修复（2026-11-03 / 11-04）**：晨报“大模型输出不完整 / 无法解析”、调用拖到 344 秒，原因是 DeepSeek 不传参数时**默认开启思考模式**，推理 token 计入输出上限，要点与复核每次都顶满上限被截断。修复：调用层发送 OpenAI 兼容字段 `reasoning_effort`，默认 `none`（Q31），并按区域分别可调（Q32：设置页“晨报思考强度”“AI 工作区思考强度”）。`9c6c11f`、本分支后续提交。**第 5 阶段 AI 工作区的场景名不能以 `briefing` 开头**，否则会用晨报的思考强度。
- **分支 `daily-reports`（2026-11-04 起，用户 2026-11-10 确认后快进合并到 master `04037e6`；运行中的就是这一版，上一版备份在 `%LOCALAPPDATA%\Programs\ResearchPanel-old-1105b`）**：一日三报（晨报改版、午报 12:10、复盘 15:30）。设计 `docs/superpowers/specs/2026-11-04-daily-reports-design.md`，计划 `docs/superpowers/plans/2026-11-04-daily-reports.md`（13 个 Task），进度账本 `.superpowers/sdd/2026-11-04-daily-reports/progress.md`（已完成的 Task 不要重做）。Task 1 ✅ `35b67d2`；Task 2 ✅ `38d80f1`；Task 3 ✅ `cae3705`（沪深港通不做：接口没有成交额）；Task 4 ✅ `4eb73b9`；Task 5 ✅ `236ab79`；Task 6 ✅ `f669bff`；Task 7 ✅ `6d0a48e`；Task 8 ✅ `ed5c082`；Task 9 ✅ `91dc1c9`（测试里禁止新数据源联网）；Task 10 ✅ `9f45460`（测试会等后台生成线程结束，不再联网）；Task 11 ✅ `855be72`；Task 12 ✅ `867dcc3`；整分支审查修复 `7e875bf`。决定 Q37–Q62 见 `phase3-decisions.md`（Q51 分句无编号时按同段编号核对；Q52–Q56 结构化数据里的数字由程序填写：模型只写〔F编号〕，保存前替换。**以后新增的 AI 场景，结构化数据一律走 `panel/ai/facts.py` 占位符**）。
  - 新数据源（`panel/data/market_sources.py`）：乐咕涨跌家数、同花顺行业 / 行业资金流、新浪概念、东财涨停池、上交所两融、腾讯指数行情（成交额万元→亿元）。**同花顺函数必须串行**（并发会让进程崩溃），已加锁且取锁最多等 60 秒。沪深港通没有成交额，不做（Q44）。
  - `market_snapshots` 表只追加，用于“比上一交易日同时段”和板块连续上榜天数；只有 11:30–13:00 的午盘、15:00 后的收盘才写快照（Q49）。
  - 测试：测试里调用新数据源一律报错“测试中禁止联网”；conftest 在关库前等晨报 / 报告后台线程结束。新写测试要自己替换取数函数。
  - 用户 2026-11-05 起用真实 Key 实际使用；11-05 截图暴露的问题已修（Q57–Q62），之后用户未再报问题，11-10 同意合并。
  - 暂缓的小问题（不影响数字对错）：复盘列表读取时清理 60 条记录偏慢；晚上补净值会刷新所有关注的基金（不只持仓）；板块连续上榜天数最多数到 6–7 天；占位符后模型自写错编号时正确数字会被删；更多见账本 `.superpowers/sdd/2026-11-04-daily-reports/progress.md` 的 `minor (deferred)` 行。
- **分支 `briefing-archive`（2026-11-04，已快进合并到 master；新版已换上 `%LOCALAPPDATA%\Programs\ResearchPanel`）**：晨报删除与归档（Q33，迁移 `008_library_archive`）。归档区是**资料库的一部分**（用户定义）：第 5 阶段公告、访谈、尽调、行业分析等产出都进同一张 `library_archive` 表，晨报页的“归档区”入口以后可扩展为资料库入口。**进归档区的内容不能有未核实数字（硬性要求）**。已在用户数据副本实机验证归档 / 查看 / 恢复。11-04 的真实晨报正常生成，说明关闭思考模式的修复生效。
- **同分支 `233f7ae`（2026-11-04）**：晨报只保留已核实数字（Q34，`briefing/clean.py`），归档区与 AI 检索隔离（Q35，已写进设计文档 §6.3 / §6.5）。去掉了“删除所有未核实数字 / 恢复原文”。
- **已修（2026-11-04，Q36）**：数字核对器漏匹配（正负号 / 方向词、来源标题里声明的数量级、“降至”等水平词）。修后用户 11-04 晨报 61/61 核实、11-03 只删 1 个真的没标来源的数字。下面这条是原记录：
- ~~下一步建议~~：数字核对器漏匹配。实测 11-04 晨报被删的 11 个数字里，像“NYMEX 原油跌 0.45、跌幅 0.47%、API 库存变动 -526.7 万桶”这类很可能是对的，疑似负号（跌 / -）与“万桶”等单位匹配不上。现在未核实的会被直接删除，核对器的准确度变得关键；先拿 11-03、11-04 被删的 18 个数字逐个对照来源找规律再修 `guard.verify`。
- 用户 `Think.txt`（项目根目录，未纳入 git）列了后续需求，已与用户商定顺序：① T+0/T+1 标签（已做）→ ② 晨报版块改版（先调研 GitHub 类似项目，出对比再定方案）→ ③ 基金经理 / 管理人尽调、④ 行业研究（写进设计文档，排入第 4、5 阶段后再出计划）。
- 用户已删除项目根目录的 `思考.txt`（工作区显示为已删除），这是用户自己的操作，不要恢复也不要提交。
- 本机 Agent 运行环境里，Python 子进程不能在系统临时目录写 SQLite；需要数据副本时放 `.superpowers/scratch/`（git 已忽略），用 SQLite `backup()` 从原库只读导出，用完删除。
- 打包版的可运行副本在 `%LOCALAPPDATA%\Programs\ResearchPanel\`（见第 6 节 Low 标记那条）；每次重新打包后都要把 `dist\ResearchPanel` 复制过去，复制前请用户先退出正在运行的面板（含托盘）。

## 4. 下一步（按顺序）

1. 第 3 阶段（含一日三报）已全部合并到 master（2026-11-10）。
2. ✅ 基金尽调与行业研究设计已定稿：`docs/superpowers/specs/2026-11-10-dd-industry-design.md`（第 4 阶段先做基金指标计算和行业页数据，第 5 阶段做研报 / 网址抓取入库和两类 AI 报告）。第 5 阶段做资料库检索时**必须排除 `library_archive`（归档区）**（Q35）。
3. 第 4 阶段计划：`docs/superpowers/plans/2026-11-10-phase4-monitor.md`（14 个 Task，分支 `phase4-monitor`，用户 2026-11-10 批准，子代理逐个做；账本 `.superpowers/sdd/2026-11-10-phase4-monitor/progress.md`）。Task 1 ✅ `9265118`；Task 2 ✅ `5131abf`（组合曲线用扣除资金进出的时间加权指数算回撤和对比基准）；Task 3 ✅ `3b96130`；Task 4 ✅ `2b26d7f`；Task 5 ✅ `d3f7f8f`（新浪规模表超过 1 万条时自动翻页）；Task 6 ✅ `6972eae`；Task 7 ✅ `74eeb50`（对比取数有超时、全市场刷新在后台）；Task 8 ✅ `0e32dc1`（沿用原有提醒设置）；Task 9 ✅ `3611c8c`；Task 10 ✅ `cf12eb4`；Task 11 ✅ `68399b4`；Task 12 ✅ `30f0c7b`；Task 13 ✅ `b93dafa`。整分支审查修复 ✅ `a41cec2`（基金类型按大类匹配、回撤每轮只提醒一次、分红/拆分不扭曲曲线、行业页每块限时 20 秒、交易日收盘后自动刷新全市场数据、改方案条件后不误报）。Task 14 ✅（决定 Q63–Q86、打包冒烟）。2026-11-11 按用户要求把各轮审查暂缓的小问题全部处理（`90b1525`…`1e85ce2`，决定 Q87–Q90）。已合并 master（`82898ff`）。
4. 第 5a 阶段：设计与计划用户 2026-11-11 定稿 / 批准，子代理逐个做，账本 `.superpowers/sdd/2026-11-11-phase5a-library-workspace/progress.md`。Task 1–14 ✅（`5d83a7b` 依赖与表、`2147ee0` 解析与 OCR、`1c93e2d` 切块、`d44800f` 向量、`51e8d5d` 入库队列、`4308b0b` 网页与研报、`9442fbe` 关键数字抽取、`08cb012` 检索与检查、`1afa13b` 资料库接口、`de3eca2` 问答服务、`85fed69` 对话接口与导出、`d45aa7a` 资料库页面、`b3ea6a2` AI 侧栏、`267e0e9` 打包）。打包后安装文件夹 331.5 MB（原 157 MB），免安装 zip 152.5 MB；`--smoke` 已含真实向量与 OCR 检查。整分支审查修复 `51c1cef` `e922b9d` `e3780ab` `a1b2c35`（决定 Q116–Q121）；坏文件最多自动处理 3 次 `d8e4b15`（Q122，迁移 `012_library_attempts`）。2026-11-14 用独立测试实例（临时数据目录，默认空间同名 personal，所以会用到用户钥匙串里的真实 Key）+ 内置浏览器试用，发现并修复：模型写 `[1, 2]` / `[1-3]` / `【1】` 时整句数字被误删 `31e14a7` `65daf06` `b4bc0f9`（Q123，编辑回答的核对也统一处理并把位置映射回原文）；PDF 切块跨页导致出处页码早一页 `4da5ee3`（Q124）。小修：测试临时目录问题 `28c4f03`（Q125）；导出框回车、标题截断加"…" `4caa954`（Q126）；设置页"重新处理全部 PDF"（不调用大模型、关键数字按原文重新挂到新切块、整块写入一个事务）`6dddc7a` `0e2ddf9`（Q127）。已入库的旧 PDF 要点这个按钮才会用上新页码。下一步：5b（先与用户确认需求再写设计和计划）。新的 AI 场景：结构化数据一律走 `panel/ai/facts.py` 占位符，场景名不要以 `briefing` 开头（否则用晨报的思考强度）。
5. 第 5b 阶段 ① 基金尽调（分支 `phase5b-dd`，账本 `.superpowers/sdd/2026-11-15-phase5b-fund-dd/progress.md`）：Task 1 ✅ `f4244ff` 迁移 013 与框架；Task 2 ✅ `f5dc0f9` 资料关联尽调对象；Task 3 ✅ `d8f0f10` 净值表 / 托管估值表；Task 4 ✅ `15945b4` `88134c5` 公募取数；Task 5 ✅ `76810fe` `ed309ba` 按检查点备来源；Task 6 ✅ `dc7c998` `f50c8d5` 生成；Task 7 ✅ `1a880e5` 后台生成与归档；Task 8 ✅ `8f0edb6` `f1e1d19` 接口；Task 9 ✅ `f1100c9` `888b7b2` 尽调模块界面；Task 10 ✅ `e273bca` `eb0ba25` 报告页、档案入口、归档区、资料库筛选；整分支审查修复 ✅ `734ca45`；Task 11 ✅ `b33ce5e`（冒烟加尽调接口）`2e89f3d`（决定 Q128–Q156）；界面走查（假模型）发现净值表被当成资料引用，已修 `679bb3a`。测试：pytest 1168 passed / 4 skipped，vitest 267 passed，打包 `--smoke` 为 `SMOKE OK`。没有用真实 Key 生成过尽调报告。下一步：用户试用并同意后合并；然后 ② 行业研究。
6. 第 5b 阶段 ② 行业研究（分支 `phase5b-industry`，账本 `.superpowers/sdd/2026-11-15-phase5b-industry/progress.md`）：先在 `phase5b-polish` 修了尽调小问题与真实 Key 试用问题（`ad37104` `f7e4e28`，Q157–Q162）。Task 1 ✅ `8a2d976` `c826d11` 迁移 014、框架、模板；Task 2 ✅ `db45801` 行业服务开放研报整表 / 行业名单；Task 3 ✅ `33a536d` `e9cdd07` 行情来源；Task 4 ✅ `61b5e29` `a47be4a` 股票所属行业、基金重仓行业；Task 5 ✅ `377a666` `2b3010c` 备来源；Task 6 ✅ `e3a432d` `feff10e` 生成；Task 7 ✅ `8c74ede` `148310f` 后台生成与归档；Task 8 ✅ `4595edb` 接口；Task 9 ✅ `cadb585` `a101e48` 报告组件与行业页卡片；Task 10 ✅ `2ee3c1f` `8f36a2c` 标的行业研究页与入口；整分支审查修复 ✅ `86cfd4b`；真实 Key 试用（半导体，5 篇研报入库）修复 ✅ `63bd84c` `d98b230`。一份行业报告 6 次调用、约 2 万 token、约 50 秒。
7. 第 5b 阶段 ③ 模板管理（分支 `phase5b-templates`，账本 `.superpowers/sdd/2026-11-15-phase5b-templates/progress.md`）：Task 1 ✅ `24d16b0` `0d9b564` 字段定义、保存、恢复默认（共用 `save_builtin`）；Task 2 ✅ `dc700ce` 统一接口（`GET /api/templates`、`PUT /api/templates/item/{id}`、`POST …/reset`；晨报旧接口不变）；Task 3 ✅ `91657e7` 模板页；整分支审查修复 ✅ `105fea7`（晨报抽屉仍可改模型、切换工作空间重置模板页）。
8. 用户的总体要求仍是“一步一步来”：一次一个 Task，TDD，单独提交，不推送。

## 5. 第 3 阶段已定的关键事项（执行时别改）

- 模型：**只用 `deepseek-flash`**（服务端当前是 DeepSeek-V4.1-Flash-1017）。**不用 `deepseek-v4-pro`**。`deepseek-chat` / `deepseek-reasoner` 已从官方文档消失。
- DeepSeek 用 `httpx` 直调 `POST {base_url}/chat/completions`，不引入 openai SDK，不依赖 `response_format`。
- token 控制：场景预算、规则抽关键句（≤300 字）、sha256 结果缓存、用量记账、每日上限 300 万、截断时 2× 重试（最多 8000）。详见计划 Global Constraints 与 spec §8.2。
- 防幻觉：共用系统提示（全文在计划里，模板不能关）、编号来源表、程序核对数字、未核实数字替换为“〔未核实数字已删除〕”、今日要点做一次复核调用。核对时来源标题和时间也计入语料；货币/时间单位分开匹配（Q1–Q24 的最终修复）。
- 计划替用户做的决定 E1–E11 列在计划正文“本计划替用户做的决定”一节，交付时要向用户说明。
- 迁移编号：`004_llm`、`005_briefing`、`006_snapshots`（001–003 已存在，不要改旧迁移）。
- 打包相关的 Q21–Q24：Anaconda 的 OpenSSL DLL 必须显式收集；打包版 smoke 失败原因写 `smoke-result.txt`；CA 证书优先用 8.3 短路径，失败才复制到用户临时目录。详细理由见 `docs/superpowers/phase3-decisions.md`。

## 6. 环境与已知坑（踩过的，别再踩）

- （2026-11-15）在 Agent 环境里用 `packaging/smoke_test.ps1`（`Start-Process -Wait`）跑新打包的 exe 会一直挂起、不出结果；直接从 bash 运行 `dist/ResearchPanel/ResearchPanel.exe --smoke` 则正常返回 `SMOKE OK`。冒烟请直接运行 exe。
- （2026-11-15）尽调：净值表 / 托管估值表（资料的 `dd_role` 为 nav / custody）只给程序计算用，检索资料库给报告找出处时必须排除（`search_ctx(..., exclude_dd_roles=[...])`），否则每个检查点都会引用净值表。
- （2026-11-15）`test_industry_api.py::test_industry_detail_bounded_when_source_hangs` 只给 0.3 秒，机器忙时会偶发失败，单独重跑即可，不是代码问题。
- （2026-11-15）真实 Key 测试脚本轮询时不要每次睡 5 秒复用同一连接：服务端 keep-alive 也是 5 秒，会报“Server disconnected”。
- （2026-11-15）界面走查尽调用 `.superpowers/scratch/uitest/run_dd_backend.py`（端口 8766，假模型，不会调用 DeepSeek），不要用会读真实 Key 的 `run_test_backend.py` 去点"生成报告"。

| 问题 | 处理办法 |
|------|----------|
| 本机有两个 Python：项目 venv 是 3.12（Anaconda 基底），系统里还有 VeighNa 的 3.13 | **永远用 `.venv/Scripts/python.exe`**，不要用裸 `python` |
| 本机时区是澳大利亚东部（UTC+11），不是北京时间 | 所有存储时间和时间比较都用 `backend/panel/clock.py`（规则 P14），不要用 `datetime.now()` |
| 项目路径含中文（`操作面板`），curl_cffi 读不了非 ASCII 路径的 CA 证书 | `ensure_ascii_ca_bundle` 先用 Windows 8.3 短路径指向同一证书文件，取不到才复制到用户临时目录（Q23/Q24）；新增数据源走 `panel/data/` 现有入口即可 |
| 打包后启动报 `ImportError: DLL load failed while importing _ssl` | venv 是 Anaconda Python，`_ssl.pyd` 依赖 `anaconda3\Library\bin` 的 `libssl-3-x64.dll`、`libcrypto-3-x64.dll`；`packaging/research_panel.spec` 已显式收集（Q21） |
| 打包 smoke 只显示 `SMOKE FAIL: exit code 1` | 现在会把原因写到 `dist/ResearchPanel/smoke-result.txt`，并由 `smoke_test.ps1` 打印（Q22） |
| pytest 在沙箱里因临时目录 0700 ACL 报大量 PermissionError | 用 `.superpowers/scratch/pytest_tmp_mode_plugin.py`（run-only，不入库）强制 0755，并把 `--basetemp` 指到 ASCII 可写目录；正常环境直接 `pytest -q` |
| vitest/vite 在沙箱里 `spawn EPERM` | `NODE_OPTIONS=--require .superpowers/runtime/noexec.cjs` + `npx vitest run --pool=threads`；正常环境不需要 |
| 东方财富 push2、雪球接口在本机被拦 | 已换源：K 线 / 指数 / 分钟线用新浪，行情与五档用腾讯 `qt.gtimg.cn`，公司资料用巨潮 |
| AKShare 版本 | 固定 `==1.20.2`（试过 1.20.6，东财照样被拦，没升级） |
| 研报 PDF 在 `pdf.dfcfw.com` | 下载白名单已含 `*.dfcfw.com`（P12） |
| 调外部数据的探测脚本会卡死 | 每次调用加超时（如 `timeout 60`），脚本放 scratchpad，不入库 |
| `python -` 加 heredoc 在本机会卡住 | 改用写临时脚本文件或用 Edit 工具 |
| 打包版一启动就弹 `Unhandled exception in script`，`PermissionError ... logs\app.log`（2026-11-01） | 不是代码问题：Agent 沙箱给项目根目录设了 `Mandatory Label\Low`，`dist/` 下的 exe 继承后会以低完整性运行，写不了 `%LOCALAPPDATA%\ResearchPanel`。**不要直接运行项目里的 `dist\ResearchPanel\ResearchPanel.exe`**；把整个 `dist\ResearchPanel` 复制到 `%LOCALAPPDATA%\Programs\ResearchPanel` 再运行（复制出的文件不带 Low 标记）。不要去改项目目录的完整性标记（那是沙箱的安全设置）。 |
| 打包失败“文件被占用” | 用户开着 `dist/ResearchPanel/ResearchPanel.exe`，请用户关掉再打包 |
| 5173 端口上有一个旧 vite（没有代理配置） | 自己起的 vite 用 5174；旧进程没动过，不要擅自杀进程，需要时请用户处理 |
| 后台有 `C:\veighna_studio\python.exe -` 进程 | 来源不明，与本项目无关，不要碰 |
| Inno Setup 未安装 | 安装器那一步会自动跳过；安装它需要用户同意（许可证） |

暂缓未修的问题（第 3 阶段终审确认可接受、或影响很小）：

- 联网取数关闭时，晨报页仍会每 5 秒轮询记录（没有终止条件；有上限速率，但会一直转）。
- 后台任务生成完晨报后，记录视图会刷新，但左侧历史列表要等下次刷新/重进页面。
- 核对语料包含来源时间戳，裸数字（如 `7`）可能匹配到时间里的数字，属于放宽的误报面。
- 设置页“本月用量”仍用每日上限做分母显示，标签有误导。
- 复核理由 `consistency_reason` 里的数字没有单独核对/删除。
- 15:30 收盘后抓基金估算时当天净值通常还没公布，`actual_unit` 多为空；只能日后从净值历史回看。
- 无法解析的模型输出也会进结果缓存，重新生成会多一次缓存命中 + 一次真实重试。
- 快讯适配两个来源任一失败会整块失败（没有只保留健康源）。
- ~~引用格式只认 `[1][3]`，不认 `[1,3]` / `[ 1 ]`。~~ 已修（Q123，2026-11-14）。
- 旧数据库里已保存的 `deepseek-chat` 不会自动迁移到 `deepseek-flash`。
- 快照的 valuation / ranking / overview / managers 没有按目标交易日绑定（Q19 已接受），补跑时可能写入“最新缓存”而不是当天值。
- 晨报列表接口有 N+1 读取（≤60 行本地 SQLite，已接受）。
- 证券代码表后台刷新“先删后插”没加锁 → 上面那个偶发测试失败；刷新瞬间搜索可能短暂为空。第 1 阶段遗留。
- 第 2 阶段终审留下的小问题（K 线默认缩放、持仓页重复请求、Chart ref 等），见 `docs/superpowers/phase2-decisions.md`。
- **pip 装包会卡死**：pip 会去读 Windows 凭据管理器然后一直不动。必须加 `--keyring-provider disabled` 并设环境变量 `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring`（2026-11-11）。会话临时目录里不能建虚拟环境，探测用的环境放 `.superpowers/scratch/`。
- **打包要从 bash 调 `powershell.exe -File packaging/build.ps1`**：在 PowerShell 5.1 里直接执行会把 vite 写到 stderr 的警告当成错误而中断。
- 向量模型文件在 `packaging/cache/models/bge-small-zh-v1.5/`（已 git 忽略），`build.ps1` 按固定 sha256 校验，缺了才下载。
- **本机项目 venv 的 Python 写不进系统 Temp**（沙箱内外都一样），`tempfile.gettempdir()` 退回到项目目录：pytest 的 `pytest-of-*`、冒烟的 `rp-smoke-*` 会出现在项目根目录（已 git 忽略，可删）；`test_ca_bundle` 两个用例因此跳过（Q125）。
- `test_industry_api::test_industry_detail_bounded_when_source_hangs` 只在 Agent 沙箱里失败，沙箱外稳定通过（2026-11-15 连跑确认），不是代码问题。全量后端测试建议在沙箱外跑。
- 前端全量 vitest 在本机并行负载下，`BriefingPage.test.tsx`“显示五个板块且顺序正确”和 `SettingsRemount.test.tsx` 偶尔超时（文件第一个用例冷启动渲染超过 `findByText` 默认 1 秒 / 用例默认 5 秒）；单独跑这两个文件 44/44 通过。未修。
- Git Bash 自带的 curl 上传中文文件名会乱码（标题只剩扩展名、提示“不支持的文件类型”）；调试上传接口时用 `httpx`（见 `.superpowers/scratch/uitest/upload.py` 的写法），真实界面上传不受影响。
- 试用界面的方法：`.superpowers/scratch/uitest/run_test_backend.py` 起独立后端（端口 8765、令牌固定、临时数据目录），内置浏览器打开 `http://127.0.0.1:8765/?token=uitest-token`。默认空间名和用户一样是 `personal`，会读到用户钥匙串里的真实 Key——只在用户同意时提问。
- C 盘只保留一份安装（`%LOCALAPPDATA%\Programs\ResearchPanel`）和一份备份 `ResearchPanel-old`；用户从桌面 `操作面板\投研面板.lnk`（git 已忽略，本地 `.git/info/exclude`）启动。换新版：打包 → 复制到 `ResearchPanel-new` → 用户从托盘退出 → 删旧备份、当前版改名 `ResearchPanel-old`、新版改名 `ResearchPanel`。

## 7. 常用命令（在项目根目录执行）

```bash
# 后端全量（正常环境）
.venv/Scripts/python.exe -m pytest -q

# 本机 DSH 沙箱里（临时目录 ACL 绕过，run-only，不入库）
PYTHONPATH=.superpowers/scratch .venv/Scripts/python.exe -m pytest -q \
  -p pytest_tmp_mode_plugin -p no:cacheprovider \
  --basetemp="C:/Users/<用户名>/AppData/Local/Temp/rp-pytest"

# 前端
cd frontend && npx vitest run && cd ..
npm --prefix frontend run build                       # 含 tsc 类型检查

# 打包与冒烟
powershell -ExecutionPolicy Bypass -File packaging/build.ps1
powershell -ExecutionPolicy Bypass -File packaging/smoke_test.ps1
```

- `--basetemp` 必须是 ASCII 路径；工作区路径含中文，直接用工作区目录会让 `test_ca_bundle` 的 2 个用例失败。
- 打包前确认 `ResearchPanel.exe` 没在运行，否则 PyInstaller 会报文件被占用。

## 8. 交接时要更新本文件

每完成一个 Task、每次合并、每个新发现的坑，都在本文件对应位置更新一行，并把“最后更新”日期改掉。

## 9. 交接速览（给下一位 Agent）

**已验证（2026-11-01）**

- 第 3 阶段 12 个 Task 全部完成，整分支审查 + 一轮修复 + 定向复审通过。
- 后端 442 passed（ASCII 临时目录）、前端 105 passed、前端构建通过。
- 临时工作空间 + 真实数据源 + 关闭大模型：成功生成晨报，持仓新闻 7 条、宏观 4 条、隔夜市场 8 项、市场要闻 10 条，AI 板块显示“外部大模型已在设置中关闭”。
- 真实分钟 K 线 1970 根，MACD 正常计算。
- 打包 exe 直接运行 `--smoke` 返回 `SMOKE OK`（`packaging/smoke_test.ps1` 可复跑）。

**未验证**

- 真实 DeepSeek Key 调用（模型输出、复核、数字核对的真实效果）。
- 手工点界面（只在测试里渲染过）。
- 从干净环境完整跑 `packaging\build.ps1` 的产物（我是直接调 PyInstaller 重建的；脚本本身在用户机器上曾因 OpenSSL 失败，配置已修，建议再跑一次）。
- Inno Setup 安装程序（本机未安装，按设计跳过）。

**代码地图**

- `backend/panel/llm/`：DeepSeek 调用层、预算/缓存/用量。
- `backend/panel/ai/`：`guard.py`（防幻觉核心）、`consistency.py`（要点复核）。
- `backend/panel/briefing/`：时间窗、取数、排序、生成、存储、后台服务。
- `backend/panel/data/briefing_sources.py`：隔夜市场/宏观/快讯适配。
- `backend/panel/archive/metrics.py`（MACD）、`datasets.py`（分钟数据集）、`snapshots.py`（每日快照）。
- `backend/panel/api/briefing.py`、`api/archive.py`、`api/llm.py`。
- `backend/panel/jobs/runner.py`：晨报自动生成/补跑、收盘后快照。
- `frontend/src/briefing/`：`BriefingPage`、`BriefingView`、`AiText`、`TemplateDrawer`。
- `frontend/src/archive/KlineChart.tsx`：三栏 K 线 + 成交量 + MACD，股票和 ETF 共用。
- 迁移：`004_llm.sql`、`005_briefing.sql`、`006_snapshots.sql`。

**接手第一步**

1. 读 `AGENTS.md` → 本文件 → `docs/superpowers/phase3-decisions.md`（Q1–Q24）。
2. `git status` / `git log --oneline -10` 核对是否与本节一致；不一致以 git 为准并告诉用户。
3. 不要推送、不要合并、不要用 `deepseek-v4-pro`、不要新增依赖。
4. 要开始第 4 阶段，先和用户确认需求并写计划；当前没有第 4 阶段计划文件。
