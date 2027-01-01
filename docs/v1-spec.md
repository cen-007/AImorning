> [!WARNING]
> 本文档为 v1.0/v1.1 历史设计档案；配置结构已升级至 v2 四段式 Schema（`src/aimorning/config_schema.py`），状态管理已升级为强类型 Event Sourcing（`src/aimorning/event_store.py`），模板已解耦为 `templates/email.html.j2` + `templates/site/`。后续开发严禁照抄本文档中的旧配置键与文件路径。

# AImorning v1 规格（v1.1 修订版 · 历史档案）

- 版本：v1.1（基于 v1.0 冻结版做第二轮调研与痛点修订）
- 原冻结日期：2026-12-22；v1.1 修订日期：2026-12-23（Asia/Shanghai）
- 状态：历史设计档案（产品核心定位与配额目标保留；现行配置/事件/架构以 `README.md`、`src/aimorning/config_schema.py`、ADR-0003 与 ADR-0004 为准）
- 项目路径：`E:\project\AImorning`
- 仓库：`AImorning`（public；启用 GitHub Pages）
- 决策来源：2026-12-22 初版冻结 + 2026-12-23 第二轮实证调研与方案改进拍板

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

## 2. 已冻结决策（v1.1）

| 项目 | v1.1 定稿 | 说明 |
|---|---|---|
| 推送渠道 | 邮箱主发（默认 QQ 邮箱 SMTP，配置可切换 Resend）+ PushPlus（失败补发） | 主通道发 HTML 全文（附 Pages 网页链接）；仅主通道失败时用 PushPlus 发「1 条速览 + 全部条目清单 + GitHub Pages 全文直达链接」（避开 5 req/min 限频）；两者都失败则任务失败退出 |
| 调度 | GitHub Actions；每天 06:47 CST（`47 22 * * *` UTC）触发 | 目标 08:00 前送达，接受 ±20 分钟；避开整点/10分拥堵峰；若试运行延迟超标，可零成本升级为 Cloudflare Workers Cron 调 `workflow_dispatch` |
| LLM | DeepSeek `deepseek-flash`（可选 `deepseek-v4-pro` 做二段审校） | 原 `deepseek-chat` 已于 2026-07-24 下线；OpenAI 兼容接口；06:47 CST 天然命中 Off-Peak 五折低谷价；API Key 只放 GitHub Secrets / 本地 `.env` |
| 发布节奏 | 每天，工作日深度版，周末轻量版 | 周末不跳过 |
| 工作日条数 | AI 6–8 + 科技创新 5–7 + GitHub 5 = 16–20 条 | 素材不足时可少发，不凑数；低于 12 条在运行记录中标记 `shortfall` |
| 周末条数 | 每类 3–5 条；总量不超过工作日的一半（约 8–10 条） | LLM 按当天素材密度自动挑重点 |
| 语言 | 简体中文；英文源保留英文标题，另给中文标题 | 中文源直接用原标题 |
| 输出形态 | HTML 邮件 + Markdown 存档 + GitHub Pages 静态页 | 见 §5 |
| 存档与状态 | `archive/YYYY-MM-DD.md`；状态在 `state/seen.json`、`state/sent.json`、`state/health.json` | `site/` 每次构建由 `archive/*.md` 全量生成并部署 Pages，不提交进 git 仓库 |
| 一手原则 | 一手优先 + 分析补位 + 雷达/社区验证 | 引入 Techmeme 人工焦点雷达交叉验证，但最终仍回溯一手/原文链接；见 §3 |
| 国内媒体 | 默认低权重/关闭，每天最多 0–2 条 | 只补中国本地事件或英文源遗漏，见 §3 |
| 趋势观察 | 有信号才写，80–120 字；无信号省略该节 | 避免为凑栏目写空话 |
| 去重结果 | 同一事件只出现一次；链接优先官方原文 | 见 §4.2 |
| 自查机制 | 四层免运维自查（文末健康条 + 失败 PushPlus 告警 + Healthchecks.io 死人开关 + 7 日信源体检） | 无需盯盘/开电脑/挂梯子，异常主动推送微信；见 §5.4 |

## 3. 信源体系

### 3.1 分层

