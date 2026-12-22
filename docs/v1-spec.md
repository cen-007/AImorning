# AImorning v1 规格（冻结版）

- 版本：v1.0
- 冻结日期：2026-12-22（Asia/Shanghai）
- 状态：已冻结，等待实现
- 项目路径：`E:\project\AImorning`
- 仓库：`AImorning`（public；启用 GitHub Pages）
- 决策来源：2026-12-22 会话的多轮需求澄清、竞品调研与方案 review

## 1. 目标与非目标

### 1.1 目标

每天早上生成一份中文 AI 早报，让用户在电脑和手机上用 10–15 分钟读完：

- **AI**：模型、产品、研究、政策与商业的重要变化；
- **科技创新**：AI 之外的科技、工程、科学研究与产品创新；
- **GitHub**：值得关注的仓库（日榜 + 周榜，按 star 增速混合）。

硬要求：

- 每天固定时间送达；
- 一条事件只出现一次，优先链接一手原文；
- 中文摘要准确、简短、可追溯；
- 公开仓库存档，可通过 GitHub Pages 回看；
- 一手英文信源优先，但不排斥高质量二手补位。

### 1.2 v1 不做

- 不做媒体/多用户站点：无账号、无评论、无订阅管理；
- 不接 X/Twitter（API 成本与稳定性）；
- 不抓微信公众号、微博等封闭平台；
- 不接 B 站 UP 主与 GitHub 创作者的刊物/网站（v2 再做，名单待补）；
- 不做播客、视频、付费、广告、社区；
- 不追求每天 30+ 条；v1 是精选，不是信息流；
- 不自建服务器，全部使用 GitHub Actions + GitHub Pages + 外部 API/邮箱。

## 2. 已冻结决策

| 项目 | v1 定稿 | 说明 |
|---|---|---|
| 推送渠道 | QQ 邮箱（主）+ PushPlus（失败补发） | QQ 邮箱发 HTML 全文；仅 QQ 邮箱发送失败时用 PushPlus 补发；长文自动分片；两者都失败则任务失败退出 |
| 调度 | GitHub Actions；每天 07:10 CST（23:10 UTC）触发 | 目标 08:00 前送达，接受 ±20 分钟；原讨论为 07:30，因 Actions cron 延迟风险前移，改 workflow 一行即可调回 |
| LLM | DeepSeek `deepseek-chat` | OpenAI 兼容接口；API Key 只放 GitHub Secrets / 本地 `.env` |
| 发布节奏 | 每天，工作日深度版，周末轻量版 | 周末不跳过 |
| 工作日条数 | AI 6–8 + 科技创新 5–7 + GitHub 5 = 16–20 条 | 素材不足时可少发，不凑数；低于 12 条在运行记录中标记 `shortfall` |
| 周末条数 | 每类 3–5 条；总量不超过工作日的一半（约 8–10 条） | LLM 按当天素材密度自动挑重点 |
| 语言 | 简体中文；英文源保留英文标题，另给中文标题 | 中文源直接用原标题 |
| 输出形态 | HTML 邮件 + Markdown 存档 + GitHub Pages 静态页 | 见 §5 |
| 存档 | `archive/YYYY-MM-DD.md`；去重状态在 `state/seen.json` | 与 Pages 同源 |
| 一手原则 | 一手优先 + 分析补位 + 社区验证 | 不是“只看一手”；见 §3 |
| 国内媒体 | 默认低权重/关闭，每天最多 0–2 条 | 只补中国本地事件或英文源遗漏，见 §3 |
| 趋势观察 | 有信号才写，80–120 字；无信号省略该节 | 避免为凑栏目写空话 |
| 去重结果 | 同一事件只出现一次；链接优先官方原文 | 见 §4.2 |

## 3. 信源体系

### 3.1 分层

