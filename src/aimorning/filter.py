"""规则预筛与 LLM 前去重（24h/48h 时间窗分池、seen 去重、并查集预聚类、轮转截断）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from aimorning.adapters import parse_timestamp
from aimorning.models import Candidate
from aimorning.normalize import normalize_title

TIER_PRIORITY: dict[str, int] = {"T1": 0, "T2": 1, "T3": 2, "T4": 3}


def _title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _token_jaccard(a: str, b: str) -> float:
    ta = set(a.split())
    tb = set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _is_duplicate_pair(
    c1: Candidate,
    norm1: str,
    c2: Candidate,
    norm2: str,
    *,
    title_similarity: float,
    token_jaccard: float,
) -> bool:
    if c1.canonical_url == c2.canonical_url:
        return True
    if norm1 and norm2:
        if _token_jaccard(norm1, norm2) >= token_jaccard:
            return True
        if _title_similarity(norm1, norm2) >= title_similarity:
            return True
    return False


def _representative_rank_key(cand: Candidate) -> tuple[int, int, float, str]:
    # 优先级：层级高(T1<T2<T3<T4) -> 非补位(0<1) -> 原生分高 -> 发布更早
    tier_rank = TIER_PRIORITY.get(cand.tier, 9)
    supp_rank = 1 if cand.is_supplement else 0
    neg_score = -(cand.native_score or 0.0)
    return (tier_rank, supp_rank, neg_score, cand.published_at)


def _matches_seen(
    cand: Candidate,
    norm_title: str,
    seen_urls: set[str],
    seen_norm_titles: list[str],
    *,
    title_similarity: float,
) -> bool:
    if cand.canonical_url in seen_urls:
        return True
    if norm_title:
        for seen_t in seen_norm_titles:
            if seen_t and _title_similarity(norm_title, seen_t) >= title_similarity:
                return True
    return False


def _round_robin_cap(candidates: Sequence[Candidate], max_candidates: int) -> list[Candidate]:
    """按信源轮转截断至 max_candidates，防止单一高频源挤占一手官方源配额。"""
    if len(candidates) <= max_candidates:
        return list(candidates)

    buckets: dict[str, list[Candidate]] = {}
    for cand in candidates:
        buckets.setdefault(cand.source_id, []).append(cand)

    for items in buckets.values():
        items.sort(
            key=lambda c: (
                1 if c.is_supplement else 0,
                -(c.native_score or 0.0),
                c.published_at,
            )
        )

    # 优先轮转高层级信源（T1 -> T2 -> T3 -> T4）
    ordered_sources = sorted(
        buckets.keys(),
        key=lambda sid: (TIER_PRIORITY.get(buckets[sid][0].tier, 9), sid),
    )

    picked: list[Candidate] = []
    idx = 0
    while len(picked) < max_candidates:
        progressed = False
        for sid in ordered_sources:
            items = buckets[sid]
            if idx < len(items):
                picked.append(items[idx])
                progressed = True
                if len(picked) >= max_candidates:
                    break
        if not progressed:
            break
        idx += 1
    return picked


def prefilter_and_dedupe(
    candidates: Sequence[Candidate],
    *,
    now: datetime,
    settings: dict[str, Any],
    seen_entries: Sequence[dict[str, Any]] = (),
    exclude_seen_date: str | None = None,
) -> tuple[list[Candidate], dict[str, int]]:
    """执行时间窗分池、seen 去重、并查集预聚类与上限截断，返回 (candidates, stats)。

    当提供 exclude_seen_date（如当日重跑或 --force）时，自动忽略该日期自身的 seen 记录，
    避免当日刚生成的条目在同日重跑时被误杀。
    """
    windows_cfg = settings.get("windows", {})
    select_cfg = settings.get("select", {})
    dedupe_cfg = settings.get("dedupe", {})
    llm_cfg = settings.get("llm", {})

    primary_hours = int(windows_cfg.get("primary_hours", 24))
    supplement_hours = int(windows_cfg.get("supplement_hours", 48))
    supplement_tiers = set(select_cfg.get("supplement_tiers", ["T2", "T3"]))
    title_sim = float(dedupe_cfg.get("title_similarity", 0.88))
    token_jacc = float(dedupe_cfg.get("token_jaccard", 0.75))
    max_candidates = int(llm_cfg.get("max_candidates", 70))

    primary_cutoff = now - timedelta(hours=primary_hours)
    supplement_cutoff = now - timedelta(hours=supplement_hours)

    active_seen = [
        e
        for e in seen_entries
        if exclude_seen_date is None or str(e.get("date") or "") != exclude_seen_date
    ]
    seen_urls = {str(e.get("key") or "") for e in active_seen if e.get("key")}
    seen_norm_titles = [
        normalize_title(str(e.get("title") or ""))
        for e in active_seen
        if e.get("title")
    ]

    window_kept: list[Candidate] = []
    dropped_window = 0
    dropped_seen = 0

    for cand in candidates:
        dt = parse_timestamp(cand.published_at)
        if dt is None:
            dropped_window += 1
            continue

        if dt >= primary_cutoff:
            adjusted = replace(cand, is_supplement=False)
        elif dt >= supplement_cutoff and cand.tier in supplement_tiers:
            adjusted = replace(cand, is_supplement=True)
        else:
            dropped_window += 1
            continue

        norm_t = normalize_title(adjusted.title)
        if _matches_seen(
            adjusted,
            norm_t,
            seen_urls,
            seen_norm_titles,
            title_similarity=title_sim,
        ):
            dropped_seen += 1
            continue
        window_kept.append(adjusted)

    # 并查集预聚类合并同链接/高相似标题，每组保留最高优先级代表
    n = len(window_kept)
    parent = list(range(n))
    norm_titles = [normalize_title(c.title) for c in window_kept]

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        for j in range(i + 1, n):
            if _is_duplicate_pair(
                window_kept[i],
                norm_titles[i],
                window_kept[j],
                norm_titles[j],
                title_similarity=title_sim,
                token_jaccard=token_jacc,
            ):
                _union(i, j)

    groups: dict[int, list[Candidate]] = {}
    for idx, cand in enumerate(window_kept):
        groups.setdefault(_find(idx), []).append(cand)

    deduped = [min(group, key=_representative_rank_key) for group in groups.values()]
    merged_dupes = n - len(deduped)

    capped = _round_robin_cap(deduped, max_candidates)
    stats = {
        "input": len(candidates),
        "dropped_window": dropped_window,
        "dropped_seen": dropped_seen,
        "merged_dupes": merged_dupes,
        "capped_out": len(deduped) - len(capped),
        "output": len(capped),
    }
    return capped, stats
