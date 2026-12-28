# AImorning v2 迭代开发与 TDD 切片蓝图

- 创建日期：2026-12-28
- 架构依据：[ADR-0004 · v2 架构升级与 Horizon 借鉴](../decisions/2026-12-28-v2架构升级与Horizon借鉴.md)
- 适用对象：**主推进开发会话**（编码 + 离线 TDD 测试）与 **CI / 版本控制会话**（切分支 / 跑门禁 / 合入 / 打 Tag）
- 硬性约束：全程遵守 [AGENTS.md](../AGENTS.md) 5 条架构红线与 7 条分支开发规范（**主推进会话严禁在共享工作区执行 `git checkout`/`commit`/`push`**）。

---

## 1. 迭代全景与切片依赖图

v2 采用**「基线锁定（S0）→ 核心引擎 7 个垂直切片（S1–S7）→ 交互外壳（S8）」**的敏捷节奏，每个切片独立过 CI、独立可合入、独立可回滚，杜绝大爆炸重构。

```mermaid
flowchart TD
    S0["V2-S0 基线锁定\nbatch=2 实测 + 定时上线 + Golden Eval Set"]
    S1["V2-S1 四段式配置 Schema\nvalidate-config + locale 锁死"]
    S2["V2-S2 多 Provider LLMRouter\n单层熔断防放大 + 安全护栏 + CI Pin SHA"]
    S3["V2-S3 适配器/抽取器注册表\nProtocol 解耦 + 长文首中尾采样"]
    S4["V2-S4 Processing Profiles\n3 套画像 + 省钱两级路由 + 严格打分"]
    S5["V2-S5 三层全局去重与四重配额\n跨板块归并 + 辅源合并 + 防垄断"]
    S6["V2-S6 结构化富化与历史检索\n零 Token BM25 + Critic 纠偏 + 模板兼容"]
    S7["V2-S7 工程收口与 Ops 控制面\npipeline 瘦身 + ops.py + 文档刷新 → v2.0.0"]
    S8["V2-S8 AI-Native 交互外壳 (v2.1)\n本机 stdio MCP + DSH/CC GUI 插件"]

    S0 --> S1
    S1 --> S2
    S1 --> S3
    S2 --> S4
    S3 --> S4
    S4 --> S5
    S5 --> S6
    S6 --> S7
    S7 --> S8
```

> **并行提示**：`V2-S2` 与 `V2-S3` 在 `V2-S1` 合入后互无强耦合；若由 CI 调度会话分配 `git worktree`，两者可并行推进。其余切片按图串行递进。

---

## 2. 全局 TDD 与重构纪律（每切片强制执行）

每个切片内部必须走完完整 4 步闭环：
1. **Red（先写失败测试）**：针对本切片的新契约、边界条件、安全约束与坏样本 Fixture 先编写离线单测，确认 `pytest -q` 精准红灯；
2. **Green（最小可行实现）**：编写满足测试的最小模块代码，严禁提前写入未接入消费端的死字段/死配置（红线 #3）；
3. **Refactor（模块化与性能重构）**：提取纯函数、消除重复逻辑、核对 Python `>=3.10` 与 Windows 兼容（红线 #4）、确认单文件职责单一且可读性高；
4. **Verify（全量门禁复核）**：本地运行 `pytest -q`（含 `test_architecture_guard.py`）、`python -m compileall -q src tests`、`aimorning validate-config`（S1 起）全绿后，交付 CI 会话验货合入。

---

## 3. 分切片施工清单

### V2-S0 · 基线锁定与 Golden Eval Set 沉淀（v1.x 收尾前置）

