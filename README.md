# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- 推送：QQ 邮箱为主（预留 Resend 配置切换）；仅主邮件失败时用 PushPlus 补发「1 条速览 + 目录 + Pages 全文链接」
- 调度：GitHub Actions，每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前送达，接受 ±20 分钟
- 存档：`archive/YYYY-MM/YYYY-MM-DD.{md,json}` + GitHub Pages（每次全量构建，不提交 `site/`）
- 自查：文末 1 行健康条 + 失败 PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源体检
- 仓库：`AImorning`（public）

## 当前状态（2026-12-26）

- **Phase 0 架构收敛完成（ADR-0003）**：保留极简强类型 Event Sourcing 底座、邮件/网页解耦模板与三阶段可重放 `daily.yml`；已删除 `admin.html`、`topics.html.j2`、`keywords.{py,yaml}`、`docs/review-prep.md`，修复同日重跑健康投影误报与 `daily.yml` Git 提交流程 Bug，并补齐防 AI 偏移架构守卫测试
- **离线验证通过**：M0 骨架、Golden 模板门禁与架构守卫测试在 Python 3.10+ 全绿；**尚未编写真实网络抓取/LLM/发信代码，尚未实测**
- **下一步**：启动首批 8 源在 GitHub Actions 真实网络环境下的采集/正文抽取/DeepSeek/QQ SMTP 最小探针证伪，再进入 M1+M2 业务实现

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
| [WORKLOG.md](WORKLOG.md) | 工作日志（共享 vault 项目日志页的普通镜像；权威实体在 Obsidian vault） |

## M0 骨架速览（v1.2 收敛版）

```text
AImorning/
  pyproject.toml                  # 6 个运行时依赖（含 trafilatura）+ pytest，兼容 Python >=3.10
  .env.example / .gitignore
  config/
    settings.yaml                 # LLM / 配额 / 健康止损 / 90 天扫描 / 渲染 / 交付
    sources.yaml                  # 16 核心源（batch 1/2）+ 3 备选源（实测前均为 enabled: false）
  src/aimorning/
    __main__.py  cli.py           # run --stage / collect / rebuild-state / trace
    models.py                     # 业务数据契约 + 4 个强类型不可变 Event 与向后兼容反序列化
    event_store.py                # Append-Only JSONL 事件溯源 + 纯函数投影（同日归并）
    envfile.py  logging_setup.py  # 零依赖 .env 解析 + 敏感凭据自动脱敏
    normalize.py  state.py        # URL/标题归一 / 派生状态只读查询与原子写盘 / 7 日体检
    pipeline.py                   # 分阶段编排骨架与 dry-run 隔离契约（待接入 M1+M2 业务模块）
    prompts/                      # score.md / write.md / critic.md（与 models.py 1:1 对齐）
  templates/
    email.html.j2                 # 保守邮件专用内联模板（<100KB，与网页解耦）
    site/                         # 独立网页主题：base/post/index/feed.xml/style.css
  .github/workflows/
    ci.yml                        # Push/PR 门禁（YAML + 单测 + Golden 模板 + 架构守卫 + 密钥扫描）
    daily.yml                     # 06:47 CST 三阶段发布（归档部署 Pages → 发信 + 单阶段重放 + 告警）
    probe-sources.yml             # 手动触发信源探针（workflow_dispatch）
  tests/
    test_m0_skeleton.py           # 离线单测与 Golden 模板门禁
    test_architecture_guard.py    # 事件强类型/版本兼容、重放幂等与 AST 单向写入守卫
```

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
- 流水线：元数据采集 → 预筛去重 → `deepseek-flash` 全局打分聚类 → 入围项正文/README 补全（`trafilatura`/GitHub API）→ 正文写作（Pass 2 Critic 默认关闭按需开启）
- 结构：今日速览 → AI → 科技创新 → GitHub → 趋势观察（有信号才写）→ 文末健康条
- 去重：同一事件只出现一次，优先链接一手原文
- 推送：QQ 邮箱 HTML 全文（可切 Resend）；失败时 PushPlus 发 1 条速览+目录+Pages 链接
- 存档：公开仓库 `archive/YYYY-MM/YYYY-MM-DD.{md,json}` + 最简 GitHub Pages（构建期生成，不入库）
- 验收：连续 14 天送达率 ≥90%、重复事件 0、一手/准一手 ≥60%、15 分钟内读完
