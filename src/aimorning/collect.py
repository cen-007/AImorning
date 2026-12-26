"""并发元数据采集与信源探针（输出验证表、候选快照与 SourceChecked 调试事件）。"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import yaml

from aimorning.adapters import (
    AdapterResult,
    clean_description,
    fetch_github_trending,
    fetch_hf_daily_papers,
    fetch_hn_algolia,
    fetch_rss,
    parse_timestamp,
)
from aimorning.event_store import append_event
from aimorning.http import create_http_client, get_with_retry
from aimorning.models import Candidate, SourceChecked
from aimorning.normalize import DEFAULT_TRACKING_PARAMS, now_shanghai
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)

_GITHUB_REPO_URL_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/?#]+)")

# 反爬/JS 禁用/付费墙假成功页特征（仅在短文本 <800 字时触发，避免误杀讨论此类话题的长技术文）
LOW_QUALITY_EXTRACT_MARKERS: tuple[str, ...] = (
    "javascript is disabled",
    "please enable javascript",
    "javascript is required",
    "enable javascript and cookies",
    "checking if the site connection is secure",
    "verify you are human",
    "just a moment",
    "subscribe to continue reading",
    "access to this page has been denied",
)
LOW_QUALITY_CHECK_MAX_CHARS = 800


def detect_low_quality_extract(text: str) -> str | None:
    """检测抽取出的网页正文是否为过短文本或反爬/JS 禁用假成功页，返回失败原因或 None。"""
    cleaned = text.strip()
    if len(cleaned) < 120:
        return "extracted_too_short_or_empty"
    if len(cleaned) < LOW_QUALITY_CHECK_MAX_CHARS:
        lowered = cleaned.lower()
        for marker in LOW_QUALITY_EXTRACT_MARKERS:
            if marker in lowered:
                return f"anti_bot_or_js_required:{marker}"
    return None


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


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def _extract_web_text(html_text: str) -> str | None:
    import trafilatura

    return trafilatura.extract(html_text, include_comments=False)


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
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """对单条候选执行正文/README 抽取探针，验证真实云机房 IP 下是否遇反爬或付费墙。"""
    t0 = time.monotonic()

    # 1. 原生 API 已自带正文（HF Daily Papers abstract / HN 站内帖 story_text），免二次抓取
    if candidate.full_text:
        text = candidate.full_text[:max_chars]
        method = "api_story_text" if candidate.source_id == "hacker_news" else "api_abstract"
        res: dict[str, Any] = {
            "source_id": candidate.source_id,
            "title": candidate.title,
            "url": candidate.canonical_url,
            "method": method,
            "ok": True,
            "chars": len(text),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "preview": text[:100],
            "error": None,
        }
        if include_full_text:
            res["full_text"] = text
        return res

    # 2. GitHub 仓库通过 REST API 校验 README 与活跃时间
    gh_match = _GITHUB_REPO_URL_RE.match(candidate.canonical_url)
    if candidate.section_hint == "github" and gh_match:
        owner, repo = gh_match.group(1), gh_match.group(2)
        headers = {"Accept": "application/vnd.github+json"}
        if github_token:
            headers["Authorization"] = f"Bearer {github_token}"
        try:
            meta_resp = get_with_retry(
                client,
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers,
                max_retries=1,
                sleep_fn=sleep_fn,
            )
            pushed_at = meta_resp.json().get("pushed_at")
            readme_headers = {**headers, "Accept": "application/vnd.github.raw+json"}
            readme_resp = get_with_retry(
                client,
                f"https://api.github.com/repos/{owner}/{repo}/readme",
                headers=readme_headers,
                max_retries=1,
                sleep_fn=sleep_fn,
            )
            cleaned = clean_description(readme_resp.text, max_chars=max_chars)
            res = {
                "source_id": candidate.source_id,
                "title": candidate.title,
                "url": candidate.canonical_url,
                "method": "github_readme_api",
                "ok": bool(cleaned),
                "chars": len(cleaned),
                "pushed_at": pushed_at,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "preview": cleaned[:100],
                "error": None if cleaned else "empty readme",
            }
            if include_full_text and cleaned:
                res["full_text"] = cleaned
            return res
        except Exception as exc:
            return {
                "source_id": candidate.source_id,
                "title": candidate.title,
                "url": candidate.canonical_url,
                "method": "github_readme_api",
                "ok": False,
                "chars": 0,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "preview": "",
                "error": str(exc),
            }

    # 3. 常规网页用 trafilatura 抽取正文（附反爬/JS 禁用假成功页拦截）
    try:
        resp = get_with_retry(client, candidate.canonical_url, max_retries=1, sleep_fn=sleep_fn)
        extracted = extractor_fn(resp.text) or ""
        cleaned = clean_description(extracted, max_chars=max_chars)
        quality_err = detect_low_quality_extract(cleaned)
        res = {
            "source_id": candidate.source_id,
            "title": candidate.title,
            "url": candidate.canonical_url,
            "method": "trafilatura",
            "status_code": resp.status_code,
            "ok": quality_err is None,
            "chars": len(cleaned),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "preview": cleaned[:100],
            "error": quality_err,
        }
        if include_full_text and quality_err is None:
            res["full_text"] = cleaned
        return res
    except Exception as exc:
        return {
            "source_id": candidate.source_id,
            "title": candidate.title,
            "url": candidate.canonical_url,
            "method": "trafilatura",
            "ok": False,
            "chars": 0,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "preview": "",
            "error": str(exc),
        }


def fetch_single_source(
    source: dict[str, Any],
    *,
    settings: dict[str, Any],
    target_date: str,
    now: datetime,
    transport: httpx.BaseTransport | None = None,
    github_token: str | None = None,
    probe_enrich: int = 0,
    extractor_fn: Callable[[str], str | None] = _extract_web_text,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SourceProbeResult:
    """抓取单个信源并返回结构化探测结果（异常隔离，不向上抛出）。"""
    collect_cfg = settings.get("collect", {})
    windows_cfg = settings.get("windows", {})
    signals_cfg = settings.get("signals", {})
    enrich_cfg = settings.get("enrich", {})
    dedupe_cfg = settings.get("dedupe", {})

    read_timeout = float(collect_cfg.get("per_source_timeout_seconds", 15))
    description_max_chars = int(collect_cfg.get("description_max_chars", 400))
    window_hours = int(windows_cfg.get("supplement_hours", 48))
    enrich_max_chars = int(enrich_cfg.get("max_chars", 3000))
    tracking_params = frozenset(dedupe_cfg.get("tracking_params", DEFAULT_TRACKING_PARAMS))

    adapter = str(source.get("adapter", "rss"))
    t0 = time.monotonic()

    try:
        with create_http_client(read_timeout=read_timeout, transport=transport) as client:
            if adapter == "rss":
                result: AdapterResult = fetch_rss(
                    client,
                    source,
                    now=now,
                    window_hours=window_hours,
                    description_max_chars=description_max_chars,
                    tracking_params=tracking_params,
                    sleep_fn=sleep_fn,
                )
            elif adapter == "hn_algolia":
                result = fetch_hn_algolia(
                    client,
                    source,
                    now=now,
                    window_hours=window_hours,
                    hn_top_n=int(signals_cfg.get("hn_top_n", 30)),
                    hn_min_points=int(signals_cfg.get("hn_min_points", 100)),
                    description_max_chars=description_max_chars,
                    enrich_max_chars=enrich_max_chars,
                    tracking_params=tracking_params,
                    sleep_fn=sleep_fn,
                )
            elif adapter == "hf_daily_papers":
                result = fetch_hf_daily_papers(
                    client,
                    source,
                    now=now,
                    target_date=target_date,
                    hf_daily_top_n=int(signals_cfg.get("hf_daily_top_n", 20)),
                    description_max_chars=description_max_chars,
                    enrich_max_chars=enrich_max_chars,
                    tracking_params=tracking_params,
                    sleep_fn=sleep_fn,
                )
            elif adapter == "github_trending":
                result = fetch_github_trending(
                    client,
                    source,
                    now=now,
                    github_daily_top_n=int(signals_cfg.get("github_daily_top_n", 10)),
                    github_weekly_top_n=int(signals_cfg.get("github_weekly_top_n", 10)),
                    description_max_chars=description_max_chars,
                    github_token=github_token,
                    tracking_params=tracking_params,
                    sleep_fn=sleep_fn,
                )
            else:
                raise ValueError(f"Unsupported adapter: {adapter}")

            latency_ms = int((time.monotonic() - t0) * 1000)
            stale = _is_stale(
                result.newest_item_at,
                now=now,
                expected_max_stale_days=source.get("expected_max_stale_days"),
            )

            enrich_samples: list[dict[str, Any]] = []
            if probe_enrich > 0 and result.candidates:
                for cand in result.candidates[:probe_enrich]:
                    enrich_samples.append(
                        probe_enrich_candidate(
                            client,
                            cand,
                            max_chars=enrich_max_chars,
                            github_token=github_token,
                            extractor_fn=extractor_fn,
                            sleep_fn=sleep_fn,
                        )
                    )

            return SourceProbeResult(
                source_id=str(source["id"]),
                source_name=str(source["name"]),
                batch=source.get("batch"),
                tier=str(source["tier"]),
                section=str(source["section"]),
                adapter=adapter,
                enabled=bool(source.get("enabled", False)),
                ok=True,
                latency_ms=latency_ms,
                candidates_count=len(result.candidates),
                stale=stale,
                newest_item_at=result.newest_item_at,
                fallback_used=result.fallback_used,
                candidates=result.candidates,
                enrich_samples=enrich_samples,
            )
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("抓取信源 %s 失败 (%dms): %s", source.get("id"), latency_ms, exc)
        return SourceProbeResult(
            source_id=str(source["id"]),
            source_name=str(source["name"]),
            batch=source.get("batch"),
            tier=str(source["tier"]),
            section=str(source["section"]),
            adapter=adapter,
            enabled=bool(source.get("enabled", False)),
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
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, list[SourceProbeResult]]:
    """执行只抓取探针：写 validation.{json,md}、candidates.json 与 out/ 调试事件流。"""
    settings = load_yaml_mapping(config_dir / "settings.yaml")
    sources_cfg = load_yaml_mapping(config_dir / "sources.yaml")
    all_sources = list(sources_cfg.get("sources", []))

    selected = [
        s
        for s in all_sources
        if (source_id is None or str(s.get("id")) == source_id)
        and (batch is None or s.get("batch") == batch)
    ]
    if not selected:
        logger.error("未匹配到任何信源 (source=%s, batch=%s)", source_id, batch)
        return 1, []

    current_now = now or now_shanghai()
    max_workers = max(1, int(settings.get("collect", {}).get("max_workers", 6)))
    github_token = os.environ.get("GITHUB_TOKEN") or None

    def _worker(src: dict[str, Any]) -> SourceProbeResult:
        return fetch_single_source(
            src,
            settings=settings,
            target_date=target_date,
            now=current_now,
            transport=transport,
            github_token=github_token,
            probe_enrich=probe_enrich,
            extractor_fn=extractor_fn,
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
