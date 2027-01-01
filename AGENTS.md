# AGENTS.md — AImorning

共享底座（先读）：`D:\agent-data\Obsidian\agents\AGENTS.md`

现行权威规格与架构真源：
- 项目门面与运行指引：`README.md`
- 四段式强类型配置契约：`src/aimorning/config_schema.py`、`config/settings.yaml`、`config/sources.yaml`
- 现行架构决策：`decisions/2026-12-26-v1.2收敛重构.md`（ADR-0003）、`decisions/2026-12-28-v2架构升级与Horizon借鉴.md`（ADR-0004）
- 二轮迭代与实证蓝图：`docs/v2-iteration-plan.md`、`docs/v2-refactor-and-quality-guide.md`
- 信源矩阵与实测记录：`docs/sources-v1.md`、`docs/research-notes.md`
- 历史基线参考（已封存，勿照抄旧配置键与旧路径）：`docs/v1-spec.md`、`decisions/2026-12-22-v1技术选型.md`（ADR-0001）、`decisions/2026-12-23-v1.1二轮对齐.md`（ADR-0002）
- 项目日志：`WORKLOG.md`（普通镜像；权威实体 `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`）

## 架构红线（防偏移）

1. **Event Sourcing 单向数据流**：所有状态变更只能通过 `event_store.append_event(TypedEvent)` 追加不可变事实，再经纯函数投影写入 `state/{seen,sent,health}.json`；严禁任何业务模块直接修改 `state/*.json` 或绕过 `event_store.py` 写 `events/`。
2. **强类型事件与版本兼容**：事件必须为 `models.py` 中注册的冻结 dataclass 且带 `schema_version`；反序列化必须忽略未知字段、可选字段补默认值，确保历史 JSONL 永不因演进变成损坏行。
3. **禁止空转字段与死配置**：未同步接入生产端与消费端的模型字段、模板分支、配置开关一律不得提前写入代码。
4. **Python `>=3.10` 与 Windows 兼容**：所有源码统一 `from __future__ import annotations`，禁用 3.11+ 独占特性（`typing.Self`、`StrEnum`、`tomllib`），路径用 `pathlib.Path`，时区通过 `normalize.get_shanghai_tz()` 安全回退。
5. **垂直切片与坏样本回归**：每次只实现并验证一个端到端垂直闭环；实测或线上遇到的坏样本（反爬页、畸形 RSS、异常 JSON）必须先脱敏落入 `tests/fixtures/` 形成回归测试，再修复实现。

## 分支开发规范

1. **保护 `main` 主干（GitHub Flow，不建长期 `dev` 总线）**：禁止直接在 `main` 上做日常功能/版面开发，也不维护长期 `dev` 总线；`main` 仅作为稳定发布基线及 `daily.yml` 自动提交 `archive/`、`events/`、`state/` 的目标分支。
2. **短期特性分支命名**：所有改动必须先同步最新 `origin/main` 后切短期独立分支，完成一个垂直切片即合入并删除，统一命名：`feat/<主题>`、`fix/<问题>`、`ui/<版面>`、`chore/<维护>`。
3. **单 CI 调度会话收口 Git 写操作**：所有分支切换、同步、CI 验货、提交、推送、合入、打 Tag 与分支清理统一由 **CI / 版本控制会话** 执行；业务/前端开发会话只专注改代码与跑本地测试，**严禁在共享工作区内自行执行 `git checkout`/`commit`/`push`**，避免单目录多会话互相踩脚。
4. **多会话并行必须 `git worktree` 隔离**：如确需前后端多会话同时编码，由 CI 调度会话通过 `git worktree` 分配独立物理目录与独立分支，完成后统一跑 CI、按顺序合入 `main` 并回收 worktree。
5. **对齐最新 `main` + CI 全绿合入**：推送特性分支即自动触发 `AImorning CI`（YAML、`validate-config`、`compileall`、`pytest` 含架构守卫与密钥扫描）；合入 `main` 前须先对齐最新 `origin/main`（消化 `github-actions[bot]` 每日归档）并确保 CI 全绿。
6. **干净主干打 Tag**：里程碑版本仅在工作区干净且 CI 全绿的 `main` 上打语义化 Tag（如 `v1.0.0-mvp`、`v1.0.0`、`v2.0.0`），禁止在未合并分支或脏工作区打正式版本。
7. **避免与日常归档冲突**：开发分支严禁提交 `out/`、`site/`，且不得手动修改 `events/`、`state/`（由 `daily.yml` 在 `main` 独占维护）。
