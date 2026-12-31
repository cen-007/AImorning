# AImorning v2 中盘工程体检、真 Bug 清单与多轮高质量重构指南

- **创建日期**：2026-12-30
- **基线提交**：`main @ 00d3ea3`（已打 `v1.0.0-mvp`，并连续合入 `V2-S1` 配置 Schema、`V2-S2` LLMRouter/安全护栏、`V2-S3` 注册表/首中尾采样、`V2-S4` Processing Profiles 分桶打分）
- **文档定位**：本文件是独立工程审查会话留下的**全量问题清单、修复方案、优雅代码设计范式、多轮重构路线图与新会话启动提示词**，供后续主开发会话与 CI 调度会话逐轮落地。
- **硬性红线**：全程严格遵守 [AGENTS.md](../AGENTS.md) 5 条架构红线与 7 条分支规范——**业务开发会话严禁执行任何 Git 写操作（`checkout`/`commit`/`push`/`merge`/`tag`），严禁触碰邮件与静态站前端视觉模板（`templates/`），所有改动必须以 `.venv` 全量本地门禁全绿交付。**

---

## 0. 已拍板治理基线（Frozen Governance Decisions）

在启动代码修改前，以下 3 项核心取舍已由用户拍板确认，后续会话直接执行、不再反复询问：

1. **远期目标与红线 #3 的平衡（用户笔记评注优先 + 严禁半成品预埋）**：
   - **保留愿景**：[ADR-0004](../decisions/2026-12-28-v2架构升级与Horizon借鉴.md) 中源自用户笔记评注的核心演进目标（一核多壳 `ops.py` 控制面 + 本机 `stdio` MCP Server + DSH / CC GUI 交互插件、本地零 Token JSON 历史脉络检索、只纠偏不润色的轻量 Critic）**在迭代蓝图中予以保留，不永久砍除**；
   - **重排时序**：必须在**修完当前链路真 Bug、清退未接消费端的空转配置、补齐 `V2-S0`（第二批 8 源云端探针 + Golden Eval Set + 16 源样刊达标 + 定时上线）**之后，再按切片逐一推进；
   - **原子闭环铁律（红线 #3）**：任何模型字段、配置开关与 Prompt 文件，**必须在同一个垂直切片内同时接通生产端与消费端**。当前已经抢跑写入 `main` 但毫无消费逻辑的悬空字段/死配置，先行清退或收拢，待对应切片真正施工时再完整引入。
2. **信源 `weight` 处置方案（拍板选 A）**：
   - 保留并正式激活 `config/sources.yaml` 中的 `weight` 字段，将其作为选品排序阶段的**温和权威度排序因子**（不篡改 LLM 原始 0–5 评分物理含义、不绕过 `min_final_score` 门槛），协助 T1/T2 高优信源压制 T3 社区高频源。
3. **非 GitHub 单信源入选硬上限（拍板确认）**：
   - 为根治 `hacker_news` 单源霸榜 50%–57% 的失衡问题，非 GitHub 信源每期入选上限设为：**工作日最多 `3` 条、周末最多 `2` 条**；
   - **保底弹性**：采用两阶段水填充（Two-Pass Water-Filling），仅当某板块在遍历完所有其他合格信源后仍不足板块 `min` 下限时，才允许从被单源上限暂缓的合格候选中按序补足至 `min`。

---

## 1. 全量问题总览矩阵（18 项：7 个真 Bug + 6 类代码/配置膨胀 + 5 项文档与实证断层）

