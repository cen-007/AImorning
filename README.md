# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- **推送**：QQ 邮箱为主（预留 Resend 一键切换）；仅主邮件失败时用 PushPlus 补发「1 条免梯子自包含卡片（速览 3 条 + 三板块轮转均衡 Top 10 + Pages 链接）」
- **调度**：GitHub Actions，每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前送达
- **存档**：`archive/YYYY-MM/YYYY-MM-DD.{md,json}` + GitHub Pages（每次全量构建，不提交 `site/`，含 `feed.xml`）
- **自查**：文末 1 行实时健康条（内存态合入当日事件投影）+ 失败 PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源衰减体检
- **仓库**：`cen-007/AImorning`（Public）

## 当前状态（2027-01-01）

- **`v1.0.0-mvp` Live 跑通 + v2 核心引擎底座（`S1–S4`）与中盘提质瘦身（`Round 1–3`）全部合入 `main`**：
  - **真实出刊验证**：已完成 `2026-12-27`、`2026-12-28` 两期真实 Live 归档、GitHub Pages 部署与 QQ SMTP 投递闭环，强类型事件流重放与 `state/{seen,sent,health}.json` 100% 一致；
  - **v2 地基四切片（`V2-S1 ~ V2-S4`）**：
    1. `schema_version: 2` 四段式强类型配置（Pydantic v2 `extra="forbid"`）、零 Token `aimorning validate-config` 与 `zh-CN` 语言口径锁死；
    2. 声明式多 Provider `LLMRouter`（SDK `max_retries=0` 根治重试放大、`401/402/403` 零重试切备、`${RUN_SESSION_ID}` 会话头按需注入）、生产默认开启 DNS SSRF 防护的 `SafeHTTPClient`、全 Prompt 防注入规则与 Workflows 40 位 SHA 锁定；
    3. `SourceAdapter` / `ContentExtractor` Protocol 注册表与长文首/中/尾（50%/25%/25%）结构化采样；
    4. `profiles/{ai-news,tech-deep,github-repo}` 三套内置画像、省钱两级分桶批量打分（每轮 ≤4 次调用）与严格打分阈值契约；
  - **中盘真 Bug 止血与去膨胀重构（`V2-G1 / V2-G2`）**：
    - 修复线上暴露的 7 项真实问题（HF 跨周末 3 日回退与 `listed_at` 时间戳、GitHub 404/短壳 README 与 HN 空壳外链的全板块候补替换及最小写作证据底线、零 Token 跨桶事件簇确定性归并、GitHub 日/周榜交替编排 + `source.weight` 过线排序微调 + 非 GitHub 单源 `3/2` 两阶段防霸榜、实时内存健康投影与禁用源静默、PushPlus 三板块均衡 Top 10、跨日 `seen` 词元 Jaccard + `event_cluster` 拦截）；
    - 将三板块事实核查要求与 AI Slop 禁词表融合进 `prompts/write.md` 立即生效，清退全部未消费死配置与预埋死码，接通 `runtime.logging.level`，独立拆出 `probe_llm.py` 并提纯 `pipeline.py`（**77 项离线单测全绿**）。
- **下一步（`V2-S0` 云端实证补课）**：在 GitHub Actions 跑 1 次新架构 `daily.yml (dry_run=true)` 回归 → 运行 `probe-sources.yml (batch=2, probe_enrich=2)` 实测启用第二批 8 个 T1/T2 核心源 → 沉淀 Golden Eval Set 并验收 16 源满载样刊 → 开启 `daily.yml` 每日 `06:47 CST` 定时上线。

## 文档导航