- **目标分支**：沿用已规划分支 `feat/batch2-sources`、`chore/enable-daily-schedule`
- **目标**：在动手改 v2 地基前，先让 `v1.0.0-mvp` 在 16 源满载状态下稳定运行，并留存客观的离线评测基准。
- **核心任务**：
  1. 在 GitHub Actions 运行 `probe-sources.yml`（`batch=2, probe_enrich=2`），逐项核验第二批信源（`google_research`、`nature_news`、`simon_willison`、`the_verge`、`ieee_spectrum`、`quanta_magazine`、`techmeme`、`lobsters`）；
  2. 任何实测遇反爬/畸形 XML/付费墙的源，先脱敏落入 `tests/fixtures/` 形成回归测试，达标源才在 `config/sources.yaml` 置 `enabled: true` 并回填 `verified_at`；
  3. 从真实 16 源 `candidates-*.json` 中脱敏抽取 **30–50 条代表性样本**，固化为 `tests/fixtures/eval_golden_candidates.json`（含人工标注：期望板块、应归并的跨源重复簇、必须淘汰的导购/水文噪音、必进头条）；
  4. 开启 `daily.yml` 每日 `47 22 * * *`（06:47 CST）定时，进入稳定运行观察。
- **DoD（完成定义）**：`batch=2` 达标源稳定产出；Golden Eval Set 落盘；`main` 每日归档正常。

---

### V2-S1 · 四段式配置 Schema 强校验 + `validate-config` + 语言口径锁死

- **目标分支**：`feat/v2-config-schema`
- **前置依赖**：`V2-S0`（建议）或 `v1.0.0-mvp`
- **涉及文件**：
  - 新增：`src/aimorning/config_schema.py`、`tests/test_config_schema.py`
  - 修改：`pyproject.toml`（显式声明 `pydantic>=2.7,<3`，零额外安装开销，因 `openai` 已自带）、`config/settings.yaml`、`src/aimorning/{cli,collect,filter,rank,enrich,summarize,render,deliver,pipeline,llm}.py`、`.github/workflows/ci.yml`
- **设计契约**：
  - `config/settings.yaml` 顶部声明 `schema_version: 2`，顶层严格限定为 `collection` / `processing` / `digest` / `runtime` 四段；
  - 所有配置 Pydantic 模型启用 `ConfigDict(extra="forbid")`：拼错键名、残留 v1 顶层旧键（如旧 `weekday`、`select`、`windows`）立即抛明确迁移提示并退出码 1；
  - `${ENV_VAR}` 展开工具：解析时未定义变量或空字符串 `""`（兼容 GitHub Actions 未设 Secret 注入空串场景）统一判为缺失；新增 `restore_env_refs()` 供未来写配置时还原占位符；
  - `digest.locale` 规范化：`zh` / `zh-CN` / `zh-Hans` 统一归口简体中文，单测锁死中英双语标题、固定板块标题与标签文案；
  - `digest.synthesis` 显式提供 `brief_mode: extractive_llm | off`、`trend_mode: auto | always | off`（交由用户开关）；
  - 新增 CLI `aimorning validate-config [--config-dir DIR] [--check-env] [--json]`，零网络、零 Token，接入 `ci.yml` 取代手写基础 YAML 断言。
- **TDD 红-绿-重构步骤**：
  - **Red**：在 `tests/test_config_schema.py` 写失败用例：合法 v2 配置加载成功；塞入未知键/废弃 v1 键报精确字段错误；`os.environ["KEY"]=""` 时 `--check-env` 报缺失；`restore_env_refs` 还原 `${VAR}`；`zh-CN` 与 `zh` 渲染固定文案 100% 一致；`synthesis.trend_mode=off` 跳过趋势输出；
  - **Green**：实现 `config_schema.py` 强类型配置模型与 `validate-config` 子命令，将全仓裸 `settings.get(...)` 替换为消费强类型 `AppConfig` 属性；
  - **Refactor**：清理已废弃的 `load_yaml_mapping` 重复解析逻辑，更新全部既有测试中的配置夹具，确认全量 `pytest -q` 与 AST 守卫全绿。
- **DoD**：`aimorning validate-config` 接入 `ci.yml` 全绿；全仓零裸 `settings.get` 静默兜底；既有 38+ 单测与新增配置测试全绿。

---

### V2-S2 · 多 Provider 去依赖化 `LLMRouter` + 单层熔断防放大 + 安全护栏

- **目标分支**：`feat/v2-llm-router`
- **前置依赖**：`V2-S1`
- **涉及文件**：
  - 新增：`src/aimorning/llm_router.py`、`src/aimorning/security.py`、`tests/test_llm_router.py`、`tests/test_security.py`
  - 修改：`src/aimorning/llm.py`（拆出路由与调用层，瘦身）、`src/aimorning/http.py`、`src/aimorning/prompts/*.md`、`config/settings.yaml`、`.github/workflows/*.yml`
