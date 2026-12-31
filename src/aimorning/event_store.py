"""极简强类型 Event Sourcing 存储（Append-Only JSONL）与纯函数状态投影器。

单向数据流铁律：
  外部副作用 -> append_event(TypedEvent) 追加到 events/YYYY-MM/YYYY-MM-DD.jsonl
             -> project_{seen,sent,health} 纯函数确定性投影
             -> write_projections 原子输出到 state/{seen,sent,health}.json
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from aimorning.models import (
    EVENT_TYPE_MAP,
    BaseEvent,
    DeliveryAttempted,
    EventRecord,
    ItemPublished,
    SourceChecked,
    parse_event_payload,
)
from aimorning.normalize import now_shanghai
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)


def event_file_for_date(events_dir: Path, target_date: str) -> Path:
    month_dir = target_date[:7]
    return events_dir / month_dir / f"{target_date}.jsonl"


def append_event(
    events_dir: Path,
    *,
    run_id: str,
    target_date: str,
    event: BaseEvent,
    ts: str | None = None,
    file_path: Path | None = None,
) -> EventRecord:
    """向当日 JSONL 原子追加一条强类型不可变事件（拒绝裸 dict 或未注册事件）。"""
    if not isinstance(event, BaseEvent):
        raise TypeError(
            f"event must be a registered BaseEvent instance, got {type(event).__name__}"
        )
    event_type = getattr(event, "event_type", "")
    if event_type not in EVENT_TYPE_MAP or EVENT_TYPE_MAP[event_type] is not type(event):
        raise TypeError(f"Unregistered event class: {type(event).__name__}")

    record = EventRecord(
        event_id=uuid.uuid4().hex[:12],
        run_id=run_id,
        date=target_date,
        ts=ts or now_shanghai().isoformat(timespec="seconds"),
        type=event_type,
        event=event,
        schema_version=event.schema_version,
    )
    path = file_path if file_path is not None else event_file_for_date(events_dir, target_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return record


def iter_events(
    events_dir: Path,
    *,
    since_date: str | None = None,
) -> tuple[list[EventRecord], int]:
    """按日期升序读取强类型事件流，自动跳过损坏行并返回 (records, corrupted_line_count)。"""
    if not events_dir.is_dir():
        return [], 0

    records: list[EventRecord] = []
    corrupted = 0
    for jsonl_path in sorted(events_dir.glob("*/*.jsonl")):
        file_date = jsonl_path.stem
        if since_date and file_date < since_date:
            continue
        for line_no, raw in enumerate(
            jsonl_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            text = raw.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
                if not isinstance(obj, dict):
                    raise TypeError("Event line must be a JSON object")
                event_type = str(obj["type"])
                payload = obj.get("payload", {})
                typed_event = parse_event_payload(event_type, payload)
                records.append(
                    EventRecord(
                        event_id=str(obj["event_id"]),
                        run_id=str(obj["run_id"]),
                        date=str(obj.get("date", file_date)),
                        ts=str(obj["ts"]),
                        type=event_type,
                        event=typed_event,
                        schema_version=int(obj.get("schema_version", typed_event.schema_version)),
                    )
                )
            except (ValueError, KeyError, TypeError) as exc:
                corrupted += 1
                logger.warning("跳过损坏事件行 %s:%d (%s)", jsonl_path, line_no, exc)
    return records, corrupted


def project_seen(
    events: Sequence[EventRecord],
    *,
    today: str,
    seen_days: int = 7,
) -> dict[str, Any]:
    """纯函数投影：生成近 seen_days 天已发布条目去重视图（seen.json）。"""
    cutoff = (date.fromisoformat(today) - timedelta(days=seen_days)).isoformat()
    seen_entries: dict[str, dict[str, Any]] = {}
    for rec in events:
        if not isinstance(rec.event, ItemPublished):
            continue
        if rec.date < cutoff:
            continue
        ev = rec.event
        if not ev.canonical_url:
            continue
        seen_entries[ev.canonical_url] = {
            "key": ev.canonical_url,
            "title": ev.title_original or ev.title_zh,
            "event_cluster": ev.event_cluster.strip(),
            "date": rec.date,
        }
    ordered = sorted(seen_entries.values(), key=lambda item: (item["date"], item["key"]))
    return {"version": 1, "entries": ordered}


def project_sent(events: Sequence[EventRecord]) -> dict[str, Any]:
    """纯函数投影：生成每日投递幂等状态视图（sent.json）。"""
    sent_days: dict[str, dict[str, Any]] = {}
    for rec in events:
        if not isinstance(rec.event, DeliveryAttempted):
            continue
        ev = rec.event
        day_rec = sent_days.setdefault(
            rec.date, {"status": "failed", "channels": [], "updated_at": rec.ts}
        )
        day_rec["channels"].append(
            {"name": ev.channel, "ok": ev.ok, "at": rec.ts, "error": ev.error}
        )
        day_rec["updated_at"] = rec.ts
        if ev.ok:
            day_rec["status"] = "supplemented" if ev.channel == "pushplus" else "sent"
    return {"version": 1, "days": dict(sorted(sent_days.items()))}


def project_health(
    events: Sequence[EventRecord],
    *,
    today: str,
    health_days: int = 7,
    corrupted_event_lines: int = 0,
) -> dict[str, Any]:
    """纯函数投影：生成近 health_days 天信源健康视图（health.json）。

    关键约束：先按 (source_id, date) 归并，取每个自然日该源最后一次事件作为当日状态，
    再按自然日升序输出，防止同日 --force 多次重跑失败被误报为连续多日失败。
    """
    cutoff = (date.fromisoformat(today) - timedelta(days=health_days)).isoformat()
    per_source_day: dict[str, dict[str, dict[str, Any]]] = {}

    for rec in events:
        if not isinstance(rec.event, SourceChecked):
            continue
        if rec.date < cutoff:
            continue
        ev = rec.event
        if not ev.source_id:
            continue
        per_source_day.setdefault(ev.source_id, {})[rec.date] = {
            "date": rec.date,
            "ok": ev.ok,
            "stale": ev.stale,
            "candidates": ev.candidates,
            "latency_ms": ev.latency_ms,
            "newest_item_at": ev.newest_item_at,
            "error": ev.error,
        }

    sources: dict[str, list[dict[str, Any]]] = {
        source_id: [day_map[d] for d in sorted(day_map)]
        for source_id, day_map in sorted(per_source_day.items())
    }
    return {
        "version": 1,
        "corrupted_event_lines": corrupted_event_lines,
        "sources": sources,
    }


def project_realtime_health(
    historical_events: Sequence[EventRecord],
    today_source_events: Sequence[SourceChecked],
    *,
    today: str,
    health_days: int = 7,
    corrupted_event_lines: int = 0,
) -> dict[str, Any]:
    """纯函数：在不提前落盘的前提下合入今日 SourceChecked 事件，生成实时内存健康投影。"""
    synthetic_today = [
        EventRecord(
            event_id=f"mem-{idx}",
            run_id=f"mem-{today}",
            date=today,
            ts=f"{today}T00:00:00+08:00",
            type=SourceChecked.event_type,
            event=ev,
        )
        for idx, ev in enumerate(today_source_events)
    ]
    return project_health(
        [*historical_events, *synthetic_today],
        today=today,
        health_days=health_days,
        corrupted_event_lines=corrupted_event_lines,
    )


def rebuild_projections(
    events_dir: Path,
    *,
    today: str,
    scan_days: int = 90,
    seen_days: int = 7,
    health_days: int = 7,
) -> dict[str, dict[str, Any]]:
    """从不可变事件流确定性重建 seen / sent / health 三份派生状态视图。"""
    today_dt = date.fromisoformat(today)
    scan_cutoff = (today_dt - timedelta(days=scan_days)).isoformat()
    events, corrupted = iter_events(events_dir, since_date=scan_cutoff)
    return {
        "seen": project_seen(events, today=today, seen_days=seen_days),
        "sent": project_sent(events),
        "health": project_health(
            events,
            today=today,
            health_days=health_days,
            corrupted_event_lines=corrupted,
        ),
    }


def write_projections(state_dir: Path, projections: dict[str, dict[str, Any]]) -> None:
    """将重建出的派生视图原子写盘到 state/（仅允许由事件溯源层调用）。"""
    for name in ("seen", "sent", "health"):
        if name in projections:
            atomic_write_json(state_dir / f"{name}.json", projections[name])


def rebuild_and_write_projections(
    events_dir: Path,
    state_dir: Path,
    *,
    today: str,
    scan_days: int = 90,
    seen_days: int = 7,
    health_days: int = 7,
) -> dict[str, dict[str, Any]]:
    """重建全部派生状态视图并原子写盘到 state/。"""
    projections = rebuild_projections(
        events_dir,
        today=today,
        scan_days=scan_days,
        seen_days=seen_days,
        health_days=health_days,
    )
    write_projections(state_dir, projections)
    return projections


def trace_events(events_dir: Path, query: str) -> list[EventRecord]:
    """按 URL、标题、source_id 或 event_cluster 关键词检索历史事件。"""
    needle = query.strip().lower()
    if not needle:
        return []
    events, _ = iter_events(events_dir)
    matched: list[EventRecord] = []
    for rec in events:
        haystack = json.dumps(rec.to_dict(), ensure_ascii=False).lower()
        if needle in haystack:
            matched.append(rec)
    return matched
