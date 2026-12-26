# AImorning v1.1 候选信源

- 状态：v1.1 重构清单（2026-12-23 第二轮调研更新），**待在 GitHub Actions runner 实测验证**后写入 `config/sources.yaml` 并标记 `enabled: true`。
- 修订要点：
  1. **补齐「科技创新」板块供给**：Ars Technica / The Verge 从 `/ai/` 放宽到全站；MIT Technology Review、IEEE Spectrum、Nature News / Quanta Magazine 提拔为核心源；
  2. **接入人工焦点雷达**：新增 Techmeme 官方 RSS 作为 AI + 科技交叉验证雷达（依然回溯原文链接）；
  3. **移除云机房必挂源**：移除匿名 JSON/RSS 在 GitHub Actions 上均 403 的 Reddit，改用免鉴权的 **Lobsters** + HN（含 Show HN）；Anthropic / Meta AI 因无官方原生 RSS 移入备选池，其重大动态通过 Techmeme / T2 / HN 捕获后回溯官网原文；
  4. **区分日更主力与周更补充**：The Batch / Import AI 调为周更补充源（进 48h 窗，不占日更稳定产出分母）；
  5. **敏捷分批验证**：先用标有 `★ 首批` 的 **8 个最稳源** 跑通第一份真实样刊，再补齐其余核心源。
- 通用限制：优先官方原生 RSS/公开 API；无登录墙；单源单次抓取 ≤15 秒；不绕过付费墙；不接 X/Twitter。

## 1. 核心候选（15 源，三板块均衡）

| # | 源 | 敏捷批次 | 主板块 | 层级 | 核验入口（待 Actions 实测） | 访问方式 | 说明 |
|---|---|---|---|---|---|---|---|
| 1 | OpenAI News | ★ 首批 | AI | T1 | `https://openai.com/news/rss.xml` | 官方 RSS | 一手发布；官方原生 XML feed |
| 2 | Google DeepMind Blog | ★ 首批 | AI | T1 | `https://deepmind.google/blog/rss.xml` | 官方 RSS | 一手研究/模型发布 |
| 3 | Hugging Face Blog | ★ 首批 | AI | T1 | `https://huggingface.co/blog/feed.xml` | 官方 RSS | 模型/开源工具/生态一手内容 |
| 4 | Google Research Blog（或 NVIDIA AI Blog） | 第二批 | AI / 科技 | T1 | `https://research.google/blog/rss/` / `https://blogs.nvidia.com/blog/category/deep-learning/feed/` | 官方 RSS | 补足无 RSS 实验室的一手稳定供给 |
| 5 | Nature News | 第二批 | 科技创新 | T1 | `https://www.nature.com/nature.rss` | 官方 RSS | 前沿科学突破一手报道（生物/能源/材料/物理等） |
| 6 | Simon Willison's Weblog | 第二批 | AI | T2 | `https://simonwillison.net/atom/everything/` | 官方 Atom | 高频 LLM 工程实践与深度评测 |
| 7 | Ars Technica（全站） | ★ 首批 | AI + 科技 | T2 | `https://feeds.arstechnica.com/arstechnica/index` | 官方 RSS | **已放宽至全站**：硬件、航天、科学、安全与 AI |
| 8 | The Verge（总榜） | 第二批 | AI + 科技 | T2 | `https://www.theverge.com/rss/index.xml` | 官方 RSS | **已放宽至总榜**：科技产品、消费电子与产业动态 |
| 9 | MIT Technology Review | ★ 首批 | 科技创新 + AI | T2 | `https://www.technologyreview.com/feed/` | 官方 RSS | 硬科技、生物技术、芯片与 AI 原创深度报道 |
| 10 | IEEE Spectrum | 第二批 | 科技创新 | T2 | `https://spectrum.ieee.org/feeds/feed.rss` | 官方 RSS | 机器人、半导体、能源与硬核工程 |
| 11 | Quanta Magazine | 第二批 | 科技创新 | T2 | `https://www.quantamagazine.org/feed/` | 官方 RSS | 数学、物理、计算机与生命科学深度科普 |
| 12 | Techmeme | 第二批 | AI + 科技雷达 | T2 | `https://www.techmeme.com/feed.xml` | 官方 RSS | **硅谷人工精选焦点雷达**；用于交叉验证与防漏重大发布（仍回溯原文） |
| 13 | Hacker News（含 Show HN） | ★ 首批 | 综合社区 | T3 | `https://hn.algolia.com/api/v1/search` | Algolia JSON API | 取当日 top 30 或 points ≥100；覆盖 AI 与工程科技 |
| 14 | Lobsters | 第二批 | 综合社区 | T3 | `https://lobste.rs/rss` | 官方 RSS | 高信噪比开发者社区；免鉴权，替代匿名 403 的 Reddit |
| 15 | Hugging Face Daily Papers | ★ 首批 | AI 论文 | T3 | `https://huggingface.co/api/daily_papers` | 官方公开 JSON API | 取当日 upvotes 前 20；原生返回 abstract 与关联 GitHub 仓库 |
| 16 | GitHub Trending + OSS Insight / Search API | ★ 首批 | GitHub | T3 | `https://github.com/trending` + OSS Insight / GitHub Search API | HTML + REST API 兜底 | 日榜 top 10 + 周榜 top 10；Enrich 阶段用 GitHub API 查 README 与 `pushed_at` |