- **设计契约**：
  - `processing.llm.providers` 改为有序 Provider 配置列表：
    ```yaml
    providers:
      - name: opencode_go
        base_url: https://opencode.ai/zen/go/v1
        model: deepseek-v4.1-flash
        api_key_env: LLM_API_KEY
        fallback_api_key_envs: [DEEPSEEK_API_KEY]
        headers:
          x-opencode-session: "${RUN_SESSION_ID}"
        supports_json_object: auto
        timeout_seconds: 90
    ```
    彻底删除 `is_opencode_base_url()` 等网关硬编码（保留 `LLM_BASE_URL`/`LLM_MODEL` 环境变量覆盖首位 Provider 的向后兼容）；
  - **防请求放大铁律**：
    - OpenAI SDK 强制 `max_retries=0`；
    - `LLMRouter` 单层错误分类：`401/402/403` → `ProviderUnavailableError`（**0 重试** + 本次运行熔断切备）；`400/422` 仅 `response_format` 不支持时记忆降级重试 1 次；`429/5xx/Timeout` 至多重试 1 次，同一 Provider 连续失败 ≥2 次即熔断切备；
  - **安全护栏**：
    - `security.py`：提供 `UNTRUSTED_INPUT_RULE` 统一防注入常量、`validate_safe_url()`（拦截回环/私网/链路本地 IP 防 Enrich SSRF）、跨源重定向剥离自定义敏感头（`Authorization`、`x-api-key`、`x-opencode-session`、`Cookie` 等）；
    - 将所有 `.github/workflows/*.yml` 中第三方 Action Pin 到 40 位 Commit SHA，并扩充 `ci.yml` 秘密扫描正则。
- **TDD 红-绿-重构步骤**：
  - **Red**：写 `tests/test_llm_router.py`（主 503 + 备 200 时 10 次逻辑调用总 HTTP 次数 ≤12 次而非 40×；主 402 时 0 重试即切备；主备全挂立刻抛 `ProviderUnavailableError` 熔断；自定义 `${RUN_SESSION_ID}` 仅注入声明该 header 的 Provider）与 `tests/test_security.py`（SSRF 拦截 `127.0.0.1` / `169.254.169.254` / `10.0.0.1` / `localhost`；跨源 302 重定向剥离自定义头；全仓所有 Prompt 模板均含 `UNTRUSTED_INPUT_RULE`）；
  - **Green**：实现 `llm_router.py` 与 `security.py`，接通 `http.py`、`llm.py` 与工作流 SHA 锁定；
  - **Refactor**：将 `llm.py` 中的 `run_llm_probe` 抽离或精简，确保模块职责单一、日志脱敏覆盖所有自定义敏感头。
- **DoD**：零网关硬编码；最坏重试放大 ≤2×；全 Prompt 防注入单测强制覆盖；工作流全部 Pin 40 位 SHA。

---

### V2-S3 · 适配器与正文抽取器注册表（Protocol 解耦 + 长文结构化采样）

- **目标分支**：`feat/v2-source-extractor-registry`
- **前置依赖**：`V2-S1`（可与 `V2-S2` 并行）
- **涉及文件**：
  - 新增：`src/aimorning/registries.py`、`src/aimorning/sampling.py`、`tests/test_registries.py`
  - 修改：`src/aimorning/{adapters,collect,enrich}.py`、`config/sources.yaml`（可选 `extractor` / `profile` 声明）
- **设计契约**：
  - `SourceAdapter` Protocol：`fetch(client, source, ctx) -> AdapterResult`，内置注册 `rss`、`hn_algolia`、`hf_daily_papers`、`github_trending`；`collect.py` 彻底消除 `if/elif` 硬编码分发；
  - `ContentExtractor` Protocol：`extract(client, candidate, ctx) -> ExtractResult`，内置有序抽取链 `api_native`（HF abstract / HN story_text）→ `github_readme` → `trafilatura`（接入 V2-S2 的 SSRF 校验与反爬假成功拦截）；
  - `sampling.py` 实现 **Head + Middle + Tail 结构化长文采样**（例如预算 3000 字：首 1500 + 中 750 + 尾 750），并在截断时显式插入 `[已截断：原文共 N 字，已保留首/中/尾关键段]`，根治“只看前段丢失文末结论”的盲区；
  - `validate-config` 同步校验 `sources.yaml` 中引用的 `adapter` 与 `extractor` 均已注册。