| 编号 | 类别 | 优先级 | 涉及模块 / 文件 | 核心问题与真实证据摘要 | 建议轮次 |
|---|---|---|---|---|---|
| **B1** | 真 Bug | P0 | `adapters.py:291-374` | `hf_daily_papers` 误取论文数日前提交 arXiv 的 `publishedAt`，且周末仅回退 1 天、漏做采集期窗口过滤 → 致 `12-27` 0 候选、`12-28` 误报 `stale=true` 假停更并在 `filter.py` 被全丢（两期均 0 入选） | Round 1 |
| **B2** | 真 Bug | P0 | `enrich.py:86-131`、`registries.py:291-358`、`rank.py:331-448` | ① GitHub 无 README 返回 HTTP 404 时 `probe.error` 不等于 `"empty readme"`，导致**完全漏触发 `github_reserve` 替换**；`<120` 字徽章壳也未拦截；② AI/Tech 无候补池，HN 指向 Reddit(403)/X(JS 拦截) Enrich 失败后仅剩 `"HN points..."`，裸进成稿产生“正文未展开/仅反映标题”废话（`12-27` AI 板块 3 条占 2 条） | Round 1 |
| **B3** | 真 Bug | P0 | `rank.py:194-310` | `V2-S4` 拆成 4 个隔离分桶调用后，各桶独立编造 `event_cluster` slug，而 `_dedupe_by_event_cluster` 仅做字符串全等去重，导致跨桶同事件（如官方桶 + `mixed` 桶 / GitHub 桶 + HN）去重失效 | Round 1 |
| **B4** | 真 Bug | P0 | `adapters.py:552-589`、`rank.py:331-448`、`models.py` | ① `github_trending` 抓完日榜 10 + 周榜 10 后在去重前直接 `[:10]`，**100% 截掉周榜**，致次日日榜重复时跌剩 2 条（`12-28`）；② `select_items` 无单源上限致 HN 占全刊 50%–57%；③ `sources.yaml` 的 `weight` 全程未消费 | Round 1 |
| **B5** | 真 Bug | P1 | `pipeline.py:369-396`、`state.py:39-66` | 构造文末健康条时读取**尚未合入今日事件**的旧 `state/health.json` → 昨日 `stale` 源今日恢复仍被误报停更、第 3 天连续故障当天漏报、已禁用源幽灵告警；且 `shortfall` 在 Enrich 前计算、降级原因未写入提醒 | Round 1 |
| **B6** | 真 Bug | P1 | `deliver.py:56-89`、`models.py:284-286` | PushPlus 微信补发卡片取 `report.all_items[:10]`（固定 `ai + tech + github` 拼接），工作日满额时 100% 截断整个 `GitHub` 板块 | Round 1 |
| **B7** | 真 Bug | P1 | `security.py:55-108`、`http.py:20-52`、`filter.py:53-67` | ① `validate_safe_url` 默认 `resolve_dns=False` 且全仓生产调用点均未开启，DNS 指向内网/云元数据 IP 可绕过 SSRF 护栏；② `_matches_seen` 未消费 `seen.json` 已落盘的 `event_cluster` 与 `token_jaccard` | Round 1 |
| **C1** | 死配置 | P1 | `settings.yaml`、`config_schema.py` | `lobsters_top_n`、`techmeme_top_n`、`per_source_max_candidates`、`total_timeout_seconds`、`repo_slug`、`pushplus.mode` 全仓 0 消费 | Round 2 |
| **C2** | 抢跑预埋 | P1 | `settings.yaml`、`config_schema.py`、`prompts/critic.md` | `critic_enabled`、`critic_model`、`temperature_critic` 与 `prompts/critic.md` 无任何生产消费逻辑（违反红线 #3） | Round 2 |
| **C3** | 架构错配 | P1 | `profiles/*`、`profiles.py`、`prompts/write.md` | Pass 1 采用全量单次 `single` 写作，导致 3 套 `profiles/*/enrichment.md`、`enrichment_blocks`、`sampling`、`topic_dedup` 加载后 0 消费，而其中宝贵的 AI Slop 禁词表反而未在 `write.md` 生效 | Round 2 |
| **C4** | 掉线配置 | P2 | `logging_setup.py`、`cli.py`、`sources.yaml` | `runtime.logging.level` 配置了但未接入 `setup_logging`；`sources.yaml` 中 `techmeme` 的 `role: radar` 0 消费 | Round 2 |
| **C5** | 预埋死码 | P2 | `config_schema.py:99-175`、`collect.py:37-52` | V2-S1 为远期写配置提前写的 75 行 `collect_env_refs`/`restore_env_refs` 0 生产调用；`collect.py` 残留旧测试重导出符号 | Round 2 |
| **C6** | 过胖模块 | P2 | `llm.py` (825 行)、`pipeline.py` (613 行) | `llm.py` 混装配置解析、Prompt 构建、严格解析器与 330 行探针 B 脚本（含已淘汰的 `by_section` 对比）；`_run_generate_stage` 单函数 310 行职责混杂 | Round 3 |
| **D1** | 文档打架 | P1 | `docs/v1-spec.md`、`ADR-0001`、`ADR-0002`、`AGENTS.md` | 旧文档仍标“生效/以此为准”，内含已废弃的平铺 `settings.yaml`、旧归档路径、直写 `state/` 与 `review-prep.md` 死链，极易误导新 AI 会话写出违规代码 | Round 4 |
| **D2** | 文档过期 | P1 | `README.md`、`docs/sources-v1.md` | `README.md` 停在 `12-26` 待发信状态，缺 v2 模块与 `.venv` 指引；`sources-v1.md` 仍写首批 8 源“待启用”，与 19 源配置脱节 | Round 4 |
| **D3** | 日志失步 | P2 | `WORKLOG.md`、Obsidian `AImorning.md` | 双端条数逼近 20 条硬上限，且 vault 侧多出 1 条未同步记录并将 `PUBLIC` 仓误记为 `Private` | Round 4 |
| **D4** | 蓝图倒挂 | P1 | `docs/v2-iteration-plan.md` | 跳过 `V2-S0` 直接合入 `S1~S4`，需按「保留用户评注远期目标、先补实证基线、严禁跨切片预埋」重排施工顺序 | Round 4 |
| **V1** | 实证断层 | P0 | GitHub Actions (`probe-sources` / `daily.yml`) | `S1~S4` 合入后 0 次真实网络/网关干跑；`batch=2` 8 个主力 T1/T2 源未探测启用（致一手占比仅 10%–14%）；无 Golden Eval Set；`daily.yml` 定时未开 | Round 4 后交 CI 会话 |

---

## 2. Part I · 7 个真实 Bug 的根因、解法与优雅代码设计

### B1 · `hf_daily_papers` 时间语义错位、周末回退不足与窗口漏筛

- **问题根因**：
  1. Hugging Face `/api/daily_papers?date=YYYY-MM-DD` 返回的 `paper.publishedAt` 是 **arXiv 初版提交时间**（常比登上 HF 日榜早 2–6 天，跨周末/假期尤甚），而非该论文登上 HF Daily Papers 的榜单日期。将其当作 `Candidate.published_at` 后，一方面 `_is_stale` 误判超过 4 天报 `疑似停更`，另一方面 `filter.py` 按 48h 时间窗把刚上榜的论文直接当旧闻全部丢弃。
  2. 周日运行时仅回退 `timedelta(days=1)` 到周六（arXiv 周六周日均无新刊），拿到空列表 `[]` 直接放弃，未能回退到周五最近一期有效榜单（`seen.json` 已能自动过滤周五已发过的论文，回退 3 天完全幂等安全）。
  3. `fetch_hf_daily_papers` 内部未像 `fetch_rss` 一样做 `cutoff` 过滤，把超窗条目也计入 `SourceChecked.candidates`，掩盖真实有效候选数。

- **优雅解法与重构思路**：
  - **分离“榜单收录时间”与“原始论文时间”**：提取 HF 条目的有效上榜时间（优先解析 `submittedOnDailyAt`；若无或早于请求榜单日，则使用实际命中的 `effective_batch_date` 当日 `08:00+08:00` 锚点，不超过 `now`），使 `stale` 判定与 24h/48h 时间窗反映“何时登上 HF 热榜”。
  - **有限多日回退循环**：用干净的 `for offset in range(0, max_lookback_days + 1):`（`max_lookback_days = 3`）替代硬编码单次 `if not items:`，命中首个非空列表即停止，若 `offset > 0` 记录 `fallback_used=f"lookback:{batch_date}"`。
  - **源内窗口对齐**：与其他适配器一致，在源内过滤 `dt >= now - timedelta(hours=window_hours)`。

- **优雅代码范式**：
  ```python
  def _resolve_hf_listed_at(
      item: Mapping[str, Any],
      paper: Mapping[str, Any],
      *,
      batch_date: str,
      now: datetime,
  ) -> datetime:
      """解析论文登上 HF Daily Papers 的有效时间（避免误用数日前的 arXiv 初稿提交时间）。"""
      for raw in (item.get("submittedOnDailyAt"), paper.get("submittedOnDailyAt")):
          dt = parse_timestamp(raw)
          if dt is not None:
              return min(dt, now)
      batch_anchor = datetime.fromisoformat(f"{batch_date}T08:00:00").replace(tzinfo=get_shanghai_tz())
      return min(batch_anchor, now)
  ```

