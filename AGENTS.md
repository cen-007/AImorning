# AGENTS.md — AImorning

共享底座（先读）：`D:\agent-data\Obsidian\agents\AGENTS.md`

项目入口：`README.md`
冻结规格：`docs/v1-spec.md`
候选信源：`docs/sources-v1.md`
调研与红线：`docs/research-notes.md`
架构决策：`decisions/2026-12-22-v1技术选型.md`、`decisions/2026-12-23-v1.1二轮对齐.md`、`decisions/2026-12-26-v1.2收敛重构.md`
项目日志：`WORKLOG.md`（普通镜像；权威实体 `D:\agent-data\Obsidian\agents\journal\projects\AImorning.md`）

## 架构红线（防偏移）

1. **Event Sourcing 单向数据流**：所有状态变更只能通过 `event_store.append_event(TypedEvent)` 追加不可变事实，再经纯函数投影写入 `state/{seen,sent,health}.json`；严禁任何业务模块直接修改 `state/*.json` 或绕过 `event_store.py` 写 `events/`。
2. **强类型事件与版本兼容**：事件必须为 `models.py` 中注册的冻结 dataclass 且带 `schema_version`；反序列化必须忽略未知字段、可选字段补默认值，确保历史 JSONL 永不因演进变成损坏行。
3. **禁止空转字段与死配置**：未同步接入生产端与消费端的模型字段、模板分支、配置开关一律不得提前写入代码。
4. **Python `>=3.10` 与 Windows 兼容**：所有源码统一 `from __future__ import annotations`，禁用 3.11+ 独占特性（`typing.Self`、`StrEnum`、`tomllib`），路径用 `pathlib.Path`，时区通过 `normalize.get_shanghai_tz()` 安全回退。
5. **垂直切片与坏样本回归**：每次只实现并验证一个端到端垂直闭环；实测或线上遇到的坏样本（反爬页、畸形 RSS、异常 JSON）必须先脱敏落入 `tests/fixtures/` 形成回归测试，再修复实现。

## 分支开发规范

1. **保护 `main` 主干**：禁止直接在 `main` 上做日常功能/版面开发；`main` 仅作为稳定发布基线及 `daily.yml` 自动提交 `archive/`、`events/`、`state/` 的目标分支。
2. **特性分支命名**：所有改动必须先同步最新 `origin/main` 后切独立分支开发，统一命名：`feat/<主题>`、`fix/<问题>`、`ui/<版面>`、`chore/<维护>`。
3. **PR + CI 门禁合入**：合入 `main` 前须先对齐最新 `main`（消化 `github-actions[bot]` 的每日归档提交），并通过 `AImorning CI`（YAML、`compileall`、`pytest` 含架构守卫与密钥扫描）全绿后再合入。
4. **干净主干打 Tag**：里程碑版本仅在工作区干净且 CI 全绿的 `main` 上打语义化 Tag（如 `v1.0.0-mvp`、`v1.0.0`），禁止在未合并分支或脏工作区打正式版本。
5. **避免与日常归档冲突**：开发分支严禁提交 `out/`、`site/`，且不得手动修改 `events/`、`state/`（由 `daily.yml` 在 `main` 独占维护）。
