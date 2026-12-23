# AImorning

每天早上的中文 AI 早报：AI 动态、科技创新、GitHub 值得关注的项目。

- 推送：QQ 邮箱为主（预留 Resend 配置切换）；仅主邮件失败时用 PushPlus 补发「1 条速览 + 目录 + Pages 全文链接」
- 调度：GitHub Actions，每天 06:47 CST（`47 22 * * *` UTC）触发，目标 08:00 前送达，接受 ±20 分钟
- 存档：`archive/YYYY-MM-DD.md` + GitHub Pages（每次全量构建，不提交 `site/`）
- 自查：文末 1 行健康条 + 失败 PushPlus 微信告警 + Healthchecks.io 死人开关 + 7 日信源体检
- 仓库：`AImorning`（public）

## 当前状态（2026-12-23）

- **v1.2 架构强化完成（待新对话独立评估）**：已落地三轨 CI/CD、JSONL 事件溯源、个人关键词规则、主备信源配置、邮件/网页模板彻底解耦与纯静态 `admin.html` 雏形
- **离线验证通过**：M0 骨架及 Golden 模板门禁测试全绿；**尚未编写真实网络抓取/LLM/发信代码，尚未实测**
- **下一步**：先基于 [docs/review-prep.md](docs/review-prep.md) 在新对话做一次不粉饰的独立架构评估与必要裁剪，再启动首批 8 源实测

## 文档

| 文档 | 用途 |
|---|---|
| [docs/review-prep.md](docs/review-prep.md) | **独立评估预备包（坦诚版）**：真实进度、7 大待拷打风险与新对话评审 Prompt |
| [docs/v1-spec.md](docs/v1-spec.md) | v1 规格基线：目标、流水线、输出、四层自查、Secrets 与验收 |
| [docs/sources-v1.md](docs/sources-v1.md) | 核心信源矩阵（含首批 8 个敏捷源与备选池）与验证清单 |
| [docs/research-notes.md](docs/research-notes.md) | 第一轮竞品底稿、第二轮实证调研要点与不可逾越红线 |
| [decisions/2026-12-22-v1技术选型.md](decisions/2026-12-22-v1技术选型.md) | ADR-0001：运行时、依赖、模块、LLM/Enrich/Critic 契约与测试 |
| [decisions/2026-12-23-v1.1二轮对齐.md](decisions/2026-12-23-v1.1二轮对齐.md) | ADR-0002：二轮调研痛点、用户决策、v1.2 强化补充与否决方案 |
| [WORKLOG.md](WORKLOG.md) | 工作日志（共享 vault 项目日志页的普通镜像；权威实体在 Obsidian vault） |

## M0 骨架速览（v1.2）

```text
AImorning/
  pyproject.toml                  # 6 个运行时依赖（含 trafilatura）+ pytest
  .env.example / .gitignore
  config/
    settings.yaml                 # LLM 分层路由 / 配额 / 三级容错 / 热点 / 冷热分层 / 交付
    sources.yaml                  # primary (16) + backup (3)，含 expected_max_stale_days
    keywords.yaml                 # 个人偏好规则（+ 加权 / ! 排除 / track 追踪 / @ 上限）
  src/aimorning/
    __main__.py  cli.py           # run --stage / collect / rebuild-state / trace
    models.py                     # 强契约序列化（schema_version / tags / evolution_badge）
    event_store.py                # Append-Only JSONL 事件溯源 + 坏行容错 + 状态投影重建
    keywords.py                   # 个人关键词规则引擎
    envfile.py  logging_setup.py  # 零依赖 .env 解析 + 敏感凭据自动脱敏
    normalize.py  state.py        # URL/标题归一 / 原子 JSON / 幂等 / 7 日信源体检
    pipeline.py                   # v1.2 分阶段编排骨架（待 M1+M2 接入真实实现）
    prompts/                      # score.md / write.md / critic.md
  templates/
    email.html.j2                 # 保守邮件专用内联模板（<100KB，与网页解耦）
    site/                         # 独立网页主题：base/post/index/topics/feed.xml/style.css/admin.html
  .github/workflows/
    ci.yml                        # Push/PR 门禁（YAML + 单测 + Golden 模板 + 密钥扫描）
    daily.yml                     # 06:47 CST 发布（先 Pages 后发信 + 分阶段重放 + failure 告警）
    probe-sources.yml             # 每周日全量信源巡检
  tests/test_m0_skeleton.py       # 离线单测 + 事件溯源/坏行/Golden 模板门禁测试
```

### 本地快速验证（离线）

```powershell
# 查看 CLI 帮助
$env:PYTHONPATH="src"; python -m aimorning --help

# 运行 M0 离线单元测试（无需额外安装依赖即可跑通）
python -m unittest discover -s tests -v

# 安装完整开发依赖并运行 pytest（进入 M1+M2 开发时）
pip install -e ".[dev]"
pytest -q
```

## v1.1 速览

- 工作日 16–20 条：AI 6–8、科技创新 5–7、GitHub 5
- 周末由 LLM 按素材密度自动挑重点：每类 3–5 条，总量不超过 10 条
- 信源分层：官方一手 > 英文科技/工程分析 & Techmeme 雷达 > 社区信号（HN/Lobsters/HF/GitHub） > 中文补漏（默认 0–2 条）
- 流水线：元数据采集 → 预筛去重 → `deepseek-flash` 单次全局打分聚类 → 入围项正文/README 补全（`trafilatura`/GitHub API）→ 单编单审写作
- 结构：今日速览 → AI → 科技创新 → GitHub → 趋势观察（有信号才写）→ 文末健康条
- 去重：同一事件只出现一次，优先链接一手原文
- 推送：QQ 邮箱 HTML 全文（可切 Resend）；失败时 PushPlus 发 1 条速览+目录+Pages 链接
- 存档：公开仓库 Markdown + 最简 GitHub Pages（构建期生成，不入库）
- 验收：连续 14 天送达率 ≥90%、重复事件 0、一手/准一手 ≥60%、15 分钟内读完
