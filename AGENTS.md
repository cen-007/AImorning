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