- **TDD 红-绿-重构步骤**：
  - **Red**：在 `tests/test_registries.py` 写失败用例：注册表分发与未知 adapter 报错；4000 字文章末尾埋入 `CRITICAL_TAIL_CONCLUSION` 经结构化采样后 100% 保留且总长 ≤ `max_chars` 且带截断标记；短文不插入截断标记；HN 外链依然命中 `trafilatura` 正文抽取且反爬页被拦截；
  - **Green**：实现 `registries.py` 与 `sampling.py`，改造 `collect.py` 与 `enrich.py`；
  - **Refactor**：合并 `collect.py` 与 `enrich.py` 中重复的 `probe_enrich_candidate` 逻辑，提升代码复用度与可读性。
- **DoD**：新增信源适配器/抽取器无需改 `collect.py`/`enrich.py` 主流程；长文末尾结论保留测试通过；既有采集测试全绿。

---

### V2-S4 · AI-Native Processing Profiles + 省钱两级路由 + 严格打分契约

- **目标分支**：`feat/v2-processing-profiles`
- **前置依赖**：`V2-S2`、`V2-S3`
- **涉及文件**：
  - 新增：`profiles/{ai-news,tech-deep,github-repo}/{profile.json,analysis.md,enrichment.md}`、`src/aimorning/profiles.py`、`tests/test_profiles.py`、`tests/test_scoring_contract.py`
  - 修改：`pyproject.toml`（确保打包数据包含 `profiles/` 且非源码目录运行时通过包相对路径/显式 `base_dir` 解析，避开 Horizon `Path.cwd()` 找不到 Profile 的坑）、`config/settings.yaml`、`config/sources.yaml`、`src/aimorning/{models,llm,rank}.py`
- **设计契约**：
  - **Profile 文件契约（`profiles/<id>/`）**：
    - `profile.json`（Pydantic `extra="forbid"`）：`id`、`section`（映射至 `ai`/`tech`/`github`）、`display_name`、`default_weights`、`default_topic_dedup`、`sampling`（`max_chars`、`strategy`）、`enrichment_blocks`（声明每个输出块的 `id`、`title`、`min_chars`、`max_chars`、`required`）；
    - `analysis.md`：该类内容的专属 0–5 评分卡 + 正反例，且**显式声明「粗筛阶段仅有元数据线索，禁止以细节不足扣分」** + 强制拼接 `UNTRUSTED_INPUT_RULE`；
    - `enrichment.md`：该类内容的专属结构化写作指令 + 正反例 + AI Slop 禁词表；
    - 读取提示词时强制 `path.resolve().is_relative_to(profile_dir.resolve())` 防路径穿越；
  - **运行时调参归 `settings.yaml -> processing.profiles.<id>`**：`min_final_score`、`min_importance`、`topic_dedup`、`weights`（覆写默认值），并由 `validate-config` 校验所有引用的 `profile_id` 存在；
  - **省钱两级路由与分桶批量打分**：
    - `sources.yaml` 显式配置 `profile` 的源（如 `openai_news` → `ai-news`、`github_trending` → `github-repo`）**零 Token 静态路由**，按 Profile 分桶批量调用 Pass 0；
    - 仅 `section: mixed` 源走一次批量调用同时输出 `profile_id` 与分数（绝不逐条发 150 次请求）；
    - 初筛放宽至 **Top 25–30** 进入后续去重与证据过滤；
  - **严格打分校验（堵死软化点 A & B）**：
    - 严格拒绝 `isinstance(val, bool)`、`math.isnan`、`math.isinf`；
    - 无法解析或缺失维度的条目标记 `score = None`（`parse_failed = True`），**任何阈值配置下（含 `threshold=None`）绝不放行 `score=None`**；
    - 仅当所有候选全部 `parse_failed` 时才判定 Pass 0 失败退出（部分失败记录告警并安全跳过）。
