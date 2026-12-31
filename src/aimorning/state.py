"""派生状态的只读查询与原子 JSON 写盘工具。

单向数据流约束：
- 本模块仅提供派生状态（state/{seen,sent,health}.json）的只读查询与底层原子写盘工具；
- 严禁业务模块直接改写 state/*.json，所有状态变更必须通过 event_store.append_event 追加强类型事件后投影生成。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """使用同目录临时文件 + os.replace 原子写入 JSON，避免半写损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, path)


def read_json_or_default(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def is_already_delivered(sent_state: dict[str, Any], target_date: str) -> bool:
    """幂等判定：sent 或 supplemented 均视为已送达，failed 允许重跑。"""
    day_record = sent_state.get("days", {}).get(target_date, {})
    return day_record.get("status") in ("sent", "supplemented")


def detect_unhealthy_sources(
    health_state: Mapping[str, Any],
    consecutive_fail_alert: int = 3,
    zero_output_days_alert: int = 7,
    *,
    enabled_ids: set[str] | frozenset[str] | None = None,
) -> list[str]:
    """扫描 project_health 产出的按自然日归并信源记录，返回异常提醒列表（忽略已禁用信源）。"""
    warnings: list[str] = []
    sources = health_state.get("sources", {})
    for source_id, records in sorted(sources.items()):
        if enabled_ids is not None and source_id not in enabled_ids:
            continue
        if not records:
            continue

        recent_fails = records[-consecutive_fail_alert:]
        if len(recent_fails) >= consecutive_fail_alert and all(
            not r.get("ok", False) for r in recent_fails
        ):
            warnings.append(f"{source_id} 连续 {consecutive_fail_alert} 天抓取失败")
            continue

        latest = records[-1]
        if latest.get("stale", False):
            warnings.append(f"{source_id} 疑似停更（超过新鲜度阈值）")

        recent_window = records[-zero_output_days_alert:]
        if len(recent_window) >= zero_output_days_alert and all(
            int(r.get("candidates", 0)) == 0 for r in recent_window
        ):
            warnings.append(f"{source_id} 连续 {zero_output_days_alert} 天零产出")
    return warnings
