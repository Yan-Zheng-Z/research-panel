# 晨报版块改版 实施计划（2026-11-03）

**需求来源**：用户 `Think.txt` 第 1 条 + 用户确认的示意图（"我觉得可以你的这个排版，先做出来看看效果" → "Build it"）。参考项目对比见对话记录（daily_stock_analysis、TrendRadar、MarketBrief、AlphaPulse AI、FinNews-AI、go-stock）。

**目标**：晨报从上到下改为：① 关键数字气泡条 → ② 今日要点（[n] 可跳转到对应条目）→ ③ 我的持仓（每个有消息的标的一张卡：交易规则标签、涨跌、一句话结论 + 利好/利空/中性、新闻与公告分开标注、页面内展开原文；无消息的标的合并成一行）→ ④ 今晚宏观数据（紧凑列表）→ ⑤ 市场要闻（同一事件多来源合并、按“与持仓相关 / 宏观政策 / 其他要闻”分组、近 3 小时标“新”、可展开原文）。

**沿用约束**：第 3 阶段全部 Global Constraints（防幻觉系统提示、编号来源、数字核对、token 预算、只用 deepseek-flash、时间用 `panel/clock.py`、红涨绿跌、不新增依赖）。

## 决定（交付时向用户说明）

- R1 **不增加模型调用**：一句话结论与倾向放进现有的 `briefing.classify` 调用里一起返回（输出从数组改为对象 `{"summary","stance","items":[...]}`；旧数组格式仍能解析，旧缓存不失效）。结论同样要求带 [n]，经数字核对，并纳入“删除未核实数字”。
- R2 **合并规则（不调用模型）**：标题去掉标点和【】前缀后，字符二元组 Jaccard ≥ 0.5 且发布时间相差 ≤ 6 小时，视为同一事件；保留最新一条为主，原文按来源依次拼接（“【财联社 05:02】……”）。先合并、再排序取前 10。
- R3 **分组规则**：命中持仓 / 关注的名称、代码、行业词 → “与持仓相关”；否则命中宏观政策关键词（央行、人民银行、国务院、财政部、发改委、证监会、统计局、美联储、降准、降息、利率、通胀、CPI、PPI、GDP、PMI、就业、非农、关税）→ “宏观政策”；其余 → “其他要闻”。
- R4 **“新”**：发布时间在生成时刻前 3 小时内。
- R5 **持仓卡片的涨跌**：股票 / ETF 取行情缓存的涨跌幅；场外基金取当天估值，没有则取最近一期净值的日涨跌（注明“净值 MM-DD”）；都没有就不显示。
- R6 **关键数字气泡**：前端由已有的隔夜市场、宏观日历、持仓新闻重要程度算出，不新增后端字段；取不到的不显示。

## 任务

1. 后端 `rank.py`：`cluster(items)`、`group_of(item, terms)`；`collect._flash_sources` 先合并再排序，记录每条要闻的来源列表、分组、是否新；`collect` 为每个标的附上涨跌与交易规则标签。测试：`test_briefing_rank.py`、`test_briefing_collect.py`。
2. 后端 `generate.py`：classify 输出对象格式与兼容解析；持仓内容加 `summary`（text / stance / checks）与每条新闻的 `kind`；要闻条目带 `group / outlets / fresh`；`api/briefing.py` 的删除 / 恢复覆盖 summary。测试：`test_briefing_generate.py`、`test_briefing_api.py`。
3. 前端 `BriefingView.tsx` 按新排版重写各节；`AiText` 点击 [n] 时滚动并高亮对应条目。测试：`BriefingPage.test.tsx`、`AiText.test.tsx`。
4. 全量测试、用户数据副本实机查看、打包冒烟、PROGRESS 与决定记录。