---

### B2 · Enrich 失败兜底缺陷（GitHub 404/短壳漏替 + HN 失败外链空壳成稿）

- **问题根因**：
  1. **用脆弱的字符串相等代替结构化失败语义**：`enrich.py:89` 写死 `empty_readme = (not probe.ok) and (probe.error == "empty readme")`。一旦仓库无 README（GitHub API 返 404 抛 `HTTPStatusError`）、触发限流或 README 只有徽章与一句口号（如 45 个字符，`bool(cleaned)` 为 `True`），`empty_readme` 全为 `False`，候补池 `github_reserve` 形同虚设。
  2. **非 GitHub 板块无证据底线与候补机制**：`fetch_hn_algolia` 为外链拼装了 `"HN points: 1526, comments: 484."` 写入 `Candidate.description`。当外链指向 `twitter.com` / `x.com` / `reddit.com` 等不可抓取页面时，`TrafilaturaExtractor` 正确判为 `ok=False`，但 `enrich.py` 无条件 `enrich_fallback=True` 放行，把毫无事实的 30 字点数字符串喂给写作模型，逼出“正文未在摘要中展开”的废话。

- **优雅解法与重构思路**：
  - **消除魔法字符串判断，赋予 `ExtractResult` 明确的领域语义**：
    - `GitHubReadmeExtractor` 对 `len(cleaned) < MIN_README_CHARS`（如 `120` 字）直接返回 `ok=False, error="readme_too_short_or_empty"`；且先请求 repo meta 拿到 `pushed_at`，即便 `/readme` 404 也能保留 `pushed_at` 信息。
    - 在 `enrich.py` 中，只要 `item.section == "github"` 且 `(not probe.ok or not probe.full_text or is_stale)`，**一律视为不合格仓库触发候补替换**，若候补耗尽仍无合格 README 则宁缺毋滥跳过该条，绝不拿 1 句 repo tagline 凑数。
  - **全板块统一候补池 + 最小可写证据门槛（Evidence Floor）**：
    - 将 `select_items` 返回值中的 `github_reserve: list[ScoredItem]` 泛化为 `reserves: dict[Section, list[ScoredItem]]`（包含 `ai`、`tech`、`github` 三板块未入选但已过打分阈值的有序候补）。
    - 定义纯函数 `has_sufficient_fallback_description(candidate: Candidate, min_chars: int = 80) -> bool`：剥离 `"HN points: ..., comments: ..."` 等纯统计前缀后，检查剩余实质摘要是否 `>= min_chars`（如 RSS 官方源自带 200 字 editorial summary，即使网页抓取偶发超时也具备可靠事实，允许降级保留；而 HN 外链无摘要且网页抓取失败时返回 `False`，自动从 `reserves[item.section]` 换入有完整正文的候补条目！）。

- **优雅代码范式**：
  ```python
  _HN_META_PREFIX_RE = re.compile(r"^HN points:\s*\d+,\s*comments:\s*\d+\.\s*", re.IGNORECASE)
  MIN_FALLBACK_DESC_CHARS = 80
  MIN_GITHUB_README_CHARS = 120

  def has_usable_writing_evidence(candidate: Candidate, probe: ExtractResult) -> bool:
      """判断单条入围项在 Enrich 后是否拥有足以支撑零幻觉写作的事实文本。"""
      if probe.ok and probe.full_text:
          return True
      substantive_desc = _HN_META_PREFIX_RE.sub("", candidate.description or "").strip()
      return len(substantive_desc) >= MIN_FALLBACK_DESC_CHARS
  ```

---

### B3 · `V2-S4` 分桶打分导致的跨桶 `event_cluster` 隔离漏洞

- **问题根因**：
  `V2-S4` 为实现按 Profile 定制评分卡，将候选拆进 `ai-news`、`tech-deep`、`github-repo`、`mixed` 四个独立请求。LLM 在 `ai-news` 桶给 DeepMind 官方博客打标签 `gemini-cryptanalysis-safeguards`，在 `mixed` 桶给 HN/Ars Technica 同事件报道打标签 `deepmind-bans-gemini-crypto`。下游 `_dedupe_by_event_cluster` 只按 `key = item.event_cluster.strip().lower()` 字典去重，跨桶去重率退化为 0。

- **优雅解法与重构思路**：
  - **零 Token 确定性跨桶簇归并（不增加第 5 次 LLM 调用）**：
    在 `rank.py` 中用约 45 行纯函数并查集替代简陋的字典去重。两条有效 `ScoredItem` 满足以下任一确定性条件即归入同一事件簇：
    1. `event_cluster` 规范化后相等；
    2. `canonical_url` 相同，或双方 URL/标题指向同一个 GitHub `owner/repo` / 同一个 arXiv ID（精准捕获 `github-repo` 桶与 `mixed`/`ai-news` 桶的同项目跨板块重复！）；
    3. 归一化标题或 `event_cluster` slug 词元的 `token_jaccard` / `SequenceMatcher` 达到去重阈值（复用 `filter.py` 的相似度原语，提取至 `normalize.py` 共享，彻底消除重复实现）。
  - 归并后每个连通分量按 `_scored_sort_key` 选出唯一最优代表（天然 `T1 > T2 > T3 > T4`），既省钱又 100% 确定可测。

---

### B4 · `github_trending` 周榜被 `[:10]` 100% 误截断 + HN 单源霸榜 + `source.weight` 激活

- **问题根因**：
  1. `fetch_github_trending`（`adapters.py:552-589`）抓日榜 10 条 + 周榜 10 条合并后立刻执行 `[:max_candidates]`（`10`），周榜永远排在 `11..20` 被全砍；等到 `filter.py` 剔除昨日已上榜的日榜仓库后，剩余候选已不足 5 条。
  2. `select_items` 只看板块配额，不看 `source_id` 集中度，也不消费 `sources.yaml` 的 `weight`。