| 层级 | 定义 | 例子 | 输出标签 |
|---|---|---|---|
| T1 官方一手 | 实验室/公司官方博客、模型卡、系统卡、技术报告、官方发布页、官方 GitHub Release；论文与权威科学期刊新闻；研究机构报告 | OpenAI、Google DeepMind、Hugging Face、Google Research / NVIDIA AI、Nature News 等官方 RSS | `一手` |
| T2 分析 / 英文科技媒体 / 焦点雷达 | 高质量分析、长期原创报道、综合科技与工程媒体、顶级人工焦点雷达（用于发现与交叉验证，最终仍回溯原文） | Simon Willison、Ars Technica（全站）、The Verge（总榜）、MIT Technology Review、IEEE Spectrum、Quanta Magazine、Techmeme 雷达 | `分析` |
| T3 社区信号 | 用于发现与交叉验证；不能单独作为重大论断的唯一依据 | Hacker News（含 Show HN）、Lobsters、Hugging Face Daily Papers、GitHub Trending / OSS Insight / GitHub Search API | `社区` |
| T4 中文补漏 | 只补英文源没覆盖的中国本地事件；默认关闭或低权重 | 机器之心、量子位、新智元、36氪 AI、极客早知道 | `中文补漏` |
| T5 创作者 | v2 再加；名单待用户提供 | B 站 UP 主（橘鸦早报、玄离199 等）、GitHub 创作者（ruanyf/weekly、HelloGitHub、GitHubDaily、歸藏、宝玉等） | 待定 |

补充规则：

- GitHub 板块的“项目仓库”本身是一手产物，但“发现”通常来自 T3 信号，链接指向仓库。
- X/Twitter 在 v1 不接入。X 上的讨论只有在被 T2 报道或被 T3 信号带出后，才可能进入候选，并回到 T1/T2 原始链接。
- 对同一事件，优先选 T1 原文；如果只能用 T2/T4，必须在条目标签和正文里如实体现，不能冒充一手。

### 3.2 v1.1 初始信源

- 候选清单与验证记录：`docs/sources-v1.md`。
- 目标：启用约 15 个高可靠原生 RSS/API 核心源，均衡覆盖 **AI / 科技创新 / GitHub** 三大板块（另有周更补充源与备选池）。
- 敏捷验证顺序：先接入 **8 个最稳的原生 RSS/API 源** 快速产出第一份真实 dry-run 样刊，确认体感后再补齐其余源；**所有信源必须在 GitHub Actions runner 真实网络环境下验证通过**，避免本地通、CI 挂。
- 单个源进入启用清单的条件：在 GitHub Actions 环境连续验证抓取成功率 ≥80%；能拿到标题、链接、时间（GitHub 榜单使用上榜检测时间/仓库 `pushed_at` 特例）、摘要线索；无登录墙；单次抓取 ≤15 秒。
- 放弃匿名必 403 的 Reddit（改用免鉴权的 Lobsters + Show HN）；Anthropic / Meta AI 因无官方原生 RSS 移入备选池，其重大发布由 Techmeme / T2 / HN 捕获后回溯官方原文。
- 每个源可配置：`tier`、`weight`、`enabled`、`max_candidates`、`adapter`。

## 4. 采集、筛选与生成

### 4.1 数据流水线（二段正文补全 + 单编单审）

1. **Collect**：轻量抓取元数据（标题、时间、链接、摘要/描述），此阶段不抓全文。
2. **Normalize**：统一时间（Asia/Shanghai）、去 tracking 参数、规范化标题与实体（GitHub 候选按上榜时间/`pushed_at` 特例处理）。
3. **Rule prefilter**：时间窗、来源白名单、热度阈值、单源候选上限，保留约 60–80 条候选。
4. **Pre-dedupe**：URL 规范化、标题相似度预合并、`state/seen.json` 7 天去重。
5. **Global LLM Rank & Cluster**：利用 `deepseek-flash` 1M 上下文，**单次全量调用**完成全局打分、跨源共振识别与统一 `event_cluster` 聚类（取消 15 条分批，消除跨批聚类不一致）。
6. **Select / fill**：按配额选 top N（工作日 16–20 / 周末 ≤10）；一手不足时用 48 小时内的分析/社区高分补位；仍不够则少发，不凑数。
7. **Enrich（新增）**：**仅对入围的最终 16–20 条**并发抓取真实正文前 3000 字（网页用 `trafilatura`，GitHub 调 REST API 拉取 README 与 `pushed_at` 并顺带剔除空 README/僵尸仓，HF Daily Papers 直接复用 API 自带 `abstract`）；单条抓取失败时降级回元数据。
8. **Summarize + Two-Pass Critic（单编单审）**：
   - Pass 1（编辑）：基于真实正文生成中文标题、摘要、为什么值得看、今日速览与可选趋势观察；
   - Pass 2（主编审校）：单次轻量审校调用核查成品的跨条重复、事实幻觉、软文水货与板块错放，输出微调修正。
