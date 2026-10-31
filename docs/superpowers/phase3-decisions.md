# 第 3 阶段实施中的决定

计划：`docs/superpowers/plans/2026-10-30-phase3-briefing.md`。计划里已写明的替用户做的决定 E1–E11 见计划正文。下面是执行时计划没写清或写漏、由实施方自行决定的事项，每条附"如果错了的代价"。

| # | 决定 | 原因 | 如果错了的代价 |
|---|------|------|----------------|
| Q1 | 把新增的 `panel.ai`、`panel.briefing` 加入 `pyproject.toml` 的 `[tool.setuptools] packages` | 计划每个 Task 的 Files 清单都没列 `pyproject.toml`，但新包需要进安装/打包清单；`packaging/build.ps1` 用 PyInstaller 分析导入，暂不依赖它，但安装与将来打包都应包含 | 一处一行改动；漏了会导致安装版导入缺包 |