- **优雅解法与重构思路**：
  1. **修复日/周榜编排**：在 `fetch_github_trending` 中对日榜和周榜采用**交替编排（Interleave: 日1, 周1, 日2, 周2... 去重）**，并将 `github_trending` 在 `sources.yaml` 的 `max_candidates` 放宽至 `16`（或 `daily_top_n + weekly_top_n`），让日榜新秀与周榜高星项目共同进入 `filter.py` 接受 `seen.json` 筛选，彻底解决次日断粮。
  2. **温和、透明地激活 `SourceConfig.weight`**：
     - 在 `Candidate` 上携带 `source_weight: float = 1.0`（由 `collect.py` 从 `SourceConfig.weight` 注入）；
     - **关键设计品味**：**绝不直接篡改 `ScoredItem.final_score`**（否则 `weight=0.85` 会把 3.4 分好文章乘成 2.89 分冤杀在 `min_final_score=3.0` 门外！）；
     - 新增专门用于排序比较的计算属性 `ScoredItem.ranking_score`：仅对**已通过 `passes_score_threshold` 门槛**的合格条目，按 `final_score * source_weight` 排序！这样阈值语义 100% 纯净，同时同为 4.0 分的文章，OpenAI (`1.0` → `4.00`) > MIT Tech Review (`0.95` → `3.80`) > Ars (`0.90` → `3.60`) > HN (`0.85` → `3.40`)，层次分明。
  3. **两阶段水填充单源防霸榜（Two-Pass Per-Source Cap）**：
     - `SelectConfig` 增加 `per_source_max_weekday: int = 3`、`per_source_max_weekend: int = 2`（作用于所有 `section != "github"` 的信源；`github` 板块在单源条件下天然豁免，若未来有多个 GitHub 源可自动生效）；
     - Pass A：带单源计数器 `source_counts[sid] < source_cap` 正常选品；被单源上限拦下的合格条目进入 `deferred_by_sec[sec]`；
     - Pass B：仅当某板块在 Pass A + 补位池选完后仍 `< q_min` 时，才从 `deferred_by_sec[sec]` 按分补到 `q_min`。

- **优雅代码范式**：
  ```python
  def _interleave_unique_repos(
      daily_rows: Sequence[dict[str, Any]],
      weekly_rows: Sequence[dict[str, Any]],
      *,
      limit: int,
  ) -> list[dict[str, Any]]:
      """日榜与周榜去重交替编排，确保日榜与昨日 seen 重合时周榜高质项目不被前置截断。"""
      merged: dict[str, dict[str, Any]] = {}
      max_len = max(len(daily_rows), len(weekly_rows))
      for i in range(max_len):
          if i < len(daily_rows):
              row = daily_rows[i]
              merged.setdefault(row["repo"], {**row, "bucket": "daily"})
          if i < len(weekly_rows):
              row = weekly_rows[i]
              merged.setdefault(row["repo"], {**row, "bucket": "weekly"})
          if len(merged) >= limit:
              break
      return list(merged.values())[:limit]
  ```

---

### B5 · 信源健康判定时序错位与状态栏口径统一

- **问题根因**：
  `pipeline.py:371` 在追加今日事件之前读旧 `state/health.json`，导致健康检查看到的永远是“截止到昨天”的滞后快照（昨日 `stale` 今日恢复仍误报、今日刚满 3 天连续失败漏报、已停用信源仍在旧 JSON 里反复报警）。同时 `shortfall` 在 `enrich` 前计算，且降级状态与 `warnings` 脱节。

- **优雅解法与重构思路**：
  - **利用 Event Sourcing 纯函数优势做“内存态实时投影”**：
    不违反红线 #1（不提前写 `state/` 或 `events/`），直接写一个 20 行的纯辅助函数 `evaluate_realtime_health(...)`：
    1. 非 `dry_run` 时用 `iter_events(events_dir, since_date=scan_cutoff)` 读出历史事件记录，拼上今日内存中的临时 `EventRecord(..., event=ev)` 列表，直接调用 `project_health(..., today=cfg.date)` 得到**含今日最新状态**的内存投影；`dry_run` 时仅投影今日 `source_events`；
    2. 将 `enabled_source_ids = {s.id for s in enabled_sources}` 传给 `detect_unhealthy_sources(health_view, enabled_ids=enabled_source_ids)`，已禁用源立刻静默；
    3. 在 `enrich_selected_items` 得出最终成稿列表后，统一计算 `first_hand_ratio` 与 `is_shortfall`；若 `is_shortfall`，向 `warnings` 加入 `f"工作日有效入选 {len(enriched_selected)} 条（低于目标下限 {weekday_min_total} 条）"`；
    4. 统一判定：`status_label = "降级" if (is_shortfall or sources_ok < sources_total or bool(warnings)) else "正常"`。

---

### B6 · PushPlus 微信补发卡片 `Top 10` 三板块均衡抽取

- **问题根因**：`report.all_items[:10]` 顺序硬切导致工作日 `github_items` 永远排在第 12–18 位被全部截掉。
- **优雅解法**：在 `deliver.py` 新增纯函数 `select_pushplus_highlights(report: DigestReport, max_items: int = 10) -> list[DigestItem]`，对 `(report.ai_items, report.tech_items, report.github_items)` 执行轮转抽取（Round-Robin），选出跨板块均衡的 Top 10（输出时可保持板块分组阅读顺序或高优轮转顺序），10 行纯函数零副作用解决。

---

### B7 · SSRF 生产环境开启真实 DNS 校验 + `seen.json` 跨日去重强化

- **问题根因**：
  1. `validate_safe_url` 默认 `resolve_dns=False`，导致线上抓 HN 用户提交的任意域名时未校验 DNS 解析结果是否指向 `127.0.0.1` / `10.0.0.0/8` / `169.254.169.254`；
  2. `filter.py:_matches_seen` 只比对 URL 和 `SequenceMatcher >= 0.88`，忽略了 `seen.json` 中已存的 `event_cluster` 与词元 `token_jaccard`。

- **优雅解法**：
  1. 在 `SafeHTTPClient.__init__` 中记录 `self._resolve_dns = (transport is None)`（即：生产环境未注入 `MockTransport` 时自动 `resolve_dns=True`；离线单元测试注入 `MockTransport` 时默认 `False` 不触发外网 DNS 查询，完美兼顾线上真安全与全离线单测零侵入！），并在 `_build_redirect_request` 与 `get_with_retry` 中读取 `getattr(client, "resolve_dns", False)` 传给 `validate_safe_url`。
  2. 在 `filter.py:_matches_seen` 中同时比对 `token_jaccard >= dedupe_cfg.token_jaccard`（使跨日去重与同日并查集标准一致）；对于 `seen.json` 中的 `event_cluster`，可在 `rank.py` 打分得出今日 `event_cluster` 后再做一次与近 7 日 `seen_clusters` 的二次过滤，形成真正的 **L1（URL/标题跨日）+ L2（同日预聚类）+ L3（打分后跨桶 & 跨日 `event_cluster` 拦截）** 闭环！

