# AImorning 会话交接

- 交接时间：2026-12-23（Asia/Shanghai）
- 上游会话：2026-12-22 规格冻结 → 2026-12-23 第二轮调研、方案痛点审查与 v1.1 修订
- 项目工作区：`E:\project\AImorning`
- 目标读者：在这里继续工作的下一位代理 / 未来的维护者

> 先读：`AGENTS.md` → `README.md` → `docs/v1-spec.md` → `docs/sources-v1.md` → 本文件。

## 1. 现在到哪了

**已完成**

- 需求澄清：推送渠道、时间、条数、板块、存档、信源原则均已确认。
- 竞品与开源调研：海外 newsletter、国内产品、InBrief/agents-watch、GitHub Trending 可靠性、B 站/GitHub 创作者生态。
- 方案 review：结论是原计划偏重，v1 收敛为「精简深度版」。
- v1.1 修订完成：同步更新 `docs/v1-spec.md`、`docs/sources-v1.md`、`decisions/2026-12-22-v1技术选型.md`、`README.md`、`HANDOFF.md` 与双端工作日志（修复模型 ID、补齐科技创新源、放弃 Reddit 改 Lobsters、加正文补全与单编单审、改 PushPlus 单条补发、加四层自查与敏捷节奏）。

**尚未开始**

- `git init` 与仓库初始化；
- `config/settings.yaml`、`config/sources.yaml`；
- 任何 Python 代码；
- 信源 dry-run 验证；
- GitHub Actions、Secrets、Pages；
- 真实发送邮件/PushPlus。

**用户尚未提供**

- GitHub 用户名与仓库 remote（仓库名已定 `AImorning`；建议 public + Pages）；
- QQ 邮箱授权码、PushPlus token、DeepSeek API key（第一次真实发送前配置）；
- v2 的 B 站 UP 主 / GitHub 创作者最终名单；
- 是否最终保留 T4 中文源启用（v1 默认关闭或低权重）。

## 2. 已确定，不要重问（v1.1）

- 技术选型：`decisions/2026-12-22-v1技术选型.md`（ADR-0001 v1.1，M0 按此执行）。
- 渠道：QQ 邮箱主发（代码层抽象 `EmailProvider`，预留 Resend 免域名直投本人可切换）；PushPlus 仅在主邮件失败时补发 **1 条精炼消息（速览 + 目录 + GitHub Pages 全文直达链接）**，避开 5 req/min 限频。
- 时间：GitHub Actions 每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前收到，允许 ±20 分钟；若延迟超标可零成本加 Cloudflare Workers Cron 调 `workflow_dispatch`。
- 模型：DeepSeek `deepseek-flash`（可选 `deepseek-v4-pro` 审校），OpenAI 兼容接口；原 `deepseek-chat` 已于 2026-07-24 下线；利用 1M 上下文做单次全局打分聚类，06:47 CST 命中 Off-Peak 半价。
- 流水线增强：精选出最终 16–20 条后再并发抓前 3000 字正文（`trafilatura`）或 GitHub README（REST API），并采用「单编单审（Two-Pass Critic）」校验事实与重复，不做多 Agent 并发辩论；字数采用弹性验收不误杀头条。
- 工作日：AI 6–8 条、科技创新 5–7 条、GitHub 5 个，总计 16–20 条。
- 周末：每类 3–5 条，总量不超过 10 条，LLM 自动挑重点。
- 结构：今日速览（≤3 条）→ AI → 科技创新 → GitHub → 趋势观察（仅在有信号时写，80–120 字）→ 文末 1 行健康条。
- 每条：中文标题（英文源保留原名）、来源、时间、来源类型标签、60–120 字摘要、≤40 字“为什么值得看”、原文链接。
- 信源：核心约 15 个高可靠原生 RSS/API 源，均衡覆盖 AI + 科技创新（Ars/Verge 放宽全站 + MIT Tech Review + IEEE Spectrum + Nature/Quanta）+ GitHub；接入 **Techmeme** 作为焦点雷达；**放弃匿名必 403 的 Reddit，改用 Lobsters + HN**；The Batch / Import AI 调为周更补充源；Anthropic / Meta AI 无官方 RSS 移入备选池；T4 中文补漏默认关闭/低权重。
- GitHub 选品：日榜 top 10 + 周榜 top 10，OSS Insight / GitHub Search API 兜底；上榜时间特例处理，Enrich 阶段用 GitHub API 校验 README 与 `pushed_at`。
- 去重：URL 规范化 + 标题相似度 + 单次全局 LLM 事件聚类 + 7 天 seen 记录。
- 存档与状态：`archive/YYYY-MM-DD.md` + `state/seen.json` + `state/sent.json` + `state/health.json`；**`site/` 不提交 Git**，每次构建全量生成并部署 GitHub Pages；回写前先 `git pull --rebase`。
- 四层自查：文末健康条 + Workflow `if: failure()` PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源衰减体检。
- 公开仓库：早报内容全网可见，不写个人敏感信息，不提交任何密钥。
- v1 不做：X/Twitter、Reddit、B 站 UP 主、GitHub 创作者刊物、播客/视频、多 Agent 辩论、用户系统、数据库/向量库。
- 安静日原则：宁可少发，不以低价值内容凑数；一手不足时最多用 48 小时内 T2/T3 补位并标注。

