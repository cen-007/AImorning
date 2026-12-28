# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- 推送：QQ 邮箱为主（预留 Resend 配置切换）；仅主邮件失败时用 PushPlus 补发「1 条免梯子自包含卡片（速览 3 条 + Top 10 标题与 why + Pages 链接）」
- 调度：GitHub Actions，每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前送达，接受 ±20 分钟
- 存档：`archive/YYYY-MM/YYYY-MM-DD.{md,json}` + GitHub Pages（每次全量构建，不提交 `site/`）
- 自查：文末 1 行健康条 + 失败 PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源体检
- 仓库：`AImorning`（public）

## 当前状态（2026-12-26）

- **Phase 0 收敛 + M1/M2/M3 全链路代码完成（待云端探针 C 实测发信）**：
  - **探针 A（云端实测通过）**：首批 8 源在 GitHub Actions 上 **8/8 全部通过**并已启用，2 个真实 Enrich 坏样本（`JavaScript is disabled` 假成功页、`Tell HN` 站内帖）已落盘回归修复；
  - **探针 B（云端实测通过）**：LLM 层已升级为**通用 OpenAI 兼容接口**（默认对接 OpenCode Go：`https://opencode.ai/zen/go/v1` + `deepseek-v4.1-flash` + 自动注入 `x-opencode-session` + `json_object` 自动回退），同时支持通过环境变量 `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY`（兼容回退 `DEEPSEEK_API_KEY`）一键回切 DeepSeek 官方直连；实测 Pass 0 35/35 召回，Pass 1 `single` 写作 29.2s 10/10 召回零越界，双 `max_tokens` 已放宽至 `16384`；
  - **M2/M3 端到端闭环**：`collect → filter → rank → enrich → summarize(single) → render → deliver` 全链路打通；`deliver.py` 实现 `qq_smtp` / `resend` 双通道切换、PushPlus 免梯子自包含单条补发卡片、Healthchecks.io 心跳与 `DeliveryAttempted` 事件投影（退出码 `0/2` 契约 + 同日幂等）；
- **下一步（S2 实测 → S3 → S4）**：通过 `daily.yml` 实测发信与 GitHub Pages 部署（探针 C）→ S3 探测启用 `batch=2` 补齐三板块配额 → S4 开启每日定时上线。

## 文档

| 文档 | 用途 |
|---|---|
| [AGENTS.md](AGENTS.md) | 项目入口索引与 5 条《架构红线（防偏移）》 |
| [docs/v1-spec.md](docs/v1-spec.md) | v1 规格基线：目标、流水线、输出、四层自查、Secrets 与验收 |
| [docs/sources-v1.md](docs/sources-v1.md) | 核心信源矩阵（含首批 8 个敏捷源与备选池）与验证清单 |
| [docs/research-notes.md](docs/research-notes.md) | 第一轮竞品底稿、第二轮实证调研要点与不可逾越红线 |
| [decisions/2026-12-22-v1技术选型.md](decisions/2026-12-22-v1技术选型.md) | ADR-0001：运行时、依赖、模块、LLM/Enrich/Critic 契约与测试 |
| [decisions/2026-12-23-v1.1二轮对齐.md](decisions/2026-12-23-v1.1二轮对齐.md) | ADR-0002：二轮调研痛点、用户决策与否决方案 |
| [decisions/2026-12-26-v1.2收敛重构.md](decisions/2026-12-26-v1.2收敛重构.md) | ADR-0003：Phase 0 收敛重构、极简强类型 Event Sourcing 与 CI Bug 修复 |
| [decisions/2026-12-28-v2架构升级与Horizon借鉴.md](decisions/2026-12-28-v2架构升级与Horizon借鉴.md) | ADR-0004：对标 Horizon 2.0 的 v2 架构决策、评注审查与安全/防偏移边界 |
| [docs/v2-iteration-plan.md](docs/v2-iteration-plan.md) | v2 敏捷 TDD 垂直切片蓝图（V2-S0 ~ V2-S8，供主推进会话直接施工） |
| [WORKLOG.md](WORKLOG.md) | 工作日志（共享 vault 项目日志页的普通镜像；权威实体在 Obsidian vault） |

## 仓库结构速览（v1.2 · M2 闭环）