---

## 3. Part II · 配置与代码去膨胀方案（克制瘦身，不造新抽象）

### 3.1 配置与 Schema 逐项处置表

| 配置 / 字段路径 | 动作 | 具体做法与工程理由 |
|---|---|---|
| `sources.yaml -> *.weight` | **接通消费** | 注入 `Candidate.source_weight`，参与阈值后 `ScoredItem.ranking_score` 排序（已拍板 2-A） |
| `runtime.logging.level` | **接通消费** | `setup_logging(level=..., verbose=...)` 支持读取配置日志级别（`-v` 覆写为 `DEBUG`） |
| `processing.select.per_source_max_{weekday,weekend}` | **新增有效配置** | 默认 `3` / `2`，直接驱动 `select_items` 单源防霸榜（一进仓库即有生产+消费闭环） |
| `collection.signals.{lobsters_top_n, techmeme_top_n, per_source_max_candidates}` | **删除** | RSS 源统一由 `sources.yaml` 的 `max_candidates` 控制，消除误导性的双轨死开关 |
| `collection.fetch.total_timeout_seconds` | **删除** | 已有单源 15s 超时与 Actions Job 超时兜底，删除未消费死字段 |
| `digest.deliver.{repo_slug, pushplus.mode}` | **删除** | 全仓 0 消费 |
| `sources.yaml -> techmeme.role` & `SourceConfig.role` | **删除** | 全仓 0 消费 |
| `processing.llm.{critic_enabled, critic_model, temperature_critic}` + `prompts/critic.md` | **暂退回蓝图** | 当前 `critic.py` 未实现，留在 `main` 违反红线 #3；待后续 Critic 切片施工时随消费代码原子回归（保留 `IssueGenerated.critic_fixes=0` 默认值不动，确保历史事件 100% 兼容） |
| `profiles/*/profile.json` 中的 `enrichment_blocks`、`sampling`、`default_topic_dedup`、`enrichment_prompt` + `profiles/*/enrichment.md` + `settings.yaml -> processing.profiles.*.topic_dedup` | **提炼精华后瘦身** | 将 3 份 `enrichment.md` 中的**分板块事实核查要求 + AI Slop 禁词表 + 正反例**直接融合进 `src/aimorning/prompts/write.md` 立刻生效！`profiles/<id>/` 收敛为纯粹服务 Pass 0 分桶路由的 `profile.json`（`id`/`section`/`display_name`/`default_weights`/`analysis_prompt`）+ `analysis.md`，零空转字段 |
| `config_schema.py` 中的 `collect_env_refs` / `restore_env_refs` | **暂退回蓝图** | 75 行无调用方的预埋写配置代码，待未来 `ops.py` 受控写配置切片落地时再引入 |

### 3.2 过胖模块职责拆分方案（纯平铺模块，严禁套娃抽象）

1. **拆分 `src/aimorning/llm.py`（825 行 → ~310 行 + 独立 `probe_llm.py` ~210 行）**：
   - `llm.py` 仅保留主流水线核心职责：凭据/模型优先级解析、Prompt 加载与请求体构造（`load_prompt`、`build_score_user_prompt`、`build_write_user_prompt`，删掉无用私有别名 `_build_*`）、严格 JSON 提取与打分/写作边界校验解析器（`extract_json_object`、`parse_strict_score`、`parse_score_response`、`parse_write_response`）；
   - 新建 `src/aimorning/probe_llm.py` 承接手动探针 `run_llm_probe` 与 Markdown 报告渲染，**顺手删除 ADR-0003 早已否决淘汰的 `_run_write_by_section` 及 CLI `--no-compare-write` 参数**（探针 B 直接对齐主流水线的分桶打分 + `single` 写作，让探针真正测到线上真实代码路径，而不是测一套早已弃用的旧路径！）。
2. **共享文本相似度纯函数归位 `src/aimorning/normalize.py`**：
   - 将 `filter.py` 中的 `title_similarity` 与 `token_jaccard` 提为 `normalize.py` 公开纯函数，供 `filter.py`（L1/L2 去重）与 `rank.py`（L3 跨桶事件簇归并）共享，消灭复制粘贴。
3. **提纯 `src/aimorning/pipeline.py`（613 行 → ~360 行）**：
   - 将 310 行的 `_run_generate_stage` 按数据流阶段拆成 4 个输入输出明确的同模块纯/薄辅助函数：
     - `_collect_sources(...) -> tuple[list[SourceProbeResult], list[SourceChecked]]`
     - `_score_select_and_enrich(...) -> tuple[list[ScoredItem], dict[str, Any]]`
     - `_evaluate_issue_health(...) -> HealthSummary`
     - `_persist_issue_artifacts(...) -> int`
   - `_run_generate_stage` 本身缩短至 ~50 行，一眼看清完整业务脉络，且不引入任何多余的 Class / Manager / Factory 包装。

---

## 4. Part III · 文档防漂移与蓝图重排方案

1. **历史文档封存标头（不删历史资产，防 AI 误抄）**：
   - 在 [docs/v1-spec.md](v1-spec.md)、[decisions/2026-12-22-v1技术选型.md](../decisions/2026-12-22-v1技术选型.md)、[decisions/2026-12-23-v1.1二轮对齐.md](../decisions/2026-12-23-v1.1二轮对齐.md) 顶部第一行插入统一的 `> [!WARNING]` 归档提示框，明确指出：**「本文档为 v1.0/v1.1 历史设计档案；配置结构已升级至 v2 四段式 Schema（`config_schema.py`），状态管理已升级为强类型 Event Sourcing（`event_store.py`），模板已解耦为 `email.html.j2` + `templates/site/`。后续开发严禁照抄本文档中的旧配置键与文件路径。」** 同时清除 `ADR-0002` 中指向已删除文件 `docs/review-prep.md` 的死链。
   - 更新 [AGENTS.md](../AGENTS.md) 顶部索引：将现行权威规格指向 `README.md`、`config_schema.py`、`ADR-0003`、`ADR-0004` 与修订后的 `docs/v2-iteration-plan.md`，把 v1 文档明确归入「历史基线参考」。
