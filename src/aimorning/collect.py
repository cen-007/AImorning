"""并发元数据采集与信源探针（输出验证表、候选快照与 SourceChecked 调试事件）。"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from aimorning.adapters import parse_timestamp
from aimorning.config_schema import (
    AppConfig,
    SourceConfig,
    load_app_config,
    load_sources_config,
)
from aimorning.event_store import append_event
from aimorning.http import create_http_client
from aimorning.models import Candidate, SourceChecked
from aimorning.normalize import now_shanghai
from aimorning.registries import (
    DEFAULT_ADAPTER_REGISTRY,
    DEFAULT_EXTRACTOR_REGISTRY,
    AdapterContext,
    ContentExtractorRegistry,
    ExtractContext,
    SourceAdapterRegistry,
    default_trafilatura_extract,
)
from aimorning.sampling import (
    LOW_QUALITY_CHECK_MAX_CHARS,
    LOW_QUALITY_EXTRACT_MARKERS,
    detect_low_quality_extract,
)
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)

__all__ = [
    "LOW_QUALITY_CHECK_MAX_CHARS",
    "LOW_QUALITY_EXTRACT_MARKERS",
    "SourceProbeResult",
    "detect_low_quality_extract",
    "fetch_single_source",
    "probe_enrich_candidate",
    "render_validation_markdown",
    "run_collect_probe",
]


@dataclass(frozen=True)
class SourceProbeResult:
    source_id: str
    source_name: str
    batch: int | None
    tier: str
    section: str
    adapter: str
    enabled: bool
    ok: bool
    latency_ms: int
    candidates_count: int
    stale: bool
    newest_item_at: str | None = None
    fallback_used: str | None = None
    error: str | None = None
    candidates: list[Candidate] = field(default_factory=list)
    enrich_samples: list[dict[str, Any]] = field(default_factory=list)


def _source_as_dict(source: SourceConfig | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, SourceConfig):
        return source.model_dump()
    return dict(source)


def _extract_web_text(html_text: str) -> str | None:
    return default_trafilatura_extract(html_text)


def _is_stale(
    newest_item_at: str | None,
    *,
    now: datetime,
    expected_max_stale_days: int | None,
) -> bool:
    if not newest_item_at or not expected_max_stale_days or expected_max_stale_days <= 0:
        return False
    newest_dt = parse_timestamp(newest_item_at)
    if newest_dt is None:
        return False
    return (now - newest_dt) > timedelta(days=expected_max_stale_days)


def probe_enrich_candidate(
    client: httpx.Client,
    candidate: Candidate,
    *,
    max_chars: int = 3000,
    github_token: str | None = None,
    include_full_text: bool = False,
    extractor_fn: Callable[[str], str | None] = _extract_web_text,
    preferred_extractor: str | None = None,
    extractor_registry: ContentExtractorRegistry | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """通过 ContentExtractorRegistry 对单条候选执行正文/README 抽取并返回探针字典。"""
    registry = extractor_registry or DEFAULT_EXTRACTOR_REGISTRY
    result = registry.extract(
        client,
        candidate,
        ExtractContext(
            max_chars=max_chars,
            github_token=github_token,
            include_full_text=include_full_text,
            extractor_fn=extractor_fn,
            preferred_extractor=preferred_extractor,
            sleep_fn=sleep_fn,
        ),
    )
    return result.to_probe_dict(include_full_text=include_full_text)


def fetch_single_source(
    source: SourceConfig | dict[str, Any],
    *,
    settings: AppConfig,
    target_date: str,
    now: datetime,
    transport: httpx.BaseTransport | None = None,
    github_token: str | None = None,
    probe_enrich: int = 0,
    extractor_fn: Callable[[str], str | None] = _extract_web_text,
    adapter_registry: SourceAdapterRegistry | None = None,
    extractor_registry: ContentExtractorRegistry | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SourceProbeResult:
    """抓取单个信源并返回结构化探测结果（通过注册表分发，异常隔离不向上抛出）。"""
    src_dict = _source_as_dict(source)
    fetch_cfg = settings.collection.fetch
    windows_cfg = settings.collection.windows
    signals_cfg = settings.collection.signals
    enrich_cfg = settings.collection.enrich
    dedupe_cfg = settings.processing.dedupe

    adapter_name = str(src_dict.get("adapter", "rss"))
    preferred_extractor = src_dict.get("extractor")
    registry = adapter_registry or DEFAULT_ADAPTER_REGISTRY
    ctx = AdapterContext(
        now=now,
        target_date=target_date,
        window_hours=windows_cfg.supplement_hours,
        description_max_chars=fetch_cfg.description_max_chars,
        enrich_max_chars=enrich_cfg.max_chars,
        hn_top_n=signals_cfg.hn_top_n,
        hn_min_points=signals_cfg.hn_min_points,
        hf_daily_top_n=signals_cfg.hf_daily_top_n,
        github_daily_top_n=signals_cfg.github_daily_top_n,
        github_weekly_top_n=signals_cfg.github_weekly_top_n,
        github_token=github_token,
        tracking_params=frozenset(dedupe_cfg.tracking_params),
        sleep_fn=sleep_fn,
    )
    t0 = time.monotonic()

    try:
        with create_http_client(
            read_timeout=fetch_cfg.per_source_timeout_seconds,
            transport=transport,
        ) as client:
            result = registry.fetch(adapter_name, client, src_dict, ctx)
            raw_weight = src_dict.get("weight", 1.0)
            try:
                cfg_weight = float(raw_weight) if float(raw_weight) > 0.0 else 1.0
            except (TypeError, ValueError):
                cfg_weight = 1.0
            weighted_candidates = [
                replace(cand, source_weight=cfg_weight)
                if cand.source_weight != cfg_weight
                else cand
                for cand in result.candidates
            ]

            latency_ms = int((time.monotonic() - t0) * 1000)
            stale = _is_stale(
                result.newest_item_at,
                now=now,
                expected_max_stale_days=src_dict.get("expected_max_stale_days"),
            )

            enrich_samples: list[dict[str, Any]] = []
            if probe_enrich > 0 and weighted_candidates:
                for cand in weighted_candidates[:probe_enrich]:
                    enrich_samples.append(
                        probe_enrich_candidate(
                            client,
                            cand,
                            max_chars=enrich_cfg.max_chars,
                            github_token=github_token,
                            extractor_fn=extractor_fn,
                            preferred_extractor=preferred_extractor,
                            extractor_registry=extractor_registry,
                            sleep_fn=sleep_fn,
                        )
                    )

            return SourceProbeResult(
                source_id=str(src_dict["id"]),
                source_name=str(src_dict["name"]),
                batch=src_dict.get("batch"),
                tier=str(src_dict["tier"]),
                section=str(src_dict["section"]),
                adapter=adapter_name,
                enabled=bool(src_dict.get("enabled", False)),
                ok=True,
                latency_ms=latency_ms,
                candidates_count=len(weighted_candidates),
                stale=stale,
                newest_item_at=result.newest_item_at,
                fallback_used=result.fallback_used,
                candidates=weighted_candidates,
                enrich_samples=enrich_samples,
            )
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("抓取信源 %s 失败 (%dms): %s", src_dict.get("id"), latency_ms, exc)
        return SourceProbeResult(
            source_id=str(src_dict["id"]),
            source_name=str(src_dict["name"]),
            batch=src_dict.get("batch"),
            tier=str(src_dict["tier"]),
            section=str(src_dict["section"]),
            adapter=adapter_name,
            enabled=bool(src_dict.get("enabled", False)),
            ok=False,
            latency_ms=latency_ms,
            candidates_count=0,
            stale=False,
            error=str(exc),
        )


def render_validation_markdown(
    *,
    target_date: str,
    results: list[SourceProbeResult],
) -> str:
    ok_count = sum(1 for r in results if r.ok)
    total_candidates = sum(r.candidates_count for r in results)
    lines = [
        f"# AImorning 信源探针报告 · {target_date}",
        "",
        f"- 探测信源数：**{len(results)}**（成功 **{ok_count}** / 失败 **{len(results) - ok_count}**）",
        f"- 窗口内候选总数：**{total_candidates}**",
        "",
        "## 1. 信源抓取实测表",
        "",
        "| 源 ID | 名称 | 批次 | 层级 | 适配器 | 状态 | 耗时(ms) | 候选数 | Stale | 最新条目时间 | 备注/错误 |",
        "|---|---|---|---|---|---|---:|---:|---|---|---|",
    ]
    for r in results:
        status = "OK" if r.ok else "FAIL"
        note = r.error or (f"fallback:{r.fallback_used}" if r.fallback_used else "")
        lines.append(
            f"| `{r.source_id}` | {r.source_name} | {r.batch or '-'} | {r.tier} | `{r.adapter}` "
            f"| {status} | {r.latency_ms} | {r.candidates_count} | {'是' if r.stale else '否'} "
            f"| {r.newest_item_at or '-'} | {note.replace('|', '/')} |"
        )

    enrich_rows = [sample for r in results for sample in r.enrich_samples]
    if enrich_rows:
        lines.extend(
            [
                "",
                "## 2. 正文 / README 抽取抽样（Enrich 探针）",
                "",
                "| 源 ID | 方式 | 状态 | 有效字数 | 耗时(ms) | 前 100 字预览 / 错误 |",
                "|---|---|---|---:|---:|---|",
            ]
        )
        for sample in enrich_rows:
            status = "OK" if sample.get("ok") else "DEGRADED"
            preview = str(sample.get("preview") or sample.get("error") or "").replace("|", "/").replace("\n", " ")
            lines.append(
                f"| `{sample['source_id']}` | `{sample.get('method', '-')}` | {status} "
                f"| {sample.get('chars', 0)} | {sample.get('latency_ms', 0)} | {preview} |"
            )

    lines.append("")
    return "\n".join(lines)


def run_collect_probe(
    *,
    target_date: str,
    config_dir: Path,
    out_dir: Path,
    source_id: str | None = None,
    batch: int | None = None,
    probe_enrich: int = 0,
    now: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] = _extract_web_text,
    adapter_registry: SourceAdapterRegistry | None = None,
    extractor_registry: ContentExtractorRegistry | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, list[SourceProbeResult]]:
    """执行只抓取探针：写 validation.{json,md}、candidates.json 与 out/ 调试事件流。"""
    settings = load_app_config(config_dir / "settings.yaml")
    sources_cfg = load_sources_config(config_dir / "sources.yaml")
    all_sources = list(sources_cfg.sources)

    selected = [
        s
        for s in all_sources
        if (source_id is None or s.id == source_id)
        and (batch is None or s.batch == batch)
    ]
    if not selected:
        logger.error("未匹配到任何信源 (source=%s, batch=%s)", source_id, batch)
        return 1, []

    current_now = now or now_shanghai()
    max_workers = max(1, settings.collection.fetch.max_workers)
    github_token = os.environ.get("GITHUB_TOKEN") or None

    def _worker(src: SourceConfig) -> SourceProbeResult:
        return fetch_single_source(
            src,
            settings=settings,
            target_date=target_date,
            now=current_now,
            transport=transport,
            github_token=github_token,
            probe_enrich=probe_enrich,
            extractor_fn=extractor_fn,
            adapter_registry=adapter_registry,
            extractor_registry=extractor_registry,
            sleep_fn=sleep_fn,
        )

    with ThreadPoolExecutor(max_workers=min(max_workers, len(selected))) as pool:
        results = list(pool.map(_worker, selected))

    out_dir.mkdir(parents=True, exist_ok=True)

    # 严格走 Event Sourcing 写入调试事件到 out/，绝不污染正式 events/ 与 state/
    probe_event_file = out_dir / f"events-collect-{target_date}.jsonl"
    run_id = f"collect-{target_date}"
    for r in results:
        append_event(
            out_dir,
            run_id=run_id,
            target_date=target_date,
            event=SourceChecked(
                source_id=r.source_id,
                ok=r.ok,
                candidates=r.candidates_count,
                latency_ms=r.latency_ms,
                stale=r.stale,
                newest_item_at=r.newest_item_at,
                error=r.error,
            ),
            file_path=probe_event_file,
        )

    validation_payload = {
        "date": target_date,
        "total_sources": len(results),
        "ok_sources": sum(1 for r in results if r.ok),
        "total_candidates": sum(r.candidates_count for r in results),
        "sources": [
            {
                "source_id": r.source_id,
                "source_name": r.source_name,
                "batch": r.batch,
                "tier": r.tier,
                "section": r.section,
                "adapter": r.adapter,
                "enabled": r.enabled,
                "ok": r.ok,
                "latency_ms": r.latency_ms,
                "candidates_count": r.candidates_count,
                "stale": r.stale,
                "newest_item_at": r.newest_item_at,
                "fallback_used": r.fallback_used,
                "error": r.error,
                "enrich_samples": r.enrich_samples,
            }
            for r in results
        ],
    }
    atomic_write_json(out_dir / f"validation-{target_date}.json", validation_payload)

    md_text = render_validation_markdown(target_date=target_date, results=results)
    (out_dir / f"validation-{target_date}.md").write_text(md_text, encoding="utf-8")

    all_candidates = [asdict(cand) for r in results for cand in r.candidates]
    atomic_write_json(
        out_dir / f"candidates-{target_date}.json",
        {"date": target_date, "count": len(all_candidates), "candidates": all_candidates},
    )

    logger.info(
        "信源探针完成：%d/%d 成功，共 %d 条候选，已输出至 %s",
        validation_payload["ok_sources"],
        validation_payload["total_sources"],
        validation_payload["total_candidates"],
        out_dir,
    )
    return 0, results