## 3. 下一会话按敏捷顺序做

### M0 仓库与骨架

1. 在 `E:\project\AImorning` 执行 `git init`（用户尚未指定 remote 时，不推送、不 commit 到远端）。
2. 建立 `src/aimorning/`、`config/`、`templates/`、`tests/`、`.github/workflows/`。
3. 写最小可运行入口 `python -m aimorning --help`，建立 `.gitignore`（至少忽略 `.env`、`out/`、`site/`、`__pycache__`）。
4. 依赖保持轻薄：`feedparser`、`httpx`、`openai`、`PyYAML`、`Jinja2`、`trafilatura`（开发依赖 `pytest`）。

**完成标准**：离线可运行 help 与基础 fixture 测试；未发送任何外部消息。

### M1+M2 敏捷闭环（首批 8 源 → 首份真实样刊）

1. 先接入 `docs/sources-v1.md` 标有 `★ 首批` 的 8 个最稳原生 RSS/API 源，写入 `config/settings.yaml` 与 `config/sources.yaml`。
2. 实现采集、预筛去重、全局单次打分聚类、Enrich 正文/README 补全、单编单审写作、Markdown/HTML 渲染（含文末健康条）。
3. 用真实数据运行 `--dry-run`，产出 `out/YYYY-MM-DD.md` + HTML 预览给用户审阅。

**完成标准**：用户最快看到一份真实样刊并确认阅读体感；确认后进入 M3。

### M3 补齐信源 + 交付 + 四层自查

1. 补齐 `docs/sources-v1.md` 其余核心源，并在 GitHub Actions runner 实测验证。
2. 实现 `EmailProvider`（默认 QQ SMTP，预留 Resend）、PushPlus 单条补发（速览+目录+Pages 链接）、全量 `site/` 构建部署 Pages、`state/sent.json` 幂等与四层自查（健康条 / `if: failure()` 告警 / Healthchecks.io 心跳 / `state/health.json`）。
3. 验证回退路径与故障告警。

**完成标准**：全链路通过；用户收到真邮件；Pages 可访问；故障告警演练通过。

### M4 上线与调参

1. 用户提供 Secrets 与仓库后，配置 Actions Secrets、Pages、workflow 权限。
2. 开启每天 06:47 CST 定时；连续 14 天观察并按 `docs/v1-spec.md §9.2` 验收。
3. 按数据调整源、阈值、配额（若 cron 延迟超标再加 Cloudflare Workers Cron）。

**完成标准**：连续 14 天核心指标达标。

## 4. 首次真实发送前必须配置

| Secret | 必需 | 用途 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 是 | DeepSeek API |
| `QQ_SMTP_USER` | 使用 `qq_smtp` 时必需 | QQ 邮箱账号 |
| `QQ_SMTP_AUTH_CODE` | 使用 `qq_smtp` 时必需 | QQ 邮箱 SMTP 授权码（不是登录密码） |
| `MAIL_TO` | 否 | 收件人；默认同 `QQ_SMTP_USER` |
| `RESEND_API_KEY` | 使用 `resend` 时必需 | Resend API（免域名直投本人邮箱） |
| `PUSHPLUS_TOKEN` | 是（补发 + 告警） | PushPlus 微信补发与故障告警 |
| `HEALTHCHECKS_PING_URL` | 推荐 | Healthchecks.io 死人开关心跳 URL |
| `QQ_SMTP_HOST` | 否 | 默认 `smtp.qq.com` |
| `QQ_SMTP_PORT` | 否 | 默认 `465`（SSL） |
| `GITHUB_TOKEN` | 自动 | GitHub API / 回写 archive & state / 部署 Pages |

