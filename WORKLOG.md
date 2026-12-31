# AImorning WORKLOG

> Windows 工作区创建符号链接需要管理员权限，本文件改用普通镜像日志；权威实体在 `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`。每次收尾写日志时两处同步。

## 2026-12-22 12:14 · v1 规格冻结与会话交接
- 结论：v1 定为「精简深度版」：工作日 AI 6–8 / 科技创新 5–7 / GitHub 5（16–20 条），周末每类 3–5、总量 ≤10；QQ 邮箱主发、失败时 PushPlus 补发；一手优先 + 分析补位 + 社区验证；07:10 CST 触发。
- 产出：`E:\project\AImorning\` 下 `docs/v1-spec.md`、`docs/sources-v1.md`、`README.md`、`HANDOFF.md`、`AGENTS.md`、`WORKLOG.md`（普通镜像）；共享 vault 项目日志页；`agents/workspaces.md` 登记。
- 坑：WORKLOG 软链因 Windows 管理员权限失败，改普通镜像；OpenViking MCP 交接时 disconnected，以文件与 Obsidian 日志为准；GitHub Actions cron 有延迟，触发点前移到 07:10；GitHub Trending 曾停更，需 Trendshift / API 兜底；核心信源入口尚未逐项验证。
- 状态：规格与交接完成；代码、config、dry-run、Actions、Secrets、Pages 均未开始。

## 2026-12-22 17:52 · 会话交接读取与信息获取
- 结论：已读工作区 6 个文件（AGENTS/README/HANDOFF/docs/v1-spec/docs/sources-v1/WORKLOG）与 vault 项目日志；v1 规格冻结、代码未开工，下一步按 HANDOFF 从 M0（git init + 骨架）开始，再进 M1（14 源验证）。
- 坑：OpenViking MCP 仍 disconnected（list_mcp_resources 报 server is disconnected）；pwsh 沙箱 workspace grant 失败（SetNamedSecurityInfoW failed Win32 5），需文件工具或 danger-full-access。
- 状态：交接完成，等待执行 M0。

## 2026-12-22 17:59 · v1 技术选型定稿
- 结论：Python 3.12 + pyproject（setuptools，src 布局）；运行时仅 httpx/feedparser/openai/PyYAML/Jinja2，开发 pytest；同步 httpx + ThreadPoolExecutor(6) 抓取；DeepSeek `json_object` 两段（打分 temp 0.1 / 写作 temp 0.3）；stdlib smtplib 发 QQ、httpx 调 PushPlus 分片；state 为 JSON 原子写；pytest + MockTransport 全离线；单 workflow 两 job（build / deploy Pages），workflow_dispatch `dry_run` 默认 true。
- 产出：`E:\project\AImorning\decisions\2026-12-22-v1技术选型.md`（ADR-0001）；README 文档表、HANDOFF §2 加指针；WORKLOG 与 vault 日志同步。
- 坑/待定：Reddit 未登录 JSON 在 Actions IP 可能 403（回退 old.reddit RSS）；OpenAI/Anthropic 等官方站无 RSS 时 M1 评估 html_generic；PushPlus 单条上限待实测（先 16000 字符/片）。
- 状态：完成，下一步 M0。

## 2026-12-23 21:50 · 第二轮实证调研与 v1.1 方案修订
- 结论：保留原有产品需求，基于第二轮调研修订 v1.1：1）LLM 切换至 `deepseek-flash`（原 `deepseek-chat` 已于 2026-07-24 下线），改单次全局打分聚类 + 弹性字数验收 + 单编单审（Two-Pass Critic）；2）补齐「科技创新」核心信源（Ars/Verge 放宽全站 + MIT Tech Review + IEEE Spectrum + Nature/Quanta），接入 Techmeme 焦点雷达，放弃匿名必 403 的 Reddit 改用 Lobsters + HN，The Batch/Import AI 调为周更补充源；3）新增 Enrich 二段正文/README 补全（引入 `trafilatura` + GitHub REST API）防摘要幻觉；4）主邮件抽象 `EmailProvider`（默认 QQ SMTP，预留 Resend 免域名切换），PushPlus 补发改为 1 条速览+目录+Pages 链接（避开 5 req/min 限频）；5）新增四层免运维自查（文末健康条 + `if: failure()` 微信告警 + Healthchecks.io 死人开关 + `state/health.json`）；6）`site/` 不提交 git、cron 改为 `47 22 * * *`（06:47 CST）、改为先用首批 8 源最快出样刊的敏捷节奏。
- 产出：同步更新 `docs/v1-spec.md`、`docs/sources-v1.md`、`decisions/2026-12-22-v1技术选型.md`、`README.md`、`HANDOFF.md`、`WORKLOG.md` 与 Obsidian vault 权威项目日志。
- 状态：v1.1 规格与选型定稿，等待按敏捷路线启动 M0 + 首批 8 源样刊闭环。

## 2026-12-23 22:08 · 首次 Push、M0 骨架搭建与 HANDOFF 持久化消除拉平
- 结论：1）已将 v1.1 文档修订提交（`2bc4ccf`）并 push 至 `origin/main`；2）搭建完整 M0 骨架（`pyproject.toml`、`config/settings.yaml`、`config/sources.yaml`、`src/aimorning/`、`templates/`、`.github/workflows/daily.yml`、`tests/test_m0_skeleton.py`），8 项离线单测 0.19s 全通过；3）新增 `decisions/2026-12-23-v1.1二轮对齐.md`（ADR-0002，同步 Obsidian `agents/decisions/`）与 `docs/research-notes.md`；4）将原 `HANDOFF.md` 归档留底至 `D:\agent-data\Obsidian\_archive\aimorning\2026-12\HANDOFF-2026-12-23.md` 并从工作区消除拉平，项目入口统一至 `README.md`、`docs/`、`decisions/`、`WORKLOG.md`。
- 产出：M0 全套骨架与测试、`decisions/2026-12-23-v1.1二轮对齐.md`、`docs/research-notes.md`、更新 `AGENTS.md`/`README.md`/`WORKLOG.md` 及 Obsidian 决策/归档/工作区登记页。
- 坑：Windows 沙箱内写 `.git/index.lock` 报 Permission denied（需 BypassSandbox 执行 git 写操作）；本机 Python 为 3.10.2，`subprocess` 传精简 `env` 会丢 `SYSTEMROOT` 触发 `_Py_HashRandomization_Init`（已改 `{**os.environ, ...}` 修复，并确保 `pyproject.toml` 兼容 `>=3.10` + `tzdata` 回退）。
- 状态：完成；等待用户检阅 M0 骨架后决定是否提交推送并启动 M1+M2 首批 8 源样刊闭环。

## 2026-12-23 23:15 · v1.2 M0 强化与独立评估预备包
- 结论：完成 v1.2 骨架强化（三轨 CI/CD `ci/daily/probe-sources.yml`、`event_store.py` 轻量 JSONL 事件溯源与投影重建、`keywords.py` 个人偏好引擎、主备信源池与停更阈值配置、邮件模板 `email.html.j2` 与独立网页主题 `templates/site/` 解耦含 `topics/feed.xml/admin.html`），并撰写不粉饰的 `docs/review-prep.md` 主动暴露 7 项潜在风险与过度设计隐患，供用户新开对话独立评估。
- 产出：新增 `event_store.py`、`keywords.py`、`config/keywords.yaml`、`templates/email.html.j2`、`templates/site/*`、`ci.yml`、`probe-sources.yml`、`docs/review-prep.md`；更新 `settings.yaml`、`sources.yaml`、`daily.yml`、`models.py`、`cli.py`、`pipeline.py`、`tests/test_m0_skeleton.py`、ADR-0002、`README.md`、`AGENTS.md` 与双端日志。
- 坑：尚未做任何真实联网实测，且引入事件溯源/三轨 CI/admin.html 后存在架构膨胀嫌疑，已全部如实写入 `docs/review-prep.md` 供第三方评审裁剪。
- 状态：完成；等待用户新开对话评估后再决定裁剪/提交与开工。

## 2026-12-26 15:25 · Phase 0 架构收敛重构（ADR-0003）
- 结论：在保留极简强类型 Event Sourcing 底座、邮件/网页模板解耦、轻量 `feed.xml.j2` 与三阶段可重放 `daily.yml` 的前提下，完成 Phase 0 收敛重构：1）删除 `templates/site/admin.html`（消除共享 Origin `localStorage` PAT 泄露隐患）、`templates/site/topics.html.j2`、`src/aimorning/keywords.py`、`config/keywords.yaml`、`docs/review-prep.md`；2）`models.py` 清理悬空字段并定义 4 个带 `schema_version` 的冻结事件（`SourceChecked` / `IssueGenerated` / `ItemPublished` / `DeliveryAttempted`）及向后/向前兼容反序列化；3）`event_store.py` 拆为 `project_{seen,sent,health}` 纯函数投影器，修复 `project_health` 同日重跑多次失败误报为连续多日失败的 Bug；4）`state.py` 删除 `prune_seen_entries` 消除双范式冲突并补齐 `stale` 停更告警；5）修复 `daily.yml` 两处 `git add` 空目录与 `git pull --rebase` 先于 `commit` 的致命 Bug，`probe-sources.yml` 移除定时 cron 改纯手动；6）新增 `tests/test_architecture_guard.py`（事件兼容、重放幂等/同日归并、AST 单向写入守卫）与 `AGENTS.md` 5 条架构红线。
- 产出：新增 `decisions/2026-12-26-v1.2收敛重构.md`、`tests/test_architecture_guard.py`；重构 `src/aimorning/{models,event_store,state,pipeline,cli}.py`、`src/aimorning/prompts/{score,write,critic}.md`、`config/{settings,sources}.yaml`、`templates/{email.html.j2,site/{base,post,index}.html.j2}`、`.github/workflows/{ci,daily,probe-sources}.yml`、`tests/test_m0_skeleton.py`、`AGENTS.md`、`README.md`、`WORKLOG.md`。
- 状态：Phase 0 离线验证通过（未推送远端）；下一步启动首批 8 源在 GitHub Actions 真实环境下的采集/正文/DeepSeek/QQ SMTP 证伪探针。

## 2026-12-26 16:15 · M1 垂直切片：4 种采集适配器与 Actions 首批 8 源探针闭环
- 结论：完成 M1 首批 8 源采集与正文抽取探针垂直切片：1）新增 `http.py`（同步 `httpx.Client` + 429/5xx 退避重试）与 `adapters.py`（`rss` / `hn_algolia` / `hf_daily_papers` 含前日回退 / `github_trending` 含 Search API 自动回退，兼容 Python 3.10 `Z` 时间戳与反爬 HTML 200 拦截页识别）；2）新增 `collect.py`（并发采集、停更 `stale` 判定、可选 `--probe-enrich` 实测 `trafilatura`/GitHub README 有效字数，将 `SourceChecked` 事件写入 `out/events-collect-*.jsonl` 严格不污染正式 `events/` 与 `state/`，并输出 `validation.{json,md}` 与 `candidates.json`）；3）接通 `pipeline.py`、`cli.py` 与 `probe-sources.yml`（默认 `batch=1`、`probe_enrich=2` 并直接输出至 GitHub Actions Step Summary）；4）安装 `.venv` 全部依赖并补充 6 份离线坏样本 Fixtures 与 `tests/test_collect.py`。
- 坑：坏样本 `rss_cloudflare_block.html` 实测暴露出 `feedparser` 解析 HTTP 200 反爬 HTML 时 `bozo=False` 但 `feed.version==""` 的隐患，已补强 `not entries and (bozo or not version)` 判错。
- 状态：19 项离线单测（含架构守卫、M0 骨架、M1 采集与坏样本）+ YAML 校验全绿；下一步推送后在 GitHub Actions 手动运行 `probe-sources.yml` 实测首批 8 源并据此启用达标源、进入探针 B（DeepSeek API）与探针 C（QQ SMTP）。

## 2026-12-26 16:52 · 探针 A 云端实测留档与 CI/版本控制治理
- 结论：1）`8a24fae` 推送后 `AImorning CI` 与 `AImorning Source Probe (Manual)`（`batch=1, probe_enrich=2`）均全绿，首批 8 源在 GitHub Actions Azure IP 上 **8/8 全部 OK**（耗时 169–1415ms，候选 35 条，MIT Tech Review / Ars Technica 正文均干净未撞付费墙）；2）人工核验表 2 抓出 2 个 Enrich 坏样本（`hacker_news` 外链命中 `JavaScript is disabled` 293 字假成功页；`Tell HN` 站内帖混入导航栏噪音），及 `ars_technica` 全站夹带导购/纪录片需在 `score.md` 过滤，已记入 `docs/sources-v1.md` 交由业务推进会话按红线先落 fixture 再修；3）完成 CI 与版本控制治理：新增 `.gitattributes` 统一 `lf`、`daily.yml` 上线前临时注释 `schedule` 消除无效每日红叉、`ci.yml` 补齐 `.github/workflows/*.yml` 校验与 `compileall`（按约定做到 MVP 再打 Tag）。
- 产出：新增 `.gitattributes`；更新 `.github/workflows/daily.yml`、`.github/workflows/ci.yml`、`docs/sources-v1.md`、`WORKLOG.md` 与 Obsidian vault 权威项目日志。
- 状态：完成并推送；业务推进会话可直接基于实测表做坏样本回归、启用首批 8 源并进入探针 B。

## 2026-12-26 17:05 · 探针 A 坏样本回归、启用首批 8 源与探针 B（DeepSeek 实测）闭环
- 结论：1）按红线先落 2 个探针 A 坏样本 Fixture（`enrich_js_disabled.html`、`hn_tell_hn.json`）并完成修复与回归：`adapters.py` 为 HN 站内帖优先保留完整 `story_text` 到 `full_text`（走 `api_story_text` 免抓导航栏噪音），`collect.py` 新增 `detect_low_quality_extract()` 拦截 `<800` 字的 `JavaScript is disabled` 等假成功拦截页（不误杀长技术文），`prompts/score.md` 增加消费导购/影视娱乐评测低分过滤规则；2）依据 2026-12-26 Actions 8/8 实测达标记录，在 `config/sources.yaml` 启用全部 8 个 `batch: 1` 信源并回填 `verified_at: "2026-12-26"`；3）实现 `src/aimorning/llm.py`（DeepSeek/OpenAI 兼容 JSON 客户端、强类型边界解析器 `parse_score_response`/`parse_write_response`、探针 B 打分 + 正文补全 + `single` vs `by_section` 写作对比），接通 `aimorning probe-llm` CLI 与手动工作流 `.github/workflows/probe-llm.yml`（结果直出 Actions Step Summary），并补齐 `llm_truncated_score.txt` 截断坏样本与 `tests/test_llm.py` 全离线测试。
- 产出：新增 `src/aimorning/llm.py`、`.github/workflows/probe-llm.yml`、`tests/test_llm.py`、`tests/fixtures/{enrich_js_disabled.html,hn_tell_hn.json,llm_truncated_score.txt}`；更新 `src/aimorning/{adapters,collect,pipeline,cli}.py`、`src/aimorning/prompts/score.md`、`config/sources.yaml`、`tests/test_collect.py`、`WORKLOG.md`。
- 状态：离线全量单测、AST 守卫、YAML 与 Python 3.10/3.12 编译全绿；下一步推送后在 GitHub Actions 手动运行 `AImorning LLM Probe B (Manual)` 实测 DeepSeek 模型名、截断情况与写作模式对比。

## 2026-12-26 17:20 · LLM 适配通用 OpenAI 兼容配置（OpenCode Go）与 json_object 自动回退
- 结论：将 LLM 接入层从 DeepSeek 官方直连升级为通用 OpenAI 兼容配置（默认 `https://opencode.ai/zen/go/v1` + `deepseek-v4.1-flash`）：1）凭据优先级 `LLM_API_KEY` > 兼容回退 `DEEPSEEK_API_KEY`，`base_url` 优先级 `--base-url` > `LLM_BASE_URL` > `settings.yaml`，`model` 优先级 `--model` > `LLM_MODEL` > `settings.yaml`；2）`OpenAICompatibleLLMClient` 在网关不支持 `response_format={"type":"json_object"}` 返回 400/422 时自动记忆并降级至纯 Prompt JSON 重试，且不吞掉 401 等鉴权错误；3）同步更新 `.env.example`、`config/settings.yaml`、`daily.yml`、`probe-llm.yml`（新增 `base_url` 输入框并透传 `secrets`/`vars`）与 `tests/test_llm.py`。
- 状态：全部离线测试、AST 守卫、YAML 与 Python 3.10/3.12 编译校验全绿，等待 CI 验货推送后运行探针 B。

## 2026-12-26 17:52 · 修复 OpenCode Go 必填会话头 `x-opencode-session`
- 结论：探针 B 实测 OpenCode Go 鉴权已通、报 `400 MissingSessionID: Request is missing x-opencode-session`。已在 `src/aimorning/llm.py` 新增按严格 hostname 匹配的 `build_default_headers()`，对 `opencode.ai` / `*.opencode.ai` 端点按单次运行客户端实例自动注入稳定且跨次唯一的 `x-opencode-session: ses_<uuid>`，非 `opencode.ai` 端点与仿冒域名不注入；同步在 `tests/test_llm.py` 补齐离线单测。
- 状态：全部 27 项离线单测与 Python 3.10/3.12 编译全绿，等待 CI 会话验货推送并重测探针 B。

## 2026-12-26 18:10 · M2 端到端 `--dry-run` 样刊闭环与双 `max_tokens` 扩容
- 结论：基于探针 B 云端实测（OpenCode Go + `deepseek-v4.1-flash` + `json_object`，Pass 0 35/35 召回 5344 tokens，Pass 1 `single` 29.2s 10/10 召回 5381 tokens 零越界），完成 M2 端到端垂直切片：1）`settings.yaml` 与 `llm.py` 定型 `single` 写作并将 `max_tokens_score` / `max_tokens_write` 统一放宽至 `16384`；2）新增 `filter.py`（24h/48h 分池、`seen` 去重、并查集预聚类、轮转截断）、`rank.py`（单次全局打分含遗漏补评 1 次 + 工作日/周末配额与一手占比替换）、`enrich.py`（并发正文/README 补全 + 僵尸/空 README 候补替换）、`summarize.py`（`single` 写作 + 弹性字数局部重写 + 趋势门槛校验）、`render.py`（Markdown / 邮件 HTML / 独立静态站全量构建）；3）打通 `pipeline.py` `run --dry-run`（输出 `out/YYYY-MM-DD.{md,html}`、`out/run-YYYY-MM-DD.json`、`out/events-YYYY-MM-DD.jsonl`，零污染 `events/state/archive/site`）与 Live `generate`→`render` 路径，并在 `daily.yml` 干跑阶段增加 Step Summary 样刊直显；4）新增 `tests/test_m2_pipeline.py` 全离线覆盖。
- 产出：新增 `src/aimorning/{filter,rank,enrich,summarize,render}.py`、`tests/test_m2_pipeline.py`；更新 `config/settings.yaml`、`src/aimorning/{llm,pipeline}.py`、`.github/workflows/daily.yml`、`WORKLOG.md`。
- 状态：全部离线测试、AST 单向写入守卫、YAML 与 Python 3.10/3.12 编译全绿；下一步切回 CI 会话跑门禁并 push，在 Actions 跑一次 `daily.yml (dry_run=true)` 审阅首份真实样刊，随后进入探针 C（QQ SMTP / Resend）与 M3 投递闭环。

## 2026-12-26 18:35 · S1 前 4 项 Bug 收口与 OpenCode Go 文档同步
- 结论：按审查清单在 S1 推送前完成全部 A 类 4 项 Bug 修复与 B3 文档同步：1）`filter.py` 新增 `exclude_seen_date`、`pipeline.py` Live 生成传入 `cfg.date`，修复同日 `--force` 重跑被当日 `state/seen.json` 误杀问题；2）`pipeline.py` Live `generate` 入口新增 `is_already_delivered` 幂等跳过（未传 `--force` 且当日已送达时 0 HTTP / 0 LLM 直接退出 0）；3）`daily.yml` 干跑分支先写 `publish_pages=false`/`should_deliver=false` 再执行 Python，确保干跑中途失败也能上传 `out/` 排障产物；4）`pipeline.py` 非 `dry_run` 调用未实现的 `stage=deliver` 改为显式返回 `EXIT_ERROR (1)` 杜绝假绿灯；5）在 `README.md` 与 ADR-0003（§4）补齐 OpenCode Go 通用 OpenAI 兼容配置、一键回切 DeepSeek 官方直连说明及 S1–S4 防偏移边界。
- 状态：全部 33 项离线单测、AST 守卫、双版本编译与 YAML 校验全绿，等待 CI 会话验货推送并触发 S1 首份云端 `--dry-run` 样刊审阅。

## 2026-12-26 21:18 · M3 投递与发布闭环（`deliver.py` + `stage=deliver`）
- 结论：按 C 类硬性契约完成 M3 投递与发布闭环（全程未改动 `templates/`，避免与并行版面打磨会话冲突；未新增第 5 个 workflow）：1）新增精炼单一职责模块 `src/aimorning/deliver.py`（`qq_smtp` 465 SSL / `resend` HTTP API 可由 `EMAIL_PROVIDER` 或 `settings.yaml` 一键切换；主邮件失败时 PushPlus 固定发 1 条免梯子自包含卡片——含今日速览 3 条 + Top 10 中文标题与一句话 `why` + Pages 链接，并校验响应体 `code == 200`；成功时 Ping `HEALTHCHECKS_PING_URL` 且心跳失败仅记 warning 不阻断退出 0；双通道失败返回 `EXIT_DELIVERY_FAILED=2`）；2）接通 `pipeline.py` 的 `_run_deliver_stage` 与 `stage=full`，严格只读检查 `state/sent.json` 幂等，所有成功/失败尝试均经 `event_store.append_event(DeliveryAttempted)` 落库并调用 `rebuild_and_write_projections` 重建投影；3）`daily.yml` 的 `deliver` job 透传可选 `EMAIL_PROVIDER`，并为「提交投递事件」步骤加 `if: always() && steps.deliver_step.outcome != 'skipped'` 确保双失败时仍持久化 `status: failed` 审计事件；4）新增 `tests/test_deliver.py` 覆盖全投递矩阵。
- 状态：全部 38 项离线单测、AST 守卫、双版本编译与 YAML 校验全绿；下一步推上远端配好发信 Secrets 与 Pages（Source=GitHub Actions）即可在 `daily.yml` 做首轮真实 Live 发布与探针 C 实测。

## 2026-12-28 10:45 · MVP 首尾体检与分支开发规范固化
- 结论：完成端到端 MVP 体检：1）`2026-12-27` 真实 Live 全链路已跑通（`3f48916` 生成归档 + Pages 部署、`366fe35` QQ SMTP 投递成功 `status: sent`），`events/2026-12/2026-12-27.jsonl` 20 条强类型事件 0 损坏行且 `rebuild_projections` 重放与磁盘 `state/{seen,sent,health}.json` 100% 字节语义一致；2）工作区未提交的新版 `templates/` 实测渲染 `2026-12-27` 真实归档通过（邮件 HTML 19,230 bytes < 100KB、网页全量生成无 `<script>`），38 项 `pytest` 与 Python 3.10/3.12 编译全绿；3）将分支开发策略写入 `AGENTS.md`（保护 `main`、`feat/fix/ui/chore` 命名、PR + CI 门禁、干净主干打 Tag、禁止开发分支改 `events/state` 防与 bot 冲突）。
- 待收尾（打 Tag 前/后）：提交当前工作区 `templates/` + `AGENTS.md` + `WORKLOG.md` 后即可在干净 `main` 上打 `v1.0.0-mvp`；随后按新分支策略推进 `feat/batch2-sources`（S3 补齐第二批信源提升一手/分析占比）与 `chore/enable-daily-schedule`（S4 开启 `daily.yml` 每日 06:47 CST 定时进入 14 天试运行）。

## 2026-12-28 20:55 · v2 架构对齐、Horizon 2.0 调研审查与 TDD 迭代蓝图持久化（ADR-0004）
- 结论：逐项审查 `Horizon 调研报告.md` 及用户核心评注，确立 AImorning v2.0→v2.1 升级路径：1）守住已有 4 大优势（`--dry-run` 零副作用、Event Sourcing 跨运行记忆、`Asia/Shanghai` 时区、先筛选后全源 Enrich）；2）以「证据前置 + 有限 3 阶段漏斗 + 确定性校验」平衡信息失真与 AI Slop；3）冻结四段式配置 Schema（Pydantic v2 `extra="forbid"` + `validate-config`）、去依赖化单层熔断 `LLMRouter`（SDK `max_retries=0` 根治 4×~12× 放大）、适配器/抽取器注册表 + 首中尾长文采样、3 套内置 Processing Profiles + 省钱两级批量路由、三层全局跨板块去重（激活 `resonance_count` 与辅源合并）+ 四重防垄断配额、零 Token 本地 JSON 历史检索 + 只纠偏不润色的 Critic、以及 `aimorning.ops` 控制面（为 v2.1 本机 `stdio` MCP 与 DSH 插件奠基）；4）拆分为 V2-S0 ~ V2-S8 九个独立 TDD 垂直切片供主推进会话按红绿重构节奏施工。
- 产出：新增 `E:\project\AImorning\decisions\2026-12-28-v2架构升级与Horizon借鉴.md`（ADR-0004，同步 Obsidian vault）、`E:\project\AImorning\docs\v2-iteration-plan.md`；更新 `AGENTS.md`、`README.md`、`WORKLOG.md` 与 vault 权威项目日志。
- 坑：未执行任何 Git 写操作（严格遵守单 CI 调度会话收口规则）；`V2-S0`（`batch=2` 实测 + Golden Eval Set 沉淀）应先于大规模 v2 重构合入。
- 状态：完成；主推进会话可直接按 `docs/v2-iteration-plan.md` 启动 `V2-S0` / `V2-S1`。

## 2026-12-28 21:15 · V2-S1 垂直切片完成：四段式配置 Schema 强校验、`validate-config` 与语言口径锁死
- 结论：严格按 TDD（先写 `tests/test_config_schema.py` 确认 RED → 最小实现 GREEN → 清理重复并全仓消除裸 `settings.get`）完成 `V2-S1` 切片：1）新增 `src/aimorning/config_schema.py`（Pydantic v2 `extra="forbid"` + `frozen=True`），将 `config/settings.yaml` 升级为 `schema_version: 2` 四段式结构（`collection` / `processing` / `digest` / `runtime`），残留 v1 顶层旧键立即报明确迁移提示；2）实现 `${ENV_VAR}` 展开（空串/纯空白统一判缺失）与 `restore_env_refs()` 占位符还原；3）锁死 `digest.locale`（`zh`/`zh-CN`/`zh-Hans` 统一归口 `zh-CN` 固定中文文案），正式接入 `digest.synthesis.{brief_mode,trend_mode}` 至 `summarize.py`；4）新增零网络零 Token CLI `aimorning validate-config [--check-env] [--json]` 并接入 `.github/workflows/ci.yml`；5）全仓 `collect/filter/rank/enrich/summarize/render/deliver/llm/pipeline` 全部改消费强类型 `AppConfig`（裸 `settings.get(` 归零）。
- 状态：44 项 `pytest`（含 AST 单向写入守卫与 6 项 V2-S1 新单测）、`validate-config`、Python 3.10/3.12 `compileall`、YAML 与密钥扫描全绿，已达 CI 标准；交由 CI / 版本控制会话切分支 `feat/v2-config-schema`（注意当前工作区还含之前未提交的 v2 规划文档，建议先单独提交文档或一并规划）、推送并跑云端 CI。

## 2026-12-28 21:30 · V2-S2 垂直切片完成：多 Provider `LLMRouter`、单层熔断防放大、安全护栏与 CI SHA Pin
- 结论：严格按 TDD（先落 `tests/test_llm_router.py` 与 `tests/test_security.py` 确认 RED → 最小实现 GREEN → 清理硬编码与旧客户端）完成 `V2-S2` 切片：1）新增 `src/aimorning/llm_router.py` 声明式多 Provider `LLMRouter`（SDK 层锁死 `max_retries=0` 根治 4×~12× 放大；`401/402/403` 0 重试即熔断、`400/422` 不支持 `json_object` 粘性降级重试 1 次、`429/5xx/timeout` 单层退避并在阈值熔断切备用 Provider；支持声明式 `headers` 与 `${RUN_SESSION_ID}` 单次运行稳定会话注入），彻底删除 `llm.py` 内 `is_opencode_base_url()` 与 `OpenAICompatibleLLMClient` 硬编码；2）`config_schema.py` 与 `config/settings.yaml` 升级为 `processing.llm.providers[]`、`circuit_breaker_threshold`、`max_retries_per_provider` 及 `RUNTIME_PLACEHOLDERS` 免检白名单；3）新增 `src/aimorning/security.py` 并接入 `http.py`（`SafeHTTPClient` 跨源重定向剔除敏感头 + SSRF IPv4/IPv6/回环/元数据/DNS 校验）与 `prompts/{score,write,critic}.md`（统一注入 `UNTRUSTED_INPUT_RULE`）；4）`.github/workflows/{ci,daily,probe-sources,probe-llm}.yml` 全部第三方 Action Pin 至经 `git ls-remote` 核验的 40 位 Commit SHA，`ci.yml` 补齐 `ghp_/gho_/Bearer/PUSHPLUS_TOKEN` 扩展密钥扫描。
- 产出：新增 `src/aimorning/{llm_router,security}.py`、`tests/test_{llm_router,security}.py`；更新 `src/aimorning/{config_schema,http,llm,pipeline}.py`、`src/aimorning/prompts/{score,write,critic}.md`、`config/settings.yaml`、`.github/workflows/{ci,daily,probe-sources,probe-llm}.yml`、`tests/test_{config_schema,llm}.py`、`WORKLOG.md`。
- 状态：50 项 `pytest`、Python 3.10/3.12 编译、`validate-config`、YAML 与扩展密钥扫描全绿，已达 CI 标准；交由 CI / 版本控制会话切分支 `feat/v2-llm-router`、推送并跑云端 CI。

## 2026-12-30 13:00 · V2-S3 垂直切片完成：Adapter/Extractor Protocol 注册表与长文首中尾采样
- 结论：在 `V2-S2` 合入 `main`（`2768bbe`）后，严格按 TDD（先落 `tests/test_registries.py` 确认 RED → 最小实现 GREEN → 合并 `collect.py`/`enrich.py` 重复抽取逻辑）完成 `V2-S3` 切片：1）新增 `src/aimorning/sampling.py`，实现 Head+Middle+Tail 结构化长文采样（保留首 50% / 中 25% / 尾 25%，长文必带 `[已截断：原文共 N 字，已保留首/中/尾关键段]` 且总长严格 `<= max_chars`，短文原样不加标记）并统一托管网页低质/反爬检测；2）新增 `src/aimorning/registries.py`，定义 `SourceAdapter` / `ContentExtractor` Protocol 与 `SourceAdapterRegistry` / `ContentExtractorRegistry`（内置注册 `rss`/`hn_algolia`/`hf_daily_papers`/`github_trending` 适配器及 `api_native → github_readme → trafilatura` 有序抽取链，全链接入 SSRF 校验、反爬拦截与结构化采样）；3）重构 `collect.py` 彻底消除 `adapter == ...` 硬编码分支（净减 136 行），重构 `enrich.py` 直接消费强类型 `ExtractResult` 与按源 `source_extractors` 声明；4）`config_schema.py` 的 `SourceConfig` 开放可选 `extractor` 字段并让 `validate-config` 校验 `adapter`/`extractor` 均已在注册表登记（严守红线 #3，未提前写入属 V2-S4 的 `profile` 字段）。
- 产出：新增 `src/aimorning/{sampling,registries}.py`、`tests/test_registries.py`；更新 `src/aimorning/{adapters,collect,enrich,config_schema,pipeline}.py`、`WORKLOG.md`。
- 状态：56 项 `pytest`、Python 3.10/3.12 编译、`validate-config`、YAML 与扩展密钥扫描全绿，地基三切片（S1–S3）全部收官；交由 CI / 版本控制会话切分支 `feat/v2-source-extractor-registry`、推送并合入 `main`。

## 2026-12-30 13:15 · V2-S4 垂直切片完成：Processing Profiles、省钱两级路由与严格打分契约
- 结论：在 `V2-S3` 合入 `main`（`b03159d`）后，严格按 TDD（先落 `tests/test_profiles.py` 与 `tests/test_scoring_contract.py` 确认 RED → 最小实现 GREEN → 复用共享权重模型与簇统计纯函数 Refactor）完成 `V2-S4` 切片：1）新增 3 套内置画像 `profiles/{ai-news,tech-deep,github-repo}/{profile.json,analysis.md,enrichment.md}`（强 Schema `extra="forbid"` + 权重和=1.0 + 粗筛仅元数据不因细节不足扣分声明 + 正反例 + AI Slop 禁词表 + `UNTRUSTED_INPUT_RULE`）；2）新增 `src/aimorning/profiles.py`，实现基于包/仓库/wheel 多级相对路径解析（脱离 `Path.cwd()` 依赖）与 `is_relative_to()` 路径穿越防护，并在 `pyproject.toml` 注册 `profiles` 打包数据；3）升级 `config/settings.yaml`（`processing.profiles.<id>` 运行时调参覆写）与 `config/sources.yaml`（单一板块信源静态绑定 `profile`），`validate-config` 同步校验 `profile_id` 存在性与非 `mixed` 板块一致性；4）实现省钱两级路由与分桶批量打分（静态绑定源零 Token 路由，仅 `mixed` 源一次批量调用同时输出 `profile_id` 与分数，单轮总调用 ≤4 次）；5）堵死打分软化点 A & B：`parse_strict_score()` 严拒 `bool`/`NaN`/`Inf`/非数值，明确区分 `0.0`（有效低分）与 `None`（解析失败），`passes_score_threshold()` 在任何阈值（含 `None`）下绝不放行 `parse_failed` / `score=None`，仅全量失败抛 `ScoringFailedError`、部分失败记告警安全跳过。
- 产出：新增 `profiles/{ai-news,tech-deep,github-repo}/{profile.json,analysis.md,enrichment.md}`、`src/aimorning/profiles.py`、`tests/test_{profiles,scoring_contract}.py`；更新 `pyproject.toml`、`config/{settings,sources}.yaml`、`src/aimorning/{models,config_schema,llm,rank,pipeline}.py`、`src/aimorning/prompts/score.md`、`tests/test_m2_pipeline.py`、`WORKLOG.md`。
- 状态：66 项 `pytest`、Python 编译、`validate-config`、YAML 与扩展密钥扫描全绿，已达 CI 标准；交由 CI / 版本控制会话切分支 `feat/v2-processing-profiles`、推送并合入 `main`。

## 2026-12-30 19:15 · v2 中盘独立工程体检、真 Bug 清单与多轮重构指南落盘
- 结论：完成全仓源码、配置、文档与 `12-27`/`12-28` 两期真实早报及事件日志独立审查，定位 18 项问题（7 个真实链路/选品/健康/安全 Bug、6 类死配置与过胖模块膨胀、5 项过期文档与 `V2-S0` 云端实证断层），并确认 3 项拍板基线：1）保留 ADR-0004 用户评注远期目标但重排到 `V2-S0` 16 源实证达标之后，且严守红线 #3 清退未接消费端的抢跑预埋字段；2）激活 `sources.yaml` 的 `weight` 参与过线候选 `ranking_score` 排序；3）新增非 GitHub 单源入选硬上限（工作日 3 / 周末 2，不足 `min` 保底时两阶段放宽）。
- 产出：新增 `E:\project\AImorning\docs\v2-refactor-and-quality-guide.md`（含 18 项问题根因与优雅代码解法、4 轮渐进重构路线图、二阶演进可能性、8 条代码品味准则及新会话即拷即用提示词）；同步更新双端 `WORKLOG`。
- 状态：审查与重构蓝图就绪（零 Git 写操作、零模板改动、全量门禁全绿），交由新开开发会话从 Round 1 按 TDD 逐轮落地。
