"""二段正文与 GitHub README 补全（仅对最终入围 16–20 条并发抓取，复用反爬坏样本拦截）。"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import httpx

from aimorning.adapters import parse_timestamp
from aimorning.config_schema import AppConfig
from aimorning.http import create_http_client
from aimorning.models import ScoredItem
from aimorning.registries import (
    DEFAULT_EXTRACTOR_REGISTRY,
    ContentExtractorRegistry,
    ExtractContext,
    ExtractResult,
)

logger = logging.getLogger(__name__)


def _is_github_stale(pushed_at: str | None, *, now: datetime, stale_days: int) -> bool:
    if not pushed_at or stale_days <= 0:
        return False
    dt = parse_timestamp(pushed_at)
    if dt is None:
        return False
    return (now - dt) > timedelta(days=stale_days)


def enrich_selected_items(
    selected: Sequence[ScoredItem],
    *,
    now: datetime,
    settings: AppConfig,
    github_reserve: Sequence[ScoredItem] = (),
    github_token: str | None = None,
    transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    source_extractors: Mapping[str, str] | None = None,
    extractor_registry: ContentExtractorRegistry | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """并发补全入围条目的正文/README；GitHub 空 README 或僵尸仓自动用候补池顺位替换。"""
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
        return [], {"total": 0, "enriched": 0, "fallbacks": 0, "github_replaced": 0}

    with ThreadPoolExecutor(max_workers=min(max_workers, len(items_list))) as pool:
        results = list(pool.map(_enrich_one, items_list))

    final_items: list[ScoredItem] = []
    reserve_queue = list(github_reserve)
    enriched_ok = 0
    fallbacks = 0
    github_replaced = 0

    for item, probe in zip(items_list, results):
        # GitHub 空 README 或超过 180 天未更新僵尸仓：尽量用候补池替换
        if item.section == "github":
            empty_readme = (not probe.ok) and (probe.error == "empty readme")
            stale_repo = _is_github_stale(
                probe.pushed_at,
                now=now,
                stale_days=github_stale_days,
            )
            if empty_readme or stale_repo:
                replaced = False
                while reserve_queue:
                    backup = reserve_queue.pop(0)
                    b_probe = _enrich_one(backup)
                    b_stale = _is_github_stale(
                        b_probe.pushed_at,
                        now=now,
                        stale_days=github_stale_days,
                    )
                    if b_probe.ok and b_probe.full_text and not b_stale:
                        backup.candidate.full_text = b_probe.full_text
                        backup.candidate.enrich_fallback = False
                        final_items.append(backup)
                        enriched_ok += 1
                        github_replaced += 1
                        replaced = True
                        logger.info(
                            "GitHub 僵尸/空 README 仓库 %s 已由候补 %s 替换",
                            item.candidate.title,
                            backup.candidate.title,
                        )
                        break
                if replaced:
                    continue
                if empty_readme or stale_repo:
                    logger.info("GitHub 仓库 %s 命中空 README/僵尸仓且无可用候补，跳过该条", item.candidate.title)
                    continue

        if probe.ok and probe.full_text:
            item.candidate.full_text = probe.full_text
            item.candidate.enrich_fallback = False
            enriched_ok += 1
        else:
            item.candidate.enrich_fallback = True
            fallbacks += 1
        final_items.append(item)

    stats = {
        "total": len(final_items),
        "enriched": enriched_ok,
        "fallbacks": fallbacks,
        "github_replaced": github_replaced,
    }
    return final_items, stats