9. **Render / Publish / Deliver / Self-Check**：先生成 Markdown 与全量 `site/` → 部署 GitHub Pages → 发送主邮件（附当期 Pages 链接）→ 失败时 PushPlus 单条补发 → 更新 `seen/sent/health` 并 `git pull --rebase` 回写 → Ping Healthchecks.io 死人开关。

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
| Hacker News（含 Show HN） | 当日 top 30，或 points ≥100 |
| Lobsters | 当日热门 top 15（免鉴权 RSS，替代匿名 403 的 Reddit） |
| Techmeme 雷达 | 当日头条 top 20（作为 AI + 科技交叉验证与焦点发现源） |
| Hugging Face Daily Papers | 当天 upvotes 前 20 |
| GitHub Trending | 日榜 top 10 + 周榜 top 10，合并后按 star 增速/相关度筛；失败时切 OSS Insight / GitHub Search API 兜底 |
| 单源候选上限 | 5 条/源/天（GitHub 源 10 条） |
| 进入 LLM 的候选上限 | 60–80 条（单次全局打分） |

- GitHub 项目过滤：通过 Enrich 阶段拉取 GitHub REST API 校验 README 与 `pushed_at`，去掉纯营销/搬运项目、空 README、长期无更新项目；纯 awesome-list 默认不进 GitHub 板块，除非确有信息增量。
- 任何阈值不硬编码，放 `config/settings.yaml`。

### 4.4 LLM 打分、选择与单编单审

全量候选由 DeepSeek（默认 `deepseek-flash`）**单次调用**返回 JSON，至少包含：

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
- 字数弹性验收：Prompt 严格要求上述字数，代码验收放宽为弹性区间（摘要 40–180 字、`why` ≤65 字），超宽界时局部重写 1 次；**绝不因字数微超直接丢弃高分条目**。
- 二段审校（Critic）：对最终入选项做 1 次轻量全局审校，剔除或修正漏网的跨条重复、无原文依据的脑补数字、软文水货及板块错放。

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
- 页面顶部注明：生成日期、条数统计、一手/分析/社区占比、当期 GitHub Pages 网页版链接。
- 页面底部附 1 行系统健康条（例如：`状态正常 · 信源 14/15 · 入选 18 · 一手占比 72% · 审校修正 1 · 耗时 45s`），连续异常源自动标黄提示。

### 5.2 推送与失败处理

- 主邮件通道抽象为可配置 Provider：默认 `qq_smtp`（`smtp.qq.com:465` SSL），预留 `resend`（使用免费版 `onboarding@resend.dev` 免域名直投注册本人邮箱）一键切换。
- PushPlus 仅在主邮件发送失败时触发：**固定发送 1 条精炼补发**（包含今日速览 + 全部条目中文标题目录 + GitHub Pages 当期全文直达链接），彻底规避 PushPlus 5 req/min 限频与微信刷屏问题。
- 两个通道都失败：workflow 退出非 0，触发失败告警，记录当天状态为 `failed`，不标记已发送。
- 重跑幂等：`state/sent.json` 记录已完成日期/通道；同日重复运行不重复发送（除非显式 `--force`，该参数不进定时任务）。
- `--dry-run`：只生成 `out/YYYY-MM-DD.md` 和 HTML 预览，不发送任何通道、不写入正式 archive。

### 5.3 存档与 GitHub Pages