| 层级 | 定义 | 例子 | 输出标签 |
|---|---|---|---|
| T1 官方一手 | 实验室/公司官方博客、模型卡、系统卡、技术报告、官方发布页、官方 GitHub Release；论文原文；研究机构报告（如 Stanford HAI、Epoch AI、METR） | OpenAI、Anthropic、Google DeepMind、Meta AI、Hugging Face、Microsoft Research、NVIDIA 等官方页面 | `一手` |
| T2 分析 / 英文科技媒体 | 高质量分析、长期原创报道、专业科技媒体 | The Batch、Import AI、Simon Willison、Latent Space、The Verge、Ars Technica、MIT Technology Review、IEEE Spectrum | `分析` |
| T3 社区信号 | 用于发现与交叉验证；不能单独作为重大论断的唯一依据 | Hacker News、Reddit r/LocalLLaMA / r/MachineLearning、Hugging Face Daily Papers、GitHub Trending / Trendshift、Product Hunt | `社区` |
| T4 中文补漏 | 只补英文源没覆盖的中国本地事件；默认关闭或低权重 | 机器之心、量子位、新智元、36氪 AI、极客早知道 | `中文补漏` |
| T5 创作者 | v2 再加；名单待用户提供 | B 站 UP 主（橘鸦早报、玄离199 等）、GitHub 创作者（ruanyf/weekly、HelloGitHub、GitHubDaily、歸藏、宝玉等） | 待定 |

补充规则：

- GitHub 板块的“项目仓库”本身是一手产物，但“发现”通常来自 T3 信号，链接指向仓库。
- X/Twitter 在 v1 不接入。X 上的讨论只有在被 T2 报道或被 T3 信号带出后，才可能进入候选，并回到 T1/T2 原始链接。
- 对同一事件，优先选 T1 原文；如果只能用 T2/T4，必须在条目标签和正文里如实体现，不能冒充一手。

### 3.2 v1 初始信源

- 候选清单与验证记录：`docs/sources-v1.md`。
- 目标：启用 14 个核心源（5 个 T1 + 5 个 T2 + 4 个 T3），另有备选池。
- 单个源进入启用清单的条件：近 7 天 dry-run 抓取成功率 ≥80%；能拿到标题、链接、时间、至少一段摘要或正文线索；无登录墙；单次抓取 ≤15 秒。
- 每个源可配置：`tier`、`weight`、`enabled`、`max_candidates`、`adapter`。

## 4. 采集、筛选与生成

### 4.1 数据流水线

1. **Collect**：抓取元数据（标题、时间、链接、摘要/描述），不抓全文。
2. **Normalize**：统一时间（Asia/Shanghai）、去 tracking 参数、从标题提取实体。
3. **Rule prefilter**：时间窗、来源白名单、关键词、热度阈值、单源候选上限。
4. **Dedupe / cluster**：URL 规范化、标题相似度、同一事件聚类。
5. **LLM score**：候选 40–60 条，分批 10–15 条，JSON 输出打分。
6. **Select / fill**：按配额选 top N；一手不足时用 48 小时内的分析/社区高分补位；仍不够则少发，不凑数。
7. **Summarize**：仅对入选项生成中文摘要、速览、可选趋势观察。
8. **Render / deliver / archive**：Markdown + HTML + 邮件 + 补发 + 存档 + Pages。

### 4.2 时间窗与去重

- 主时间窗：24 小时。
- 补位时间窗：最多放宽到 48 小时；补位条目需在元数据里标注 `supplement`。
- 去重：
  - URL：去掉 `utm_*` 等 tracking 参数、统一大小写与尾斜杠；
  - 标题相似度；
  - 候选集内的 LLM 事件聚类（同一发布/同一论文/同一交易只留一条）；
  - `state/seen.json` 记录已发链接/标题，保留 7 天。
- 同一事件有重大更新时：在新一天视为新事件，但必须链到最新一手来源，并在“为什么值得看”里说明更新点。

### 4.3 规则阈值（默认值，dry-run 后调参）

| 信号 | 默认过滤 |
|---|---|
| Hacker News | 当日 top 30，或 points ≥100 |
| Reddit | `r/LocalLLaMA`、`r/MachineLearning` 各取当天 top 15 |
| Hugging Face Daily Papers | 当天 upvotes 前 20 |
| GitHub Trending | 日榜 top 10 + 周榜 top 10，合并后按 star 增速/相关度筛 |
| 单源候选上限 | 5 条/源/天 |
| 进入 LLM 的候选上限 | 60 条 |

- GitHub 项目过滤：去掉纯营销/搬运项目、空 README、长期无更新项目；纯 awesome-list 默认不进 GitHub 板块，除非确有信息增量。
- 任何阈值不硬编码，放 `config/settings.yaml`。

### 4.4 LLM 打分与选择

每批候选由 DeepSeek 返回 JSON，至少包含：