本地用 `.env`，仓库只保留 `.env.example`（键名，无值）。日志不得输出密钥。

## 5. 不能越过的红线

- **未经用户看过 dry-run 样刊，不发送真实邮件/PushPlus。**
- 不把任何密钥、授权码写入仓库、文档、提交记录或日志。
- 不擅自改 v1 配额（AI 6–8 / 科技 5–7 / GitHub 5 / 周末 ≤10）；用户明确要求后才改。
- 不擅自加 X/Twitter、B 站、微信公众号、播客、用户系统、数据库/向量库。
- 每条必须带可点击的一手/原文链接；不能用二手转述冒充一手。
- 同一事件只出现一次；不得用低价值内容凑数。
- 公开仓库内容默认全网可见；不写个人敏感信息。
- 信源必须验证后再 `enabled: true`；不把文档中的“待验证”入口当成已可用。

## 6. 研究底稿（不要重做调研）

关键结论：

- 海外头部 newsletter 已到百万级：The Rundown、TLDR、The Batch、Superhuman 等；但同质化、偏“技术兴奋”，FT 称之为 “slopaganda”。
- 国内以公众号/视频为主，强在速度和口播；「一手英文源 → 中文深读 → GitHub 选品 → 可追溯」的固定组合仍是空档。
- 头部日更拉新快、周更留存高；新入场者应做差异化，不与泛 AI 快讯拼覆盖面。
- 开源已有轮子：InBrief（三层层级、LLM 过滤/打分/去重，但偏重且面向英文技术读者）、agents-watch（GitHub Actions 08:00 CST、多源、双语）。我们只写薄编排层。
- GitHub Trending 曾停更，必须有 Trendshift/GitHub API 兜底。

参考入口：

- CreativeAINews 行业分析：https://www.creativeainews.com/articles/ai-newsletter-landscape-2026/
- The Rundown 2025 复盘：https://www.therundown.ai/articles/the-rundowns-2025-year-in-review
- InBrief：https://github.com/frankzch/ai-news-brief
- agents-watch：https://github.com/Bigwuking/agents-watch
- ai-source-map：https://github.com/hjxccc/ai-source-map
- GitHub Trending 停更讨论：https://github.com/orgs/community/discussions/180801
- Trendshift：https://trendshift.io/
- Platformer 转向原创报道：https://www.niemanlab.org/2026/04/more-scoops-less-aggregation-and-analysis-how-casey-newton-is-revamping-his-newsletter-to-compete-with-ai/

## 7. 持久化位置

- 项目文档：`E:\project\AImorning\`
- 共享规则：`D:\agent-data\Obsidian\agents\AGENTS.md`
- 项目日志实体：`D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`
- 工作区登记：`D:\agent-data\Obsidian\agents\workspaces.md`
- 工作区日志入口：`E:\project\AImorning\WORKLOG.md` 是普通镜像文件（Windows 创建符号链接需管理员权限，已回退）；权威实体仍是上面 vault 页，收尾时两处同步。
- 备注：交接时 OpenViking MCP 处于 disconnected 状态；本次交接以文件和 Obsidian 日志为准。

## 8. 可直接粘贴给下一会话的开场指令

```text
继续 AImorning 项目。请在 E:\project\AImorning 下工作，先读 AGENTS.md、README.md、HANDOFF.md、docs/v1-spec.md、docs/sources-v1.md、decisions/2026-12-22-v1技术选型.md。
按 v1.1 敏捷节奏执行：初始化 git 与 M0 项目骨架，然后先接入首批 8 个最稳的官方 RSS/API 源（含 Enrich 正文补全与单编单审），直接用真实数据跑出第一份 --dry-run 早报样刊给我看；先不要发送任何真实邮件。
```