| 文档 | 状态 / 用途 |
|---|---|
| [AGENTS.md](AGENTS.md) | **现行必读**：权威规格索引、5 条《架构红线》与 7 条《分支开发规范》 |
| [docs/v2-iteration-plan.md](docs/v2-iteration-plan.md) | **现行蓝图**：v2 演进路线图（含 `V2-S0` 云端实证步骤与用户评注远期演进切片） |
| [docs/v2-refactor-and-quality-guide.md](docs/v2-refactor-and-quality-guide.md) | **现行准则**：中盘体检报告、B1–B7/C1–C6 根因解法与 8 条代码品味准绳 |
| [docs/sources-v1.md](docs/sources-v1.md) | **现行信源**：`sources.yaml` 全部 19 源矩阵（首批 8 源已启用 + 第二批 8 核心源 + 3 备选）与实测记录 |
| [docs/research-notes.md](docs/research-notes.md) | 竞品底稿、实证调研要点与不可逾越红线 |
| [decisions/2026-12-26-v1.2收敛重构.md](decisions/2026-12-26-v1.2收敛重构.md) | **ADR-0003（生效）**：Phase 0 收敛重构、强类型 Event Sourcing 与三阶段 CI/CD |
| [decisions/2026-12-28-v2架构升级与Horizon借鉴.md](decisions/2026-12-28-v2架构升级与Horizon借鉴.md) | **ADR-0004（生效）**：一核多壳定位、v2 四段式配置、多 Provider 路由与渐进演进决策 |
| [docs/v1-spec.md](docs/v1-spec.md) | 历史档案：v1.0/v1.1 早期产品规格（配置键与路径已升级，勿直接照抄） |
| [decisions/2026-12-22-v1技术选型.md](decisions/2026-12-22-v1技术选型.md) | 历史档案（ADR-0001）：v1 早期技术选型记录 |
| [decisions/2026-12-23-v1.1二轮对齐.md](decisions/2026-12-23-v1.1二轮对齐.md) | 历史档案（ADR-0002）：v1.1 二轮调研痛点与否决方案记录 |
| [WORKLOG.md](WORKLOG.md) | 项目工作日志镜像（权威实体位于 Obsidian vault，上限 20 条，早期条目按月归档） |

## 仓库结构速览（v2）

```text
AImorning/
  pyproject.toml                  # 7 个显式运行时依赖（含 pydantic v2 / trafilatura）+ pytest，兼容 Python >=3.10
  .env.example / .gitignore / .gitattributes
  config/
    settings.yaml                 # schema_version: 2 四段式强类型配置（collection / processing / digest / runtime）
    sources.yaml                  # 19 个候选信源（batch 1 的 8 源已启用；batch 2 含 8 核心源 + 3 备选源）
  profiles/
    ai-news/  tech-deep/  github-repo/
      profile.json  analysis.md   # Pass 0 分桶路由专属评分权重、评分卡、正反例与防注入约束
  src/aimorning/
    __main__.py  cli.py           # run --stage / collect / probe-llm / rebuild-state / trace / validate-config
    config_schema.py              # Pydantic v2 extra="forbid" 四段式 Schema、${ENV_VAR} 展开与零 Token 校验器
    profiles.py                   # Processing Profiles 安全加载器（脱离 CWD 解析 + is_relative_to 防路径穿越）
    models.py                     # 业务数据契约（含 ranking_score）+ 4 个强类型不可变事件与兼容反序列化
    event_store.py  state.py      # Append-Only JSONL 事件存储 + 纯函数状态投影（含内存态实时健康投影）
    security.py  http.py          # 防注入常量、默认开启 DNS 校验的 SSRF 防护与跨源重定向敏感头剥离
    registries.py  sampling.py    # Adapter/Extractor Protocol 注册表 + 首/中/尾结构化长文采样与反爬检测
    adapters.py  collect.py       # rss / hn_algolia / hf_daily_papers(多日回退) / github_trending(日周交替)
    normalize.py  filter.py       # URL/标题归一、共享相似度纯函数、24h/48h 分池与跨日 seen / 并查集去重
    llm_router.py  llm.py         # 多 Provider 单层熔断路由器 + Prompt 构建与严格 JSON 边界解析器
    probe_llm.py                  # 探针 B：对齐主流水线分桶打分 + single 写作的零副作用实测模块
    rank.py                       # 省钱两级分桶打分、零 Token 跨桶事件簇归并、两阶段单源 3/2 水填充选品
    enrich.py  summarize.py       # 并发正文/README 补全（全板块候补替换 + 证据门槛）+ single 模式写作
    render.py  deliver.py         # Markdown/邮件 HTML/静态站渲染 + QQ SMTP/Resend/PushPlus 均衡卡片/心跳
    pipeline.py                   # 分阶段纯/薄编排（generate / render / deliver / full）与单向 ES 落盘
    envfile.py  logging_setup.py  # 零依赖 .env 解析 + runtime.logging.level 驱动与敏感凭据自动脱敏
    prompts/                      # score.md（混合桶评分） / write.md（含三板块事实要素与 AI Slop 禁词表）
  templates/
    email.html.j2                 # 保守邮件专用内联模板（<100KB，禁 <script>，与网页解耦）
    site/                         # 独立网页主题：base/post/index/feed.xml/style.css
  .github/workflows/
    ci.yml                        # Push/PR 全量门禁（YAML + validate-config + compileall + pytest + 密钥扫描）
    daily.yml                     # 三阶段发布（V2-S0 验收前暂挂 schedule，支持 dry-run Step Summary 直显）
    probe-sources.yml             # 手动信源探针 A（workflow_dispatch）
    probe-llm.yml                 # 手动 LLM 探针 B（workflow_dispatch）
  tests/
    fixtures/                     # 离线样本与真实坏样本（CF 拦截 / JS 禁用 / Tell HN / 截断 JSON / HF 旧 arXiv 时间戳）
    test_*.py                     # 14 个离线单测套件（77 项用例，覆盖架构守卫、安全护栏、配置、路由与全链路回归）
```

