"""防 AI 偏移架构守卫测试（仅保留 3 项高价值硬约束，兼容 pytest 与 unittest）。"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.event_store import (
    append_event,
    event_file_for_date,
    iter_events,
    rebuild_projections,
)
from aimorning.models import (
    BaseEvent,
    DeliveryAttempted,
    ItemPublished,
    SourceChecked,
    parse_event_payload,
)
from aimorning.state import detect_unhealthy_sources

# 仅允许事件溯源层与状态底层工具直接写入 state/ 或 events/
STATE_WRITE_ALLOWED_MODULES = frozenset({"event_store.py", "state.py"})
FORBIDDEN_PATH_TOKENS = ("state_dir", "events_dir", "state/", "events/", "seen.json", "sent.json", "health.json")


def _ast_contains_forbidden_path(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in ("state_dir", "events_dir"):
            return True
        if isinstance(child, ast.Attribute) and child.attr in ("state_dir", "events_dir"):
            return True
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            lowered = child.value.replace("\\", "/").lower()
            if any(tok in lowered for tok in FORBIDDEN_PATH_TOKENS):
                return True
    return False


def _is_write_open_call(call: ast.Call) -> bool:
    mode_node: ast.AST | None = None
    if len(call.args) >= 2:
        mode_node = call.args[1]
    for kw in call.keywords:
        if kw.arg == "mode":
            mode_node = kw.value
    if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
        return any(ch in mode_node.value for ch in ("w", "a", "x", "+"))
    return False


def _scan_module_for_write_violations(py_file: Path) -> list[str]:
    """扫描业务模块 AST，拦截绕过 Event Sourcing 直接写 state/ 或 events/ 的越界调用。"""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "write_projections":
                    violations.append(f"{py_file.name}:{node.lineno} 禁止导入 write_projections")

        if not isinstance(node, ast.Call):
            continue

        func = node.func
        func_name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else ""
        )

        if func_name == "write_projections":
            violations.append(f"{py_file.name}:{node.lineno} 禁止直接调用 write_projections")

        elif func_name == "atomic_write_json":
            if node.args and _ast_contains_forbidden_path(node.args[0]):
                violations.append(f"{py_file.name}:{node.lineno} 禁止用 atomic_write_json 直接写入 state/events")

        elif func_name in ("write_text", "write_bytes") and isinstance(func, ast.Attribute):
            if _ast_contains_forbidden_path(func.value):
                violations.append(f"{py_file.name}:{node.lineno} 禁止直接写文件到 state/events")

        elif func_name == "open" and _is_write_open_call(node):
            target = func.value if isinstance(func, ast.Attribute) else (node.args[0] if node.args else None)
            if target is not None and _ast_contains_forbidden_path(target):
                violations.append(f"{py_file.name}:{node.lineno} 禁止 open 写模式直写 state/events")

    return violations


class TestArchitectureGuard(unittest.TestCase):
    def test_event_strong_typing_and_schema_compatibility(self) -> None:
        # 1. 拒绝裸 dict 与未注册事件类型
        with tempfile.TemporaryDirectory() as tmp:
            events_dir = Path(tmp) / "events"
            with self.assertRaises(TypeError):
                append_event(
                    events_dir,
                    run_id="r1",
                    target_date="2026-12-26",
                    event={"source_id": "openai_news"},  # type: ignore[arg-type]
                )

            class UnregisteredEvent(BaseEvent):
                event_type = "custom.unregistered"
                schema_version = 1

            with self.assertRaises(TypeError):
                append_event(
                    events_dir,
                    run_id="r1",
                    target_date="2026-12-26",
                    event=UnregisteredEvent(),
                )

        with self.assertRaises(ValueError):
            parse_event_payload("unknown.event_type", {"foo": "bar"})

        # 2. 向后兼容：旧版载荷缺失可选字段与 schema_version 时自动补默认
        old_ev = parse_event_payload("source.checked", {"source_id": "hn", "ok": True})
        self.assertIsInstance(old_ev, SourceChecked)
        assert isinstance(old_ev, SourceChecked)
        self.assertEqual(old_ev.candidates, 0)
        self.assertEqual(old_ev.latency_ms, 0)
        self.assertFalse(old_ev.stale)
        self.assertEqual(old_ev.schema_version, 1)

        # 3. 向前兼容：未来版本载荷带有未知多余字段时自动忽略，不变损坏行
        with tempfile.TemporaryDirectory() as tmp:
            events_dir = Path(tmp) / "events"
            evt_file = event_file_for_date(events_dir, "2026-12-26")
            evt_file.parent.mkdir(parents=True, exist_ok=True)
            future_line = json.dumps(
                {
                    "event_id": "future01",
                    "run_id": "r-future",
                    "date": "2026-12-26",
                    "ts": "2026-12-26T07:00:00+08:00",
                    "type": "source.checked",
                    "schema_version": 2,
                    "payload": {
                        "source_id": "openai_news",
                        "ok": True,
                        "candidates": 4,
                        "schema_version": 2,
                        "future_unknown_flag": True,
                        "future_nested": {"a": 1},
                    },
                },
                ensure_ascii=False,
            )
            evt_file.write_text(future_line + "\n", encoding="utf-8")

            records, corrupted = iter_events(events_dir)
            self.assertEqual(corrupted, 0)
            self.assertEqual(len(records), 1)
            self.assertIsInstance(records[0].event, SourceChecked)
            assert isinstance(records[0].event, SourceChecked)
            self.assertEqual(records[0].event.source_id, "openai_news")
            self.assertEqual(records[0].event.candidates, 4)

    def test_replay_idempotency_same_day_rerun_and_stale_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            events_dir = Path(tmp) / "events"

            # 同日 --force 重跑 3 次失败：只能算 1 个自然日，不应误报连续 3 天失败
            for i in range(3):
                append_event(
                    events_dir,
                    run_id=f"rerun-{i}",
                    target_date="2026-12-26",
                    event=SourceChecked(source_id="flaky_today", ok=False, error="timeout"),
                    ts=f"2026-12-26T07:0{i}:00+08:00",
                )

            # 同日先失败后成功：以当天最后一次为准，应投影为 ok=True
            append_event(
                events_dir,
                run_id="rec-1",
                target_date="2026-12-26",
                event=SourceChecked(source_id="recovered_today", ok=False, error="502"),
                ts="2026-12-26T07:00:00+08:00",
            )
            append_event(
                events_dir,
                run_id="rec-2",
                target_date="2026-12-26",
                event=SourceChecked(source_id="recovered_today", ok=True, candidates=5),
                ts="2026-12-26T07:10:00+08:00",
            )

            # 连续 3 个不同自然日失败：必须触发连续 3 天告警
            for day in ("2026-12-24", "2026-12-25", "2026-12-26"):
                append_event(
                    events_dir,
                    run_id=f"broken-{day}",
                    target_date=day,
                    event=SourceChecked(source_id="really_broken", ok=False, error="403"),
                )

            # 停更节点（HTTP 200 但 stale=True）：必须触发停更告警
            append_event(
                events_dir,
                run_id="stale-1",
                target_date="2026-12-26",
                event=SourceChecked(source_id="stale_blog", ok=True, candidates=0, stale=True),
            )

            append_event(
                events_dir,
                run_id="pub-1",
                target_date="2026-12-26",
                event=ItemPublished(
                    canonical_url="https://openai.com/news/demo",
                    title_original="Demo",
                    title_zh="示例",
                    section="ai",
                    source_id="openai_news",
                    tier="T1",
                    event_cluster="openai-demo",
                ),
            )
            append_event(
                events_dir,
                run_id="del-1",
                target_date="2026-12-26",
                event=DeliveryAttempted(channel="qq_smtp", ok=True),
            )

            # 连续重建两次结果完全一致（幂等）
            first = rebuild_projections(events_dir, today="2026-12-26")
            second = rebuild_projections(events_dir, today="2026-12-26")
            self.assertEqual(first, second)

            health = first["health"]
            self.assertEqual(len(health["sources"]["flaky_today"]), 1)
            self.assertTrue(health["sources"]["recovered_today"][-1]["ok"])
            self.assertEqual(len(health["sources"]["really_broken"]), 3)

            warnings = detect_unhealthy_sources(health, consecutive_fail_alert=3)
            self.assertFalse(any("flaky_today" in w for w in warnings), msg=warnings)
            self.assertFalse(any("recovered_today" in w for w in warnings), msg=warnings)
            self.assertTrue(any("really_broken" in w and "连续 3 天" in w for w in warnings), msg=warnings)
            self.assertTrue(any("stale_blog" in w and "停更" in w for w in warnings), msg=warnings)

    def test_ast_one_way_write_guard(self) -> None:
        pkg_dir = SRC / "aimorning"
        all_violations: list[str] = []
        for py_file in sorted(pkg_dir.glob("*.py")):
            if py_file.name in STATE_WRITE_ALLOWED_MODULES:
                continue
            all_violations.extend(_scan_module_for_write_violations(py_file))

        self.assertEqual(
            all_violations,
            [],
            msg="发现绕过 Event Sourcing 直接写入 state/events 的越界代码:\n" + "\n".join(all_violations),
        )


if __name__ == "__main__":
    unittest.main()
