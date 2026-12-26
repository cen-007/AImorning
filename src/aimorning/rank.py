"""Pass 0 全局单次打分聚类与工作日/周末配额选品引擎。"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from typing import Any

from aimorning.filter import TIER_PRIORITY
from aimorning.llm import (
    LLMClient,
    build_score_user_prompt,
    extract_json_object,
    load_prompt,
    parse_score_response,
)
from aimorning.models import Candidate, ScoredItem, Section

logger = logging.getLogger(__name__)


def _scored_sort_key(item: ScoredItem) -> tuple[float, int, int, str]:
    return (
        -item.final_score,
        TIER_PRIORITY.get(item.candidate.tier, 9),
        1 if item.candidate.is_supplement else 0,
        item.candidate.published_at,
    )


def score_candidates(
    client: LLMClient,
    candidates: Sequence[Candidate],
    *,
    model: str,
    temperature: float = 0.1,
    max_tokens: int = 16384,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """调用 Pass 0 全局打分聚类；若有遗漏 ID 自动对缺失子集补评 1 次。"""
    if not candidates:
        return [], {"input_count": 0, "returned_count": 0, "missing_ids": [], "calls": 0}

    score_prompt = load_prompt("score")
    call1 = client.complete_json(
        model=model,
        system_prompt=score_prompt,
        user_prompt=build_score_user_prompt(candidates),
        temperature=temperature,
        max_tokens=max_tokens,
    )
    raw1 = extract_json_object(call1.content)
    scored, stats = parse_score_response(raw1, candidates)
    total_prompt_tokens = call1.prompt_tokens
    total_completion_tokens = call1.completion_tokens
    calls = 1

    # 遗漏条目补评 1 次，仍缺则安全丢弃
    missing_ids: list[str] = list(stats.get("missing_ids", []))
    if missing_ids:
        by_id = {c.id: c for c in candidates}
        retry_cands = [by_id[cid] for cid in missing_ids if cid in by_id]
        if retry_cands:
            logger.warning("Pass 0 遗漏 %d 条候选，发起 1 次补评", len(retry_cands))
            try:
                call2 = client.complete_json(
                    model=model,
                    system_prompt=score_prompt,
                    user_prompt=build_score_user_prompt(retry_cands),
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                calls += 1
                total_prompt_tokens += call2.prompt_tokens
                total_completion_tokens += call2.completion_tokens
                raw2 = extract_json_object(call2.content)
                retry_scored, _ = parse_score_response(raw2, retry_cands)
                existing_ids = {s.candidate.id for s in scored}
                for item in retry_scored:
                    if item.candidate.id not in existing_ids:
                        scored.append(item)
                        existing_ids.add(item.candidate.id)
                missing_ids = [c.id for c in candidates if c.id not in existing_ids]
            except Exception as exc:
                logger.warning("Pass 0 缺失条目补评失败（已跳过）: %s", exc)

    scored.sort(key=_scored_sort_key)
    stats = {
        **stats,
        "returned_count": len(scored),
        "missing_ids": missing_ids,
        "calls": calls,
        "finish_reason": call1.finish_reason,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "actual_model": call1.model,
    }
    return scored, stats


def _dedupe_by_event_cluster(scored: Sequence[ScoredItem]) -> list[ScoredItem]:
    """同一 event_cluster 只保留综合分最高的一条（并列优先 T1 > T2 > T3 > T4）。"""
    best_by_cluster: dict[str, ScoredItem] = {}
    for item in sorted(scored, key=_scored_sort_key):
        key = item.event_cluster.strip().lower() or item.candidate.id
        if key not in best_by_cluster:
            best_by_cluster[key] = item
    return sorted(best_by_cluster.values(), key=_scored_sort_key)


def _first_hand_ratio(items: Sequence[ScoredItem]) -> float:
    if not items:
        return 0.0
    fh = sum(1 for s in items if s.candidate.tier in ("T1", "T2"))
    return fh / len(items)


def select_items(
    scored: Sequence[ScoredItem],
    *,
    target_date: str,
    settings: dict[str, Any],
) -> tuple[list[ScoredItem], list[ScoredItem], dict[str, Any]]:
    """按工作日/周末配额、T4 上限与一手占比目标选品，返回 (selected, github_reserve, meta)。"""
    select_cfg = settings.get("select", {})
    weekday_cfg = settings.get("weekday", {})
    weekend_cfg = settings.get("weekend", {})
    shortfall_cfg = settings.get("shortfall", {})

    min_final = float(select_cfg.get("min_final_score", 3.0))
    min_importance = float(select_cfg.get("min_importance", 3.0))
    t4_max = int(select_cfg.get("t4_max_per_day", 2))
    fh_target = float(select_cfg.get("first_handedness_target", 0.60))
    weekday_min_total = int(shortfall_cfg.get("weekday_min_total", 12))

    is_weekend = date.fromisoformat(target_date).weekday() >= 5
    if is_weekend:
        per_sec = weekend_cfg.get("per_section", {})
        sec_min = int(per_sec.get("min", 3))
        sec_max = int(per_sec.get("max", 5))
        quotas: dict[Section, tuple[int, int]] = {
            "ai": (sec_min, sec_max),
            "tech": (sec_min, sec_max),
            "github": (sec_min, sec_max),
        }
        total_max: int | None = int(weekend_cfg.get("total_max", 10))
    else:
        ai_q = weekday_cfg.get("ai", {})
        tech_q = weekday_cfg.get("tech", {})
        gh_q = weekday_cfg.get("github", {})
        gh_count = int(gh_q.get("count", 5))
        quotas = {
            "ai": (int(ai_q.get("min", 6)), int(ai_q.get("max", 8))),
            "tech": (int(tech_q.get("min", 5)), int(tech_q.get("max", 7))),
            "github": (gh_count, gh_count),
        }
        total_max = None

    deduped = _dedupe_by_event_cluster(scored)
    qualified = [
        s
        for s in deduped
        if s.final_score >= min_final
        and s.importance >= min_importance
        and not (s.section == "github" and s.candidate.tier == "T4")
    ]

    by_section: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    for item in qualified:
        by_section[item.section].append(item)

    chosen_by_sec: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    t4_used = 0

    for sec in ("ai", "tech", "github"):
        q_min, q_max = quotas[sec]
        pool = by_section[sec]
        primaries = [s for s in pool if not s.candidate.is_supplement]
        supplements = [s for s in pool if s.candidate.is_supplement]

        for item in primaries:
            if len(chosen_by_sec[sec]) >= q_max:
                break
            if item.candidate.tier == "T4" and t4_used >= t4_max:
                continue
            chosen_by_sec[sec].append(item)
            if item.candidate.tier == "T4":
                t4_used += 1

        # 主池不足 min 时用 24–48h 补位池补到 min（不超 min）
        for item in supplements:
            if len(chosen_by_sec[sec]) >= q_min:
                break
            if item.candidate.tier == "T4" and t4_used >= t4_max:
                continue
            chosen_by_sec[sec].append(item)
            if item.candidate.tier == "T4":
                t4_used += 1

    # 一手/准一手占比保护：若 (T1+T2)/总数 < 目标，按同板块用未选 T1/T2 替换最低分 T3/T4
    def _all_chosen() -> list[ScoredItem]:
        return [*chosen_by_sec["ai"], *chosen_by_sec["tech"], *chosen_by_sec["github"]]

    while _all_chosen() and _first_hand_ratio(_all_chosen()) < fh_target:
        swapped = False
        chosen_ids = {s.candidate.id for s in _all_chosen()}
        for sec in ("ai", "tech"):
            unselected_fh = [
                s
                for s in by_section[sec]
                if s.candidate.id not in chosen_ids and s.candidate.tier in ("T1", "T2")
            ]
            replaceable = [
                s for s in chosen_by_sec[sec] if s.candidate.tier in ("T3", "T4")
            ]
            if unselected_fh and replaceable:
                victim = max(replaceable, key=_scored_sort_key)  # 分数最低的 T3/T4
                replacement = min(unselected_fh, key=_scored_sort_key)  # 分数最高的未选 T1/T2
                chosen_by_sec[sec].remove(victim)
                chosen_by_sec[sec].append(replacement)
                chosen_by_sec[sec].sort(key=_scored_sort_key)
                swapped = True
                break
        if not swapped:
            break

    # 周末总量硬上限（默认 <=10），优先裁剪条数最多的板块末尾，尽量保持三板块均衡
    if total_max is not None:
        while len(_all_chosen()) > total_max:
            non_empty = [sec for sec in ("ai", "tech", "github") if chosen_by_sec[sec]]
            if not non_empty:
                break
            # 挑“超过 3 条的板块中末尾分最低的”，若都 <=3 则全局末尾分最低
            over_min = [sec for sec in non_empty if len(chosen_by_sec[sec]) > 3]
            candidates_sec = over_min or non_empty
            drop_sec = max(candidates_sec, key=lambda sec: _scored_sort_key(chosen_by_sec[sec][-1]))
            chosen_by_sec[drop_sec].pop()

    selected = _all_chosen()
    selected_ids = {s.candidate.id for s in selected}
    github_reserve = [s for s in by_section["github"] if s.candidate.id not in selected_ids]

    ratio = _first_hand_ratio(selected)
    shortfall = (not is_weekend) and (len(selected) < weekday_min_total)
    meta = {
        "is_weekend": is_weekend,
        "qualified_count": len(qualified),
        "selected_count": len(selected),
        "section_counts": {sec: len(chosen_by_sec[sec]) for sec in ("ai", "tech", "github")},
        "first_hand_ratio": round(ratio, 4),
        "below_first_handedness_target": bool(selected) and (ratio < fh_target),
        "shortfall": shortfall,
    }
    return selected, github_reserve, meta