2. **刷新现行门面文档**：
   - 更新 [README.md](../README.md)：同步 `v1.0.0-mvp` 已上线两期真实早报 + `V2-S1~S4` 已合入的真实进度、准确的目录模块表、`.venv` 下的本地验证命令（`pytest -q` + `aimorning validate-config`）及声明式多 Provider `headers` 说明；
   - 更新 [docs/sources-v1.md](sources-v1.md)：将首批 8 源状态更新为“已启用”，补齐 `sources.yaml` 全部 19 源（8 启用 + 8 第二批核心待探针 + 3 备选）的对照说明。
3. **重排 [docs/v2-iteration-plan.md](v2-iteration-plan.md)（兼顾实证稳健与用户笔记评注愿景）**：
   - 如实标记 `V2-S1 ~ V2-S4` 已完成；
   - 将下一步主线明确重排为：
     1. **`V2-G1` 真 Bug 止血与选品提质**（本指南 Round 1）
     2. **`V2-G2` 死配置清退与过胖模块瘦身**（本指南 Round 2 & Round 3）
     3. **`V2-S0（补课）` 第二批 8 源云端探针 + Golden Eval Set + 16 源样刊验收 + 开启每日定时**
     4. **`V2-S6` 零 Token JSON 历史检索（待归档积累后启用）+ 轻量只纠偏 Critic（按真实漏网坏样本按需开启）**（保留用户评注设计，规定生产+消费同切片落地，且不动前端版面）
     5. **`V2-S7` `aimorning.ops` 薄控制面 + `V2-S8` 本机 `stdio` MCP Server & DSH / CC GUI 交互插件**（完整保留用户评注的“一核多壳 AI-Native 情报工作台”目标，作为 16 源日常出刊完全稳定后的 v2.1 独立演进阶段）。
4. **双端 `WORKLOG` 对齐与减重**：
   - 对齐仓库 `WORKLOG.md` 与 Obsidian `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`，修正“Public 仓被误记为 Private 仓”的笔误；若总条数超过公共底座规定的 20 条上限，按规矩把最早期 M0 前条目剪切归档至 `D:\agent-data\Obsidian\agents\worklog\2026-12-aimorning.md`（只追加不改写历史正文）。

---

## 5. Part IV · 多轮重构路线图与未来二阶演进可能性

### 为什么必须分轮推进（严禁大爆炸重构）

如果把「修 7 个业务逻辑 Bug + 删十几个 Schema 字段 + 拆 800 行 `llm.py` + 改 6 篇文档」塞进同一个分支一次性改动 30+ 个文件：
1. 既有 12 个测试文件里的 YAML/Profile 夹具与业务断言会同时报错，难以区分是“删字段引起的夹具更新”还是“改算法引入的真回归”；
2. 一旦云端干跑发现选品分数分布变化，无法快速定位与单步回滚。

### 推荐的 4 轮渐进式推进批次（每轮独立过全量门禁、独立交 CI 会话合入）

| 轮次 | 建议分支名 | 核心交付范围 | 风险等级与回滚方式 | 本地交付门槛 |
|---|---|---|---|---|
| **Round 1**<br>真 Bug 止血与提质 | `fix/v2-pipeline-quality-bugs` | 修复 **B1–B7** 全部 7 个真 Bug + 激活 `source.weight` + 单源 `3/2` 防霸榜上限；先落坏样本/失败单测（HF 跨周末 arXiv 旧时间戳、GitHub 404/短壳 README、HN 失败空壳外链替补、跨桶同事件去重、日/周榜交替、实时健康投影、PushPlus 均衡 Top 10、SSRF 生产 DNS 校验）再修代码 | **中**（改变选品与健康判定行为）；独立分支随时可 `git revert` | 新增回归单测全绿 + 原有 66 项单测全绿 + `validate-config` + `compileall` |
| **Round 2**<br>配置与 Profile 去膨胀 | `chore/v2-debloat-config-profiles` | 执行 **C1–C5**：合并 `enrichment.md` 精华（含 AI Slop 禁词表）至 `prompts/write.md`，清退 `settings.yaml`/`sources.yaml`/`profiles/` 未消费字段与 `restore_env_refs` 预埋函数，接通 `runtime.logging.level`，同步更新测试配置夹具 | **低**（纯删减未消费死分支，Pydantic `extra="forbid"` 自动兜底零遗漏） | `validate-config` 全绿 + 全量 `pytest -q` 全绿 + YAML/密钥扫描全绿 |
| **Round 3**<br>过胖模块职责拆分 | `chore/v2-slim-llm-and-pipeline` | 执行 **C6**：将探针 B 拆至 `probe_llm.py`（移除已废弃 `by_section` 对比并让探针走真实分桶打分链路），提取 `normalize.py` 共享相似度原语，将 `pipeline.py:_run_generate_stage` 拆分为 4 个清晰内部阶段函数 | **极低**（纯结构重整，外部行为与测试断言 100% 不变） | 全量 `pytest -q` + `test_architecture_guard.py` + `compileall` 零警告 |
| **Round 4**<br>文档拉平与实证交接 | `chore/v2-docs-and-baseline-prep` | 执行 **D1–D4**：v1 历史文档加封条去死链、刷新 `README.md` / `sources-v1.md` / `AGENTS.md`、重排 `docs/v2-iteration-plan.md`（保留用户评注目标）、对齐双端 `WORKLOG`，产出交由 CI 会话执行的 **`V2-S0` 云端 4 步实证操作单** | **零代码风险**（纯文档与运维清单） | 全量 `pytest -q` + `ci.yml` 秘密扫描与 YAML 校验全绿 |

> **合并弹性**：若主开发会话执行顺畅，**Round 2 与 Round 3** 可在同一特性分支 `chore/v2-debloat-and-slim` 内分两小步完成后一并交 CI 会话合入，将总合入轮次压缩至 **3 批**。

### 未来多轮演进与二阶重构可能性（条件触发，当前绝不提前过度设计）

