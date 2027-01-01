# AImorning v2 迭代开发、实证补课与渐进演进蓝图

- **初版日期**：2026-12-28；**中盘修订日期**：2027-01-01
- **架构依据**：[ADR-0004 · v2 架构升级与 Horizon 借鉴](../decisions/2026-12-28-v2架构升级与Horizon借鉴.md)、[v2 中盘体检与重构指南](v2-refactor-and-quality-guide.md)
- **适用对象**：**主推进开发会话**（编码 + 离线 TDD 测试）与 **CI / 版本控制与云端实证会话**（切分支 / 跑门禁 / 云端探针 / 合入 / 打 Tag）
- **硬性治理基线**：
  1. **保留用户笔记评注远期愿景**：一核多壳 `aimorning.ops` 控制面、本机 `stdio` MCP Server 与 DSH / CC GUI 交互插件、本地零 Token JSON 历史脉络检索、轻量只纠偏不润色的 Critic 完整保留在路线图中；
  2. **实证优先重排时序**：在完成地基四切片（`S1–S4`）与中盘止血瘦身（`G1–G2`）后，**必须先补齐 `V2-S0`（第二批 8 源云端探针 + Golden Eval Set + 16 源样刊达标 + 开启每日定时）**，待日常 16 源出刊稳定后再按需逐一推进 `S6 → S7 → S8`；
  3. **严禁跨切片预埋（红线 #3）**：任何模型字段、配置开关与 Prompt 文件必须在同一个垂直切片内**同时接通生产端与消费端**，严禁提前埋入无消费逻辑的空转开关，且日常后端迭代不动 `templates/` 前端视觉版面。

---

## 1. 迭代全景与当前真实进度（截至 `main @ 5aeb6c3`）

```mermaid
flowchart TD
    S1["✅ V2-S1 四段式配置 Schema\nvalidate-config + zh-CN 锁死 (689e266)"]
    S2["✅ V2-S2 多 Provider LLMRouter\n单层熔断 + 安全护栏 + SHA Pin (2768bbe)"]
    S3["✅ V2-S3 适配器/抽取器注册表\nProtocol 解耦 + 首中尾采样 (b03159d)"]
    S4["✅ V2-S4 Processing Profiles\n3 套画像 + 分桶路由 + 严格打分 (00d3ea3)"]
    G1["✅ V2-G1 真 Bug 止血与选品提质\nB1-B7 修复 + weight 排序 + 单源 3/2 上限 (57694ca)"]
    G2["✅ V2-G2 去膨胀与模块瘦身\n禁词入 write.md + 死配置清零 + 拆 probe_llm (5aeb6c3)"]
    S0["🎯 V2-S0（当前最高优先级 · 云端补课）\n新架构干跑 + batch=2 8 源探针 + Golden Eval Set + 定时上线"]
    S6["⏳ V2-S6（归档积累 30+ 期后按需启动）\n本地零 Token JSON 历史检索 + 只纠偏 Critic（生产消费同切片）"]
    S7["⏳ V2-S7 薄函数式 Ops 控制面\naimorning.ops (Pydantic StrictModel 映射) → v2.0.0"]
    S8["⏳ V2-S8 AI-Native 交互外壳 (v2.1)\n本机 stdio MCP Server + DSH / CC GUI 插件"]

    S1 --> S2 --> S4
    S1 --> S3 --> S4
    S4 --> G1 --> G2 --> S0
    S0 --> S6 --> S7 --> S8
```

### 已完成切片台账

| 阶段编号 | 状态 | 合入提交 | 核心交付成果与门禁水位 |
|---|---|---|---|
| **V2-S1** | ✅ 已完成 | `689e266` | `config_schema.py`（Pydantic v2 `extra="forbid"` 四段式 `schema_version: 2`）、`${ENV_VAR}` 展开、`zh-CN` 锁死、`validate-config` 接入 CI（44 passed） |
| **V2-S2** | ✅ 已完成 | `2768bbe` | `llm_router.py` 多 Provider 单层熔断（SDK `max_retries=0`）、`security.py` 防注入/SSRF/跨源剥离敏感头、全 Workflow 40 位 SHA 锁定（50 passed） |
| **V2-S3** | ✅ 已完成 | `b03159d` | `registries.py` Protocol 注册表消除硬编码分发、`sampling.py` 首 50%/中 25%/尾 25% 长文采样与反爬拦截（56 passed） |
| **V2-S4** | ✅ 已完成 | `00d3ea3` | `profiles/{ai-news,tech-deep,github-repo}` 评分画像、省钱两级分桶路由（≤4 次调用/轮）、`parse_strict_score` 严格打分契约（66 passed） |
| **V2-G1** | ✅ 已完成 | `57694ca` | 修复 B1–B7（HF 3 日回退与 `listed_at`、三板块候补替换与写作证据底线、**零 Token 跨桶事件簇 & 实体锚点归并**、GitHub 日周交替、`source.weight` 排序、**非 GitHub 单源 `3/2` 两阶段水填充**、实时健康投影、PushPlus 均衡 Top 10、默认开启 SSRF DNS 校验与跨日 `seen` 强化；提前以确定性纯函数覆盖原 `V2-S5` 核心防重与防霸榜目标，73 passed） |
| **V2-G2** | ✅ 已完成 | `5aeb6c3` | 将三板块事实核查要求与 AI Slop 禁词表融合进 `prompts/write.md` 立即生效；清退 11 项死配置、4 个未消费提示词文件与预埋函数；接通 `runtime.logging.level`；独立拆出 `probe_llm.py` 并提纯 `pipeline.py`（77 passed） |