```text
AImorning/
  pyproject.toml                  # 6 个运行时依赖（含 trafilatura）+ pytest，兼容 Python >=3.10
  .env.example / .gitignore / .gitattributes
  config/
    settings.yaml                 # 通用 OpenAI 兼容 LLM（默认 OpenCode Go）/ 配额 / 健康止损 / 渲染 / 交付
    sources.yaml                  # 16 核心源（batch 1 的 8 源已实测启用）+ 3 备选源
  src/aimorning/
    __main__.py  cli.py           # run --stage / collect / probe-llm / rebuild-state / trace
    models.py                     # 业务数据契约 + 4 个强类型不可变 Event 与向后兼容反序列化
    event_store.py                # Append-Only JSONL 事件溯源 + 纯函数投影（同日归并）
    http.py  adapters.py          # 统一 HTTP 重试客户端 + rss/hn_algolia/hf_daily_papers/github_trending
    collect.py  filter.py         # 并发采集、反爬假成功拦截、24h/48h 分池与并查集预聚类
    llm.py  rank.py               # 通用 OpenAI 兼容客户端（OpenCode Go / DeepSeek 可切）+ Pass 0 选品
    enrich.py  summarize.py       # 并发正文/README 补全（僵尸仓替换）+ single 模式写作与局部重写
    render.py  deliver.py         # Markdown/邮件 HTML/独立静态站渲染 + QQ SMTP/Resend/PushPlus/心跳投递
    pipeline.py                   # 端到端分阶段编排（generate / render / deliver / full）与单向 ES 落盘
    envfile.py  logging_setup.py  # 零依赖 .env 解析 + 敏感凭据自动脱敏
    normalize.py  state.py        # URL/标题归一 / 派生状态只读查询与原子写盘 / 7 日体检
    prompts/                      # score.md / write.md / critic.md（与 models.py 1:1 对齐）
  templates/
    email.html.j2                 # 保守邮件专用内联模板（<100KB，与网页解耦）
    site/                         # 独立网页主题：base/post/index/feed.xml/style.css
  .github/workflows/
    ci.yml                        # Push/PR 门禁（YAML + compileall + 单测 + Golden 模板 + 架构守卫 + 密钥扫描）
    daily.yml                     # 三阶段发布（S4 上线前暂挂 schedule，支持 dry-run Step Summary 直显）
    probe-sources.yml             # 手动触发信源探针（workflow_dispatch）
    probe-llm.yml                 # 手动触发 LLM 探针 B（workflow_dispatch）
  tests/
    fixtures/                     # 离线测试样本与真实坏样本回归（CF 拦截页 / JS 禁用页 / Tell HN / 截断 JSON）
    test_m0_skeleton.py           # M0 骨架与 Golden 模板门禁
    test_architecture_guard.py    # 事件强类型/版本兼容、重放幂等与 AST 单向写入守卫
    test_collect.py               # M1 采集适配器与探针 A 坏样本回归
    test_llm.py                   # 通用 OpenAI 兼容客户端、会话头与探针 B 单测
    test_m2_pipeline.py           # M2 端到端 dry-run / Live generate+render / 幂等守卫单测
    test_deliver.py               # M3 投递通道、PushPlus 自包含卡片、退出码 0/2 与事件投影单测
```

### LLM 端点切换说明（OpenCode Go ↔ DeepSeek 官方直连）

默认配置指向 OpenCode Go（`config/settings.yaml`：`base_url=https://opencode.ai/zen/go/v1`，`model=deepseek-v4.1-flash`，代码自动按单次运行注入 `x-opencode-session` 并在网关不支持 `json_object` 时自动回退）。如需一键回切 DeepSeek 官方直连或其他 OpenAI 兼容网关，无需改代码，仅配置环境变量（或在 GitHub Repository Secrets/Variables 中设置）即可覆盖：

- `LLM_API_KEY`（优先级高于兼容项 `DEEPSEEK_API_KEY`）
- `LLM_BASE_URL`（如 `https://api.deepseek.com`；非 `opencode.ai` 域名自动不注入会话头）
- `LLM_MODEL`（如 `deepseek-flash` / `deepseek-chat`）

### 本地快速验证（离线）

```powershell
# 查看 CLI 帮助
$env:PYTHONPATH="src"; python -m aimorning --help

# 运行全部离线单元测试（无需额外安装依赖即可跑通，Python 3.10+）
python -m unittest discover -s tests -v

# 安装完整开发依赖并运行 pytest（进入 M1+M2 开发时）
pip install -e ".[dev]"
pytest -q
```

## v1.1 核心规格速览

- 工作日 16–20 条：AI 6–8、科技创新 5–7、GitHub 5
- 周末由 LLM 按素材密度自动挑重点：每类 3–5 条，总量不超过 10 条
- 信源分层：官方一手 > 英文科技/工程分析 & Techmeme 雷达 > 社区信号（HN/Lobsters/HF/GitHub） > 中文补漏（默认 0–2 条）
- 流水线：元数据采集 → 预筛去重 → OpenAI 兼容 LLM（默认 OpenCode Go `deepseek-v4.1-flash`，可一键回切官方 DeepSeek）全局打分聚类 → 入围项正文/README 补全（`trafilatura`/GitHub API）→ `single` 模式正文写作（Pass 2 Critic 默认关闭按需开启）
- 结构：今日速览 → AI → 科技创新 → GitHub → 趋势观察（有信号才写）→ 文末健康条
- 去重：同一事件只出现一次，优先链接一手原文
- 推送：QQ 邮箱 HTML 全文（可切 Resend）；失败时 PushPlus 发 1 条速览+目录+Pages 链接
- 存档：公开仓库 `archive/YYYY-MM/YYYY-MM-DD.{md,json}` + 最简 GitHub Pages（构建期生成，不入库）
- 验收：连续 14 天送达率 ≥90%、重复事件 0、一手/准一手 ≥60%、15 分钟内读完
