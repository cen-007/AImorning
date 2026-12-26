"""二段正文与 GitHub README 补全（仅对最终入围 16–20 条并发抓取，复用反爬坏样本拦截）。"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import httpx

from aimorning.adapters import parse_timestamp
from aimorning.collect import probe_enrich_candidate
from aimorning.http import create_http_client
from aimorning.models import ScoredItem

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
    settings: dict[str, Any],
    github_reserve: Sequence[ScoredItem] = (),
    github_token: str | None = None,
    transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """并发补全入围条目的正文/README；GitHub 空 README 或僵尸仓自动用候补池顺位替换。"""
    enrich_cfg = settings.get("enrich", {})
    collect_cfg = settings.get("collect", {})
    max_chars = int(enrich_cfg.get("max_chars", 3000))
    timeout_seconds = float(enrich_cfg.get("timeout_seconds", 10))
    github_stale_days = int(enrich_cfg.get("github_stale_days", 180))
    max_workers = max(1, int(collect_cfg.get("max_workers", 6)))
    token = github_token if github_token is not None else (os.environ.get("GITHUB_TOKEN") or None)

    def _enrich_one(item: ScoredItem) -> dict[str, Any]:
        with create_http_client(read_timeout=timeout_seconds, transport=transport) as client:
            kwargs: dict[str, Any] = {
                "max_chars": max_chars,
                "github_token": token,
                "include_full_text": True,
                "sleep_fn": sleep_fn,
            }
            if extractor_fn is not None:
                kwargs["extractor_fn"] = extractor_fn
            return probe_enrich_candidate(client, item.candidate, **kwargs)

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
            empty_readme = (not probe.get("ok")) and (probe.get("error") == "empty readme")
            stale_repo = _is_github_stale(
                probe.get("pushed_at"),
                now=now,
                stale_days=github_stale_days,
            )
            if empty_readme or stale_repo:
                replaced = False
                while reserve_queue:
                    backup = reserve_queue.pop(0)
                    b_probe = _enrich_one(backup)
                    b_stale = _is_github_stale(
                        b_probe.get("pushed_at"),
                        now=now,
                        stale_days=github_stale_days,
                    )
                    if b_probe.get("ok") and b_probe.get("full_text") and not b_stale:
                        backup.candidate.full_text = str(b_probe["full_text"])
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

        if probe.get("ok") and probe.get("full_text"):
            item.candidate.full_text = str(probe["full_text"])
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
