"""探针 B：对齐主流水线分桶打分 + single 写作的 OpenAI 兼容 LLM 实测工具（零副作用，仅输出至 out/）。"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from aimorning.collect import probe_enrich_candidate
from aimorning.config_schema import WriteGuardrailsConfig, load_app_config, load_sources_config
from aimorning.http import create_http_client
from aimorning.llm import (
    LLMClient,
    build_write_user_prompt,
    extract_json_object,
    load_prompt,
    parse_write_response,
    resolve_llm_api_key,
    resolve_llm_base_url,
    resolve_llm_model,
)
from aimorning.llm_router import LLMRouter
from aimorning.models import Candidate, ScoredItem, Section, _filter_known_fields
from aimorning.profiles import load_all_profiles
from aimorning.rank import _dedupe_by_event_cluster, score_candidates
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)


def _load_candidates_file(path: Path) -> list[Candidate]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("candidates", []) if isinstance(raw, dict) else raw
    return [
        Candidate(**_filter_known_fields(Candidate, row))
        for row in rows
        if isinstance(row, dict)
    ]


def _load_optional_source_maps(config_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    sources_path = config_dir / "sources.yaml"
    if not sources_path.is_file():
        return {}, {}
    sources_cfg = load_sources_config(sources_path)
    source_profiles = {s.id: s.profile for s in sources_cfg.sources if s.profile}
    source_extractors = {s.id: s.extractor for s in sources_cfg.sources if s.extractor}
    return source_profiles, source_extractors


def _pick_probe_write_subset(scored: Sequence[ScoredItem], *, top_n: int) -> list[ScoredItem]:
    """基于跨桶归并后的有效条目，按三板块轮转抽取 Top N 进入写作实测。"""
    deduped = _dedupe_by_event_cluster(scored)
    by_sec: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    for item in deduped:
        by_sec[item.section].append(item)

    picked: list[ScoredItem] = []
    for idx in range(max(1, top_n)):
        for sec in ("ai", "tech", "github"):
            bucket = by_sec[sec]
            if idx < len(bucket) and len(picked) < top_n:
                picked.append(bucket[idx])
        if len(picked) >= top_n:
            break
    return picked


def _enrich_probe_selection(
    selected: Sequence[ScoredItem],
    *,
    max_chars: int,
    timeout_seconds: float,
    source_extractors: Mapping[str, str],
    http_transport: httpx.BaseTransport | None,
    extractor_fn: Callable[[str], str | None] | None,
    sleep_fn: Callable[[float], None],
) -> list[ScoredItem]:
    github_token = os.environ.get("GITHUB_TOKEN") or None
    enriched: list[ScoredItem] = []
    with create_http_client(read_timeout=timeout_seconds, transport=http_transport) as http_client:
        for item in selected:
            if item.candidate.full_text:
                enriched.append(item)
                continue
            kwargs: dict[str, Any] = {
                "max_chars": max_chars,
                "github_token": github_token,
                "include_full_text": True,
                "preferred_extractor": source_extractors.get(item.candidate.source_id),
                "sleep_fn": sleep_fn,
            }
            if extractor_fn is not None:
                kwargs["extractor_fn"] = extractor_fn
            probe = probe_enrich_candidate(http_client, item.candidate, **kwargs)
            if probe.get("ok") and probe.get("full_text"):
                cand = replace(
                    item.candidate,
                    full_text=str(probe["full_text"]),
                    enrich_fallback=False,
                )
            else:
                cand = replace(item.candidate, enrich_fallback=True)
            enriched.append(replace(item, candidate=cand))
    return enriched


def _run_write_single(
    client: LLMClient,
    *,
    model: str,
    write_prompt: str,
    selected: Sequence[ScoredItem],
    temperature: float,
    max_tokens: int,
    guardrails: WriteGuardrailsConfig,
) -> dict[str, Any]:
    brief_ids = [s.candidate.id for s in selected[:3]]
    user_prompt = build_write_user_prompt(selected, brief_ids=brief_ids, include_trend=True)
    try:
        call = client.complete_json(
            model=model,
            system_prompt=write_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        parsed_json = extract_json_object(call.content)
        result, stats = parse_write_response(
            parsed_json,
            [s.candidate.id for s in selected],
            summary_min_chars=guardrails.summary_min_chars,
            summary_max_chars=guardrails.summary_max_chars,
            why_max_chars=guardrails.why_max_chars,
        )
        return {
            "mode": "single",
            "ok": True,
            "calls": 1,
            "finish_reasons": [call.finish_reason],
            "latency_ms": call.latency_ms,
            "prompt_tokens": call.prompt_tokens,
            "completion_tokens": call.completion_tokens,
            "stats": stats,
            "result": result,
            "error": None,
        }
    except Exception as exc:
        return {
            "mode": "single",
            "ok": False,
            "calls": 1,
            "finish_reasons": [],
            "latency_ms": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "stats": {},
            "result": {},
            "error": str(exc),
        }


def render_llm_probe_markdown(report: dict[str, Any]) -> str:
    score_sec = report.get("score", {})
    lines = [
        f"# AImorning 探针 B（OpenAI 兼容 LLM 实测报告）· {report['date']}",
        "",
        f"- 接口地址：`{report.get('base_url', '-')}`",
        f"- 请求模型：`{report['requested_model']}`（实际返回：`{score_sec.get('actual_model', '-')}`）",
        f"- 输入候选数：**{report['input_candidates']}**",
        "",
        "## 1. Pass 0 分桶打分与跨桶聚类实测",
        "",
    ]
    if not score_sec.get("ok"):
        lines.extend([f"- **状态：FAIL** — `{score_sec.get('error')}`", ""])
        return "\n".join(lines)

    s_stats = score_sec["stats"]
    sec_counts = s_stats.get("section_counts", {})
    lines.extend(
        [
            "| 指标 | 实测值 |",
            "|---|---|",
            f"| 状态 / 调用次数 | OK / {s_stats.get('calls', 1)} 次 (`{score_sec['finish_reason']}`) |",
            f"| Tokens | prompt {score_sec['prompt_tokens']} + completion {score_sec['completion_tokens']} |",
            f"| ID 召回率 | {s_stats['returned_count']}/{s_stats['input_count']} ({s_stats['recall_ratio'] * 100:.1f}%) |",
            f"| 板块分布 | AI {sec_counts.get('ai', 0)} / Tech {sec_counts.get('tech', 0)} / GitHub {sec_counts.get('github', 0)} |",
            f"| 聚类与共振 | 共 {s_stats['unique_clusters']} 簇（跨源共振 {s_stats['multi_source_clusters']} 簇） |",
            "",
            "### 高分 Top 5 与低分 Bottom 3 抽查",
            "",
            "| 排名 | ID | 板块 | 综合分 | 事件簇 | 标题 | 理由 |",
            "|---|---|---|---:|---|---|---|",
        ]
    )
    for label, key in (("Top", "top_preview"), ("Low", "bottom_preview")):
        for row in score_sec.get(key, []):
            lines.append(
                f"| {label} | `{row['id']}` | `{row['section']}` | {row['final_score']:.2f} "
                f"| `{row['event_cluster']}` | {row['title'].replace('|', '/')} | {row['reason'].replace('|', '/')} |"
            )

    writes = report.get("write_runs", [])
    if writes:
        lines.extend(
            [
                "",
                "## 2. Pass 1 全量单次写作实测（`single`）",
                "",
                "| 模式 | 状态 | 调用次数 | `finish_reason` | 耗时(ms) | Prompt/Completion Tokens | ID 召回 | 字数区间(摘要/why) | 越界数 |",
                "|---|---|---:|---|---:|---|---|---|---|",
            ]
        )
        for w in writes:
            st = w.get("stats", {})
            status = "OK" if w.get("ok") else f"FAIL: {w.get('error')}"
            recall = f"{st.get('returned_count', 0)}/{st.get('input_count', 0)}" if st else "-"
            lens = f"{st.get('summary_min', 0)}–{st.get('summary_max', 0)} / ≤{st.get('why_max', 0)}" if st else "-"
            viols = len(st.get("guardrail_violations", [])) if st else "-"
            lines.append(
                f"| `{w['mode']}` | {status} | {w.get('calls', 0)} | `{', '.join(w.get('finish_reasons', [])) or '-'}` "
                f"| {w.get('latency_ms', 0)} | {w.get('prompt_tokens', 0)} / {w.get('completion_tokens', 0)} "
                f"| {recall} | {lens} | {viols} |"
            )

        sample_run = next((w for w in writes if w.get("ok") and w.get("result", {}).get("items")), None)
        if sample_run is not None:
            lines.extend(["", "## 3. 中文样刊片段预览（前 5 条）", ""])
            for item in sample_run["result"]["items"][:5]:
                lines.extend(
                    [
                        f"### {item['title_zh']} (`{item['id']}`)",
                        item["summary"],
                        f"**为什么值得看：** {item['why']}",
                        "",
                    ]
                )

    lines.append("")
    return "\n".join(lines)


def run_llm_probe(
    *,
    target_date: str,
    config_dir: Path,
    out_dir: Path,
    candidates_file: Path | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
    write_top_n: int = 10,
    llm_client: LLMClient | None = None,
    http_transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, dict[str, Any]]:
    """执行探针 B：基于主流水线真实分桶打分 + single 写作链路实测 LLM（仅输出至 out/）。"""
    settings = load_app_config(config_dir / "settings.yaml")
    llm_cfg = settings.processing.llm
    enrich_cfg = settings.collection.enrich
    guardrails = settings.processing.write_guardrails

    base_url = resolve_llm_base_url(llm_cfg, override=base_url_override)
    model = resolve_llm_model(llm_cfg, override=model_override)
    cand_path = candidates_file or (out_dir / f"candidates-{target_date}.json")
    if not cand_path.is_file():
        logger.error("未找到候选文件 %s，请先运行 `aimorning collect --batch 1 --out %s`", cand_path, out_dir)
        return 1, {}

    candidates = _load_candidates_file(cand_path)[: llm_cfg.max_candidates]
    if not candidates:
        logger.error("候选文件 %s 为空，无法执行探针 B", cand_path)
        return 1, {}

    client = llm_client
    if client is None:
        if not resolve_llm_api_key():
            logger.error("缺少环境变量 LLM_API_KEY（或兼容回退 DEEPSEEK_API_KEY），无法调用 LLM API")
            return 1, {}
        client = LLMRouter.from_llm_config(
            llm_cfg,
            base_url_override=base_url_override,
            model_override=model_override,
            sleep_fn=sleep_fn,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "date": target_date,
        "base_url": base_url,
        "requested_model": model,
        "input_candidates": len(candidates),
        "score": {},
        "write_runs": [],
    }

    profiles = load_all_profiles()
    source_profiles, source_extractors = _load_optional_source_maps(config_dir)
    t0 = time.monotonic()
    try:
        scored, score_stats = score_candidates(
            client,
            candidates,
            model=model,
            temperature=llm_cfg.temperature_score,
            max_tokens=llm_cfg.max_tokens_score,
            settings=settings,
            profiles=profiles,
            source_profiles=source_profiles,
        )
        valid_scored = [s for s in scored if not s.parse_failed and s.final_score is not None]
        report["score"] = {
            "ok": True,
            "actual_model": score_stats.get("actual_model", model),
            "finish_reason": score_stats.get("finish_reason", "stop"),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "prompt_tokens": score_stats.get("prompt_tokens", 0),
            "completion_tokens": score_stats.get("completion_tokens", 0),
            "stats": score_stats,
            "top_preview": [
                {
                    "id": s.candidate.id,
                    "section": s.section,
                    "final_score": round(s.final_score or 0.0, 3),
                    "event_cluster": s.event_cluster,
                    "title": s.candidate.title,
                    "reason": s.keep_with_reason,
                }
                for s in valid_scored[:5]
            ],
            "bottom_preview": [
                {
                    "id": s.candidate.id,
                    "section": s.section,
                    "final_score": round(s.final_score or 0.0, 3),
                    "event_cluster": s.event_cluster,
                    "title": s.candidate.title,
                    "reason": s.keep_with_reason,
                }
                for s in valid_scored[-3:]
            ],
        }
    except Exception as exc:
        logger.error("探针 B Pass 0 分桶打分失败: %s", exc)
        report["score"] = {"ok": False, "error": str(exc)}
        atomic_write_json(out_dir / f"probe-llm-{target_date}.json", report)
        (out_dir / f"probe-llm-{target_date}.md").write_text(
            render_llm_probe_markdown(report), encoding="utf-8"
        )
        return 3, report

    selected = _pick_probe_write_subset(scored, top_n=max(1, write_top_n))
    enriched_selected = _enrich_probe_selection(
        selected,
        max_chars=enrich_cfg.max_chars,
        timeout_seconds=enrich_cfg.timeout_seconds,
        source_extractors=source_extractors,
        http_transport=http_transport,
        extractor_fn=extractor_fn,
        sleep_fn=sleep_fn,
    )

    single_run = _run_write_single(
        client,
        model=model,
        write_prompt=load_prompt("write"),
        selected=enriched_selected,
        temperature=llm_cfg.temperature_write,
        max_tokens=llm_cfg.max_tokens_write,
        guardrails=guardrails,
    )
    report["write_runs"] = [single_run]

    atomic_write_json(out_dir / f"probe-llm-{target_date}.json", report)
    (out_dir / f"probe-llm-{target_date}.md").write_text(
        render_llm_probe_markdown(report), encoding="utf-8"
    )
    logger.info("探针 B 完成，实测报告已输出至 %s", out_dir / f"probe-llm-{target_date}.md")
    return (0 if single_run.get("ok") else 3), report