- **TDD 红-绿-重构步骤**：
  - **Red**：写 `tests/test_profiles.py`（3 套内置 Profile Schema 合法、未知字段拒载、路径穿越 `../../` 报错、异目录 CWD 仍能正确解析内置 Profile）与 `tests/test_scoring_contract.py`（`importance: true` 被拒、`NaN`/`Inf` 被拒、`score=None` 即使 `threshold=None` 仍被拦截、静态绑定源零额外路由请求、按 Profile 权重计算独立分值）；
  - **Green**：实现 `profiles.py`、3 套内置 Profile 与分桶批量打分；
  - **Refactor**：用 V2-S0 的 `eval_golden_candidates.json` 跑离线回归 + 1 次云端 `probe-llm` 对照，微调 3 套 `analysis.md` 正反例并记录基线分数分布。
- **DoD**：用户修改 `profiles/` 或 `settings.yaml` 即可定制评分卡与输出结构而无需改 Python；堵死所有打分软化点；批量调用次数 ≤4 次/轮。

---

### V2-S5 · 三层全局去重（主报道合并辅源）与四重防垄断配额

- **目标分支**：`feat/v2-dedup-and-quotas`
- **前置依赖**：`V2-S4`
- **涉及文件**：
  - 新增：`src/aimorning/dedup.py`、`src/aimorning/selection.py`、`src/aimorning/prompts/dedup.md`、`tests/test_dedup_and_quotas.py`
  - 修改：`src/aimorning/{models,rank,pipeline}.py`、`config/settings.yaml`
- **设计契约**：
  - **三层去重**：
    - L1 跨运行 `state/seen.json`（保留 `exclude_seen_date` 同日重跑防误杀）；
    - L2 `filter.py` 确定性并查集预聚类；
    - L3 `dedup.py` **跨板块全局 AI 话题归并**：对过阈候选做一次轻量批量话题归并（含 `UNTRUSTED_INPUT_RULE`），识别 Pass 0 命名不一致的同事件簇（如 `ai-news` 与 `github-repo` 报道同一开源发布）；按 `topic_dedup` 开关控制是否参与合并；合并时按 `T1 > T2 > T3 > T4` 权威优先 + 综合分选出唯一主报道，**将被合并辅源写入 `ScoredItem.related_sources`（`list[RelatedSource]`）并准确统计 `resonance_count`**；
  - **四重防垄断配额（`selection.py` 纯函数）**：
    1. 各板块 `[min, max]`（主池 24h 优先，不足 `min` 才用 24–48h 补位池）；
    2. 工作日/周末全局 `max_items` 硬顶（默认工作日 20、周末 10）；
    3. 单信源入选上限 `per_source_max_selected`（默认工作日 3、周末 2）；
    4. `first_handedness_target: 0.60` 同板块无损换入 + `t4_max_per_day: 2`；
  - `--dry-run` 额外输出 `out/scored-YYYY-MM-DD.json`（含原始分、归并簇与淘汰原因），支持零 Token 离线调参复盘。
- **TDD 红-绿-重构步骤**：
  - **Red**：在 `tests/test_dedup_and_quotas.py` 建立完整边界矩阵（至少 15+ 用例）：AI+GitHub 跨板块同事件合并保留 T1 主报道与辅源列表；`topic_dedup=false` 的 Profile 不被误合并；`resonance_count` 准确计数；单源 8 条高分被 `per_source_max_selected=3` 拦下不霸榜；工作日 `max_items=20` 与周末 `max_items=10` 均衡保底裁剪；T4 超限拦截；一手占比不足时自动换入未选 T1/T2；`shortfall` 降级标记；
  - **Green**：实现 `dedup.py` 与 `selection.py`，接入 `rank.py`/`pipeline.py`；
  - **Refactor**：清理 `rank.py` 旧内联逻辑，确保 `dedup.py` 与 `selection.py` 100% 无副作用纯函数、核心逻辑分支覆盖 ≥90%。
