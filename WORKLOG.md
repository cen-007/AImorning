# AImorning WORKLOG

> Windows 工作区创建符号链接需要管理员权限，本文件改用普通镜像日志；权威实体在 `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`（上限 20 条 / 400 行，每次收尾两处同步）。早期 `2026-12-22` → `2026-12-26 16:52` 共 9 条记录已按序归档至 `D:\agent-data\Obsidian\agents\worklog\2026-12-aimorning.md`。

## 2026-12-26 17:05 · 探针 A 坏样本回归、启用首批 8 源与探针 B（DeepSeek 实测）闭环
- 结论：1）按红线先落 2 个探针 A 坏样本 Fixture（`enrich_js_disabled.html`、`hn_tell_hn.json`）并完成修复与回归：`adapters.py` 为 HN 站内帖优先保留完整 `story_text` 到 `full_text`（走 `api_story_text` 免抓导航栏噪音），`collect.py` 新增 `detect_low_quality_extract()` 拦截 `<800` 字的 `JavaScript is disabled` 等假成功拦截页（不误杀长技术文），`prompts/score.md` 增加消费导购/影视娱乐评测低分过滤规则；2）依据 2026-12-26 Actions 8/8 实测达标记录，在 `config/sources.yaml` 启用全部 8 个 `batch: 1` 信源并回填 `verified_at: "2026-12-26"`；3）实现 `src/aimorning/llm.py`（DeepSeek/OpenAI 兼容 JSON 客户端、强类型边界解析器 `parse_score_response`/`parse_write_response`、探针 B 打分 + 正文补全 + `single` vs `by_section` 写作对比），接通 `aimorning probe-llm` CLI 与手动工作流 `.github/workflows/probe-llm.yml`（结果直出 Actions Step Summary），并补齐 `llm_truncated_score.txt` 截断坏样本与 `tests/test_llm.py` 全离线测试。
- 产出：新增 `src/aimorning/llm.py`、`.github/workflows/probe-llm.yml`、`tests/test_llm.py`、`tests/fixtures/{enrich_js_disabled.html,hn_tell_hn.json,llm_truncated_score.txt}`；更新 `src/aimorning/{adapters,collect,pipeline,cli}.py`、`src/aimorning/prompts/score.md`、`config/sources.yaml`、`tests/test_collect.py`、`WORKLOG.md`。
- 状态：已过全量 CI 门禁（24 passed）并推送 `origin/main`；下一步在 GitHub Actions 手动运行 `AImorning LLM Probe B (Manual)` 实测 DeepSeek。

## 2026-12-26 17:20 · LLM 适配通用 OpenAI 兼容配置（OpenCode Go）与 json_object 自动回退
- 结论：将 LLM 接入层从 DeepSeek 官方直连升级为通用 OpenAI 兼容配置（默认 `https://opencode.ai/zen/go/v1` + `deepseek-v4.1-flash`）：1）凭据优先级 `LLM_API_KEY` > 兼容回退 `DEEPSEEK_API_KEY`，`base_url` 优先级 `--base-url` > `LLM_BASE_URL` > `settings.yaml`，`model` 优先级 `--model` > `LLM_MODEL` > `settings.yaml`；2）`OpenAICompatibleLLMClient` 在网关不支持 `response_format={"type":"json_object"}` 返回 400/422 时自动记忆并降级至纯 Prompt JSON 重试，且不吞掉 401 等鉴权错误；3）同步更新 `.env.example`、`config/settings.yaml`、`daily.yml`、`probe-llm.yml`（新增 `base_url` 输入框并透传 `secrets`/`vars`）与 `tests/test_llm.py`。
- 状态：26 项离线单测、AST 守卫、YAML 与编译校验全绿，已推送 `origin/main`，等待在 GitHub Actions 手动触发探针 B。

## 2026-12-26 17:52 · 修复 OpenCode Go 必填会话头 `x-opencode-session`
- 结论：探针 B 实测 OpenCode Go 鉴权已通、报 `400 MissingSessionID: Request is missing x-opencode-session`。已在 `src/aimorning/llm.py` 新增按严格 hostname 匹配的 `build_default_headers()`，对 `opencode.ai` / `*.opencode.ai` 端点按单次运行客户端实例自动注入稳定且跨次唯一的 `x-opencode-session: ses_<uuid>`，非 `opencode.ai` 端点与仿冒域名不注入；同步在 `tests/test_llm.py` 补齐离线单测。
- 状态：27 项离线单测全绿并推送 `origin/main`，等待重测探针 B。

