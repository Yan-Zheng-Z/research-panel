# AGENTS.md · 接手本项目的工作规则

你在接手一个已经进行到一半的项目：Windows 桌面"投研面板"。前面的 Agent 已经完成第 1、2 阶段并写好第 3 阶段计划。你的工作是**按既有计划继续**，不是重新设计。

用户说中文。所有回复、界面文字、提交说明以外的文档都用简体中文。回复要短，先说结果。

---

## 1. 开始前必须读（按顺序）

1. `PROGRESS.md`：现在到哪了、下一步、已知坑。**以它为准，不凭记忆。**
2. 当前阶段的计划：`docs/superpowers/plans/2026-10-30-phase3-briefing.md`。先读开头的 Global Constraints、Review Focus 和"本计划替用户做的决定"三节，再读你要做的那个 Task。
3. 设计文档中与当前 Task 相关的章节：`docs/superpowers/specs/2026-10-29-research-panel-design.md`（例如晨报 §6.3、DeepSeek §8、防幻觉 §8.1、token 控制 §8.2、数字存储 §7.3）。
4. 前两阶段的实施决定：`docs/superpowers/phase1-decisions.md`、`docs/superpowers/phase2-decisions.md`。这些决定已经生效，不要推翻。
5. 再执行 `git status` 和 `git log --oneline -15`，确认分支和最近的提交与 `PROGRESS.md` 一致。不一致时，以 git 为准，并把差异告诉用户。

权威顺序：用户在对话里的话 > 设计文档 > 计划 > 决定记录 > 你自己的判断。

---

## 2. 绝对不要做的事

- **不要在用户明确批准前开始写第 3 阶段代码。** `PROGRESS.md` 写着"等用户批准"时，你的第一句话是问用户能否开始。
- **不要推送，不要建远程仓库**，不要 `gh repo create`。用户说过"先不推送"。将来推送也只能推到用户的账号 **Yan-Zheng-Z**，本机 `gh` 登录的 `zyz122302-lang` 不是本项目的账号。
- **不要合并到 master**，除非用户亲口同意。
- **不要用 `deepseek-v4-pro`**。默认模型和候选项都只有 `deepseek-flash`。
- **不要新增依赖**（Python 和前端都不加），除非计划里写了。前端依赖全部固定精确版本，不要改版本号。AKShare 固定 `==1.20.2`。
- **不要新建计划之外的文件、目录、模块或数据库表。** 计划每个 Task 都有 Files 清单，只动清单里的文件。确实需要清单外的文件时，先在决定记录里写一条（见第 5 节）再动手，而且新文件放在已有的目录结构里。
- **不要改动已存在的迁移文件**（`backend/panel/migrations/001–003`），新表只用新编号的迁移。
- **不要重构与当前 Task 无关的代码**，不要"顺手"改格式、改名、整理目录。
- **不要删除数据**：原始数据只追加；第 3 阶段晨报"重新生成"时旧版本进 `briefing_versions`，不删。
- **不要把 API Key、提示词原文、新闻正文、模型输出原文写进日志、错误信息或测试快照**（`panel/logsafe.py` 的规则）。
- **不要用真实的 DeepSeek Key 调用**，除非用户同意。测试一律用假模型 / fixture。
- **不要杀进程、不要装软件**（例如 Inno Setup）。需要时给用户一条带绝对路径的 PowerShell 命令，让用户自己执行。
- **不要在根目录或 `docs/` 下堆临时脚本、探测脚本、草稿。** 临时文件放会话的 scratchpad 或 `.superpowers/`（已被 git 忽略）。
- 不要跳过 git hooks（`--no-verify`），不要 `git reset --hard`、`git clean -fdx`、`push --force`。

---

## 3. 代码约定（违反就是 bug）

