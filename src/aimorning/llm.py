"""主流水线 LLM 凭据解析、Prompt 构建与严格结构化 JSON 边界解析器。"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aimorning.config_schema import LLMConfig
from aimorning.llm_router import LLMCallResult, LLMClient
from aimorning.models import Candidate, ScoredItem, Section

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "LLMCallResult",
    "LLMClient",
    "build_score_user_prompt",
    "build_write_user_prompt",
    "extract_json_object",
    "load_prompt",
    "parse_score_response",
    "parse_strict_score",
    "parse_write_response",
    "recompute_cluster_stats",
    "resolve_llm_api_key",
    "resolve_llm_base_url",
    "resolve_llm_model",
]

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

DEFAULT_BASE_URL = "https://opencode.ai/zen/go/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"


def resolve_llm_api_key(env: Mapping[str, str] | None = None) -> str | None:
    """解析 LLM API Key：优先 LLM_API_KEY，兼容回退 DEEPSEEK_API_KEY。"""
    source = env if env is not None else os.environ
    for key in ("LLM_API_KEY", "DEEPSEEK_API_KEY"):
        val = str(source.get(key) or "").strip()
        if val:
            return val
    return None


def resolve_llm_base_url(
    llm_cfg: LLMConfig,
    *,
    override: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """解析首位 Provider base_url：CLI --base-url > 环境变量 LLM_BASE_URL > settings.yaml > 默认值。"""
    if override and override.strip():
        return override.strip()
    source = env if env is not None else os.environ
    env_val = str(source.get("LLM_BASE_URL") or "").strip()
    if env_val:
        return env_val
    return llm_cfg.primary_provider.base_url.strip() or DEFAULT_BASE_URL


def resolve_llm_model(
    llm_cfg: LLMConfig,
    *,
    override: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """解析首位 Provider 模型 ID：CLI --model > 环境变量 LLM_MODEL > settings.yaml > 默认值。"""
    if override and override.strip():
        return override.strip()
    source = env if env is not None else os.environ
    env_val = str(source.get("LLM_MODEL") or "").strip()
    if env_val:
        return env_val
    return llm_cfg.primary_provider.model.strip() or DEFAULT_MODEL


def load_prompt(name: str) -> str:
    path = _PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8").strip()


def extract_json_object(raw: str) -> dict[str, Any]:
    """解析 LLM 返回的 JSON 对象（兼容 ```json 代码块包裹，拒绝截断或非对象）。"""
    text = raw.strip()
    if not text:
        raise ValueError("Empty LLM response")
    cleaned = _FENCE_RE.sub("", text).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("LLM response does not contain a complete JSON object")
        parsed = json.loads(cleaned[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def parse_strict_score(value: Any) -> float | None:
    """严格解析 0-5 评分：拒绝 bool、NaN、Inf 与非数值；0.0 是有效低分而非 None。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned or cleaned.lower() in (
            "nan",
            "inf",
            "+inf",
            "-inf",
            "true",
            "false",
            "null",
            "none",
        ):
            return None
        try:
            num = float(cleaned)
        except ValueError:
            return None
    else:
        return None

    if math.isnan(num) or math.isinf(num):
        return None
    return max(0.0, min(5.0, num))


def recompute_cluster_stats(scored: Sequence[ScoredItem]) -> tuple[dict[str, int], int, int]:
    """统一重算跨源共振数（resonance_count）与板块/簇统计（仅统计有效条目）。"""
    cluster_sources: dict[str, set[str]] = {}
    for item in scored:
        if not item.parse_failed:
            cluster_sources.setdefault(item.event_cluster, set()).add(item.candidate.source_id)
    for item in scored:
        item.resonance_count = len(
            cluster_sources.get(item.event_cluster, {item.candidate.source_id})
        )

    section_counts = {"ai": 0, "tech": 0, "github": 0}
    for item in scored:
        if not item.parse_failed:
            section_counts[item.section] += 1

    unique_clusters = len(cluster_sources)
    multi_source_clusters = sum(1 for srcs in cluster_sources.values() if len(srcs) >= 2)
    return section_counts, unique_clusters, multi_source_clusters


def _coerce_section(raw_section: Any, candidate: Candidate) -> Section:
    if candidate.section_hint == "github":
        return "github"
    val = str(raw_section or "").strip().lower()
    if val in ("ai", "tech"):
        return val  # type: ignore[return-value]
    return "tech" if candidate.section_hint == "tech" else "ai"


def parse_score_response(
    raw_json: dict[str, Any],
    candidates: Sequence[Candidate],
    *,
    forced_profile: Any | None = None,
    profiles: Mapping[str, Any] | None = None,
    profile_overrides: Mapping[str, Any] | None = None,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """将 Pass 0 打分 JSON 校验并转换为强类型 ScoredItem 列表与召回/解析失败统计。"""
    from aimorning.profiles import SECTION_TO_DEFAULT_PROFILE, resolve_effective_weights

    items_raw = raw_json.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("Score response missing 'items' list")

    by_id = {c.id: c for c in candidates}
    seen_ids: set[str] = set()
    unknown_ids: list[str] = []
    parse_failed_ids: list[str] = []
    scored: list[ScoredItem] = []

    for row in items_raw:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id", "")).strip()
        if not cid or cid not in by_id:
            if cid:
                unknown_ids.append(cid)
            continue
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        cand = by_id[cid]

        imp = parse_strict_score(row.get("importance"))
        fh = parse_strict_score(row.get("first_handedness"))
        nov = parse_strict_score(row.get("novelty"))
        rel = parse_strict_score(row.get("relevance"))
        parse_failed = any(v is None for v in (imp, fh, nov, rel))
        if parse_failed:
            parse_failed_ids.append(cid)

        resolved_profile = forced_profile
        if resolved_profile is not None:
            section: Section = resolved_profile.section
            profile_id = resolved_profile.id
        else:
            raw_pid = str(row.get("profile_id") or "").strip().lower()
            if (
                profiles
                and raw_pid in profiles
                and (cand.section_hint != "github" or profiles[raw_pid].section == "github")
            ):
                resolved_profile = profiles[raw_pid]
                section = resolved_profile.section
                profile_id = resolved_profile.id
            else:
                section = _coerce_section(row.get("section"), cand)
                profile_id = SECTION_TO_DEFAULT_PROFILE[section]
                if profiles and profile_id in profiles:
                    resolved_profile = profiles[profile_id]

        weights = resolve_effective_weights(resolved_profile, overrides=profile_overrides)
        cluster = str(row.get("event_cluster") or cid).strip().lower()
        scored.append(
            ScoredItem(
                candidate=cand,
                importance=imp,
                first_handedness=fh,
                novelty=nov,
                relevance=rel,
                section=section,
                event_cluster=cluster,
                keep_with_reason=str(row.get("keep_with_reason") or "").strip(),
                profile_id=profile_id,
                weights=weights,
                parse_failed=parse_failed,
            )
        )

    section_counts, unique_clusters, multi_source_clusters = recompute_cluster_stats(scored)
    scored.sort(
        key=lambda s: (
            not s.parse_failed and s.final_score is not None,
            s.final_score if s.final_score is not None else -1.0,
            s.importance if s.importance is not None else -1.0,
        ),
        reverse=True,
    )
    missing_ids = [c.id for c in candidates if c.id not in seen_ids]
    input_count = len(candidates)
    valid_count = sum(
        1 for item in scored if not item.parse_failed and item.final_score is not None
    )
    stats = {
        "input_count": input_count,
        "returned_count": len(scored),
        "valid_count": valid_count,
        "parse_failed_count": len(parse_failed_ids),
        "parse_failed_ids": parse_failed_ids,
        "missing_ids": missing_ids,
        "unknown_ids": unknown_ids,
        "recall_ratio": round(len(scored) / input_count, 4) if input_count else 1.0,
        "unique_clusters": unique_clusters,
        "multi_source_clusters": multi_source_clusters,
        "section_counts": section_counts,
    }
    return scored, stats


def parse_write_response(
    raw_json: dict[str, Any],
    selected_ids: Sequence[str],
    *,
    summary_min_chars: int = 40,
    summary_max_chars: int = 180,
    why_max_chars: int = 65,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """校验 Pass 1 写作 JSON（对齐 DigestReport/DigestItem 契约并统计弹性字数合规率）。"""
    items_raw = raw_json.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("Write response missing 'items' list")

    expected = set(selected_ids)
    parsed_items: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    summary_lengths: list[int] = []
    why_lengths: list[int] = []
    guardrail_violations: list[str] = []

    for row in items_raw:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id", "")).strip()
        if not cid or cid not in expected or cid in seen_ids:
            continue
        seen_ids.add(cid)
        title_zh = str(row.get("title_zh") or "").strip()
        summary = str(row.get("summary") or "").strip()
        why = str(row.get("why") or "").strip()
        parsed_items.append({"id": cid, "title_zh": title_zh, "summary": summary, "why": why})

        s_len = len(summary)
        w_len = len(why)
        summary_lengths.append(s_len)
        why_lengths.append(w_len)
        if s_len < summary_min_chars or s_len > summary_max_chars:
            guardrail_violations.append(f"{cid}:summary={s_len}字")
        if w_len == 0 or w_len > why_max_chars:
            guardrail_violations.append(f"{cid}:why={w_len}字")

    brief_raw = raw_json.get("brief")
    brief_items: list[dict[str, str]] = []
    if isinstance(brief_raw, list):
        for b in brief_raw:
            if isinstance(b, dict) and str(b.get("text") or "").strip():
                brief_items.append(
                    {"id": str(b.get("id") or "").strip(), "text": str(b["text"]).strip()}
                )

    trend_raw = raw_json.get("trend")
    trend_obj = trend_raw if isinstance(trend_raw, dict) and trend_raw.get("text") else None

    missing_ids = [cid for cid in selected_ids if cid not in seen_ids]
    total = len(selected_ids)
    stats = {
        "input_count": total,
        "returned_count": len(parsed_items),
        "missing_ids": missing_ids,
        "recall_ratio": round(len(parsed_items) / total, 4) if total else 1.0,
        "summary_min": min(summary_lengths) if summary_lengths else 0,
        "summary_max": max(summary_lengths) if summary_lengths else 0,
        "why_max": max(why_lengths) if why_lengths else 0,
        "guardrail_violations": guardrail_violations,
        "brief_count": len(brief_items),
        "has_trend": trend_obj is not None,
    }
    return {"brief": brief_items, "items": parsed_items, "trend": trend_obj}, stats


def build_score_user_prompt(candidates: Sequence[Candidate]) -> str:
    compact = [
        {
            "id": c.id,
            "source_id": c.source_id,
            "source_name": c.source_name,
            "tier": c.tier,
            "section_hint": c.section_hint,
            "published_at": c.published_at,
            "title": c.title,
            "description": c.description,
            "url": c.canonical_url,
            "native_score": c.native_score,
        }
        for c in candidates
    ]
    return "以下是当天预筛候选条目，请严格按规则输出 JSON：\n\n" + json.dumps(
        {"candidates": compact}, ensure_ascii=False, indent=2
    )


def build_write_user_prompt(
    items: Sequence[ScoredItem],
    *,
    brief_ids: Sequence[str],
    include_trend: bool = True,
) -> str:
    payload_items = [
        {
            "id": s.candidate.id,
            "section": s.section,
            "source_name": s.candidate.source_name,
            "source_type": s.source_type,
            "published_at": s.candidate.published_at,
            "title": s.candidate.title,
            "url": s.candidate.canonical_url,
            "content": s.candidate.full_text or s.candidate.description,
            "content_source": "full_text" if s.candidate.full_text else "description_fallback",
        }
        for s in items
    ]
    body: dict[str, Any] = {
        "brief_target_ids": list(brief_ids),
        "include_trend": include_trend,
        "items": payload_items,
    }
    return "以下是已补全正文/摘要的入围条目，请严格按写作红线输出 JSON：\n\n" + json.dumps(
        body, ensure_ascii=False, indent=2
    )
