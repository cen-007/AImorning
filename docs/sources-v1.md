# AImorning v1 候选信源

- 状态：候选清单，**尚未验证**；M1 阶段逐项 dry-run 后，才能写入 `config/sources.yaml` 并标记 `enabled: true`。
- 目标：核心可用 14 个源（5 个 T1 + 5 个 T2 + 4 个 T3）；其余为备选池。
- 通用限制：优先 RSS/API；无登录墙；单源单次抓取 ≤15 秒；不绕过付费墙；不接 X/Twitter。
- 本表中的 RSS/API 路径若写“待验证”，只是候选，不得直接认为可用。

## 1. 核心候选（14）

| # | 源 | 层级 | 入口 | 访问方式（待验证） | 说明 |
|---|---|---|---|---|---|
| 1 | OpenAI News | T1 | https://openai.com/news/ | RSS / 官方页面解析 | 一手发布；RSS 是否存在需验证 |
| 2 | Anthropic News | T1 | https://www.anthropic.com/news | RSS / 官方页面解析 | 一手发布；RSS 是否存在需验证 |
| 3 | Google DeepMind Blog | T1 | https://deepmind.google/discover/blog/ | RSS / 官方页面解析 | 一手研究/模型发布 |
| 4 | Meta AI Blog | T1 | https://ai.meta.com/blog/ | RSS / 官方页面解析 | Llama 等模型与论文 |
| 5 | Hugging Face Blog | T1 | https://huggingface.co/blog | RSS（常见入口 `feed.xml`，待验证） | 模型/工具/生态一手内容 |
| 6 | The Batch | T2 | https://www.deeplearning.ai/the-batch/ | RSS / 页面解析 | 吴恩达团队；周更为主，观点+新闻 |
| 7 | Import AI | T2 | https://importai.substack.com/ | RSS（Substack，待验证） | Jack Clark；研究/政策 |
| 8 | Simon Willison's Weblog | T2 | https://simonwillison.net/ | RSS/Atom | LLM 工程实践与评测 |
| 9 | The Verge AI | T2 | https://www.theverge.com/ai-artificial-intelligence | RSS（待验证） | 产品/公司/商业动态 |
| 10 | Ars Technica AI | T2 | https://arstechnica.com/ai/ | RSS（待验证） | 技术与产业报道 |
| 11 | Hacker News | T3 | https://hn.algolia.com/api | Algolia JSON API | 取当日 top 30 或 points ≥100 |
| 12 | Reddit：r/LocalLLaMA + r/MachineLearning | T3 | https://www.reddit.com/r/LocalLLaMA/ ；https://www.reddit.com/r/MachineLearning/ | Reddit JSON（`top.json?t=day`） | 各取 top 15；合并为一个适配器 |
| 13 | Hugging Face Daily Papers | T3 | https://huggingface.co/papers | API / JSON（待验证） | 取当日 upvotes 前 20 |
| 14 | GitHub Trending + Trendshift | T3 | https://github.com/trending ；https://trendshift.io/ | HTTP 页面/API（待验证） | 日榜 top 10 + 周榜 top 10；Trending 不稳定时用 Trendshift / GitHub Search API 兜底 |

## 2. 备选池（核心验证不够或想扩场景时加入）

### T1 官方一手

| 源 | 入口 | 备注 |
|---|---|---|
| Google Research Blog | https://research.google/blog/ | 研究论文/工程博客 |
| Microsoft Research Blog | https://www.microsoft.com/en-us/research/blog/ | 研究报告 |
| Microsoft AI Blog | https://blogs.microsoft.com/ai/ | 产品/合作发布 |
| NVIDIA Blog（AI/Deep Learning） | https://blogs.nvidia.com/blog/category/deep-learning/ | GPU、模型、基础设施 |
| Apple Machine Learning Research | https://machinelearning.apple.com/ | 苹果 ML 论文与模型 |
| DeepSeek News | https://api-docs.deepseek.com/news/ | 国内实验室一手；dry-run 验证入口 |
| 通义千问 / 月之暗面 / 智谱 / MiniMax 官方博客或新闻页 | 待逐项确认 | 中国 AI 一手发布；入口易变动，需验证 |
| Stanford HAI / Epoch AI / METR | 各自官网报告页 | 低频但高价值研究报告，出现时优先 |

### T2 分析 / 英文科技媒体

| 源 | 入口 | 备注 |
|---|---|---|
| MIT Technology Review | https://www.technologyreview.com/ | 科技趋势与原创新闻 |
| IEEE Spectrum AI | https://spectrum.ieee.org/topic/artificial-intelligence/ | 工程/学术视角 |
| Latent Space | https://www.latent.space/ | AI 工程师访谈与工程分析 |
| Interconnects | https://www.interconnects.ai/ | 模型生态与政策分析 |
| TechCrunch AI | https://techcrunch.com/category/artificial-intelligence/ | 融资/创业/产品 |
| Wired | https://www.wired.com/ | 科技与社会；需筛 AI/创新相关 |
| The Decoder | https://the-decoder.com/ | 模型与产品快讯；作为 T2 备选 |

### T3 其他信号

| 源 | 入口 | 备注 |
|---|---|---|
| Product Hunt | https://www.producthunt.com/ | 产品发布；API 需 token，RSS 是否可用待验证 |
| GitHub Search API | https://api.github.com/search/repositories | 作为 Trending 的兜底，按 created/pushed/stars 条件查询 |
| Show HN | 通过 HN Algolia 过滤 `show_hn` | 无需单独源 |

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

## 5. M1 验证方法

对每个候选源做 7 天（或至少 3 天）dry-run：

1. 能否稳定拿到：标题、链接、发布时间、摘要/正文线索；
2. 抓取成功率 ≥80%；
3. 平均延迟 ≤15 秒；
4. 近 7 天有内容更新（低频研究源除外，可降到 ≥1 次/周）；
5. 链接是否为 canonical 原文；
6. 是否需要登录、验证码、付费墙或反爬；
7. 估算每天候选量与进入 LLM 的候选量。

### 验证记录模板

| 日期 | 源 | 适配器 | 成功/尝试 | 平均耗时 | 日候选数 | 问题 | 结论（启用/备选/淘汰） |
|---|---|---|---|---|---|---|---|
|  |  |  |  |  |  |  |  |

## 6. 启用与淘汰

- 达标：写入 `config/sources.yaml`，设 `enabled: true`、`tier`、`weight`、`adapter`、`max_candidates`。
- 不达标：保留在备选池；连续 3 天失败或需要登录/付费墙的源标 `disabled`。
- 核心 14 个源若替换，保持总数 14 左右；每新增一个源就记录理由，避免无边界扩源。

## 7. 参考来源

- InBrief：https://github.com/frankzch/ai-news-brief（三层信源结构、LLM 过滤/打分/去重）
- agents-watch：https://github.com/Bigwuking/agents-watch（GitHub Actions 每日 08:00 CST，多源双语日报）
- ai-source-map：https://github.com/hjxccc/ai-source-map（165 个 AI 一手信源）
- GitHub Trending 可靠性讨论：https://github.com/orgs/community/discussions/180801
- Trendshift：https://trendshift.io/