- 存档：`archive/YYYY-MM-DD.md` 与 `state/*.json` 由 workflow 提交回仓库（回写前先 `git pull --rebase` 防冲突）。
- 静态站：`site/` **不提交进 Git 仓库**；每次 workflow 由全部 `archive/*.md` 全量重新渲染生成 `site/posts/YYYY-MM-DD.html` 与 `site/index.html`，通过 GitHub Pages Actions 发布（改一次模板全站历史期自动同步刷新）。
- Pages 页面最简：最近条目列表 + 每期正文；不做多余前端框架。
- 公开仓库意味着 archive 内容全网可见；不写任何个人敏感信息。

### 5.4 四层免运维自查机制

无需日常开电脑、挂梯子或登录后台盯盘，异常主动触达微信/邮箱：

1. **每期文末 1 行健康条**：随早报正文一起送达，扫一眼即知当日信源成功率、入选数、一手占比、审校修正数与耗时。
2. **故障即时告警**：GitHub Actions 增加 `if: failure()` 步骤，任何阶段异常立即通过 PushPlus 推送报错摘要与日志链接到微信。
3. **死人开关（Dead Man's Switch）**：接入免费版 Healthchecks.io；任务全流程成功后 Ping 心跳 URL；若每天 08:15 CST 前未收到心跳（例如 GitHub Actions 静默未启动），由外部服务自动触发断更告警。
4. **7 日信源衰减体检**：`state/health.json` 记录各源近 7 天抓取成功率与有效产出；某源连续 3 天失败或连续 7 天 0 产出时，自动在早报底部黄字标出提醒替换/禁用。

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
    enrich.py
    summarize.py
    critic.py
    render.py
    deliver.py
  templates/
    digest.html.j2
    index.html.j2
  archive/YYYY-MM-DD.md
  state/seen.json
  state/sent.json
  state/health.json
  site/                  # 构建期生成，不提交 Git
  out/                   # dry-run 输出，不提交
  docs/v1-spec.md
  docs/sources-v1.md
  docs/research-notes.md
  decisions/
  README.md
  WORKLOG.md
  tests/
```

依赖保持轻薄：`feedparser`、`httpx`、`openai`、`PyYAML`、`Jinja2`、`trafilatura`；不引入数据库或向量库。

## 7. 配置与 Secrets

### 7.1 `config/settings.yaml` 示例

```yaml
timezone: Asia/Shanghai
llm:
  provider: deepseek
  model: deepseek-flash
  critic_model: deepseek-flash   # 可选切换 deepseek-v4-pro
  max_candidates: 70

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
  lobsters_top_n: 15
  techmeme_top_n: 20
  hf_daily_top_n: 20
  github_daily_top_n: 10
  github_weekly_top_n: 10
  per_source_max_candidates: 5

deliver:
  email_provider: qq_smtp        # qq_smtp | resend
  pushplus_mode: summary_link    # 单条速览 + 目录 + Pages 链接