## 2026-12-26 18:10 · M2 端到端 `--dry-run` 样刊闭环与双 `max_tokens` 扩容
- 结论：基于探针 B 云端实测（OpenCode Go + `deepseek-v4.1-flash` + `json_object`，Pass 0 35/35 召回 5344 tokens，Pass 1 `single` 29.2s 10/10 召回 5381 tokens 零越界），完成 M2 端到端垂直切片：1）`settings.yaml` 与 `llm.py` 定型 `single` 写作并将 `max_tokens_score` / `max_tokens_write` 统一放宽至 `16384`；2）新增 `filter.py`、`rank.py`、`enrich.py`、`summarize.py`、`render.py`；3）打通 `pipeline.py` `run --dry-run`（输出 `out/YYYY-MM-DD.{md,html}`、`out/run-YYYY-MM-DD.json`、`out/events-YYYY-MM-DD.jsonl`）与 Live `generate`→`render` 路径，并在 `daily.yml` 干跑阶段增加 Step Summary 样刊直显；4）新增 `tests/test_m2_pipeline.py` 全离线覆盖。
- 产出：新增 `src/aimorning/{filter,rank,enrich,summarize,render}.py`、`tests/test_m2_pipeline.py`；更新 `config/settings.yaml`、`src/aimorning/{llm,pipeline}.py`、`.github/workflows/daily.yml`、`WORKLOG.md`。
- 状态：已完成。

## 2026-12-26 18:35 · S1 前 4 项 Bug 收口与 OpenCode Go 文档同步
- 结论：完成全部 A 类 4 项 Bug 修复与 B3 文档同步（同日 `--force` 重跑不被当日 `seen` 误杀、Live `generate` 幂等跳过、`daily.yml` 干跑失败仍上传 `out/`、未实现 `deliver` 显式返回错误码 1），并在 `README.md` 与 ADR-0003 补齐 OpenCode Go 配置与回切 DeepSeek 官方直连说明。
- 状态：33 项离线单测、AST 守卫、编译与 YAML 校验全绿，已推送 `origin/main`，等待触发 S1 首份云端 `--dry-run` 样刊审阅。

## 2026-12-26 21:18 · M3 投递与发布闭环（`deliver.py` + `stage=deliver`）及模板打磨
- 结论：完成 M3 投递与发布闭环（`src/aimorning/deliver.py` 支持 QQ SMTP / Resend 一键切换、PushPlus 1 条免梯子自包含卡片补发、Healthchecks 心跳、`DeliveryAttempted` 事件溯源与 `sent.json` 幂等，`daily.yml` 双失败仍落盘审计事件）及邮件/网页模板视觉打磨。
- 产出：新增 `src/aimorning/deliver.py`、`tests/test_deliver.py`；更新 `src/aimorning/pipeline.py`、`.github/workflows/daily.yml`、`templates/email.html.j2`、`templates/site/*`、`tests/test_m2_pipeline.py`、`README.md`、`WORKLOG.md`。
- 状态：38 项离线单测、AST 守卫、编译与 YAML 校验全绿，已推送 `origin/main`，进入首轮真实 Live 发布与探针 C 实测。

## 2026-12-28 10:45 · MVP 首尾体检、分支开发规范固化与 `v1.0.0-mvp` 发版
- 结论：1）`2026-12-27` 真实 Live 全链路已跑通（`3f48916` 归档与 Pages 200、`366fe35` QQ SMTP 送达 `status: sent`，20 条事件重放与磁盘 `state/` 100% 一致）；2）新版 `templates/` 实测渲染通过（邮件 HTML 19,230 bytes < 100KB），38 项 `pytest` 全绿；3）将分支开发规范写入 `AGENTS.md`（保护 `main`、`feat/fix/ui/chore` 命名、PR + CI 门禁、干净主干打 Tag、开发分支不碰 `events/state`），提交收尾改动并在干净 `main` 上打并推送语义化里程碑 Tag `v1.0.0-mvp`。
- 状态：MVP 封版完成；后续按特性分支规范推进 `feat/batch2-sources` 与 `chore/enable-daily-schedule`。