- **DoD**：跨板块重复率回归为 0；`resonance_count` 与 `related_sources` 正式生产消费打通；边界矩阵单测全绿。

---

### V2-S6 · 结构化富化写作 + 本地零 Token 历史检索 + 轻量 Critic 纠偏

- **目标分支**：`feat/v2-enrich-history-critic`
- **前置依赖**：`V2-S5`
- **涉及文件**：
  - 新增：`src/aimorning/history.py`、`src/aimorning/critic.py`、`tests/test_history.py`、`tests/test_critic.py`
  - 修改：`src/aimorning/{models,enrich,summarize,render,pipeline}.py`、`src/aimorning/prompts/critic.md`、`templates/email.html.j2`、`templates/site/*.html.j2`、`tests/test_m2_pipeline.py`
- **设计契约**：
  - **零 Token 确定性历史检索（`history.py`）**：
    - 只读扫描近 90–180 天 `archive/YYYY-MM/YYYY-MM-DD.json` 强契约快照（绝不解析 Markdown）；
    - 使用纯 Python BM25 + `event_cluster` 精确/词元匹配（零数据库依赖），为每条入围项召回至多 2 条历史关联前情（日期、标题、摘要、归档链接），注入写作上下文 `historical_context`；
  - **Profile 驱动结构化富化 + 引用校验（`summarize.py`）**：
    - 按各条目所属 Profile 的 `enrichment.md` 与 `enrichment_blocks` 契约生成结构化块（如 `github-repo` 突出痛点/技术栈/协议/活跃度，`ai-news` 突出事实/行业影响/前情脉络，`tech-deep` 突出突破点/工程制约）；
    - `DigestItem` 新增可选字段 `profile_id`、`related_sources`、`historical_refs`、`blocks`（均带默认值，保持 `DigestReport.from_dict` 100% 向后兼容所有历史 v1 `archive/*.json`！）；
    - 代码层强制校验：LLM 返回文本/引用中不得出现不在输入证据与历史归档集合内的伪造 URL；
  - **有限纠偏 Pass 2 Critic（`critic.py`）**：
    - 由 `processing.llm.critic_enabled` 控制（支持在实测稳定后默认开启）；
    - **严禁润色文风**，仅输出结构化纠偏指令（`drop_ids`、`fix_facts`、`reclassify`、`notes`），重点抓漏网重复、原文未出现的幻觉数字、PR 软文、板块错放；超时或异常安全回退 Pass 1，绝不阻断出刊，将修正数写入 `IssueGenerated.critic_fixes` 与健康条；
  - **渲染与模板升级**：
    - 邮件与网页模板优雅展示辅源交叉印证（`相关报道/讨论`）、历史脉络链接与结构化要点，同时严格守住邮件 HTML `<100KB`、无 `<script>`、历史 v1 归档全量渲染零报错的 Golden 门禁。
- **TDD 红-绿-重构步骤**：
  - **Red**：写 `tests/test_history.py`（从 JSON 归档命中同事件历史进展、排除当日自身、兼容旧版 v1 JSON、无归档目录安全返回空）、`tests/test_critic.py`（Critic 删重/纠偏数字/回填 `critic_fixes`、超时降级不抛错、不改写无错条目）、扩展 `tests/test_m2_pipeline.py`（伪链接拦截、v1+v2 混合归档渲染、`email_max_bytes` 门禁）；
  - **Green**：实现 `history.py`、`critic.py`、结构化写作与模板升级；
  - **Refactor**：执行真实 `--dry-run` 样刊对比（v1 vs v2），人工验收信息密度、去 AI Slop 程度、Token 成本与总耗时。
- **DoD**：离线全测绿灯；历史 v1 归档渲染零回归；真实样刊体感显著优于 `v1.0.0-mvp` 且耗时/费用可控。

---

### V2-S7 · 工程化收口、Ops 控制面（`aimorning.ops`）与 `v2.0.0` 封版

- **目标分支**：`feat/v2-ops-facade`
- **前置依赖**：`V2-S6`
- **涉及文件**：
  - 新增：`src/aimorning/ops.py`、`tests/test_ops.py`
  - 修改：`src/aimorning/{pipeline,cli,models,event_store}.py`、`tests/test_architecture_guard.py`、`README.md`、`docs/`
