"""JSON 状态持久化（原子写 tmp -> os.replace）、幂等检查与 7 日信源健康体检。"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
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


def prune_seen_entries(
    seen_state: dict[str, Any],
    today: str,
    keep_days: int = 7,
) -> dict[str, Any]:
    """清理超过 keep_days 天的历史 seen 记录。"""
    cutoff = (date.fromisoformat(today) - timedelta(days=keep_days)).isoformat()
    entries = [
        entry
        for entry in seen_state.get("entries", [])
        if str(entry.get("date", "")) >= cutoff
    ]
    return {"version": 1, "entries": entries}


def detect_unhealthy_sources(
    health_state: dict[str, Any],
    consecutive_fail_alert: int = 3,
    zero_output_days_alert: int = 7,
) -> list[str]:
    """扫描近 7 日信源记录，返回需在文末标黄提醒的异常摘要列表。"""
    warnings: list[str] = []
    sources = health_state.get("sources", {})
    for source_id, records in sorted(sources.items()):
        if not records:
            continue
        # records 按日期升序存储：[{"date": "...", "ok": true, "candidates": 5}, ...]
        recent_fails = records[-consecutive_fail_alert:]
        if len(recent_fails) >= consecutive_fail_alert and all(
            not r.get("ok", False) for r in recent_fails
        ):
            warnings.append(f"{source_id} 连续 {consecutive_fail_alert} 天抓取失败")
            continue

        recent_window = records[-zero_output_days_alert:]
        if len(recent_window) >= zero_output_days_alert and all(
            int(r.get("candidates", 0)) == 0 for r in recent_window
        ):
            warnings.append(f"{source_id} 连续 {zero_output_days_alert} 天零产出")
    return warnings
