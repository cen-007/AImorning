# AImorning 候选信源矩阵与云端实测档案

- **当前状态（2027-01-01）**：`config/sources.yaml` 共登记 **19 个信源**——其中 **首批 8 个核心源（`batch: 1`）已在 GitHub Actions 实测通过并正式启用（`enabled: true`）**；**第二批 8 个核心源（`batch: 2`）**已写入配置保持 `enabled: false`，待 `V2-S0` 云端探针实测达标后启用；另有 **3 个备选源（`batch: 2`）**默认关闭按需启用。
- **核心选源准则**：
  1. **云端实测准入铁律**：所有信源必须在 GitHub Actions runner（Azure 云 IP）真实网络环境下经 `probe-sources.yml` 验证通过（无 403/Cloudflare/付费墙阻断，单源抓取 ≤15 秒）后，方可置为 `enabled: true` 并回填 `verified_at`；
  2. **三板块均衡与权威度权重**：`weight`（`0.80–1.00`）作为过线候选 `ranking_score` 的温和权威度因子，协助 T1/T2 压制高频社区源；非 GitHub 单源受工作日 `3` 条 / 周末 `2` 条硬上限约束；
  3. **新鲜度与健康体检**：每个源配置 `expected_max_stale_days`，配合内存态实时健康投影检测 HTTP 200 但长期停更的“假活”节点（连续 3 天失败或连续 7 天零产出自动在早报末尾告警）。

---

## 1. `config/sources.yaml` 全量 19 源对照总表

### 1.1 首批已启用核心源（`batch: 1` · 8 源全部 `enabled: true`）

| # | `id` | 名称 | 层级 | `weight` | `section` / `profile` | `adapter` | `max_candidates` | 停更阈值 | 状态与 `verified_at` |
|---|---|---|---|---:|---|---|---:|---:|---|
| 1 | `openai_news` | OpenAI News | T1 | `1.00` | `ai` / `ai-news` | `rss` | 5 | 14 天 | **已启用**（`2026-12-26`） |
| 2 | `deepmind_blog` | Google DeepMind Blog | T1 | `1.00` | `ai` / `ai-news` | `rss` | 5 | 14 天 | **已启用**（`2026-12-26`） |
| 3 | `huggingface_blog` | Hugging Face Blog | T1 | `1.00` | `ai` / `ai-news` | `rss` | 5 | 10 天 | **已启用**（`2026-12-26`） |
| 4 | `ars_technica` | Ars Technica（全站） | T2 | `0.90` | `mixed`（动态路由） | `rss` | 5 | 3 天 | **已启用**（`2026-12-26`） |
| 5 | `mit_tech_review` | MIT Technology Review | T2 | `0.95` | `mixed`（动态路由） | `rss` | 5 | 5 天 | **已启用**（`2026-12-26`） |
| 6 | `hacker_news` | Hacker News（含 Show HN） | T3 | `0.85` | `mixed`（动态路由） | `hn_algolia` | 10 | 2 天 | **已启用**（`2026-12-26`） |
| 7 | `hf_daily_papers` | Hugging Face Daily Papers | T3 | `0.85` | `ai` / `ai-news` | `hf_daily_papers` | 8 | 4 天 | **已启用**（`2026-12-26`，支持跨周末 3 日回退与 `listed_at` 锚点） |
| 8 | `github_trending` | GitHub Trending | T3 | `0.90` | `github` / `github-repo` | `github_trending` | 16 | 2 天 | **已启用**（`2026-12-26`，日榜 10 + 周榜 10 交替编排 + Search API 兜底） |

### 1.2 第二批待探针核心源（`batch: 2` · 8 源待 `V2-S0` 云端实测后启用）

| # | `id` | 名称 | 层级 | `weight` | `section` / `profile` | `adapter` | `max_candidates` | 停更阈值 | 核验入口与定位说明 |
|---|---|---|---|---:|---|---|---:|---:|---|
| 9 | `google_research` | Google Research Blog | T1 | `0.95` | `mixed`（动态路由） | `rss` | 5 | 14 天 | `https://research.google/blog/rss/` · 补足算法与系统科学一手发布 |
| 10 | `nature_news` | Nature News | T1 | `0.95` | `tech` / `tech-deep` | `rss` | 5 | 7 天 | `https://www.nature.com/nature.rss` · 前沿科学突破一手报道（生物/材料/能源/物理） |
| 11 | `simon_willison` | Simon Willison's Weblog | T2 | `0.95` | `ai` / `ai-news` | `rss` | 5 | 7 天 | `https://simonwillison.net/atom/everything/` · 高信噪比 LLM 工程实践与实测 |
| 12 | `the_verge` | The Verge（总榜） | T2 | `0.85` | `mixed`（动态路由） | `rss` | 5 | 3 天 | `https://www.theverge.com/rss/index.xml` · 科技产品与产业动态（导购由 `score.md` 过滤） |
| 13 | `ieee_spectrum` | IEEE Spectrum | T2 | `0.90` | `tech` / `tech-deep` | `rss` | 5 | 7 天 | `https://spectrum.ieee.org/feeds/feed.rss` · 半导体、机器人、能源与硬核工程 |
| 14 | `quanta_magazine` | Quanta Magazine | T2 | `0.90` | `tech` / `tech-deep` | `rss` | 5 | 10 天 | `https://www.quantamagazine.org/feed/` · 数学、物理、计算机与生命科学深度报道 |
| 15 | `techmeme` | Techmeme | T2 | `0.95` | `mixed`（动态路由） | `rss` | 10 | 2 天 | `https://www.techmeme.com/feed.xml` · 硅谷人工精选焦点雷达（辅助交叉发现） |
| 16 | `lobsters` | Lobsters | T3 | `0.85` | `mixed`（动态路由） | `rss` | 5 | 3 天 | `https://lobste.rs/rss` · 高信噪比系统/编程社区，免鉴权替代匿名 403 的 Reddit |

