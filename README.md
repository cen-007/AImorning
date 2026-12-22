# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- 推送：QQ 邮箱为主；仅 QQ 邮箱失败时用 PushPlus 补发
- 调度：GitHub Actions，每天 07:10 CST（23:10 UTC）触发，目标 08:00 前送达，接受 ±20 分钟
- 存档：`archive/YYYY-MM-DD.md` + GitHub Pages
- 仓库：`AImorning`（public）

## 当前状态（2026-12-22）

- v1 规格已冻结
- 代码尚未初始化
- 下一步从 [HANDOFF.md](HANDOFF.md) 开始

## 文档

| 文档 | 用途 |
|---|---|
| [HANDOFF.md](HANDOFF.md) | 会话交接：当前状态、下一步、Secrets、红线 |
| [docs/v1-spec.md](docs/v1-spec.md) | v1 冻结规格：目标、流程、输出、验收 |
| [docs/sources-v1.md](docs/sources-v1.md) | v1 候选信源与 M1 验证清单 |
| [decisions/2026-12-22-v1技术选型.md](decisions/2026-12-22-v1技术选型.md) | v1 技术选型（ADR-0001）：运行时、依赖、模块、LLM 契约、CI、测试 |
| [WORKLOG.md](WORKLOG.md) | 工作日志（共享 vault 项目日志页的普通镜像；Windows 软链需管理员权限，已回退） |

## v1 速览

- 工作日 16–20 条：AI 6–8、科技创新 5–7、GitHub 5
- 周末由 LLM 按素材密度自动挑重点：每类 3–5 条，总量不超过 10 条
- 信源分层：官方一手 > 高质量分析/英文科技媒体 > 社区信号 > 中文补漏（默认最多 0–2 条）
- 结构：今日速览 → AI → 科技创新 → GitHub → 趋势观察（有信号才写）
- 去重：同一事件只出现一次，优先链接一手原文
- 推送：QQ 邮箱 HTML 全文；失败时 PushPlus 补发并分片
- 存档：公开仓库 Markdown + 最简 GitHub Pages
- 验收：连续 14 天送达率 ≥90%、重复事件 0、一手/准一手 ≥60%、15 分钟内读完