> 注：以上共 16 条目（其中 #1–#15 为资讯/论文源，#16 为 GitHub 专项源），首批标 `★` 的 8 个源即可覆盖 AI + 科技创新 + GitHub 完整三板块，优先跑出第一份真实样刊。

## 2. 周更补充源 & 备选池

### 周更补充源（进 48h 窗口，不占日更稳定产出分母）

| 源 | 层级 | 入口 | 备注 |
|---|---|---|---|
| The Batch | T2 | `https://www.deeplearning.ai/the-batch/` | 吴恩达团队周报，有更新时作信号参考 |
| Import AI | T2 | `https://importai.substack.com/feed` | Jack Clark 周报，研究与政策深度分析 |

### T1 官方一手（备选 / 无官方 RSS）

| 源 | 入口 | 备注 |
|---|---|---|
| Anthropic News | `https://www.anthropic.com/news` | 经核验无官方原生 RSS；重大发布由 Techmeme / T2 / HN 捕获后回溯官网链接，必要时再评社区镜像 |
| Meta AI Blog | `https://ai.meta.com/blog/` | 经核验无官方原生 RSS 且反爬严；同上处理 |
| Microsoft Research Blog | `https://www.microsoft.com/en-us/research/blog/` | 研究报告 |
| Microsoft AI Blog | `https://blogs.microsoft.com/ai/` | 产品/合作发布 |
| Apple Machine Learning Research | `https://machinelearning.apple.com/` | 苹果 ML 论文与模型 |
| DeepSeek News | `https://api-docs.deepseek.com/news/` | 国内实验室一手；需验证入口 |
| 通义千问 / 月之暗面 / 智谱 / MiniMax 官方博客或新闻页 | 待逐项确认 | 中国 AI 一手发布；入口易变动，需验证 |
| Stanford HAI / Epoch AI / METR | 各自官网报告页 | 低频但高价值研究报告，出现时优先 |

### T2 分析 / 英文科技媒体（备选）

| 源 | 入口 | 备注 |
|---|---|---|
| Latent Space | `https://www.latent.space/feed` | AI 工程师访谈与工程分析 |
| Interconnects | `https://www.interconnects.ai/feed` | 模型生态与政策分析 |
| TechCrunch | `https://techcrunch.com/feed/` | 融资/创业/产品 |
| Wired | `https://www.wired.com/feed/rss` | 科技与社会；需筛 AI/创新相关 |
| The Decoder | `https://the-decoder.com/feed/` | 模型与产品快讯 |

### T3 其他信号（备选）

| 源 | 入口 | 备注 |
|---|---|---|
| Product Hunt | `https://www.producthunt.com/` | 产品发布；API 需 token |
| Reddit（r/LocalLLaMA / r/MachineLearning） | `https://oauth.reddit.com/` | **仅 OAuth2 可用**；v1.1 已决策不接入，改由 Lobsters + HN 替代 |
| Trendshift | `https://trendshift.io/` | 开源热度参考 |

## 3. T4 中文补漏（默认关闭 / 低权重）

| 源 | 入口 | v1 策略 |
|---|---|---|
| 机器之心 | https://www.jiqizhixin.com/ | 默认关闭；仅在当天英文源缺少中国本地重大事件时人工或规则启用 |
| 量子位 | https://www.qbitai.com/ | 同上 |
| 极客早知道 | https://w.geekpark.net/column/74 | 同上；偏科技综合 |
| 36氪 AI | https://36kr.com/information/AI/ | 同上；商业/融资 |
| 新智元 | 公众号/官网入口待核 | 默认关闭 |

T4 总量：每天 0–2 条；必须标 `中文补漏`；不得用中文二手稿替代可获得的官方链接。

## 4. T5 创作者（v2，不在 v1 实现）