## 多 Provider LLM 配置与端点切换

`config/settings.yaml` 通过 `processing.llm.providers` 声明有序主备网关列表（默认首位为 OpenCode Go `https://opencode.ai/zen/go/v1` + `deepseek-v4.1-flash`，通过声明式 `headers: {"x-opencode-session": "${RUN_SESSION_ID}"}` 按单次运行注入稳定会话头，无任何域名硬编码；SDK 层锁死 `max_retries=0` 防止重试放大）。

如需临时覆盖首位网关或回切 DeepSeek 官方直连，可在 `.env` 或 GitHub Secrets/Variables 中设置：

- `LLM_API_KEY`（首位默认读取，缺失时自动回退 `fallback_api_key_envs: [DEEPSEEK_API_KEY]`）
- `LLM_BASE_URL`（例如 `https://api.deepseek.com`）
- `LLM_MODEL`（例如 `deepseek-chat`）

亦可在 `settings.yaml` 的 `providers` 列表中追加第二个备用 Provider，主网关连续失败或遇到 `401/402/403` 时将在当次运行内自动熔断切备。

## 本地开发与全量门禁验证（离线零 Token）

项目推荐使用工作区 `.venv` 虚拟环境运行全部门禁（与 GitHub Actions `ci.yml` 100% 对齐）：

```powershell
# 1. 安装开发依赖（首次）
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. 零网络、零 Token 强校验 settings.yaml + sources.yaml + profiles/
.\.venv\Scripts\python.exe -m aimorning validate-config

# 3. 字节码编译检查与全量离线测试（含 AST 单向写入守卫与 Golden 模板门禁）
.\.venv\Scripts\python.exe -m compileall -q src tests
.\.venv\Scripts\python.exe -m pytest -q

# 4. 查看 CLI 全量子命令
.\.venv\Scripts\python.exe -m aimorning --help
```

## 核心产品规格速览

- **配额与防霸榜**：工作日 16–20 条（AI 6–8、科技创新 5–7、GitHub 5），周末每板块 3–5 条且总量 ≤10 条；非 GitHub 单一信源每期上限工作日 `3` 条、周末 `2` 条（仅当遍历所有其他合格源仍不足板块 `min` 时两阶段保底回填）
- **信源分层与权重**：`T1` 官方一手 > `T2` 深度分析/科技媒体/焦点雷达 > `T3` 社区信号（HN/Lobsters/HF/GitHub） > `T4` 中文补漏（≤2 条/天）；`sources.yaml` 的 `weight` 驱动过线候选 `ranking_score` 排序微调，不篡改 0–5 原始质量分阈值
- **四道去重防线**：L1 跨日 `seen.json`（URL + 标题相似度 + 词元 `token_jaccard`）→ L2 同日预聚类并查集 → L3 分桶打分后零 Token 跨桶事件簇 & 实体锚点（GitHub `owner/repo` / arXiv ID）归并 + 近 7 日 `seen_clusters` 拦截
- **零幻觉与反 AI Slop**：入围项经首/中/尾结构化采样补全真实正文/README，无实质证据的失败外链或 `<120` 字空壳仓库自动由三板块候补池替换；`prompts/write.md` 强制执行分板块事实要素与 AI Slop 禁词表