## 2026-12-28 20:55 · v2 架构对齐、Horizon 2.0 调研审查与 TDD 迭代蓝图持久化（ADR-0004）
- 结论：逐项审查 `Horizon 调研报告.md` 及用户核心评注，确立 AImorning v2.0→v2.1 升级路径：1）守住已有 4 大优势（`--dry-run` 零副作用、Event Sourcing 跨运行记忆、`Asia/Shanghai` 时区、先筛选后全源 Enrich）；2）以「证据前置 + 有限 3 阶段漏斗 + 确定性校验」平衡信息失真与 AI Slop；3）冻结四段式配置 Schema（Pydantic v2 `extra="forbid"` + `validate-config`）、去依赖化单层熔断 `LLMRouter`（SDK `max_retries=0` 根治 4×~12× 放大）、适配器/抽取器注册表 + 首中尾长文采样、3 套内置 Processing Profiles + 省钱两级批量路由、三层全局跨板块去重（激活 `resonance_count` 与辅源合并）+ 四重防垄断配额、零 Token 本地 JSON 历史检索 + 只纠偏不润色的 Critic、以及 `aimorning.ops` 控制面（为 v2.1 本机 `stdio` MCP 与 DSH 插件奠基）；4）拆分为 V2-S0 ~ V2-S8 九个独立 TDD 垂直切片供主推进会话按红绿重构节奏施工。
- 产出：新增 `E:\project\AImorning\decisions\2026-12-28-v2架构升级与Horizon借鉴.md`、`D:\agent-data\Obsidian\agents\decisions\2026-12-28-AImorning-v2架构升级与Horizon借鉴.md`（ADR-0004）、`E:\project\AImorning\docs\v2-iteration-plan.md`；更新 `E:\project\AImorning\{AGENTS.md,README.md,WORKLOG.md}` 与 vault 权威项目日志。
- 坑：未执行任何 Git 写操作（严格遵守单 CI 调度会话收口规则）；`V2-S0`（`batch=2` 实测 + Golden Eval Set 沉淀）应先于大规模 v2 重构合入。
- 状态：完成；主推进会话可直接按 `docs/v2-iteration-plan.md` 启动 `V2-S0` / `V2-S1`。

## 2026-12-28 21:15 · V2-S1 垂直切片完成：四段式配置 Schema 强校验、`validate-config` 与语言口径锁死
- 结论：按 TDD 完成 `V2-S1`（`config_schema.py` Pydantic v2 四段式 `schema_version: 2` 强校验、`${ENV_VAR}` 展开、`digest.locale` 锁死 `zh-CN`、`validate-config` 接入 `ci.yml`、全仓裸 `settings.get(` 归零）；本地 44 项 `pytest`、`validate-config`、`compileall`、YAML 与密钥扫描全绿。
- 状态：云端 `AImorning CI`（Run `52302070207`）全绿，已 `--no-ff` 合入 `main`（`689e266`）并清理本地/远端 `feat/v2-config-schema` 分支。

## 2026-12-28 21:30 · V2-S2 垂直切片完成：多 Provider `LLMRouter`、单层熔断防放大、安全护栏与 CI SHA Pin
- 结论：按 TDD 完成 `V2-S2`（新增 `llm_router.py` 单层熔断多 Provider 路由与 `security.py` SSRF/跨源敏感头防护、Prompt 不可信输入规则、全量 Action Pin 40 位 Commit SHA、扩展密钥扫描，删除 `llm.py` 硬编码）；本地 50 项 `pytest`、`validate-config`、`compileall` 与 YAML 全绿。
- 状态：云端 `AImorning CI`（Run `52305316669`）全绿，已 `--no-ff` 合入 `main`（`2768bbe`）并清理本地/远端 `feat/v2-llm-router` 分支。