- B 站 UP 主：橘鸦Juya（AI 早报）、玄离199 等；最终名单待用户提供。
- GitHub 创作者刊物/站点：`ruanyf/weekly`、HelloGitHub、GitHubDaily、歸藏、宝玉等；入口逐个验证。
- v2 先做适配器接口与配置位，名单未定前不启用。

## 5. 敏捷验证方法（v1.1）

不再先空跑 7 天采集再写业务代码，改为两阶段实测：

1. **阶段 A（首批 8 源快速验证）**：先对 8 个 `★ 首批` 源执行 `python -m aimorning collect` 并跑出第一份真实 `--dry-run` 样刊，确认抓取质量与三板块可读性；
2. **阶段 B（GitHub Actions 实测补全）**：接入其余核心源并在 GitHub Actions runner 实际运行验证（规避本地网络通、云机房 IP 被拦的问题），运行后由 `state/health.json` 自动持续统计 7 日健康度：
   - 能稳定拿到标题、链接、发布时间（GitHub 榜单使用上榜检测时间/`pushed_at`）、摘要线索；
   - 抓取成功率 ≥80%、平均延迟 ≤15 秒、无登录墙/反爬；
   - 连续 3 天失败或 7 天 0 产出时，早报底部健康条自动标黄提示。

### 验证记录（GitHub Actions 实测）

| 日期 | 源 | 运行环境 | 适配器 | 成功/尝试 | 平均耗时 | 日候选数 | 问题 / Enrich 抽样观察 | 结论（启用/备选/淘汰） |
|---|---|---|---|---|---|---|---|---|
| 2026-12-26 | `openai_news` | GitHub Actions (ubuntu-latest) | `rss` | 1/1 | 728ms | 0 | 圣诞+周六淡季（最新 12-23），`Stale=否`，无 403/CF 拦截 | 达标，待启用 |
| 2026-12-26 | `deepmind_blog` | GitHub Actions (ubuntu-latest) | `rss` | 1/1 | 254ms | 0 | 圣诞+周六淡季（最新 12-22），`Stale=否`，直连秒通 | 达标，待启用 |
| 2026-12-26 | `huggingface_blog` | GitHub Actions (ubuntu-latest) | `rss` | 1/1 | 169ms | 0 | 圣诞+周六淡季（最新 12-22），`Stale=否`，直连秒通 | 达标，待启用 |
| 2026-12-26 | `ars_technica` | GitHub Actions (ubuntu-latest) | `rss` | 1/1 | 232ms | 5 | `trafilatura` 2030/2573 字正文干净；全站含消费导购/影视文，需在 `score.md` 过滤 | 达标，待启用 |
| 2026-12-26 | `mit_tech_review` | GitHub Actions (ubuntu-latest) | `rss` | 1/1 | 207ms | 2 | `trafilatura` 2999/3000 字正文干净，未撞付费墙拦截 | 达标，待启用 |
| 2026-12-26 | `hacker_news` | GitHub Actions (ubuntu-latest) | `hn_algolia` | 1/1 | 740ms | 10 | **抓出 2 个 Enrich 坏样本**：① 外链命中 `JavaScript is disabled` 假成功页（293 字）；② `Tell HN` 站内帖混入 HN 导航栏噪音（需优先用 Algolia `story_text`） | 达标，修坏样本后启用 |
| 2026-12-26 | `hf_daily_papers` | GitHub Actions (ubuntu-latest) | `hf_daily_papers` | 1/1 | 262ms | 8 | 自动回退前日 `2026-12-25`；`api_abstract` 0ms 拿 1091/1764 字完整摘要 | 达标，待启用 |
| 2026-12-26 | `github_trending` | GitHub Actions (ubuntu-latest) | `github_trending` | 1/1 | 1415ms | 10 | 直连成功未回退；`github_readme_api` 463–493ms 稳拿 3000 字 README | 达标，待启用 |

## 6. 启用与淘汰

- 达标：写入 `config/sources.yaml`，设 `enabled: true`、`tier`、`weight`、`adapter`、`max_candidates`。
- 不达标：保留在备选池；连续 3 天失败或需要登录/付费墙的源标 `disabled`（并在早报底部健康条标黄提醒）。
- 核心源保持在 15 个左右；每新增一个源就记录理由，避免无边界扩源。

## 7. 参考来源

- InBrief：https://github.com/frankzch/ai-news-brief（三层信源结构、LLM 过滤/打分/去重）
- agents-watch：https://github.com/Bigwuking/agents-watch（GitHub Actions 每日 08:00 CST，多源双语日报）
- ai-source-map：https://github.com/hjxccc/ai-source-map（165 个 AI 一手信源）
- GitHub Trending 可靠性讨论：https://github.com/orgs/community/discussions/180801
- Trendshift：https://trendshift.io/
