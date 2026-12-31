"""二段正文与 GitHub README 补全（全板块候补池替换 + 最小可写证据门槛，杜绝空壳成稿）。"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import httpx

from aimorning.adapters import parse_timestamp
from aimorning.config_schema import AppConfig
from aimorning.http import create_http_client
from aimorning.models import Candidate, ScoredItem, Section
from aimorning.registries import (
    DEFAULT_EXTRACTOR_REGISTRY,
    ContentExtractorRegistry,
    ExtractContext,
    ExtractResult,
)

logger = logging.getLogger(__name__)

_HN_META_PREFIX_RE = re.compile(r"^HN points:\s*\d+,\s*comments:\s*\d+\.\s*", re.IGNORECASE)
MIN_FALLBACK_DESC_CHARS = 80


def _is_github_stale(pushed_at: str | None, *, now: datetime, stale_days: int) -> bool:
    if not pushed_at or stale_days <= 0:
        return False
    dt = parse_timestamp(pushed_at)
    if dt is None:
        return False
    return (now - dt) > timedelta(days=stale_days)


def has_sufficient_fallback_description(
    candidate: Candidate,
    *,
    min_chars: int = MIN_FALLBACK_DESC_CHARS,
) -> bool:
    """剥离 HN 点数等纯统计前缀后，判断元数据摘要是否具备足以支撑零幻觉写作的实质事实。"""
    substantive = _HN_META_PREFIX_RE.sub("", candidate.description or "").strip()
    return len(substantive) >= min_chars


def has_usable_writing_evidence(
    candidate: Candidate,
    probe: ExtractResult,
    *,
    min_fallback_chars: int = MIN_FALLBACK_DESC_CHARS,
) -> bool:
    """判断单条非 GitHub 入围项在 Enrich 后是否拥有可支撑写作的事实文本。"""
    if probe.ok and probe.full_text:
        return True
    return has_sufficient_fallback_description(candidate, min_chars=min_fallback_chars)


def _assess_primary_probe(
    item: ScoredItem,
    probe: ExtractResult,
    *,
    now: datetime,
    github_stale_days: int,
) -> ScoredItem | None:
    """评估入围项抽取结果：合格返回带正文的不可变新副本，不合格返回 None 以触发候补替换。"""
    if item.section == "github":
        is_stale = _is_github_stale(probe.pushed_at, now=now, stale_days=github_stale_days)
        if not probe.ok or not probe.full_text or is_stale:
            return None
        return replace(
            item,
            candidate=replace(item.candidate, full_text=probe.full_text, enrich_fallback=False),
        )

    if probe.ok and probe.full_text:
        return replace(
            item,
            candidate=replace(item.candidate, full_text=probe.full_text, enrich_fallback=False),
        )
    if has_usable_writing_evidence(item.candidate, probe):
        return replace(
            item,
            candidate=replace(item.candidate, enrich_fallback=True),
        )
    return None


def _pop_healthy_replacement(
    reserve_queue: list[ScoredItem],
    *,
    enrich_fn: Callable[[ScoredItem], ExtractResult],
    now: datetime,
    github_stale_days: int,
) -> ScoredItem | None:
    """从同板块候补队列按序抽取并探测，返回第一条拥有完整有效正文/README 的替补项。"""
    while reserve_queue:
        backup = reserve_queue.pop(0)
        b_probe = enrich_fn(backup)
        if not (b_probe.ok and b_probe.full_text):
            continue
        if backup.section == "github" and _is_github_stale(
            b_probe.pushed_at,
            now=now,
            stale_days=github_stale_days,
        ):
            continue
        return replace(
            backup,
            candidate=replace(
                backup.candidate,
                full_text=b_probe.full_text,
                enrich_fallback=False,
            ),
        )
    return None


def enrich_selected_items(
    selected: Sequence[ScoredItem],
    *,
    now: datetime,
    settings: AppConfig,
    reserves: Mapping[Section, Sequence[ScoredItem]] | None = None,
    github_reserve: Sequence[ScoredItem] = (),
    github_token: str | None = None,
    transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    source_extractors: Mapping[str, str] | None = None,
    extractor_registry: ContentExtractorRegistry | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """并发补全入围条目正文/README；无证据空壳外链或不合格 GitHub 仓自动由同板块候补池顺位替换。"""
    enrich_cfg = settings.collection.enrich
    fetch_cfg = settings.collection.fetch
    max_chars = enrich_cfg.max_chars
    timeout_seconds = enrich_cfg.timeout_seconds
    github_stale_days = enrich_cfg.github_stale_days
    max_workers = max(1, fetch_cfg.max_workers)
    token = github_token if github_token is not None else (os.environ.get("GITHUB_TOKEN") or None)
    registry = extractor_registry or DEFAULT_EXTRACTOR_REGISTRY
    extractor_map = source_extractors or {}

    def _enrich_one(item: ScoredItem) -> ExtractResult:
        with create_http_client(read_timeout=timeout_seconds, transport=transport) as client:
            ctx = ExtractContext(
                max_chars=max_chars,
                github_token=token,
                include_full_text=True,
                extractor_fn=extractor_fn,
                preferred_extractor=extractor_map.get(item.candidate.source_id),
                sleep_fn=sleep_fn,
            )
            return registry.extract(client, item.candidate, ctx)

    items_list = list(selected)
    if not items_list:
        return [], {
            "total": 0,
            "enriched": 0,
            "fallbacks": 0,
            "github_replaced": 0,
            "replaced": 0,
            "dropped": 0,
        }

    with ThreadPoolExecutor(max_workers=min(max_workers, len(items_list))) as pool:
        probes = list(pool.map(_enrich_one, items_list))

    reserve_queues: dict[Section, list[ScoredItem]] = {
        "ai": list(reserves.get("ai", ())) if reserves is not None else [],
        "tech": list(reserves.get("tech", ())) if reserves is not None else [],
        "github": (
            list(reserves.get("github", github_reserve))
            if reserves is not None
            else list(github_reserve)
        ),
    }

    final_items: list[ScoredItem] = []
    enriched_ok = 0
    fallbacks = 0
    github_replaced = 0
    replaced_total = 0
    dropped = 0

    for item, probe in zip(items_list, probes):
        assessed = _assess_primary_probe(
            item,
            probe,
            now=now,
            github_stale_days=github_stale_days,
        )
        if assessed is not None:
            final_items.append(assessed)
            if assessed.candidate.enrich_fallback:
                fallbacks += 1
            else:
                enriched_ok += 1
            continue

        replacement = _pop_healthy_replacement(
            reserve_queues[item.section],
            enrich_fn=_enrich_one,
            now=now,
            github_stale_days=github_stale_days,
        )
        if replacement is not None:
            final_items.append(replacement)
            enriched_ok += 1
            replaced_total += 1
            if item.section == "github":
                github_replaced += 1
            logger.info(
                "板块 %s 条目 %s 正文不足/仓库不合格，已由候补 %s 替换",
                item.section,
                item.candidate.title,
                replacement.candidate.title,
            )
            continue

        dropped += 1
        logger.info(
            "板块 %s 条目 %s 缺少可用写作证据且无健康候补，已跳过",
            item.section,
            item.candidate.title,
        )

    stats = {
        "total": len(final_items),
        "enriched": enriched_ok,
        "fallbacks": fallbacks,
        "github_replaced": github_replaced,
        "replaced": replaced_total,
        "dropped": dropped,
    }
    return final_items, stats