## 2026-12-30 12:44 · CI / 版本控制会话交接记忆固化
- 当前基线：遵循 `AGENTS.md` 单 CI 调度会话制（只管分支、同步、本地/云端 CI、合入、Tag 与清理）；里程碑 Tag：`v1.0.0-mvp`（`5325ea7`）。
- 关键运维事实（新 CI 会话必读，防偏移）：
  1. **分支与角色红线**：所有新开发先同步 `origin/main`（消化 bot 归档）再切短期分支（`feat/*`、`fix/*`、`ui/*`、`chore/*`），不建长期 `dev` 总线，多会话并行必须 `git worktree`；开发分支严禁修改 `events/`、`state/` 或提交 `out/`、`site/`。
  2. **本地工具链**：依赖装在 `.\.venv\Scripts\python.exe`（Python 3.12.16，含 `pytest`/`PyYAML`/`pydantic`），系统 `python` 为 3.10.2 缺包，跑本地门禁（YAML + `secrets.` 守卫、`compileall`、`validate-config`、`pytest -q`、扩展密钥扫描）一律使用 `.venv`。
  3. **GitHub 插件全自动闭环**：已安装并登录官方 GitHub 插件（账号 `cen-007`，含 `repo` + `workflow` 权限），调用路径 `C:\Users\ASUS\.gemini\config\plugins\github\skills\github\scripts\gh.cmd`，沙箱内直接可用（`gh run list` / `gh run watch --exit-status` / `gh run view --log-failed` / `gh workflow run`）。
  4. **Windows 沙箱坑**：本地 `git add/commit/checkout/merge/tag/fetch/push` 在沙箱内会因 `.git/index.lock` 报 Permission denied 或网络策略 403，按规范先沙箱试一次再用同 `toolSummary` + `BypassSandbox: true` 执行。
  5. **仓库开关现状**：`cen-007/AImorning` 为 **Public 仓**（原误记 Private 已订正）；`daily.yml` 定时 `schedule:` 仍注释（`V2-S0` 验收前保持手动触发）；`ci.yml` 已监听 `main` + `feat/**`/`fix/**`/`ui/**`/`chore/**` 且全量 Action 已 Pin 40 位 SHA；`WORKLOG.md` 与 vault 权威页保持双端同步。
- 状态：已完成记忆固化。

## 2026-12-30 13:00 · V2-S3 垂直切片完成：Adapter/Extractor Protocol 注册表与长文首中尾采样
- 结论：按 TDD 完成 `V2-S3`（新增 `sampling.py` 首中尾长文采样与反爬低质检测、`registries.py` `SourceAdapter`/`ContentExtractor` Protocol 注册表，重构 `collect.py` 消除硬编码分支、重构 `enrich.py` 消费强类型 `ExtractResult` 与按源 `source_extractors`、`config_schema.py` 校验已注册 `adapter`/`extractor`）；本地 56 项 `pytest`、`validate-config`、`compileall`、YAML 与扩展密钥扫描全绿。
- 状态：云端 `AImorning CI`（Run `52682679149`）全绿，已 `--no-ff` 合入 `main`（`b03159d`）并清理本地/远端 `feat/v2-source-extractor-registry` 分支；地基三切片（S1–S3）全部收官。

## 2026-12-30 13:15 · V2-S4 垂直切片完成：Processing Profiles、省钱两级路由与严格打分契约
- 结论：按 TDD 完成 `V2-S4`（新增 3 套内置画像 `profiles/{ai-news,tech-deep,github-repo}/` 与 `profiles.py` 强校验/路径穿越防护/脱离 CWD 解析、`settings.yaml` 画像调参覆写、`sources.yaml` 静态绑定与 `validate-config` 校验、省钱两级路由分桶批量打分、`parse_strict_score`/`passes_score_threshold` 严格区分 0.0 与解析失败）；本地 66 项 `pytest`、`validate-config`、`compileall`、YAML 与扩展密钥扫描全绿。
- 状态：云端 `AImorning CI`（Run `52684870844`）全绿，已 `--no-ff` 合入 `main`（`00d3ea3`）并清理本地/远端 `feat/v2-processing-profiles` 分支。

## 2026-12-30 19:15 · v2 中盘独立工程体检、真 Bug 清单与多轮重构指南落盘
- 结论：完成全仓源码、配置、文档与 `12-27`/`12-28` 两期真实早报及事件日志独立审查，定位 18 项问题（7 个真实链路/选品/健康/安全 Bug、6 类死配置与过胖模块膨胀、5 项过期文档与 `V2-S0` 云端实证断层），并确认 3 项拍板基线：1）保留 ADR-0004 用户评注远期目标但重排到 `V2-S0` 16 源实证达标之后，且严守红线 #3 清退未接消费端的抢跑预埋字段；2）激活 `sources.yaml` 的 `weight` 参与过线候选 `ranking_score` 排序；3）新增非 GitHub 单源入选硬上限（工作日 3 / 周末 2，不足 `min` 保底时两阶段放宽）。
- 产出：新增 `E:\project\AImorning\docs\v2-refactor-and-quality-guide.md`；同步更新双端日志。
- 状态：审查与重构蓝图就绪，交由开发会话从 Round 1 按 TDD 逐轮落地。