- `importance` 0–5
- `first_handedness` 0–5
- `novelty` 0–5
- `relevance` 0–5
- `source_type`：`一手` / `分析` / `社区` / `中文补漏`
- `event_cluster`
- `keep_with_reason`

综合分（默认）：

```text
final = 0.35 * importance + 0.25 * first_handedness + 0.20 * novelty + 0.20 * relevance
```

- 同事件只留综合分最高的一条；若并列优先 T1 原文。
- 配额按 §2：工作日 AI 6–8、科技创新 5–7、GitHub 5；周末每类 3–5、总量不超过 10。
- 若候选不足配额，允许低于下限；不得用无信息增量的条目填充。
- 目标：一手/准一手（T1 + T2）条目占比 ≥60%。

### 4.5 中文写作规则

- 标题：英文源写成“中文译题（English original title）”或英文原标题；中文源保留原标题。
- 摘要：60–120 字，2–3 句，只写原文有的事实。
- “为什么值得看”：≤40 字，说明影响/变化/使用价值，不写空泛评价。
- 必须保留：来源、日期、原文链接、来源类型标签。
- 数字、日期、机构名、模型名按原文；不确定就是“官方称”或省略。
- 禁止：脑补、夸张标题党、无来源判断、把社区猜测写成事实。
- 今日速览：最多 3 条，每条一句话（≤40 字），从当天入选项中挑最重要的。
- 趋势观察：仅当至少 3 条入选项指向同一趋势且有 T1/T2 依据时写；80–120 字；否则省略整节。

## 5. 输出与交付

### 5.1 邮件

- 主题：`AImorning · YYYY-MM-DD`
- 版式：移动端优先的单列 HTML；内联 CSS；不依赖外部 JS；最大宽度 640px。
- 顺序：`今日速览` → `AI` → `科技创新` → `GitHub` → `趋势观察`（可选）。
- 单条格式：

```markdown
### 中文标题（English original title）
`一手` · 来源：Source Name · YYYY-MM-DD HH:MM

2–3 句中文摘要（60–120 字）。

**为什么值得看：** ≤40 字

[原文](canonical_url)
```

- 每条必须有可点击的原文链接；链接必须是 canonical 原文，不是聚合站或短链。
- 页面顶部注明：生成日期、条数统计（可选）、一手/分析/社区占比（可选，内部验收用）。

### 5.2 推送与失败处理

- QQ 邮箱作为主通道，通过 `smtp.qq.com` 发送；SMTP 授权码放 secret。
- PushPlus 仅在 QQ 邮箱发送失败时触发；内容为全文；超出单次长度上限时自动分片；仍放不下时给出 GitHub Pages 存档链接。
- 两个通道都失败：workflow 退出非 0，记录当天状态为 `failed`，不标记已发送。
- 重跑幂等：`state/sent.json` 记录已完成日期/通道；同日重复运行不重复发送（除非显式 `--force`，该参数不进定时任务）。
- `--dry-run`：只生成 `out/YYYY-MM-DD.md` 和 HTML 预览，不发送任何通道、不写入正式 archive。

### 5.3 存档与 GitHub Pages

- 存档：`archive/YYYY-MM-DD.md`，同时由 workflow 提交回仓库。
- 静态站：`render` 阶段生成 `site/posts/YYYY-MM-DD.html` 与 `site/index.html`；通过 GitHub Pages Actions 发布。
- Pages 页面最简：最近条目列表 + 每期正文；不做多余前端框架。
- 公开仓库意味着 archive 内容全网可见；不写任何个人敏感信息。

## 6. 仓库结构（建议）

```text
AImorning/
  .github/workflows/daily.yml
  config/
    settings.yaml
    sources.yaml
  src/aimorning/
    __main__.py
    collect.py
    filter.py
    rank.py
    summarize.py
    render.py
    deliver.py
  templates/email.html.j2
  archive/YYYY-MM-DD.md
  state/seen.json
  state/sent.json
  site/                  # 生成物，可由 workflow 生成
  out/                   # dry-run 输出，不提交
  docs/v1-spec.md
  docs/sources-v1.md
  HANDOFF.md
  README.md
  WORKLOG.md
  tests/
```

依赖保持轻薄：`feedparser`、`httpx`、`openai`、`PyYAML`、`Jinja2`；不引入数据库或向量库。

## 7. 配置与 Secrets

### 7.1 `config/settings.yaml` 示例

