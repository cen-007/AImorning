# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- 推送：QQ 邮箱为主（预留 Resend 配置切换）；仅主邮件失败时用 PushPlus 补发「1 条速览 + 目录 + Pages 全文链接」
- 调度：GitHub Actions，每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前送达，接受 ±20 分钟
- 存档：`archive/YYYY-MM-DD.md` + GitHub Pages（每次全量构建，不提交 `site/`）
- 自查：文末 1 行健康条 + 失败 PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源体检
- 仓库：`AImorning`（public）

## 当前状态（2026-12-23）

- v1.1 规格、信源矩阵与 ADR-0001 已完成第二轮调研修订
- 代码尚未初始化
- 下一步按敏捷节奏从 [HANDOFF.md](HANDOFF.md) 开始：先搭 M0 骨架 + 首批 8 个最稳源跑出第一份真实样刊

## 文档

| 文档 | 用途 |
|---|---|
| [HANDOFF.md](HANDOFF.md) | 会话交接：当前状态、下一步、Secrets、红线 |
| [docs/v1-spec.md](docs/v1-spec.md) | v1 冻结规格：目标、流程、输出、验收 |
| [docs/sources-v1.md](docs/sources-v1.md) | v1 候选信源与 M1 验证清单 |
| [decisions/2026-12-22-v1技术选型.md](decisions/2026-12-22-v1技术选型.md) | v1 技术选型（ADR-0001）：运行时、依赖、模块、LLM 契约、CI、测试 |
| [WORKLOG.md](WORKLOG.md) | 工作日志（共享 vault 项目日志页的普通镜像；Windows 软链需管理员权限，已回退） |

## v1.1 速览

- 工作日 16–20 条：AI 6–8、科技创新 5–7、GitHub 5
- 周末由 LLM 按素材密度自动挑重点：每类 3–5 条，总量不超过 10 条
- 信源分层：官方一手 > 英文科技/工程分析 & Techmeme 雷达 > 社区信号（HN/Lobsters/HF/GitHub） > 中文补漏（默认 0–2 条）
- 流水线：元数据采集 → 预筛去重 → `deepseek-flash` 单次全局打分聚类 → 入围项正文/README 补全（`trafilatura`/GitHub API）→ 单编单审写作
- 结构：今日速览 → AI → 科技创新 → GitHub → 趋势观察（有信号才写）→ 文末健康条
- 去重：同一事件只出现一次，优先链接一手原文
- 推送：QQ 邮箱 HTML 全文（可切 Resend）；失败时 PushPlus 发 1 条速览+目录+Pages 链接
- 存档：公开仓库 Markdown + 最简 GitHub Pages（构建期生成，不入库）
- 验收：连续 14 天送达率 ≥90%、重复事件 0、一手/准一手 ≥60%、15 分钟内读完