---

## 2. 全局 TDD 与代码品味铁律（后续切片强制执行）

每个切片内部必须走完 **Red → Green → Refactor → Verify** 完整闭环，并遵守 [v2-refactor-and-quality-guide.md §6](v2-refactor-and-quality-guide.md) 8 条代码品味准则：
1. **Red（先写失败单测 / 坏样本 Fixture）**：真实线上或云端探针遇到的坏样本先脱敏落入 `tests/fixtures/`，在未修代码上确认预期红灯；
2. **Green（纯函数内核 + 薄 IO 外壳）**：核心判定、检索、配额与转换逻辑写成无副作用纯函数，单函数控制在 40–60 行以内、嵌套 ≤3 层，绝不引入厚重 OOP 套娃抽象；
3. **原子闭环（红线 #3）**：新增任何配置项、模型字段或 Prompt，必须在同一分支内接通真实消费代码与行为单测；
4. **Verify（全量门禁复核）**：使用 `.\.venv\Scripts\python.exe` 跑通 `aimorning validate-config`、`compileall -q src tests`、`pytest -q`（含 `test_architecture_guard.py`）及 YAML/密钥扫描全绿后，交 CI 会话收口 Git 写操作。

---

## 3. 待执行主线切片施工清单

### V2-S0（补课 · 当前最高优先级）· 云端 4 步实证闭环、第二批 8 源启用与定时上线

- **执行角色**：**CI / 版本控制与云端实证会话**（若步骤 2 抓出新反爬坏样本，交回主开发会话先落 `tests/fixtures/` 修复后再启用）
- **建议分支**：`feat/batch2-sources`（步骤 2–3）、`chore/enable-daily-schedule`（步骤 4）
- **目标**：消除 `S1–S4` 与 `Round 1–3` 合入后的云端实证断层，将核心启用信源从 8 源扩展至 ~16 源，提升一手/深度分析（`T1+T2`）占比至 ≥60%，锁定离线评测基准并开启每日自动出刊。
- **云端 4 步最小实证操作单**：
  1. **Step 1 · 新架构云端干跑基线验证**：
     - 手动触发 `.github/workflows/daily.yml`（`dry_run=true`），实证 `LLMRouter`、分桶打分、跨桶归并、单源 `3/2` 上限、全板块 Enrich 候补与实时健康条在真实 OpenCode Go 网关与 GitHub Actions 网络下端到端零退化；检查 Step Summary 样刊与 `out/run-*.json` 统计。
  2. **Step 2 · 第二批 8 个核心信源云端探针（`batch=2`）**：
     - 手动触发 `.github/workflows/probe-sources.yml`（`batch=2, probe_enrich=2`），逐一核验 `google_research`、`nature_news`、`simon_willison`、`the_verge`、`ieee_spectrum`、`quanta_magazine`、`techmeme`、`lobsters` 在 Azure 云 IP 下的 HTTP 状态、耗时、候选数与 `trafilatura` 正文有效字数；
     - 若发现反爬假成功页、畸形 Atom/RSS 或付费墙截断：先脱敏保存至 `tests/fixtures/` 补回归测试；
     - 达标信源在短期分支 `feat/batch2-sources` 中将 `config/sources.yaml` 的 `enabled` 置为 `true`、回填 `verified_at`，并将实测数据同步写入 `docs/sources-v1.md` §3.2。
  3. **Step 3 · 沉淀 Golden Eval Set 与 16 源满载样刊审阅**：
     - 从真实满载探针产物 `candidates-*.json` 中脱敏抽取 **30–40 条代表性真实候选**（涵盖 T1 官方发布、跨源同事件报道、消费导购噪音、GitHub 项目与硬科技论文），落盘为 `tests/fixtures/eval_golden_candidates.json`；
     - 合入 `feat/batch2-sources` 后触发 1 次满载 `daily.yml (dry_run=true)`，交用户审阅样刊条数（工作日 16–20 条）、`hacker_news` 占比（≤3 条）、一手/分析占比与反 AI Slop 文风。
  4. **Step 4 · 开启每日 `06:47 CST` 定时试运行**：
     - 经用户确认样刊体感达标后，切短期分支 `chore/enable-daily-schedule` 取消 `.github/workflows/daily.yml` 中 `schedule: cron: '47 22 * * *'` 的注释，合入 `main` 进入连续 14 天免盯盘试运行。
- **DoD（完成定义）**：第二批达标源稳定启用；`eval_golden_candidates.json` 落盘；16 源样刊经用户确认；每日 06:47 CST 定时稳定送达且 `main` 自动归档无冲突。

