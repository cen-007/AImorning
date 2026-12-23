# AImorning 调研笔记与运营红线

> 本文件持久化承接原 `HANDOFF.md` 中的第一轮行业调研底稿与项目红线，并补充 2026-12-23 第二轮实证调研结果。不要重做基础调研。

---

## 1. 第一轮行业与竞品调研底稿（2026-12-22）

### 关键结论
- 海外头部 newsletter 已到百万级：The Rundown、TLDR、The Batch、Superhuman 等；但同质化、偏“技术兴奋”，FT 称之为 “slopaganda”。
- 国内以公众号/视频为主，强在速度和口播；「一手英文源 → 中文深读 → GitHub 选品 → 可追溯」的固定组合仍是空档。
- 头部日更拉新快、周更留存高；新入场者应做差异化，不与泛 AI 快讯拼覆盖面。
- 开源已有轮子：InBrief（三层层级、LLM 过滤/打分/去重，但偏重且面向英文技术读者）、agents-watch（GitHub Actions 08:00 CST、多源、双语）。我们只写薄编排层。
- GitHub Trending 曾停更，必须有结构化 API 兜底。

### 参考入口
- CreativeAINews 行业分析：https://www.creativeainews.com/articles/ai-newsletter-landscape-2026/
- The Rundown 2025 复盘：https://www.therundown.ai/articles/the-rundowns-2025-year-in-review
- InBrief：https://github.com/frankzch/ai-news-brief
- agents-watch：https://github.com/Bigwuking/agents-watch
- ai-source-map：https://github.com/hjxccc/ai-source-map
- GitHub Trending 停更讨论：https://github.com/orgs/community/discussions/180801
- Trendshift：https://trendshift.io/
- Platformer 转向原创报道：https://www.niemanlab.org/2026/04/more-scoops-less-aggregation-and-analysis-how-casey-newton-is-revamping-his-newsletter-to-compete-with-ai/

---

## 2. 第二轮实证调研要点（2026-12-23）

### 2.1 模型与成本实证
- DeepSeek 旧别名 `deepseek-chat` / `deepseek-reasoner` 已于 **2026-07-24** 正式下线；现行主力为 **`deepseek-flash`**（DeepSeek-V4.1-Flash）与 `deepseek-v4-pro`，上下文窗口均达 **1M tokens**。
- DeepSeek 采用 Peak / Off-Peak 动态定价（Off-Peak 为半价）：高峰为 UTC 01:00–04:00 与 06:00–10:00（北京时间 09:00–12:00 / 14:00–18:00）。AImorning 在 **06:47 CST（22:47 UTC）** 执行，天然 100% 命中低谷半价 + 自动硬盘前缀缓存（Cache Hit 省至 \$0.003/1M tokens）。

### 2.2 信源可达性与正文抽取实证
- **官方原生 RSS 核验**：OpenAI（`openai.com/news/rss.xml`）、Google DeepMind（`deepmind.google/blog/rss.xml`）、Hugging Face（`huggingface.co/blog/feed.xml`）、MIT Tech Review（`technologyreview.com/feed/`）、Ars Technica（`feeds.arstechnica.com/arstechnica/index`）、IEEE Spectrum（`spectrum.ieee.org/feeds/feed.rss`）、Nature News（`nature.com/nature.rss`）、Quanta Magazine（`quantamagazine.org/feed/`）、Techmeme（`techmeme.com/feed.xml`）、Lobsters（`lobste.rs/rss`）。
- **无原生 RSS / 高反爬源**：Anthropic News、Meta AI Blog 均无官方原生 RSS；Reddit 对 Azure/AWS 云机房 IP 的匿名 `.json` 与 `old.reddit.com/.rss` 均系统性 403，必须 OAuth2 才能用（v1.1 已放弃）。
- **正文抽取选型**：`trafilatura`（纯 Python 本地毫秒级抽取、零 API 成本、无速率限制）适合做入围 16–20 条的二段正文补全；GitHub 仓库通过 REST API `/repos/{owner}/{repo}/readme`（带 `GITHUB_TOKEN`）直接拉取真实 README；HF Daily Papers `/api/daily_papers` 原生含 `abstract` 与关联仓库。

### 2.3 推送、调度与自查实证
- **QQ SMTP vs Resend**：海外共享云 IP 直连 `smtp.qq.com` 偶发超时/进垃圾箱（上线需将发件人加白名单）；Resend 免费版（100 封/天、3000 封/月）虽要求自有域名才能群发，但 `onboarding@resend.dev` 可**免域名直投注册账号本人邮箱**，与单人早报场景天然契合，已抽象为可切换备选。
- **PushPlus 限频**：需实名认证，且单分钟硬限频 **5 次/分钟**；改发 1 条精炼卡片（速览 + 目录 + Pages 链接）最稳妥。
- **成熟开源参考**：`TrendRadar`、`giftedunicorn/ai-news-bot`、`lijunliu-gh/ai-news-digest`、`heussd/daily-digest`；确认自建薄脚本（~1000 行 Python）在定制自由度与运维清晰度上最优。
- **免盯盘自查**：GitHub Actions `if: failure()` 无法捕获“cron 静默未启动”，需配合免费版 **Healthchecks.io** 死人开关（每日 08:15 CST 前未收到心跳即外部告警）。

---

## 3. 不能越过的运营与工程红线

- **未经用户看过 dry-run 样刊，不发送真实邮件/PushPlus。**
- 不把任何密钥、授权码写入仓库、文档、提交记录或日志；本地只用 `.env`（已 `.gitignore`），仓库只留 `.env.example`。
- 不擅自改 v1 配额（AI 6–8 / 科技 5–7 / GitHub 5 / 周末 ≤10）；用户明确要求后才改。
- 不擅自加 X/Twitter、Reddit、B 站、微信公众号、播客、多 Agent 辩论、用户系统、数据库/向量库。
- 每条必须带可点击的一手/原文链接；不能用二手转述冒充一手。
- 同一事件只出现一次；不得用低价值内容凑数。
- 公开仓库内容默认全网可见；不写个人敏感信息。
- 信源必须在 GitHub Actions runner 验证后再 `enabled: true`；不把文档中的候选入口当成已可用。
