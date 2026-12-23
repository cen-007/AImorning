"""轻量级 Git-Native 事件溯源存储（Append-Only JSONL）与确定性状态投影重建。

设计原则：
1. 按月/按天分片：events/YYYY-MM/YYYY-MM-DD.jsonl，避免跨天 Git 合并冲突；
2. 逐行容错解析：单行截断/损坏自动跳过并记录 warning，绝不拖垮整个系统；
3. 状态即投影：seen.json / sent.json / health.json / topics.json 均可由 events/ 确定性重建；
4. 冷热分层：日常投影默认只扫描近 hot_days（默认 90 天）内的热事件文件。
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from aimorning.normalize import now_shanghai
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    event_id: str
    run_id: str
    date: str
    ts: str
    type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "date": self.date,
            "ts": self.ts,
            "type": self.type,
            "payload": self.payload,
        }


def event_file_for_date(events_dir: Path, target_date: str) -> Path:
    month_dir = target_date[:7]
    return events_dir / month_dir / f"{target_date}.jsonl"


def append_event(
    events_dir: Path,
    *,
    run_id: str,
    target_date: str,
    event_type: str,
    payload: dict[str, Any],
    ts: str | None = None,
) -> Event:
    """向当日 JSONL 文件原子追加一条不可变事件。"""
    evt = Event(
        event_id=uuid.uuid4().hex[:12],
        run_id=run_id,
        date=target_date,
        ts=ts or now_shanghai().isoformat(timespec="seconds"),
        type=event_type,
        payload=payload,
    )
    path = event_file_for_date(events_dir, target_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(evt.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return evt


def iter_events(
    events_dir: Path,
    *,
    since_date: str | None = None,
) -> tuple[list[Event], int]:
    """按日期升序读取事件流，自动跳过损坏行并返回 (events, corrupted_line_count)。"""
    if not events_dir.is_dir():
        return [], 0

    events: list[Event] = []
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
                events.append(
                    Event(
                        event_id=str(obj["event_id"]),
                        run_id=str(obj["run_id"]),
                        date=str(obj.get("date", file_date)),
                        ts=str(obj["ts"]),
                        type=str(obj["type"]),
                        payload=dict(obj.get("payload", {})),
                    )
                )
            except (ValueError, KeyError, TypeError) as exc:
                corrupted += 1
                logger.warning(
                    "跳过损坏事件行 %s:%d (%s)", jsonl_path, line_no, exc
                )
    return events, corrupted


def rebuild_projections(
    events_dir: Path,
    *,
    today: str,
    hot_days: int = 90,
    seen_days: int = 7,
    health_days: int = 7,
    topic_window_days: int = 30,
    min_days_to_track: int = 2,
    min_resonance_sources: int = 3,
    max_timeline_nodes: int = 10,
) -> dict[str, dict[str, Any]]:
    """从不可变事件流确定性重建 seen / sent / health / topics 四份派生状态视图。"""
    today_dt = date.fromisoformat(today)
    hot_cutoff = (today_dt - timedelta(days=hot_days)).isoformat()
    seen_cutoff = (today_dt - timedelta(days=seen_days)).isoformat()
    health_cutoff = (today_dt - timedelta(days=health_days)).isoformat()
    topic_cutoff = (today_dt - timedelta(days=topic_window_days)).isoformat()

    events, corrupted = iter_events(events_dir, since_date=hot_cutoff)

    seen_entries: dict[str, dict[str, Any]] = {}
    sent_days: dict[str, dict[str, Any]] = {}
    health_sources: dict[str, list[dict[str, Any]]] = {}
    topic_buckets: dict[str, dict[str, Any]] = {}

    for evt in events:
        p = evt.payload

        # 1. 信源健康投影（含停更/新鲜度字段）
        if evt.type in ("source.fetched", "source.failed", "source.stale_detected"):
            if evt.date >= health_cutoff:
                sid = str(p.get("source_id", ""))
                if sid:
                    health_sources.setdefault(sid, []).append(
                        {
                            "date": evt.date,
                            "ok": evt.type == "source.fetched",
                            "stale": evt.type == "source.stale_detected",
                            "candidates": int(p.get("candidates", 0)),
                            "newest_item_at": p.get("newest_item_at"),
                            "error": p.get("error"),
                        }
                    )

        # 2. 已发布条目投影 -> seen.json + topics.json
        elif evt.type == "issue.item_published":
            key = str(p.get("canonical_url", ""))
            cluster = str(p.get("event_cluster", "")).strip()
            if key and evt.date >= seen_cutoff:
                seen_entries[key] = {
                    "key": key,
                    "title": p.get("title_original") or p.get("title_zh", ""),
                    "event_cluster": cluster,
                    "date": evt.date,
                }
            if cluster and evt.date >= topic_cutoff:
                bucket = topic_buckets.setdefault(
                    cluster,
                    {
                        "topic_id": cluster,
                        "title": p.get("title_zh") or cluster,
                        "first_seen": evt.date,
                        "last_updated": evt.date,
                        "days": set(),
                        "max_resonance": 1,
                        "force_tracked": False,
                        "timeline": [],
                    },
                )
                bucket["last_updated"] = max(bucket["last_updated"], evt.date)
                bucket["first_seen"] = min(bucket["first_seen"], evt.date)
                bucket["days"].add(evt.date)
                bucket["max_resonance"] = max(
                    bucket["max_resonance"], int(p.get("resonance_count", 1))
                )
                if p.get("force_tracked"):
                    bucket["force_tracked"] = True
                bucket["timeline"].append(
                    {
                        "date": evt.date,
                        "headline": p.get("title_zh") or p.get("title_original", ""),
                        "url": key,
                        "issue_date": evt.date,
                    }
                )

        # 3. 发信幂等状态投影 -> sent.json
        elif evt.type in ("delivery.succeeded", "delivery.failed"):
            day_rec = sent_days.setdefault(
                evt.date, {"status": "failed", "channels": [], "updated_at": evt.ts}
            )
            channel = str(p.get("channel", "unknown"))
            ok = evt.type == "delivery.succeeded"
            day_rec["channels"].append(
                {"name": channel, "ok": ok, "at": evt.ts, "error": p.get("error")}
            )
            day_rec["updated_at"] = evt.ts
            if ok:
                day_rec["status"] = "supplemented" if channel == "pushplus" else "sent"

    # 筛选满足追踪门槛的活跃热点
    active_topics: list[dict[str, Any]] = []
    for bucket in topic_buckets.values():
        if (
            len(bucket["days"]) >= min_days_to_track
            or bucket["max_resonance"] >= min_resonance_sources
            or bucket["force_tracked"]
        ):
            active_topics.append(
                {
                    "topic_id": bucket["topic_id"],
                    "title": bucket["title"],
                    "first_seen": bucket["first_seen"],
                    "last_updated": bucket["last_updated"],
                    "days_count": len(bucket["days"]),
                    "max_resonance": bucket["max_resonance"],
                    "timeline": bucket["timeline"][-max_timeline_nodes:],
                }
            )
    active_topics.sort(key=lambda t: (t["last_updated"], t["days_count"]), reverse=True)

    return {
        "seen": {"version": 1, "entries": list(seen_entries.values())},
        "sent": {"version": 1, "days": sent_days},
        "health": {
            "version": 1,
            "corrupted_event_lines": corrupted,
            "sources": health_sources,
        },
        "topics": {"version": 1, "active": active_topics},
    }


def write_projections(state_dir: Path, projections: dict[str, dict[str, Any]]) -> None:
    """将重建出的派生视图原子写盘到 state/。"""
    for name in ("seen", "sent", "health", "topics"):
        if name in projections:
            atomic_write_json(state_dir / f"{name}.json", projections[name])


def trace_events(events_dir: Path, query: str) -> list[Event]:
    """按 URL、标题、source_id 或 event_cluster 关键词做事件溯源检索。"""
    needle = query.strip().lower()
    if not needle:
        return []
    events, _ = iter_events(events_dir)
    matched: list[Event] = []
    for evt in events:
        haystack = json.dumps(evt.to_dict(), ensure_ascii=False).lower()
        if needle in haystack:
            matched.append(evt)
    return matched
