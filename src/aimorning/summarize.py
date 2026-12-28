"""Pass 1 中文早报写作（定型 single 模式、弹性字数重写、趋势观察校验与 DigestReport 组装）。"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from aimorning.adapters import parse_timestamp
from aimorning.config_schema import AppConfig
from aimorning.llm import (
    LLMClient,
    build_write_user_prompt,
    extract_json_object,
    load_prompt,
    parse_write_response,
)
from aimorning.models import DigestItem, DigestReport, HealthSummary, ScoredItem

logger = logging.getLogger(__name__)


def _format_published_display(iso_str: str) -> str:
    dt = parse_timestamp(iso_str)
    if dt is not None:
        return dt.strftime("%Y-%m-%d %H:%M")
    return iso_str[:16].replace("T", " ")


def _validate_trend(
    trend_obj: dict[str, Any] | None,
    by_id: dict[str, ScoredItem],
    *,
    trend_mode: str = "auto",
) -> str | None:
    """趋势观察门槛：trend_mode=off 恒关闭；auto 需>=3条且含T1/T2；always 放宽至>=2条有效入选项。"""
    if trend_mode == "off" or not isinstance(trend_obj, dict):
        return None
    text = str(trend_obj.get("text") or "").strip()
    raw_ids = trend_obj.get("item_ids")
    if not text or not isinstance(raw_ids, list):
        return None
    valid_ids = [str(cid) for cid in raw_ids if str(cid) in by_id]
    unique_valid = list(dict.fromkeys(valid_ids))
    min_refs = 2 if trend_mode == "always" else 3
    if len(unique_valid) < min_refs:
        return None
    if trend_mode == "auto":
        has_high_tier = any(by_id[cid].candidate.tier in ("T1", "T2") for cid in unique_valid)
        if not has_high_tier:
            return None
    if len(text) < 60 or len(text) > 220:
        return None
    return text


def summarize_report(
    client: LLMClient,
    selected: Sequence[ScoredItem],
    *,
    target_date: str,
    settings: AppConfig,
    model: str,
    health: HealthSummary | None = None,
    page_url: str | None = None,
    first_hand_ratio: float = 0.0,
) -> tuple[DigestReport, dict[str, Any]]:
    """使用 single 模式生成中文早报 DigestReport；单条越界/遗漏仅局部重写 1 次，绝不丢弃高分条目。"""
    llm_cfg = settings.processing.llm
    guardrails = settings.processing.write_guardrails
    synthesis = settings.digest.synthesis
    temperature = llm_cfg.temperature_write
    max_tokens = llm_cfg.max_tokens_write
    summary_min = guardrails.summary_min_chars
    summary_max = guardrails.summary_max_chars
    why_max = guardrails.why_max_chars
    brief_enabled = synthesis.brief_mode != "off"
    trend_mode = synthesis.trend_mode
    include_trend = trend_mode != "off"

    items_list = list(selected)
    if not items_list:
        empty = DigestReport(
            date=target_date,
            page_url=page_url,
            first_hand_ratio=first_hand_ratio,
            health=health,
        )
        return empty, {"calls": 0, "rewrites": 0, "returned_count": 0, "trend_included": False}

    by_id = {s.candidate.id: s for s in items_list}
    selected_ids = [s.candidate.id for s in items_list]
    top_for_brief = sorted(items_list, key=lambda s: s.final_score, reverse=True)[:3]
    brief_ids = [s.candidate.id for s in top_for_brief] if brief_enabled else []

    write_prompt = load_prompt("write")
    call1 = client.complete_json(
        model=model,
        system_prompt=write_prompt,
        user_prompt=build_write_user_prompt(
            items_list,
            brief_ids=brief_ids,
            include_trend=include_trend,
        ),
        temperature=temperature,
        max_tokens=max_tokens,
    )
    raw1 = extract_json_object(call1.content)
    parsed, stats = parse_write_response(
        raw1,
        selected_ids,
        summary_min_chars=summary_min,
        summary_max_chars=summary_max,
        why_max_chars=why_max,
    )

    written_by_id: dict[str, dict[str, str]] = {item["id"]: item for item in parsed["items"]}
    total_prompt_tokens = call1.prompt_tokens
    total_completion_tokens = call1.completion_tokens
    calls = 1
    rewrites = 0

    # 仅对遗漏或越界的条目发 1 次局部重写；仍微超则保留并记 warning，绝不丢弃头条
    offending_ids: list[str] = list(stats.get("missing_ids", []))
    for viol in stats.get("guardrail_violations", []):
        cid = str(viol).split(":", 1)[0]
        if cid in by_id and cid not in offending_ids:
            offending_ids.append(cid)

    if offending_ids:
        retry_items = [by_id[cid] for cid in offending_ids if cid in by_id]
        if retry_items:
            logger.warning(
                "Pass 1 有 %d 条遗漏或字数越界，发起 1 次局部重写: %s",
                len(retry_items),
                offending_ids,
            )
            try:
                call2 = client.complete_json(
                    model=model,
                    system_prompt=write_prompt,
                    user_prompt=build_write_user_prompt(
                        retry_items,
                        brief_ids=[],
                        include_trend=False,
                    ),
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                calls += 1
                rewrites = len(retry_items)
                total_prompt_tokens += call2.prompt_tokens
                total_completion_tokens += call2.completion_tokens
                raw2 = extract_json_object(call2.content)
                retry_parsed, _ = parse_write_response(
                    raw2,
                    [s.candidate.id for s in retry_items],
                    summary_min_chars=summary_min,
                    summary_max_chars=summary_max,
                    why_max_chars=why_max,
                )
                for item in retry_parsed["items"]:
                    written_by_id[item["id"]] = item
            except Exception as exc:
                logger.warning("局部重写失败（保留 Pass 1 原稿继续）: %s", exc)

    ai_items: list[DigestItem] = []
    tech_items: list[DigestItem] = []
    github_items: list[DigestItem] = []

    for scored in items_list:
        cand = scored.candidate
        w = written_by_id.get(cand.id)
        if w is None:
            logger.warning("条目 %s 经重写后仍缺失写作结果，使用原文标题与摘要兜底", cand.id)
            title_zh = cand.title
            summary = cand.description or cand.title
            why = scored.keep_with_reason or "值得关注的技术进展。"
        else:
            title_zh = w["title_zh"] or cand.title
            summary = w["summary"] or cand.description or cand.title
            why = w["why"] or scored.keep_with_reason or "值得关注的技术进展。"

        digest_item = DigestItem(
            id=cand.id,
            section=scored.section,
            title_zh=title_zh,
            title_original=cand.title,
            lang=cand.lang,
            source_name=cand.source_name,
            source_type=scored.source_type,
            published_at_display=_format_published_display(cand.published_at),
            summary=summary,
            why=why,
            canonical_url=cand.canonical_url,
            is_supplement=cand.is_supplement,
            event_cluster=scored.event_cluster,
        )
        if scored.section == "ai":
            ai_items.append(digest_item)
        elif scored.section == "tech":
            tech_items.append(digest_item)
        else:
            github_items.append(digest_item)

    brief_lines = [b["text"] for b in parsed["brief"][:3] if b.get("text")] if brief_enabled else []
    trend_text = _validate_trend(parsed.get("trend"), by_id, trend_mode=trend_mode)

    report = DigestReport(
        date=target_date,
        brief=brief_lines,
        ai_items=ai_items,
        tech_items=tech_items,
        github_items=github_items,
        trend_text=trend_text,
        page_url=page_url,
        first_hand_ratio=first_hand_ratio,
        health=health,
    )
    meta = {
        **stats,
        "calls": calls,
        "rewrites": rewrites,
        "finish_reason": call1.finish_reason,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "actual_model": call1.model,
        "trend_included": trend_text is not None,
    }
    return report, meta