### 1.3 已入配置备选源（`batch: 2` · 3 源默认 `enabled: false`，按需人工启用）

| # | `id` | 名称 | 层级 | `weight` | `section` / `profile` | 入口 URL | 说明 |
|---|---|---|---|---:|---|---|---|
| 17 | `nvidia_ai_blog` | NVIDIA AI Blog | T1 | `0.90` | `ai` / `ai-news` | `https://blogs.nvidia.com/blog/category/deep-learning/feed/` | GPU 推理生态与深度学习一手补充 |
| 18 | `techcrunch` | TechCrunch | T2 | `0.80` | `mixed` | `https://techcrunch.com/feed/` | 创业与投融资动态，噪音偏高默认关闭 |
| 19 | `wired` | Wired | T2 | `0.80` | `tech` / `tech-deep` | `https://www.wired.com/feed/rss` | 综合科技文化，默认关闭做备选替补 |

---

## 2. 未入 `sources.yaml` 的观察池与长期规划

- **无官方原生 RSS 的头部实验室**（Anthropic News、Meta AI Blog、DeepSeek News 等）：不写脆弱网页爬虫硬抓，其重大发布通过 `techmeme` / `hacker_news` / T2 科技媒体捕获并经跨桶归并保留最优链接；
- **周更深度通讯**（The Batch、Import AI、Latent Space、Interconnects）：后续视 `batch=2` 启用后的日常供给饱和度按需评估；
- **T4 中文补漏**（机器之心、量子位、极客早知道等）：默认不启用，全局受 `t4_max_per_day: 2` 硬顶约束；
- **T5 创作者周刊**（`ruanyf/weekly`、HelloGitHub、B 站科技早报创作者等）：待日常 16 源完全免盯盘后，通过 `SourceAdapterRegistry` 扩展专用适配器接入。

---

## 3. GitHub Actions 云端实测记录

### 3.1 首批 8 源实测与线上迭代记录（`batch=1`）

| 日期 | 源 ID | 运行环境 | 适配器 | 结果 | 耗时 | 候选数 | Enrich 与线上运行复盘结论 | 当前状态 |
|---|---|---|---|---|---:|---:|---|---|
| 2026-12-26 | `openai_news` | GitHub Actions | `rss` | 1/1 OK | 728ms | 0 | 圣诞假期无新帖，`stale=false`，直连无 CF 拦截 | **已启用** |
| 2026-12-26 | `deepmind_blog` | GitHub Actions | `rss` | 1/1 OK | 254ms | 0 | 假期无新帖，`stale=false`，直连秒通 | **已启用** |
| 2026-12-26 | `huggingface_blog` | GitHub Actions | `rss` | 1/1 OK | 169ms | 0 | 假期无新帖，`stale=false`，直连秒通 | **已启用** |
| 2026-12-26 | `ars_technica` | GitHub Actions | `rss` | 1/1 OK | 232ms | 5 | `trafilatura` 抽取 2000+ 字干净；消费导购已在 `score.md` 低分过滤 | **已启用** |
| 2026-12-26 | `mit_tech_review` | GitHub Actions | `rss` | 1/1 OK | 207ms | 2 | `trafilatura` 抽取 ~3000 字完整正文，未触发付费墙阻断 | **已启用** |
| 2026-12-26 | `hacker_news` | GitHub Actions | `hn_algolia` | 1/1 OK | 740ms | 10 | 站内帖走 `api_story_text`；JS 反爬短页与 Reddit/X 空壳外链已接入候补替换（Round 1 B2） | **已启用** |
| 2026-12-26 | `hf_daily_papers` | GitHub Actions | `hf_daily_papers` | 1/1 OK | 262ms | 8 | `api_abstract` 零请求拿摘要；Round 1 B1 已修复跨周末 3 日回退与旧 arXiv 时间戳误判 | **已启用** |
| 2026-12-26 | `github_trending` | GitHub Actions | `github_trending` | 1/1 OK | 1415ms | 16 | Round 1 B2/B4 已升级为日/周榜交替编排（上限 16）并拦截 404/`<120` 字空壳 README | **已启用** |

### 3.2 第二批核心源待办实测（`batch=2` · `V2-S0`）

执行 `.github/workflows/probe-sources.yml`（`batch=2, probe_enrich=2`）后，将实测结果追加至此表；遇到反爬或异常格式先脱敏落入 `tests/fixtures/` 建立回归单测，达标源在 `feat/batch2-sources` 分支置 `enabled: true` 并回填 `verified_at`。
