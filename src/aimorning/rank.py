"""Pass 0 分桶/全局打分聚类（省钱两级路由 + 零 Token 跨桶簇归并 + 严格阈值）与两阶段配额选品引擎。"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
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
from aimorning.normalize import EN_STOPWORDS, normalize_title, title_similarity, token_jaccard
from aimorning.profiles import SECTION_TO_DEFAULT_PROFILE, ProcessingProfile

logger = logging.getLogger(__name__)

_GH_REPO_URL_RE = re.compile(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_GH_REPO_TITLE_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")
_ARXIV_ID_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|huggingface\.co/papers/)(\d{4}\.\d{4,5})(?:v\d+)?"
)
_SLUG_SPLIT_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_DIGIT_TOKEN_RE = re.compile(r"\d+")

_RESERVED_GITHUB_OWNERS: frozenset[str] = frozenset(
    {
        "trending",
        "topics",
        "orgs",
        "features",
        "blog",
        "about",
        "sponsors",
        "settings",
        "notifications",
        "explore",
        "collections",
    }
)

_GENERIC_CLUSTER_STOPWORDS: frozenset[str] = EN_STOPWORDS | frozenset(
    {
        "ai",
        "new",
        "news",
        "release",
        "releases",
        "released",
        "launch",
        "launches",
        "launched",
        "update",
        "updates",
        "model",
        "models",
        "open",
        "source",
        "cluster",
        "tech",
        "github",
        "repo",
        "blog",
        "post",
        "item",
        "paper",
        "discussion",
    }
)


class ScoringFailedError(RuntimeError):
    """Pass 0 全部候选均解析失败或无任何有效评分时抛出。"""


def _scored_sort_key(item: ScoredItem) -> tuple[int, float, float, int, int, str]:
    invalid_rank = 1 if (item.parse_failed or item.final_score is None) else 0
    rank_val = item.ranking_score if item.ranking_score is not None else -1.0
    raw_val = item.final_score if item.final_score is not None else -1.0
    return (
        invalid_rank,
        -rank_val,
        -raw_val,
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
    """严格打分阈值校验：仅比较物理 0-5 质量分 final_score，parse_failed 或 None 绝不放行。"""
    if item.parse_failed or item.final_score is None or item.importance is None:
        return False
    if min_final_score is not None and item.final_score < min_final_score:
        return False
    if min_importance is not None and item.importance < min_importance:
        return False
    return True


# ==================== 零 Token 确定性跨桶事件簇归并 ====================


@dataclass(frozen=True)
class _ClusterFingerprint:
    bucket: str
    slug: str
    norm_title: str
    title_digits: frozenset[str]
    entity_keys: frozenset[str]
    gh_repos: frozenset[str]
    core_tokens: frozenset[str]
    digits: frozenset[str]


def _infer_routing_bucket(cand: Candidate, source_profiles: Mapping[str, str] | None = None) -> str:
    if source_profiles and cand.source_id in source_profiles:
        return source_profiles[cand.source_id]
    if cand.section_hint in SECTION_TO_DEFAULT_PROFILE:
        return SECTION_TO_DEFAULT_PROFILE[cand.section_hint]  # type: ignore[index]
    return "mixed"


def _extract_entity_anchors(cand: Candidate) -> tuple[frozenset[str], frozenset[str]]:
    keys: set[str] = set()
    gh_repos: set[str] = set()
    for url_str in (cand.canonical_url, cand.url):
        gh_m = _GH_REPO_URL_RE.match(url_str)
        if gh_m and gh_m.group(1).lower() not in _RESERVED_GITHUB_OWNERS:
            repo_slug = f"{gh_m.group(1).lower()}/{gh_m.group(2).lower().removesuffix('.git')}"
            keys.add(f"gh:{repo_slug}")
            gh_repos.add(repo_slug)
        ax_m = _ARXIV_ID_RE.search(url_str.lower())
        if ax_m:
            keys.add(f"arxiv:{ax_m.group(1)}")

    if cand.section_hint == "github":
        title_m = _GH_REPO_TITLE_RE.match(cand.title.strip())
        if title_m:
            repo_slug = f"{title_m.group(1).lower()}/{title_m.group(2).lower()}"
            keys.add(f"gh:{repo_slug}")
            gh_repos.add(repo_slug)
    return frozenset(keys), frozenset(gh_repos)


def _build_fingerprint(
    item: ScoredItem,
    *,
    source_profiles: Mapping[str, str] | None = None,
) -> _ClusterFingerprint:
    slug = item.event_cluster.strip().lower()
    raw_tokens = [tok for tok in _SLUG_SPLIT_RE.split(slug) if tok]
    core_tokens = frozenset(
        tok
        for tok in raw_tokens
        if tok not in _GENERIC_CLUSTER_STOPWORDS and not tok.isdigit()
    )
    digits = frozenset(_DIGIT_TOKEN_RE.findall(slug))
    norm_t = normalize_title(item.candidate.title)
    title_digits = frozenset(_DIGIT_TOKEN_RE.findall(norm_t))
    entity_keys, gh_repos = _extract_entity_anchors(item.candidate)
    return _ClusterFingerprint(
        bucket=_infer_routing_bucket(item.candidate, source_profiles),
        slug=slug,
        norm_title=norm_t,
        title_digits=title_digits,
        entity_keys=entity_keys,
        gh_repos=gh_repos,
        core_tokens=core_tokens,
        digits=digits,
    )


def _is_same_cross_bucket_event(
    a: ScoredItem,
    fa: _ClusterFingerprint,
    b: ScoredItem,
    fb: _ClusterFingerprint,
    *,
    title_sim_threshold: float,
    token_jaccard_threshold: float,
) -> bool:
    # 1. 硬锚点（全桶通用）：显式同 event_cluster、同规范化 URL、同 GitHub 仓库或同 arXiv 论文 ID
    if fa.slug and fa.slug == fb.slug:
        return True
    if a.candidate.canonical_url == b.candidate.canonical_url:
        return True
    if fa.entity_keys & fb.entity_keys:
        return True

    haystack_b = f"{b.candidate.title} {b.candidate.canonical_url}".lower()
    if any(repo in haystack_b for repo in fa.gh_repos):
        return True
    haystack_a = f"{a.candidate.title} {a.candidate.canonical_url}".lower()
    if any(repo in haystack_a for repo in fb.gh_repos):
        return True

    # 2. 软锚点（仅用于跨路由桶且数字/版本号无冲突的条目，不推翻同桶内 LLM 显式区分的不同簇）
    if fa.bucket == fb.bucket:
        return False

    if fa.norm_title and fb.norm_title and fa.title_digits == fb.title_digits:
        if token_jaccard(fa.norm_title, fb.norm_title) >= token_jaccard_threshold:
            return True
        if title_similarity(fa.norm_title, fb.norm_title) >= title_sim_threshold:
            return True

    if fa.digits == fb.digits and len(fa.core_tokens) >= 2 and len(fb.core_tokens) >= 2:
        shared = len(fa.core_tokens & fb.core_tokens)
        min_len = min(len(fa.core_tokens), len(fb.core_tokens))
        if shared >= 2 and (shared / min_len) >= 0.66:
            return True
    return False


def _group_cross_bucket_components(
    valid_items: Sequence[ScoredItem],
    *,
    title_sim_threshold: float = 0.88,
    token_jaccard_threshold: float = 0.75,
    source_profiles: Mapping[str, str] | None = None,
) -> list[list[ScoredItem]]:
    n = len(valid_items)
    if n <= 1:
        return [[item] for item in valid_items]

    fingerprints = [
        _build_fingerprint(item, source_profiles=source_profiles) for item in valid_items
    ]
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if _is_same_cross_bucket_event(
                valid_items[i],
                fingerprints[i],
                valid_items[j],
                fingerprints[j],
                title_sim_threshold=title_sim_threshold,
                token_jaccard_threshold=token_jaccard_threshold,
            ):
                ri, rj = _find(i), _find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: dict[int, list[ScoredItem]] = {}
    for idx, item in enumerate(valid_items):
        groups.setdefault(_find(idx), []).append(item)
    return list(groups.values())


def _harmonize_cross_bucket_clusters(
    scored: list[ScoredItem],
    *,
    settings: AppConfig | None = None,
    source_profiles: Mapping[str, str] | None = None,
) -> None:
    """将跨桶同事件连通分量的 event_cluster 统一对齐为该分量最优代表的 canonical slug。"""
    dedupe_cfg = settings.processing.dedupe if settings is not None else None
    t_sim = dedupe_cfg.title_similarity if dedupe_cfg is not None else 0.88
    t_jac = dedupe_cfg.token_jaccard if dedupe_cfg is not None else 0.75
    valid = [s for s in scored if not s.parse_failed and s.final_score is not None]
    for comp in _group_cross_bucket_components(
        valid,
        title_sim_threshold=t_sim,
        token_jaccard_threshold=t_jac,
        source_profiles=source_profiles,
    ):
        if len(comp) <= 1:
            continue
        leader = min(comp, key=_scored_sort_key)
        canonical_slug = leader.event_cluster.strip().lower() or leader.candidate.id
        for member in comp:
            member.event_cluster = canonical_slug


def _dedupe_by_event_cluster(
    scored: Sequence[ScoredItem],
    *,
    settings: AppConfig | None = None,
) -> list[ScoredItem]:
    """跨桶事件簇归并去重：每个事件簇只保留最优代表并汇总跨源共振数。"""
    dedupe_cfg = settings.processing.dedupe if settings is not None else None
    t_sim = dedupe_cfg.title_similarity if dedupe_cfg is not None else 0.88
    t_jac = dedupe_cfg.token_jaccard if dedupe_cfg is not None else 0.75
    valid = [s for s in scored if not s.parse_failed and s.final_score is not None]
    representatives: list[ScoredItem] = []
    for comp in _group_cross_bucket_components(
        valid,
        title_sim_threshold=t_sim,
        token_jaccard_threshold=t_jac,
    ):
        best = min(comp, key=_scored_sort_key)
        unique_sources = {m.candidate.source_id for m in comp}
        representatives.append(
            replace(best, resonance_count=max(best.resonance_count, len(unique_sources)))
        )
    return sorted(representatives, key=_scored_sort_key)


# ==================== 省钱两级分桶路由与 Pass 0 打分 ====================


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
                    set(stats.get("parse_failed_ids", []))
                    | set(retry_stats.get("parse_failed_ids", []))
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
    """调用 Pass 0 打分聚类（传入 profiles 时按省钱两级路由分桶批量打分并做跨桶簇归并）。"""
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

        _harmonize_cross_bucket_clusters(
            scored,
            settings=settings,
            source_profiles=source_profiles,
        )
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


# ==================== 两阶段单源限流水填充选品 ====================


def _first_hand_ratio(items: Sequence[ScoredItem]) -> float:
    if not items:
        return 0.0
    fh = sum(1 for s in items if s.candidate.tier in ("T1", "T2"))
    return fh / len(items)


def _effective_thresholds(item: ScoredItem, *, settings: AppConfig) -> tuple[float, float]:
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


def _filter_seen_clusters(
    items: Sequence[ScoredItem],
    *,
    seen_entries: Sequence[Mapping[str, Any]],
    exclude_seen_date: str | None,
) -> tuple[list[ScoredItem], int]:
    if not seen_entries:
        return list(items), 0
    seen_clusters = {
        str(e.get("event_cluster") or "").strip().lower()
        for e in seen_entries
        if (exclude_seen_date is None or str(e.get("date") or "") != exclude_seen_date)
        and str(e.get("event_cluster") or "").strip()
    }
    if not seen_clusters:
        return list(items), 0
    kept = [s for s in items if s.event_cluster.strip().lower() not in seen_clusters]
    return kept, len(items) - len(kept)


def _two_pass_water_fill(
    qualified: Sequence[ScoredItem],
    *,
    quotas: Mapping[Section, tuple[int, int]],
    per_source_cap: int,
    t4_max: int,
) -> tuple[dict[Section, list[ScoredItem]], dict[str, int]]:
    """两阶段水填充：Pass A 实施非 GitHub 单源上限；Pass B 仅在板块不足 min 时保底回填。"""
    chosen: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    deferred: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    source_counts: dict[str, int] = {}
    t4_used = 0

    def _can_take_source(item: ScoredItem) -> bool:
        if item.section == "github":
            return True
        return source_counts.get(item.candidate.source_id, 0) < per_source_cap

    def _record_pick(item: ScoredItem) -> None:
        nonlocal t4_used
        chosen[item.section].append(item)
        if item.section != "github":
            sid = item.candidate.source_id
            source_counts[sid] = source_counts.get(sid, 0) + 1
        if item.candidate.tier == "T4":
            t4_used += 1

    ordered = sorted(qualified, key=_scored_sort_key)
    primaries = [s for s in ordered if not s.candidate.is_supplement]
    supplements = [s for s in ordered if s.candidate.is_supplement]

    # Pass A1: 主池按全局 ranking_score 分配至板块 max
    for item in primaries:
        _, q_max = quotas[item.section]
        if len(chosen[item.section]) >= q_max:
            continue
        if item.candidate.tier == "T4" and t4_used >= t4_max:
            continue
        if not _can_take_source(item):
            deferred[item.section].append(item)
            continue
        _record_pick(item)

    # Pass A2: 24-48h 补位池仅在板块不足 min 时补至 min
    for item in supplements:
        q_min, _ = quotas[item.section]
        if len(chosen[item.section]) >= q_min:
            continue
        if item.candidate.tier == "T4" and t4_used >= t4_max:
            continue
        if not _can_take_source(item):
            deferred[item.section].append(item)
            continue
        _record_pick(item)

    # Pass B: 若遍历所有其他信源后仍不足板块 min，允许从被单源上限暂缓的合格候选中补足至 min
    for sec in ("ai", "tech", "github"):
        q_min, _ = quotas[sec]
        for item in deferred[sec]:
            if len(chosen[sec]) >= q_min:
                break
            if item.candidate.tier == "T4" and t4_used >= t4_max:
                continue
            _record_pick(item)
        chosen[sec].sort(key=_scored_sort_key)

    return chosen, source_counts


def _rebalance_first_hand_target(
    chosen_by_sec: dict[Section, list[ScoredItem]],
    by_section: Mapping[Section, Sequence[ScoredItem]],
    *,
    source_counts: dict[str, int],
    per_source_cap: int,
    fh_target: float,
) -> None:
    def _all_chosen() -> list[ScoredItem]:
        return [*chosen_by_sec["ai"], *chosen_by_sec["tech"], *chosen_by_sec["github"]]

    while _all_chosen() and _first_hand_ratio(_all_chosen()) < fh_target:
        swapped = False
        chosen_ids = {s.candidate.id for s in _all_chosen()}
        for sec in ("ai", "tech"):
            unselected_fh = [
                s
                for s in by_section[sec]
                if s.candidate.id not in chosen_ids
                and s.candidate.tier in ("T1", "T2")
                and source_counts.get(s.candidate.source_id, 0) < per_source_cap
            ]
            replaceable = [s for s in chosen_by_sec[sec] if s.candidate.tier in ("T3", "T4")]
            if unselected_fh and replaceable:
                victim = max(replaceable, key=_scored_sort_key)
                replacement = min(unselected_fh, key=_scored_sort_key)
                chosen_by_sec[sec].remove(victim)
                chosen_by_sec[sec].append(replacement)
                chosen_by_sec[sec].sort(key=_scored_sort_key)
                v_sid = victim.candidate.source_id
                r_sid = replacement.candidate.source_id
                source_counts[v_sid] = max(0, source_counts.get(v_sid, 1) - 1)
                source_counts[r_sid] = source_counts.get(r_sid, 0) + 1
                swapped = True
                break
        if not swapped:
            break


def select_items(
    scored: Sequence[ScoredItem],
    *,
    target_date: str,
    settings: AppConfig,
    seen_entries: Sequence[Mapping[str, Any]] = (),
    exclude_seen_date: str | None = None,
) -> tuple[list[ScoredItem], dict[Section, list[ScoredItem]], dict[str, Any]]:
    """按配额、单源 3/2 上限、T4 上限、严格阈值与一手占比选品，返回 (selected, reserves, meta)。"""
    select_cfg = settings.processing.select
    weekday_cfg = select_cfg.weekday
    weekend_cfg = select_cfg.weekend
    shortfall_cfg = settings.runtime.shortfall

    is_weekend = date.fromisoformat(target_date).weekday() >= 5
    per_source_cap = (
        select_cfg.per_source_max_weekend if is_weekend else select_cfg.per_source_max_weekday
    )
    if is_weekend:
        sec_min, sec_max = weekend_cfg.per_section.min, weekend_cfg.per_section.max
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

    deduped = _dedupe_by_event_cluster(scored, settings=settings)
    unseen_items, dropped_seen_cluster = _filter_seen_clusters(
        deduped,
        seen_entries=seen_entries,
        exclude_seen_date=exclude_seen_date,
    )

    qualified: list[ScoredItem] = []
    for item in unseen_items:
        if item.section == "github" and item.candidate.tier == "T4":
            continue
        min_final, min_imp = _effective_thresholds(item, settings=settings)
        if passes_score_threshold(item, min_final_score=min_final, min_importance=min_imp):
            qualified.append(item)

    by_section: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    for item in qualified:
        by_section[item.section].append(item)

    chosen_by_sec, source_counts = _two_pass_water_fill(
        qualified,
        quotas=quotas,
        per_source_cap=per_source_cap,
        t4_max=select_cfg.t4_max_per_day,
    )
    _rebalance_first_hand_target(
        chosen_by_sec,
        by_section,
        source_counts=source_counts,
        per_source_cap=per_source_cap,
        fh_target=select_cfg.first_handedness_target,
    )

    def _all_chosen() -> list[ScoredItem]:
        return [*chosen_by_sec["ai"], *chosen_by_sec["tech"], *chosen_by_sec["github"]]

    if total_max is not None:
        sec_floor = weekend_cfg.per_section.min
        while len(_all_chosen()) > total_max:
            non_empty = [sec for sec in ("ai", "tech", "github") if chosen_by_sec[sec]]
            if not non_empty:
                break
            over_min = [sec for sec in non_empty if len(chosen_by_sec[sec]) > sec_floor]
            drop_sec = max(
                over_min or non_empty,
                key=lambda sec: _scored_sort_key(chosen_by_sec[sec][-1]),
            )
            chosen_by_sec[drop_sec].pop()

    selected = _all_chosen()
    selected_ids = {s.candidate.id for s in selected}
    reserves: dict[Section, list[ScoredItem]] = {
        sec: [s for s in by_section[sec] if s.candidate.id not in selected_ids]
        for sec in ("ai", "tech", "github")
    }

    ratio = _first_hand_ratio(selected)
    shortfall = (not is_weekend) and (len(selected) < shortfall_cfg.weekday_min_total)
    meta = {
        "is_weekend": is_weekend,
        "per_source_cap": per_source_cap,
        "dropped_seen_cluster": dropped_seen_cluster,
        "qualified_count": len(qualified),
        "selected_count": len(selected),
        "section_counts": {sec: len(chosen_by_sec[sec]) for sec in ("ai", "tech", "github")},
        "first_hand_ratio": round(ratio, 4),
        "below_first_handedness_target": bool(selected) and (ratio < select_cfg.first_handedness_target),
        "shortfall": shortfall,
    }
    return selected, reserves, meta