## 2026-12-31 23:10 · Round 1 真 Bug 修复（B1–B7）全绿合入 `main`
- 结论：完成 B1–B7 全部 7 项真实链路/选品/健康/安全 Bug 修复并补齐坏样本 `tests/fixtures/hf_daily_papers_old_arxiv.json` 与 7 项 TDD 回归测试 `tests/test_round1_bugfixes.py`（HF 周末多日回溯与 `listed_at` 时间戳、GitHub 404/短 README 与 HN 空外链候补替换、跨桶事件聚类与实体锚点归并、GitHub 交错+信源权重+单源上限配额、实时健康投影与禁用源静默、PushPlus 超 10 条三板块均衡、生产默认 SSRF DNS 校验与跨日 Jaccard/聚类去重）；本地 73 项 `pytest`、`validate-config`、`compileall`、YAML 与扩展密钥扫描全绿。
- 状态：云端 `AImorning CI`（Run `52987747776`）全绿，连同 `docs/v2-refactor-and-quality-guide.md` 一并 `--no-ff` 合入 `main`（`57694ca`）并清理本地/远端 `fix/round1-pipeline-bugs` 分支。

## 2027-01-01 22:50 · Round 2–3 清退死配置与模块瘦身全绿合入 `main`
- 结论：完成 Round 2–3 去膨胀与模块瘦身（C1–C6）：清理死配置与空转预埋（删除 `critic.md`、`profiles/*/enrichment.md` 及未接入配置项）、将原 `enrichment.md` 写作要点并入 `prompts/write.md`、将 `runtime.logging.level` 接入 `setup_logging` 与 CLI、抽离 `src/aimorning/probe_llm.py`（改用分桶打分并移除 `by_section` 对比分支）并大幅瘦身 `llm.py`、`pipeline.py` 与 `profiles.py`；新增 4 项回归测试 `tests/test_round2_3_debloat_and_slim.py`，本地 77 项 `pytest`、`validate-config`、`compileall`、YAML 与扩展密钥扫描全绿。
- 状态：云端 `AImorning CI`（Run `53154215572`）全绿，已 `--no-ff` 合入 `main`（`5aeb6c3`）并清理本地/远端 `chore/round2-3-debloat-and-slim` 分支。

## 2027-01-01 22:58 · Round 4 文档防漂移拉平、迭代蓝图重排与双端 `WORKLOG` 归档对齐
- 结论：完成 4 轮渐进重构收官轮（D1–D4）：1）在 `docs/v1-spec.md`、ADR-0001、ADR-0002 顶部插入统一 `> [!WARNING]` 归档封条并清除 `docs/review-prep.md` 死链，更新 `AGENTS.md` 权威规格索引；2）刷新 `README.md`（同步 `v1.0.0-mvp` 两期上线、`V2-S1~S4` 与 `Round 1~3` 进度、准确 v2 目录结构与 `.venv` 全套门禁命令）及 `docs/sources-v1.md`（首批 8 源标记已启用并补齐 `sources.yaml` 全部 19 源对照总表）；3）重排 `docs/v2-iteration-plan.md`，保留用户评注的一核多壳 `ops.py`/本机 `stdio` MCP/本地 JSON 历史检索/只纠偏 Critic 愿景，将 `V2-S0` 云端 4 步实证补课前置并强化严禁跨切片预埋纪律；4）按公共底座 20 条上限规则将最早 9 条记录归档至 `D:\agent-data\Obsidian\agents\worklog\2026-12-aimorning.md`，订正 `Public` 仓记录并使双端 `WORKLOG`（现 17 条）100% 同步。
- 产出：新增 `D:\agent-data\Obsidian\agents\worklog\2026-12-aimorning.md`；更新 `E:\project\AImorning\{AGENTS.md,README.md,WORKLOG.md}`、`E:\project\AImorning\docs\{v1-spec.md,sources-v1.md,v2-iteration-plan.md}`、`E:\project\AImorning\decisions\{2026-12-22-v1技术选型.md,2026-12-23-v1.1二轮对齐.md}` 及 Obsidian `AImorning.md`、`INDEX.md`。
- 状态：本地全量门禁（77 passed）全绿；交由 CI 会话切 `chore/v2-docs-and-baseline-prep` 合入 `main` 后直接执行 `V2-S0` 云端 4 步实证闭环。