1. **二阶可能性 A（当信源适配器扩展至 6+ 种，如接入 T5 GitHub 创作者周刊时）**：
   - **现状痛点**：目前 `adapters.py`（595 行裸函数）与 `registries.py`（515 行 Protocol 包装类）存在“双层透传”——`AdapterContext` 挂了 13 个特定适配器专属参数（如 `hn_min_points`、`hf_daily_top_n`），每加一种源都要改 `AdapterContext`。
   - **未来优雅演进**：当且仅当接入新适配器类型时，将每个 Adapter 实现内聚为直接消费 `(client, SourceConfig, CollectionConfig, now)` 的独立小模块（`adapters/rss.py`、`adapters/hn.py`、`adapters/github.py`），彻底消灭中间传话筒式的参数拆包。**当前仅 4 种稳定适配器，维持单文件不动更克制。**
2. **二阶可能性 B（当真实早报稳定积累 30+ 期 JSON 归档后，启动 `V2-S6` 历史脉络关联）**：
   - **优雅实现思路**：绝不引入向量库、SQLite 或第三方分词巨兽。用 `<100` 行纯函数扫描近 90 天 `archive/*/*.json` 中的 `DigestItem(title_original, title_zh, event_cluster, canonical_url, date)`，先匹配 `event_cluster` 词根与核心专有名词（模型名/仓库名/机构名大写与连字符 token），命中高置信前情才作为 `historical_refs` 喂给写作 Prompt，宁空勿滥。
3. **二阶可能性 C（当日常出刊完全免盯盘后，启动 `V2-S7/S8` 本机 `stdio` MCP 与 DSH/CC GUI 外壳）**：
   - **优雅实现思路**：不要把 `ops.py` 写成厚重的 OOP Service 层。只需定义一组入参/出参均为 `Pydantic StrictModel` 的纯应用函数映射表 `OPS_HANDLERS: dict[str, Callable[..., BaseModel]]`——天然自带 `model_json_schema()` 供 CLI `--describe` 与 `stdio` MCP `list_tools` 直接复用，一套 Schema 同时驱动 CLI、MCP 与前端插件，代码量可控制在 200 行以内。

---

## 6. Part V · 代码怎么写才既对又优雅（本项目专属代码品味准则）

后续接手重构与开发的会话，必须把以下 **8 条代码品味准则** 当作硬性准绳：

1. **用「结构化领域状态」代替「脆弱的字符串猜测」**
   - ❌ 坏味道：`if (not probe.ok) and (probe.error == "empty readme"):`（底层抛 HTTP 404 或改一句报错文案，上层替换逻辑立刻静默失效）。
   - ✅ 优雅写法：在边界层就把结果收敛为明确的布尔能力或枚举（例如 `ExtractResult` 提供领域属性或纯函数 `has_usable_writing_evidence(candidate, result)`），业务逻辑只对领域语义编程，绝不 grep 异常字符串。
2. **纯函数内核，薄 IO 外壳（Functional Core, Imperative Shell）**
   - 凡是涉及**时间窗切分、跨桶事件簇归并、两阶段配额水填充、实时健康告警推演、PushPlus 均衡抽样**的逻辑，一律写成**无 IO、无全局状态、显式接收 `now: datetime` / 配置片段**的纯函数。
   - 纯函数不仅极易阅读，还能在离线单测里用 5 行数据构造极端边界，无需搭任何临时目录或 Mock HTTP。
3. **不污染数据的物理含义（分离“原始度量”与“策略排序”）**
   - `ScoredItem.final_score` 代表“这篇内容本身在 0–5 分制下的质量”，用于和 `min_final_score: 3.0` 比较；`source_weight` 代表“渠道偏好”。通过独立的 `ranking_score` 属性在过线候选之间做排序倾斜，而不是把权重硬乘进 `final_score` 导致配置阈值失真。
4. **单函数不超过一屏（~40–60 行），嵌套不超过 3 层，优先早返回（Guard Clauses）**
   - 看到 `for -> if -> while -> for -> if` 五层缩进（如当前 `enrich.py:86-124` 的候补替换循环），立刻把“尝试从候补队列捞出第一条健康替补”提炼为 `_pop_healthy_replacement(reserve_queue, ...)` 独立小函数，主循环瞬间变成干净的 10 行线性逻辑。
5. **用不可变数据转换（`frozen=True` / `dataclasses.replace`）防止隐式状态篡改**
   - 事件与配置模型一律 `frozen=True`；流水线中间转换优先返回新对象或明确局部更新点，杜绝函数在深层调用里偷偷改掉入参列表顺序让调用方踩坑。
6. **配置即契约：单一真源，零裸 `dict.get` 静默回退**
   - 所有配置只经 `config_schema.py` 解析一次，下游函数只接收最小必需的强类型配置子对象（例如 `select_items` 只收 `SelectConfig` + `ShortfallConfig` 或 `AppConfig`，不传松散 `dict`），且每新增一个配置键必须在同一次提交中拥有真实消费代码与测试断言。
7. **生产安全默认开启，测试替身自动解耦**
   - 安全护栏（如 SSRF DNS 解析、Prompt `UNTRUSTED_INPUT_RULE`、路径 `is_relative_to`）在生产路径上必须 **Default-On（默认生效）**，绝不能做成默认关闭的摆设开关；通过检测注入的 `transport` / `resolver` 无感兼容离线单测。
8. **测试测“行为契约与真实坏样本”，不绑死“内部私有辅助函数名”**
   - 每一个线上踩到的真实坑（`12-27` Reddit/X 空壳摘要、`12-28` HF 论文旧 arXiv 时间戳假停更、GitHub 404 无 README 漏替、分桶不同 slug 跨源重复）都必须沉淀为有业务命名的回归测试，断言最终业务结果符合预期。

---

## 7. Part VI · 新开会话即拷即用提示词（着重强调代码质量）

### 7.1 主开发与重构会话提示词（直接复制发给新开会话）

````markdown
你是 `E:\project\AImorning` 项目的主开发与高质量重构工程师。前序独立审查会话已完成全仓体检，并将所有真 Bug 清单、拍板决策、重构方案与代码品味准则完整沉淀在 `docs/v2-refactor-and-quality-guide.md`。

### 第一步：必读上下文（动手前先完整读取）
1. `D:\agent-data\Obsidian\agents\AGENTS.md`（全机公共底座）
2. `AGENTS.md`（项目 5 条架构红线与 7 条分支开发规范）
3. `docs/v2-refactor-and-quality-guide.md`（**本轮施工的唯一权威任务单，已包含我拍板的全部决策**）
4. 本次待改模块对应的现有源码与 `tests/` 测试文件

