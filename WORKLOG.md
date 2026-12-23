# AImorning WORKLOG

> Windows 工作区创建符号链接需要管理员权限，本文件改用普通镜像日志；权威实体在 `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`。每次收尾写日志时两处同步。

## 2026-12-22 12:14 · v1 规格冻结与会话交接
- 结论：v1 定为「精简深度版」：工作日 AI 6–8 / 科技创新 5–7 / GitHub 5（16–20 条），周末每类 3–5、总量 ≤10；QQ 邮箱主发、失败时 PushPlus 补发；一手优先 + 分析补位 + 社区验证；07:10 CST 触发。
- 产出：`E:\project\AImorning\` 下 `docs/v1-spec.md`、`docs/sources-v1.md`、`README.md`、`HANDOFF.md`、`AGENTS.md`、`WORKLOG.md`（普通镜像）；共享 vault 项目日志页；`agents/workspaces.md` 登记。
- 坑：WORKLOG 软链因 Windows 管理员权限失败，改普通镜像；OpenViking MCP 交接时 disconnected，以文件与 Obsidian 日志为准；GitHub Actions cron 有延迟，触发点前移到 07:10；GitHub Trending 曾停更，需 Trendshift / API 兜底；核心信源入口尚未逐项验证。
- 状态：规格与交接完成；代码、config、dry-run、Actions、Secrets、Pages 均未开始。

## 2026-12-22 17:52 · 会话交接读取与信息获取
- 结论：已读工作区 6 个文件（AGENTS/README/HANDOFF/docs/v1-spec/docs/sources-v1/WORKLOG）与 vault 项目日志；v1 规格冻结、代码未开工，下一步按 HANDOFF 从 M0（git init + 骨架）开始，再进 M1（14 源验证）。
- 坑：OpenViking MCP 仍 disconnected（list_mcp_resources 报 server is disconnected）；pwsh 沙箱 workspace grant 失败（SetNamedSecurityInfoW failed Win32 5），需文件工具或 danger-full-access。
- 状态：交接完成，等待执行 M0。

## 2026-12-22 17:59 · v1 技术选型定稿
- 结论：Python 3.12 + pyproject（setuptools，src 布局）；运行时仅 httpx/feedparser/openai/PyYAML/Jinja2，开发 pytest；同步 httpx + ThreadPoolExecutor(6) 抓取；DeepSeek `json_object` 两段（打分 temp 0.1 / 写作 temp 0.3）；stdlib smtplib 发 QQ、httpx 调 PushPlus 分片；state 为 JSON 原子写；pytest + MockTransport 全离线；单 workflow 两 job（build / deploy Pages），workflow_dispatch `dry_run` 默认 true。
- 产出：`E:\project\AImorning\decisions\2026-12-22-v1技术选型.md`（ADR-0001）；README 文档表、HANDOFF §2 加指针；WORKLOG 与 vault 日志同步。
- 坑/待定：Reddit 未登录 JSON 在 Actions IP 可能 403（回退 old.reddit RSS）；OpenAI/Anthropic 等官方站无 RSS 时 M1 评估 html_generic；PushPlus 单条上限待实测（先 16000 字符/片）。
- 状态：完成，下一步 M0。

## 2026-12-23 21:50 · 第二轮实证调研与 v1.1 方案修订
- 结论：保留原有产品需求，基于第二轮调研修订 v1.1：1）LLM 切换至 `deepseek-flash`（原 `deepseek-chat` 已于 2026-07-24 下线），改单次全局打分聚类 + 弹性字数验收 + 单编单审（Two-Pass Critic）；2）补齐「科技创新」核心信源（Ars/Verge 放宽全站 + MIT Tech Review + IEEE Spectrum + Nature/Quanta），接入 Techmeme 焦点雷达，放弃匿名必 403 的 Reddit 改用 Lobsters + HN，The Batch/Import AI 调为周更补充源；3）新增 Enrich 二段正文/README 补全（引入 `trafilatura` + GitHub REST API）防摘要幻觉；4）主邮件抽象 `EmailProvider`（默认 QQ SMTP，预留 Resend 免域名切换），PushPlus 补发改为 1 条速览+目录+Pages 链接（避开 5 req/min 限频）；5）新增四层免运维自查（文末健康条 + `if: failure()` 微信告警 + Healthchecks.io 死人开关 + `state/health.json`）；6）`site/` 不提交 git、cron 改为 `47 22 * * *`（06:47 CST）、改为先用首批 8 源最快出样刊的敏捷节奏。
- 产出：同步更新 `docs/v1-spec.md`、`docs/sources-v1.md`、`decisions/2026-12-22-v1技术选型.md`、`README.md`、`HANDOFF.md`、`WORKLOG.md` 与 Obsidian vault 权威项目日志。
- 状态：v1.1 规格与选型定稿，等待按敏捷路线启动 M0 + 首批 8 源样刊闭环。