```

### 7.2 GitHub Secrets

| Secret | 必需 | 用途 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 是 | DeepSeek API |
| `QQ_SMTP_USER` | 使用 `qq_smtp` 时必需 | QQ 邮箱账号 |
| `QQ_SMTP_AUTH_CODE` | 使用 `qq_smtp` 时必需 | QQ 邮箱 SMTP 授权码（不是登录密码） |
| `MAIL_TO` | 否 | 收件人；默认同 `QQ_SMTP_USER` |
| `RESEND_API_KEY` | 使用 `resend` 时必需 | Resend API（免域名直投注册本人邮箱） |
| `PUSHPLUS_TOKEN` | 是（补发 + 故障告警） | PushPlus 微信补发与失败通知 |
| `HEALTHCHECKS_PING_URL` | 推荐 | Healthchecks.io 死人开关心跳 URL |
| `QQ_SMTP_HOST` | 否 | 默认 `smtp.qq.com` |
| `QQ_SMTP_PORT` | 否 | 默认 `465`（SSL） |
| `GITHUB_TOKEN` | 自动 | 调 GitHub API 查 README/Search、回写 archive/state、部署 Pages |

- 密钥不得进仓库；本地用 `.env`（`.gitignore` 忽略），仓库内只允许 `.env.example` 键名。
- Actions 日志不得打印密钥和完整请求头。

## 8. GitHub Actions

- Workflow：`.github/workflows/daily.yml`
- 定时：`cron: '47 22 * * *'`（UTC）= 每天 06:47 CST（避开整点/10分拥堵峰）。
- 手动触发：`workflow_dispatch`，参数 `dry_run`（默认 `true`）；手动 live 运行必须显式选择。
- 权限：`contents: write`（回写 archive/state）、`pages: write`、`id-token: write`（Pages 部署）。
- 步骤建议：checkout → Python 3.12 → 安装依赖 → `pytest` → 生成（dry-run 或 live）→ 全量渲染 `site/` 并部署 Pages → 发信/补发 → `git pull --rebase` 提交 `archive/` 与 `state/` → Ping Healthchecks.io；失败分支 `if: failure()` 立即推送 PushPlus 告警并退出非 0。
- 首次真实运行前必须经过用户确认 dry-run 样刊。

## 9. 验收标准

### 9.1 功能验收

- [ ] `python -m aimorning --dry-run` 能输出 Markdown 和 HTML 预览（含文末健康条），不发任何请求到邮件/PushPlus；
- [ ] 邮件能收到 HTML 全文（附当期 Pages 链接），移动端可读；
- [ ] 手动制造主邮件失败时，PushPlus 自动补发「1 条速览 + 目录 + Pages 链接」，并记录通道状态；
- [ ] 人为制造任务异常时，workflow `if: failure()` 能推送微信告警；
- [ ] 同日重复运行不会重复发信；
- [ ] archive 与 Pages 展示一致；`site/` 不提交进 git，新一天自动全量生成索引与页面；
- [ ] 所有入选项有来源、时间、标签、原文链接，且摘要基于正文/README 事实生成；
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

## 10. 敏捷实施里程碑（v1.1）

采用**最小闭环优先**策略，先最快看到真实样刊体感，再补全其余信源与观测：

- **M0 仓库与骨架**：git 初始化、目录结构、6 个核心依赖、`.env.example`、基础离线测试。
- **M1+M2 敏捷闭环（首批 8 源 → 首份真实样刊）**：先接入 8 个最稳原生 RSS/API 源，完整跑通「采集 → 预筛去重 → 全局打分聚类 → Enrich 正文/README 补全 → 单编单审写作 → Markdown/HTML 渲染」，在本地及 GitHub Actions 上生成第一份真实 dry-run 样刊供用户审阅。
- **M3 补齐信源 + 交付 + 四层自查**：按样刊反馈微调 Prompt/配额，补齐其余核心源并在 Actions 上验证；实现 QQ SMTP（预留 Resend）、PushPlus 单条补发、全量 Pages 发布、幂等与四层自查（健康条 / 失败告警 / Healthchecks.io / 7 日体检）。
- **M4 上线与 14 天调参**：配置 Secrets；开启每天 06:47 CST 定时；连续 14 天试运行，按结果调源、阈值与触发器（若 cron 延迟超标再加 Cloudflare Workers Cron）。

**v1 完成定义**：M0–M4 全部完成，且 §9.2 核心指标达标，用户确认可长期使用。

## 11. 风险与未决项

- 仓库归属、remote URL 与 Pages 设置待用户创建/确认；本地路径已定 `E:\project\AImorning`。
- 首批 8 源与后续扩展源需在 **GitHub Actions runner** 上做实测验证，避免本地通、CI 挂。
- GitHub Trending 偶发停更或改版，已规划 OSS Insight / GitHub Search API 兜底。
- GitHub Actions cron 可能延迟；06:47 触发、08:00 前后送达；若延迟仍影响体验，零成本挂 Cloudflare Workers Cron 调 `workflow_dispatch`。
- QQ SMTP 从海外云 IP 发送偶发超时或进垃圾箱：上线初期需加发件人白名单，必要时配置切换 `resend`。
- 国内直连 `github.io` 偶发慢时，邮件已含完整 HTML 全文；若需稳定网页回看，后续可零成本加挂 Cloudflare Pages 镜像。
- 安静日素材不足：允许降到 12 条以下，不凑数；连续偏低时再评估是否扩源。
- B 站 UP 主 / GitHub 创作者名单尚未提供，属于 v2 范围。
- 若用户改主意要每类 10–12 条：只改 `config/settings.yaml` 配额即可，但不改 v1 默认值。
