"""Pass 0 分桶/全局打分聚类（省钱两级路由 + 严格打分契约）与工作日/周末配额选品引擎。"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from aimorning.config_schema import AppConfig
from aimorning.filter import TIER_PRIORITY
from aimorning.llm import (
    LLMClient,
    build_score_user_prompt,
    extract_json_object,
    load_prompt,
    parse_score_response,
    recompute_cluster_stats,
)
from aimorning.models import Candidate, ScoredItem, Section
from aimorning.profiles import SECTION_TO_DEFAULT_PROFILE, ProcessingProfile

logger = logging.getLogger(__name__)


class ScoringFailedError(RuntimeError):
    """Pass 0 全部候选均解析失败或无任何有效评分时抛出。"""


def _scored_sort_key(item: ScoredItem) -> tuple[int, float, int, int, str]:
    invalid_rank = 1 if (item.parse_failed or item.final_score is None) else 0
    score_val = item.final_score if item.final_score is not None else -1.0
    return (
        invalid_rank,
        -score_val,
        TIER_PRIORITY.get(item.candidate.tier, 9),
        1 if item.candidate.is_supplement else 0,
        item.candidate.published_at,
    )


def passes_score_threshold(
    item: ScoredItem,
    *,
    min_final_score: float | None,
    min_importance: float | None,
) -> bool:
    """严格打分阈值校验：parse_failed 或 score=None 在任何阈值配置（含 None）下绝不放行。"""
    if item.parse_failed or item.final_score is None or item.importance is None:
        return False
    if min_final_score is not None and item.final_score < min_final_score:
        return False
    if min_importance is not None and item.importance < min_importance:
        return False
    return True


def route_candidates_to_buckets(
    candidates: Sequence[Candidate],
    *,
    source_profiles: Mapping[str, str] | None = None,
) -> dict[str, list[Candidate]]:
    """省钱两级路由：单一板块/显式绑定源零 Token 静态分桶，仅 mixed 源进混合桶。"""
    buckets: dict[str, list[Candidate]] = {}
    sp_map = source_profiles or {}
    for cand in candidates:
        explicit = sp_map.get(cand.source_id)
        if explicit:
            key = explicit
        elif cand.section_hint in SECTION_TO_DEFAULT_PROFILE:
            key = SECTION_TO_DEFAULT_PROFILE[cand.section_hint]  # type: ignore[index]
        else:
            key = "mixed"
        buckets.setdefault(key, []).append(cand)
    return buckets


def _score_single_batch(
    client: LLMClient,
    candidates: Sequence[Candidate],
    *,
    system_prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
    forced_profile: ProcessingProfile | None = None,
    profiles: Mapping[str, ProcessingProfile] | None = None,
    profile_overrides: Mapping[str, Any] | None = None,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    call1 = client.complete_json(
        model=model,
        system_prompt=system_prompt,
        user_prompt=build_score_user_prompt(candidates),
        temperature=temperature,
        max_tokens=max_tokens,
    )
    raw1 = extract_json_object(call1.content)
    scored, stats = parse_score_response(
        raw1,
        candidates,
        forced_profile=forced_profile,
        profiles=profiles,
        profile_overrides=profile_overrides,
    )
    total_prompt_tokens = call1.prompt_tokens
    total_completion_tokens = call1.completion_tokens
    calls = 1

    # 遗漏条目补评 1 次，仍缺则安全丢弃（不对 parse_failed 条目无限重试）
    missing_ids: list[str] = list(stats.get("missing_ids", []))
    if missing_ids:
        by_id = {c.id: c for c in candidates}
        retry_cands = [by_id[cid] for cid in missing_ids if cid in by_id]
        if retry_cands:
            logger.warning("Pass 0 遗漏 %d 条候选，发起 1 次补评", len(retry_cands))
            try:
                call2 = client.complete_json(
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=build_score_user_prompt(retry_cands),
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                calls += 1
                total_prompt_tokens += call2.prompt_tokens
                total_completion_tokens += call2.completion_tokens
                raw2 = extract_json_object(call2.content)
                retry_scored, retry_stats = parse_score_response(
                    raw2,
                    retry_cands,
                    forced_profile=forced_profile,
                    profiles=profiles,
                    profile_overrides=profile_overrides,
                )
                existing_ids = {s.candidate.id for s in scored}
                for item in retry_scored:
                    if item.candidate.id not in existing_ids:
                        scored.append(item)
                        existing_ids.add(item.candidate.id)
                missing_ids = [c.id for c in candidates if c.id not in existing_ids]
                stats["parse_failed_ids"] = sorted(
                    set(stats.get("parse_failed_ids", [])) | set(retry_stats.get("parse_failed_ids", []))
                )
                stats["parse_failed_count"] = len(stats["parse_failed_ids"])
            except Exception as exc:
                logger.warning("Pass 0 缺失条目补评失败（已跳过）: %s", exc)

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


def score_candidates(
    client: LLMClient,
    candidates: Sequence[Candidate],
    *,
    model: str,
    temperature: float = 0.1,
    max_tokens: int = 16384,
    settings: AppConfig | None = None,
    profiles: Mapping[str, ProcessingProfile] | None = None,
    source_profiles: Mapping[str, str] | None = None,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """调用 Pass 0 打分聚类（传入 profiles 时按省钱两级路由分桶批量打分）。"""
    if not candidates:
        return [], {
            "input_count": 0,
            "returned_count": 0,
            "valid_count": 0,
            "parse_failed_count": 0,
            "parse_failed_ids": [],
            "missing_ids": [],
            "calls": 0,
        }

    profile_overrides = settings.processing.profiles if settings is not None else None

    if not profiles:
        scored, stats = _score_single_batch(
            client,
            candidates,
            system_prompt=load_prompt("score"),
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            profile_overrides=profile_overrides,
        )
    else:
        buckets = route_candidates_to_buckets(candidates, source_profiles=source_profiles)
        # 稳定顺序：先按 profiles 字典序执行静态桶，最后执行 mixed 桶
        ordered_keys = [k for k in sorted(buckets.keys()) if k != "mixed"]
        if "mixed" in buckets:
            ordered_keys.append("mixed")

        scored = []
        total_calls = 0
        total_prompt_tokens = 0
        total_completion_tokens = 0
        all_missing: list[str] = []
        all_parse_failed: list[str] = []
        all_unknown: list[str] = []
        finish_reasons: list[str] = []
        actual_model = model
        bucket_counts: dict[str, int] = {}

        for bucket_key in ordered_keys:
            bucket_cands = buckets[bucket_key]
            bucket_counts[bucket_key] = len(bucket_cands)
            forced_profile = profiles.get(bucket_key) if bucket_key != "mixed" else None
            sys_prompt = (
                forced_profile.analysis_prompt_text
                if forced_profile is not None
                else load_prompt("score")
            )
            batch_scored, batch_stats = _score_single_batch(
                client,
                bucket_cands,
                system_prompt=sys_prompt,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                forced_profile=forced_profile,
                profiles=profiles,
                profile_overrides=profile_overrides,
            )
            scored.extend(batch_scored)
            total_calls += int(batch_stats.get("calls", 0))
            total_prompt_tokens += int(batch_stats.get("prompt_tokens", 0))
            total_completion_tokens += int(batch_stats.get("completion_tokens", 0))
            all_missing.extend(batch_stats.get("missing_ids", []))
            all_parse_failed.extend(batch_stats.get("parse_failed_ids", []))
            all_unknown.extend(batch_stats.get("unknown_ids", []))
            finish_reasons.append(f"{bucket_key}:{batch_stats.get('finish_reason', '')}")
            actual_model = str(batch_stats.get("actual_model") or actual_model)

        # 跨桶重算全量跨源共振数与板块统计
        section_counts, unique_clusters, multi_source_clusters = recompute_cluster_stats(scored)

        stats = {
            "input_count": len(candidates),
            "returned_count": len(scored),
            "missing_ids": all_missing,
            "unknown_ids": all_unknown,
            "parse_failed_ids": sorted(set(all_parse_failed)),
            "parse_failed_count": len(set(all_parse_failed)),
            "recall_ratio": round(len(scored) / len(candidates), 4) if candidates else 1.0,
            "unique_clusters": unique_clusters,
            "multi_source_clusters": multi_source_clusters,
            "section_counts": section_counts,
            "bucket_counts": bucket_counts,
            "calls": total_calls,
            "finish_reason": ",".join(finish_reasons),
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "actual_model": actual_model,
        }

    valid_count = sum(1 for item in scored if not item.parse_failed and item.final_score is not None)
    parse_failed_ids = list(stats.get("parse_failed_ids", []))
    if parse_failed_ids:
        logger.warning(
            "Pass 0 有 %d 条候选分值解析失败，已安全拦截（永不放行）: %s",
            len(parse_failed_ids),
            ", ".join(parse_failed_ids[:10]),
        )
    if valid_count == 0:
        raise ScoringFailedError(
            f"Pass 0 全部 {len(candidates)} 条候选均无有效评分（parse_failed={len(parse_failed_ids)}）"
        )

    scored.sort(key=_scored_sort_key)
    stats["valid_count"] = valid_count
    return scored, stats


def _dedupe_by_event_cluster(scored: Sequence[ScoredItem]) -> list[ScoredItem]:
    """同一 event_cluster 只保留综合分最高的一条（并列优先 T1 > T2 > T3 > T4）。"""
    best_by_cluster: dict[str, ScoredItem] = {}
    for item in sorted(scored, key=_scored_sort_key):
        if item.parse_failed or item.final_score is None:
            continue
        key = item.event_cluster.strip().lower() or item.candidate.id
        if key not in best_by_cluster:
            best_by_cluster[key] = item
    return sorted(best_by_cluster.values(), key=_scored_sort_key)


def _first_hand_ratio(items: Sequence[ScoredItem]) -> float:
    if not items:
        return 0.0
    fh = sum(1 for s in items if s.candidate.tier in ("T1", "T2"))
    return fh / len(items)


def _effective_thresholds(
    item: ScoredItem,
    *,
    settings: AppConfig,
) -> tuple[float, float]:
    select_cfg = settings.processing.select
    min_final = select_cfg.min_final_score
    min_imp = select_cfg.min_importance
    ov = settings.processing.profiles.get(item.profile_id) if item.profile_id else None
    if ov is not None:
        if ov.min_final_score is not None:
            min_final = ov.min_final_score
        if ov.min_importance is not None:
            min_imp = ov.min_importance
    return min_final, min_imp


def select_items(
    scored: Sequence[ScoredItem],
    *,
    target_date: str,
    settings: AppConfig,
) -> tuple[list[ScoredItem], list[ScoredItem], dict[str, Any]]:
    """按工作日/周末配额、T4 上限、严格阈值与一手占比目标选品，返回 (selected, github_reserve, meta)。"""
    select_cfg = settings.processing.select
    weekday_cfg = select_cfg.weekday
    weekend_cfg = select_cfg.weekend
    shortfall_cfg = settings.runtime.shortfall

    t4_max = select_cfg.t4_max_per_day
    fh_target = select_cfg.first_handedness_target
    weekday_min_total = shortfall_cfg.weekday_min_total

    is_weekend = date.fromisoformat(target_date).weekday() >= 5
    if is_weekend:
        sec_min = weekend_cfg.per_section.min
        sec_max = weekend_cfg.per_section.max
        quotas: dict[Section, tuple[int, int]] = {
            "ai": (sec_min, sec_max),
            "tech": (sec_min, sec_max),
            "github": (sec_min, sec_max),
        }
        total_max: int | None = weekend_cfg.total_max
    else:
        gh_count = weekday_cfg.github.count
        quotas = {
            "ai": (weekday_cfg.ai.min, weekday_cfg.ai.max),
            "tech": (weekday_cfg.tech.min, weekday_cfg.tech.max),
            "github": (gh_count, gh_count),
        }
        total_max = None

    deduped = _dedupe_by_event_cluster(scored)
    qualified: list[ScoredItem] = []
    for s in deduped:
        if s.section == "github" and s.candidate.tier == "T4":
            continue
        min_final, min_imp = _effective_thresholds(s, settings=settings)
        if passes_score_threshold(s, min_final_score=min_final, min_importance=min_imp):
            qualified.append(s)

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