---

### V2-S6 · 本地零 Token JSON 历史脉络检索 + 按需轻量只纠偏 Critic

- **目标分支**：`feat/v2-history-context` / `feat/v2-lightweight-critic`（可拆为两个独立原子小切片，绝不捆绑预埋）
- **启动条件**：
  - **历史脉络检索**：待 `archive/YYYY-MM/*.json` 稳定积累 **30+ 期真实早报**后启动（无历史积累前上线只会空转）；
  - **轻量纠偏 Critic**：仅在 14 天试运行期间确实观察到 Pass 1 仍有漏网幻觉数字、跨条隐性重复或板块错放坏样本时按需启动。
- **克制设计契约**：
  - **零数据库纯函数历史检索（`src/aimorning/history.py`，`<100` 行）**：
    - 只读扫描近 90 天 `archive/*/*.json` 中的 `DigestItem(title_original, title_zh, event_cluster, canonical_url, date)`（绝不引入向量库、SQLite 或重型分词依赖）；
    - 基于 `event_cluster` 核心词根与高区分度专有名词（模型名/仓库名/机构名 token）做高置信匹配，每条至多召回 2 条前情注入写作上下文，并校验输出不出现伪造历史链接，宁空勿滥；
  - **只纠偏不润色的 Pass 2 Critic（`src/aimorning/critic.py`）**：
    - **同切片原子引入**：配置项（`critic_enabled` / `critic_model`）、`prompts/critic.md`（含 `UNTRUSTED_INPUT_RULE`）与 `critic.py` 消费逻辑必须在同一切片一次闭环；
    - 严禁改写文风（防二次 AI Slop），仅输出结构化纠偏指令（`drop_ids`、`fix_items`、`reclassify`），超时或异常零阻断回退 Pass 1，并将真实修正数回填 `IssueGenerated.critic_fixes`；
  - **不动前端模板底线**：历史前情自然融入条目叙述或既定数据契约，不破坏现有 `templates/email.html.j2` 与 `templates/site/` 版面，确保所有 v1/v2 历史归档渲染 100% 兼容。

---

### V2-S7 · 薄函数式 Ops 控制面（`aimorning.ops`）与 `v2.0.0` 里程碑封版

- **目标分支**：`feat/v2-ops-facade`
- **前置依赖**：`V2-S0` 16 源日常出刊完全稳定（及按需完成的 `V2-S6`）
- **克制设计契约（拒绝厚重 OOP Service 层）**：
  - 新建 `src/aimorning/ops.py`（控制在 ~200 行以内）：定义一组入参/出参均为 `Pydantic _StrictModel` 的纯应用函数映射表 `OPS_HANDLERS: dict[str, Callable[..., BaseModel]]`；
  - 天然复用 Pydantic `model_json_schema()` 同时驱动 CLI `--describe`、`--json` 输出与下游 MCP `list_tools`，无需手写两套协议描述：
    - **只读能力**：`validate_config`、`list_profiles`、`list_sources`、`inspect_health`、`query_archive`、`trace_events`、`run_stage`（支持 `dry_run=True`）；
    - **受控写配置能力**（当且仅当在此切片落地写配置时，同切片引入 `collect_env_refs` / `restore_env_refs` 防止展开后的明文密钥落盘，并注册强类型审计事件 `ConfigChanged` 走 Event Sourcing 记录）：`set_source_enabled`、`update_profile_override`；
  - 全仓复核零死代码、测试全绿、文档零漂移后，由 CI 会话在干净 `main` 上打 `v2.0.0` 里程碑 Tag。

---

### V2-S8 · AI-Native 交互外壳：本机 `stdio` MCP Server + DSH / CC GUI 插件（v2.1 演进）

- **目标分支**：`feat/v2.1-agent-shell`（独立演进阶段，在 `v2.0.0` 封版后启动）
- **前置依赖**：`V2-S7`（`aimorning.ops` Schema 契约冻结）
- **核心目标**（完整兑现 ADR-0004 用户笔记评注的“一核多壳个人情报工作台”愿景，安全取代早期否决的静态 `admin.html`）：
  1. **本机 `stdio` MCP Server（`aimorning-mcp`）**：极薄包装 `aimorning.ops` 的 `OPS_HANDLERS`，**严禁监听 HTTP / `0.0.0.0` 端口**，仅允许本机可信 Agent 客户端通过 `stdio` 调用；
  2. **DSH / CC GUI 交互插件与 Agent Skill**：
     - **读视图**：在桌面端或对话中按日期、板块、关键词、事件簇检索早报归档与信源健康度，即时渲染交互卡片；
     - **写调控**：通过自然语言或设置面板启停信源、微调 Profile 权重与阈值，修改前展示 Diff，落盘强制经 `aimorning.ops` 强 Schema 校验 + `${ENV_VAR}` 占位符保护 + Event Sourcing 审计。
- **安全红线**：API Key / SMTP 授权码 / PushPlus Token 永不进入插件前端与仓库文件；所有文件读写严格限制在仓库允许子目录内（`Path.resolve().is_relative_to(...)`）。
