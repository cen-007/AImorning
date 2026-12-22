# AImorning 会话交接

- 交接时间：2026-12-22（Asia/Shanghai）
- 上游会话：DSH 会话——需求澄清 → 竞品调研 → 方案 review → v1 冻结
- 项目工作区：`E:\project\AImorning`
- 目标读者：在这里继续工作的下一位代理 / 未来的维护者

> 先读：`AGENTS.md` → `README.md` → `docs/v1-spec.md` → `docs/sources-v1.md` → 本文件。

## 1. 现在到哪了

**已完成**

- 需求澄清：推送渠道、时间、条数、板块、存档、信源原则均已确认。
- 竞品与开源调研：海外 newsletter、国内产品、InBrief/agents-watch、GitHub Trending 可靠性、B 站/GitHub 创作者生态。
- 方案 review：结论是原计划偏重，v1 收敛为「精简深度版」。
- v1 规格冻结：写入 `docs/v1-spec.md`。
- 信源候选：写入 `docs/sources-v1.md`（**尚未逐项验证**）。
- 会话交接：本文件、`README.md`、`AGENTS.md`、Obsidian 项目日志页、工作区登记。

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

## 2. 已确定，不要重问

- 技术选型：`decisions/2026-12-22-v1技术选型.md`（ADR-0001，M0 按此执行）。
- 渠道：QQ 邮箱主发；PushPlus 仅在 QQ 发送失败时补发全文，长文自动分片。
- 时间：GitHub Actions 每天 07:10 CST（23:10 UTC）触发，目标 08:00 前收到，允许 ±20 分钟。
- 模型：DeepSeek `deepseek-chat`，OpenAI 兼容接口。
- 工作日：AI 6–8 条、科技创新 5–7 条、GitHub 5 个，总计 16–20 条。
- 周末：每类 3–5 条，总量不超过 10 条，LLM 自动挑重点。
- 结构：今日速览（≤3 条）→ AI → 科技创新 → GitHub → 趋势观察（仅在有信号时写，80–120 字）。
- 每条：中文标题（英文源保留原名）、来源、时间、来源类型标签、60–120 字摘要、≤40 字“为什么值得看”、原文链接。
- 信源：一手优先（T1）+ 分析补位（T2）+ 社区验证（T3）+ 中文补漏（T4，默认关闭/低权重）。
- v1 核心 14 源：5 个 T1 + 5 个 T2 + 4 个 T3；全部需 dry-run 验证后才能启用。
- GitHub 选品：日榜 top 10 + 周榜 top 10，合并按 star 增速与相关度筛；Trendshift / GitHub Search API 兜底。
- 去重：URL 规范化 + 标题相似度 + 候选集 LLM 事件聚类 + 7 天 seen 记录。
- 存档：`archive/YYYY-MM-DD.md` + `state/seen.json` + `state/sent.json` + GitHub Pages。
- 仓库公开：早报内容全网可见，不写个人敏感信息，不提交任何密钥。
- v1 不做：X/Twitter、B 站 UP 主、GitHub 创作者刊物、播客/视频、用户系统、数据库/向量库。
- 安静日原则：宁可少发，不以低价值内容凑数；一手不足时最多用 48 小时内 T2/T3 补位并标注。

## 3. 下一会话按顺序做

### M0 仓库与骨架

1. 在 `E:\project\AImorning` 执行 `git init`（用户尚未指定 remote 时，不推送、不 commit 到远端）。
2. 建立 `src/aimorning/`、`config/`、`templates/`、`tests/`、`.github/workflows/`。
3. 写最小可运行入口 `python -m aimorning --help`，建立 `.gitignore`（至少忽略 `.env`、`out/`、`__pycache__`）。
4. 依赖保持轻薄：`feedparser`、`httpx`、`openai`、`PyYAML`、`Jinja2`。

**完成标准**：离线可运行 help 与一个 fixture 测试；未发送任何外部消息。

### M1 信源验证与采集

1. 按 `docs/sources-v1.md` 的 14 个核心源逐个写最小适配器，记录成功/失败、延迟、日候选量、RSS/HTML 入口。
2. 把通过的源写入 `config/sources.yaml`（`tier`、`weight`、`adapter`、`max_candidates`、`enabled`）。
3. 生成 1 天（最好 3 天）候选元数据快照到 `out/`，不接 LLM、不发信。

**完成标准**：≥10 个源可用；每个源的真实入口记录在文档或配置注释；失败原因可复现。

### M2 筛选与生成

1. 实现时间窗、规则预筛、去重/事件聚类、LLM 打分（JSON schema）、配额选择。
2. 实现中文摘要、今日速览、可选趋势观察。
3. 用真实候选运行 `--dry-run`，产出 `out/YYYY-MM-DD.md` + HTML 预览。

**完成标准**：一份给用户看的样刊；用户确认后才能进入 M3 真实发送测试。

### M3 交付与存档

1. QQ SMTP HTML 发送；失败时切 PushPlus（全文 + 分片）。
2. 实现 `state/sent.json` 幂等，同日重跑不重复发送。
3. 写入 `archive/YYYY-MM-DD.md`；生成最简 Pages 静态页并部署。
4. 用测试开关验证“QQ 失败 → PushPlus 成功”的回退路径；验证双失败退出非 0。

**完成标准**：本地/临时环境全链路通过；用户收到一封真邮件；页面可访问。

### M4 上线与调参

1. 用户提供 Secrets 与仓库后，配置 Actions Secrets、Pages、workflow 权限。
2. 开启每天 07:10 CST 定时；连续 14 天观察并按 `docs/v1-spec.md §9.2` 验收。
3. 按数据调整源、阈值、配额；不擅自加范围。

**完成标准**：连续 14 天核心指标达标。

## 4. 首次真实发送前必须配置

| Secret | 必需 | 用途 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 是 | DeepSeek API |
| `QQ_SMTP_USER` | 是 | QQ 邮箱账号 |
| `QQ_SMTP_AUTH_CODE` | 是 | QQ 邮箱 SMTP 授权码（不是登录密码） |
| `MAIL_TO` | 否 | 收件人；默认同 `QQ_SMTP_USER` |
| `PUSHPLUS_TOKEN` | 是（补发） | PushPlus |
| `QQ_SMTP_HOST` | 否 | 默认 `smtp.qq.com` |
| `QQ_SMTP_PORT` | 否 | 默认 `465`（SSL） |
| `GITHUB_TOKEN` | 自动 | 回写 archive/state/site、部署 Pages |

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
继续 AImorning 项目。请在 E:\project\AImorning 下工作，先读 AGENTS.md、README.md、HANDOFF.md、docs/v1-spec.md、docs/sources-v1.md。
从 HANDOFF 的 M0 开始：初始化 git 与项目骨架，然后做 M1——验证 14 个核心信源的可抓取性，写 config/settings.yaml、config/sources.yaml 和 dry-run 采集。
先不要发送任何真实邮件；完成后用真实数据生成一份 dry-run 样刊给我看。
```