- Python 只用 `.venv/Scripts/python.exe`，不要用裸 `python`（本机还有一个 3.13 的 VeighNa Python）。
- **时间一律用 `backend/panel/clock.py`（北京时间，naive）**。本机时区是澳大利亚东部，`datetime.now()` 会错 3 小时。
- 外部数据只经过 `backend/panel/data/` 里的适配函数 + `fetch_frame` / `call_source` 取得，每次网络调用都要有超时。
- `ctx.conn` 只在 `ctx.lock` 内访问；**网络请求不能在锁内**。
- 写库前核对工作空间，用第 2 阶段的 `guarded_put` / `guarded_error` 模式，防止切换工作空间后写错地方。
- 接口错误统一用 `ApiError` 错误体；后端只监听 127.0.0.1，并校验 `X-Panel-Token`。
- 数据块统一格式：`{status: ok|loading|error, data, fetched_at, source, error, last_success_at, stale}`。一块失败只影响这一块。
- 界面文字简体中文；**红涨绿跌**；每个数据块显示"更新于"。
- 东方财富 push2、雪球在本机被拦，不要再拿它们当主数据源。已用的替代源见 `PROGRESS.md` 第 6 节。

---

## 4. 工作流程

1. **在 `phase3-briefing` 分支上工作**（不要在 master 上写代码）。
2. **一次只做一个 Task**，按计划顺序 Task 1 → 12。不跳着做，不同时做多个。
3. 每个 Task 按计划里的步骤，用 TDD：
   1. 写计划里列出的失败测试，测试名用计划给的名字；
   2. 运行，确认失败；
   3. 实现，签名和数值照计划原样用；
   4. 运行该文件的测试，确认通过；
   5. 再跑全量：`.venv/Scripts/python.exe -m pytest -q`；动了前端还要在 `frontend` 目录跑 `npx vitest run` 和 `npm run build`。
4. **每个 Task 单独提交**，提交说明用计划里给的那句（如 `feat(llm): ...`），结尾必须加一行：
   ```
   Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
   ```
5. 每完成一个 Task，在 `PROGRESS.md` 第 2、4 节更新状态（例如"Task 3 ✅ 提交 abc1234"），并改"最后更新"日期。和该 Task 一起提交，或单独提交 `docs: progress`。
6. 推荐的执行方式是 superpowers 的 subagent-driven-development（每个 Task 交给一个新的实现 Agent，做完再派一个审查 Agent）。它的进度账本在 `.superpowers/sdd/` 下。如果你接手时那里已有本计划的账本，**已标完成的 Task 不要重做**，从第一个未完成的接着做。
7. 12 个 Task 做完：整分支审查 → 修问题 → 打包冒烟（`packaging/build.ps1`、`packaging/smoke_test.ps1`）→ 向用户汇报（含 E1–E11 和执行中新增的决定）→ **问用户**是否合并。

---

## 5. 遇到计划没写清楚的地方

- 小问题（命名、计划内部前后矛盾、测试与文字不一致）：自己按设计文档定，**写进 `docs/superpowers/phase3-decisions.md`**（不存在就新建，格式照抄 `phase2-decisions.md` 的表格：编号 Q1、Q2…｜决定｜原因｜如果错了的代价），然后继续。
- 只有下面几种情况停下来问用户：
  - 要做不可逆或破坏性的操作；
  - 涉及密钥或安全；
  - 会影响本机或仓库以外的东西（推送、合并、装软件、杀进程、用真 Key）；
  - 计划错到怎么做都只能靠猜。
- 测试失败时先查原因，不要改测试去迁就实现，也不要把失败说成通过。`test_search_returns_both_for_colliding_code` 偶发失败是已知问题（见 `PROGRESS.md`），重跑一次确认即可，不要在当前 Task 里修它。

---

## 6. 汇报方式

- 每轮回复第一句说结果：做完了什么，或卡在哪。
- 说清楚哪些没验证，例如"没在真实界面里点过"或"没用真实 Key 测"。
- 不说"应该没问题"，要拿测试输出或命令结果作证据。
- 用户不是一直盯着看，少用自造术语。