### 施工范围与分轮节奏
严格按照 `docs/v2-refactor-and-quality-guide.md` §5 的渐进批次推进，**一次只执行一个批次（先从 Round 1：修复 B1–B7 全部 7 个真 Bug + 激活 `source.weight` + 单源 `3/2` 防霸榜开始）**，每完成一批、跑通本地全量门禁后向我汇报并输出 CI 会话交接回执，等我确认或由 CI 会话合入后再进下一批：
- **Round 1**：真 Bug 止血与选品提质（B1–B7 + 坏样本回归测试）
- **Round 2 & 3**：配置/Profile 去膨胀（C1–C5，合并 `enrichment.md` 禁词精华至 `prompts/write.md`，清退未消费死配置/预埋空转代码，接通 `logging.level`）+ 过胖模块职责拆分（C6：拆出 `probe_llm.py` 并清理已淘汰的 `by_section`，共享 `normalize.py` 相似度纯函数，提纯 `pipeline.py`）
- **Round 4**：文档防漂移拉平（D1–D4：v1 文档加归档封条去死链、刷新 `README.md`/`sources-v1.md`/`AGENTS.md`、按“保留我的评注远期目标但严禁跨切片预埋 + 先补 `V2-S0` 实证基线”重排 `docs/v2-iteration-plan.md`、对齐双端 `WORKLOG`）

### 代码质量与架构硬标准（最高优先级，绝不妥协）
1. **严格 TDD（Red → Green → Refactor）**：每个 Bug 修复和重构点必须先编写能精准复现问题的离线失败单测/坏样本 Fixture（确认红灯），再写最小优雅实现（绿灯），最后消除重复与坏味道。
2. **Functional Core, Imperative Shell（纯函数内核 + 薄 IO 外壳）**：
   - 时间窗判定、跨桶事件簇确定性归并、两阶段单源限流水填充选品、实时内存态健康投影、PushPlus 三板块均衡抽样、写作证据充足度判定，一律实现为**无副作用、无隐式全局状态、输入输出类型精确**的纯函数；
   - 单函数控制在 40–60 行以内，嵌套不超过 3 层，用早返回（Guard Clauses）和职责清晰的小辅助函数取代深层嵌套。
3. **拒绝脆弱字符串匹配与隐式语义污染**：
   - 严禁用 `error == "empty readme"` 这类脆弱文本比较控制核心回退业务流，用明确的结构化状态或领域判定函数替代；
   - 激活 `source.weight` 时保持 `ScoredItem.final_score`（0–5 质量分）与阈值比较语义纯净，通过独立的 `ranking_score` 做过线候选排序微调；
   - 安全护栏（如 `SafeHTTPClient` 的 SSRF DNS 解析校验）在生产环境默认开启（Default-On），仅在注入 `MockTransport` 时自动免联网兼容离线测试。
4. **严守 5 条架构红线**：
   - Event Sourcing 单向数据流（实时健康检查走内存纯函数投影，绝不绕过 `event_store.py` 提前写 `state/` 或 `events/`）；
   - 事件与历史归档 JSON 100% 向后兼容（忽略未知字段、可选字段保留默认值）；
   - 零死配置、零空转字段（生产端与消费端必须同切片闭环）；
   - Python `>=3.10` 与 Windows 路径/时区兼容（全文件 `from __future__ import annotations`，禁 3.11+ 独占语法）。
5. **严守协作硬边界**：
   - **严禁执行任何 Git 写操作**（不执行 `checkout`/`commit`/`push`/`merge`/`tag`，统一交由我的 CI 会话收口）；
   - **严禁改动 `templates/` 邮件与静态站前端视觉模板**；
   - 交付前必须使用 `.\.venv\Scripts\python.exe` 跑通全套本地门禁：`pytest -q`（含 `test_architecture_guard.py`）、`python -m aimorning validate-config`、`python -m compileall -q src tests` 以及 YAML/密钥扫描全绿。

现在请先读取上述必读文件，然后直接开始 **Round 1** 的 TDD 落地。
````

---

### 7.2 配套 CI / 版本控制与云端实证会话提示词（每轮验收合入及 `V2-S0` 补课时使用）

````markdown
你是 `E:\project\AImorning` 项目的专职 CI / 版本控制与云端实证调度会话。请先读取 `AGENTS.md`、`WORKLOG.md` 与 `docs/v2-refactor-and-quality-guide.md`。

你的职责边界：
1. **收口 Git 写操作与云端 CI 门禁**：当主开发会话完成某一轮修改（Round 1 / Round 2&3 / Round 4）后，先对齐最新 `origin/main`，切出对应短期分支（如 `fix/v2-pipeline-quality-bugs`），用 `.\.venv\Scripts\python.exe` 复核本地全量门禁（YAML + `secrets.` 检查、`validate-config`、`compileall`、`pytest -q`、扩展密钥扫描），推送远端并用官方 GitHub 插件 `gh.cmd` 盯云端 `AImorning CI` 全绿后 `--no-ff` 合入 `main` 并清理短期分支（开发分支严禁提交 `out/`、`site/` 或手动改 `events/`、`state/`）。
2. **在 Round 1–4 合入后执行 `V2-S0` 云端 4 步最小实证闭环**：
   - Step 1：触发 `daily.yml (dry_run=true)` 实证新架构与 `LLMRouter` 在真实 OpenCode Go 网关与 Actions 网络下端到端零退化；
   - Step 2：触发 `probe-sources.yml (batch=2, probe_enrich=2)` 实测第二批 8 个核心信源，若有反爬/坏样本交回开发会话先落 `tests/fixtures/`，达标源在 `feat/batch2-sources` 分支启用并回填 `verified_at`；
   - Step 3：从真实满载 `candidates-*.json` 脱敏沉淀 30–40 条 `tests/fixtures/eval_golden_candidates.json`，并跑 1 次满载 `daily.yml (dry_run=true)` 供我审阅样刊条数与一手/分析占比；
   - Step 4：经我确认样刊后，切 `chore/enable-daily-schedule` 开启 `daily.yml` 每日 `47 22 * * *`（06:47 CST）定时运行。
````