- **设计契约**：
  - **编排器瘦身**：重构 `pipeline.py` 为 ~250–300 行清晰可读的阶段编排索引，所有业务规则均在独立域服务中；
  - **统一 Ops 控制面（`ops.py`）**：将核心运维与查询能力收拢为统一协议（固定输入字典 + 结构化 JSON 输出 + `describe_operations()` 自省清单）：
    - 只读操作：`validate_config`、`list_profiles`、`list_sources`、`inspect_health`、`query_archive`、`trace_events`、`run_stage`（支持 `--dry-run`）；
    - 受控写操作：`update_source_enabled`、`update_profile_settings`（必须经过 Pydantic Schema 校验 + `restore_env_refs` 密钥保护 + 追加新注册强类型事件 `ConfigChanged` 到 Event Sourcing，确保可审计与回滚）；
  - `cli.py` 改为薄入口调用 `ops.py`，新增全局 `--json` 机器可读输出模式与 `--describe` 自省参数；
  - **文档与门面升级**：刷新 `README.md`（清晰架构流程图、v2 真实样刊截图、快速上手、零死链），核对文档与代码 100% 一致。
- **TDD 红-绿-重构步骤**：
  - **Red**：在 `tests/test_ops.py` 写失败用例：所有 Ops 动作的 `--describe` schema 完整、JSON 输出可反序列化、受控写操作拒绝非法配置并还原 `${ENV_VAR}` 占位符、写操作触发 `ConfigChanged` 事件且 `test_architecture_guard.py` 持续通过；
  - **Green**：实现 `ops.py`、瘦身 `pipeline.py` 与 `cli.py`；
  - **Refactor**：全仓代码审查（清理死代码/未使用导入/性能热点），确认覆盖率与全部测试通过后由 CI 会话在干净 `main` 上打 `v2.0.0` Tag。
- **DoD**：一核多壳控制面成型；`pipeline.py` 精炼可读；文档 0 漂移；CI 全绿具备打 `v2.0.0` 条件。

---

### V2-S8 · AI-Native 交互外壳：本机 `stdio` MCP + DSH / CC GUI 插件（v2.1 演进）

- **目标分支**：`feat/v2.1-agent-shell`（仅在 `v2.0.0` 稳定运行后启动）
- **前置依赖**：`V2-S7`（`aimorning.ops` 契约稳定）
- **核心目标**：以异构协作形态取代已否决的 `admin.html`，让用户在日常 AI 会话中直接消费与调控早报雷达：
  1. **本机 `stdio` MCP Server（`aimorning-mcp`）**：极薄包装 `aimorning.ops`，**严禁绑定 HTTP / `0.0.0.0`**，仅限本机可信 Agent 客户端通过 `stdio` 调用；
  2. **Agent Skill / DSH（或 CC GUI）插件**：
     - 读视图：在对话中按日期、关键词、板块、历史脉络检索早报并由前端/模型即时渲染交互卡片；
     - 写调控：通过自然语言增删/启停信源、调整板块阈值与关键词权重，修改前预览 Diff，落盘走 `ops.py` 强校验 + Event Sourcing 审计 + Git 版本控制。
- **安全红线**：密钥永不进入插件前端与仓库文件；所有路径访问严格限制在项目根白名单内（`is_relative_to`）。

---

## 4. 主推进会话开工指引

1. **每次开工前**：先读 `AGENTS.md`、`decisions/2026-12-28-v2架构升级与Horizon借鉴.md`、本蓝图与 `WORKLOG.md` 最新一条，确认当前已合入的切片编号；
2. **一次只推一个切片**：严格按本蓝图 §3 中的 `Red → Green → Refactor` 执行，不跨切片提前写入未消费字段（红线 #3）；
3. **测试优先交付 CI 会话**：本地跑通 `pytest -q` 与 `python -m compileall -q src tests` 后，在回复中给出「改动清单 + 新增测试项 + 建议目标分支名」，交由 **CI / 版本控制会话** 执行切分支、推送、CI 验货与合入。