```yaml
timezone: Asia/Shanghai
llm:
  provider: deepseek
  model: deepseek-chat
  batch_size: 15
  max_candidates: 60

weekday:
  ai: {min: 6, max: 8}
  tech: {min: 5, max: 7}
  github: {count: 5}

weekend:
  per_section: {min: 3, max: 5}
  total_max: 10

windows:
  primary_hours: 24
  supplement_hours: 48

dedupe:
  seen_days: 7

signals:
  hn_top_n: 30
  hn_min_points: 100
  reddit_top_n: 15
  hf_daily_top_n: 20
  github_daily_top_n: 10
  github_weekly_top_n: 10
  per_source_max_candidates: 5
```

### 7.2 GitHub Secrets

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

- 密钥不得进仓库；本地用 `.env`（`.gitignore` 忽略），仓库内只允许 `.env.example` 键名。
- Actions 日志不得打印密钥和完整请求头。

## 8. GitHub Actions

- Workflow：`.github/workflows/daily.yml`
- 定时：`cron: '10 23 * * *'`（UTC）= 每天 07:10 CST。
- 手动触发：`workflow_dispatch`，参数 `dry_run`（默认 `true`）；手动 live 运行必须显式选择。
- 权限：`contents: write`（回写 archive/state/site）、`pages: write`、`id-token: write`（Pages 部署）。
- 步骤建议：checkout → Python 3.12 → 安装依赖 → 生成（dry-run 或 live）→ 提交 archive/state/site → 部署 Pages → 失败则退出非 0。
- 首次真实运行前必须经过用户确认 dry-run 样刊。

## 9. 验收标准

### 9.1 功能验收

- [ ] `python -m aimorning --dry-run` 能输出 Markdown 和 HTML 预览，不发任何请求到邮件/PushPlus；
- [ ] QQ 邮箱能收到 HTML 全文，移动端可读；
- [ ] 手动制造 QQ SMTP 失败时，PushPlus 自动补发全文，并记录通道状态；
- [ ] 同日重复运行不会重复发信；
- [ ] archive 与 Pages 展示一致；新一天自动生成索引；
- [ ] 所有入选项有来源、时间、标签、原文链接；
- [ ] 周末条数明显少于工作日。

### 9.2 连续 14 天试运行指标

| 指标 | 目标 |
|---|---|
| 08:20 前送达率 | ≥90% |
| 工作日条数 | 常态 16–20；素材不足时少发并记录 |
| 重复事件 | 0 |
| 链接失效率 | ≤2% |
| 一手/准一手（T1+T2）占比 | ≥60% |
| 用户阅读时长 | ≤15 分钟 |
| 双通道发送失败 | 有记录且 workflow 报错 |

## 10. 实施里程碑

- **M0 仓库与骨架**：git 初始化、目录结构、依赖、`.env.example`、基础测试。
- **M1 信源验证与采集**：实现 `collect`；逐项验证 `docs/sources-v1.md` 的 14 个核心源；产出 1 天原始候选列表。
- **M2 筛选与生成**：实现规则预筛、去重、LLM 打分、配额选择、中文摘要；生成一份 dry-run 样刊。
- **M3 交付与存档**：实现 QQ 邮箱、PushPlus 补发、archive、Pages、幂等；在测试环境验证失败回退。
- **M4 上线与调参**：配置 Secrets；经用户确认样刊后开启真实定时；连续 14 天试运行，按结果调源和阈值。

**v1 完成定义**：M0–M4 全部完成，且 §9.2 核心指标达标，用户确认可长期使用。

## 11. 风险与未决项

- 仓库归属、remote URL 与 Pages 设置待用户创建/确认；本地路径已定 `E:\project\AImorning`。
- 14 个核心源的 RSS/API 端点尚未逐项验证；无 RSS 的官方源需要轻量 HTML 解析。
- GitHub Trending 曾出现停更，必须保留 Trendshift/GitHub API 兜底。
- GitHub Actions cron 可能延迟；7:10 触发、8:00 前后送达，不承诺精确到分钟。
- LLM 摘要可能漂移或泛化；所有条目必须带原文链接并遵守 §4.5。
- 安静日素材不足：允许降到 12 条以下，不凑数；连续偏低时再评估是否扩源。
- B 站 UP 主 / GitHub 创作者名单尚未提供，属于 v2 范围。
- 若用户改主意要每类 10–12 条：只改 `config/settings.yaml` 配额即可，但不改 v1 默认值。
