"""AImorning v1.2 收敛版流水线编排（极简强类型事件溯源 + 端到端 --dry-run 样刊闭环）。

阶段与持久化契约：
  stage=generate:
    1. Collect    — 并发抓取已启用信源元数据，生成 SourceChecked 强类型事件
    2. Prefilter  — 24h/48h 时间窗分池、并查集预聚类、轮转截断（live 读 state/seen.json，dry-run 不读不写）
    3. Rank       — OpenAI 兼容 LLM 单次全局打分聚类 + 工作日/周末配额与一手占比选品
    4. Enrich     — 仅对入围 16–20 条并发抓前 3000 字正文(trafilatura)/GitHub README
    5. Summarize  — single 模式 Pass 1 写作 + 弹性字数局部重写 + 趋势观察校验
    6. Persist    — live 模式：通过 event_store.append_event 追加 events/，写入
                    archive/YYYY-MM/YYYY-MM-DD.{md,json}，调用 rebuild_and_write_projections 重建 state/；
                    dry-run 模式：绝不污染 events/、archive/、state/，
                    预览产物写 out/YYYY-MM-DD.{md,html} 与 out/run-YYYY-MM-DD.json，
                    调试事件流写 out/events-YYYY-MM-DD.jsonl
  stage=render:
    7. Render     — 从 archive/YYYY-MM/YYYY-MM-DD.json 强契约快照全量渲染 templates/site/
  stage=deliver:
    8. Deliver    — 读取 archive/YYYY-MM/YYYY-MM-DD.json 快照，检查 state/sent.json 幂等，
                    发主邮件（QQ SMTP / Resend），失败时 PushPlus 发 1 条自包含卡片，
                    追加 DeliveryAttempted 事件并重建 state/sent.json，成功 Ping Healthchecks
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from aimorning.event_store import (
    append_event,
    iter_events,
    project_realtime_health,
    rebuild_and_write_projections,
)
from aimorning.models import (
    DigestReport,
    EventRecord,
    HealthSummary,
    IssueGenerated,
    ItemPublished,
    SourceChecked,
)
from aimorning.normalize import now_shanghai
from aimorning.state import (
    atomic_write_json,
    detect_unhealthy_sources,
    is_already_delivered,
    read_json_or_default,
)

logger = logging.getLogger(__name__)

Stage = Literal["full", "generate", "render", "deliver"]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DELIVERY_FAILED = 2
EXIT_GENERATION_FAILED = 3


@dataclass(frozen=True)
class PipelineConfig:
    date: str
    stage: Stage = "full"
    dry_run: bool = False
    force: bool = False
    config_dir: Path = Path("config")
    events_dir: Path = Path("events")
    state_dir: Path = Path("state")
    archive_dir: Path = Path("archive")
    site_dir: Path = Path("site")
    out_dir: Path = Path("out")


def archive_paths_for_date(archive_dir: Path, target_date: str) -> tuple[Path, Path]:
    """返回指定日期的归档路径 (markdown_path, json_snapshot_path)。"""
    month_dir = archive_dir / target_date[:7]
    return month_dir / f"{target_date}.md", month_dir / f"{target_date}.json"


def dry_run_event_file(out_dir: Path, target_date: str) -> Path:
    """dry-run 调试事件流输出路径（与正式 events/ 彻底隔离）。"""
    return out_dir / f"events-{target_date}.jsonl"


def run_collect_only(
    *,
    date: str,
    config_dir: Path,
    out_dir: Path,
    source_id: str | None = None,
    batch: int | None = None,
    probe_enrich: int = 0,
) -> int:
    """M1 信源探针：抓取元数据与可选正文抽样，输出验证表与候选快照（不调 LLM、不发信）。"""
    from aimorning.collect import run_collect_probe

    exit_code, _ = run_collect_probe(
        target_date=date,
        config_dir=config_dir,
        out_dir=out_dir,
        source_id=source_id,
        batch=batch,
        probe_enrich=probe_enrich,
    )
    return exit_code


def run_llm_probe_only(
    *,
    date: str,
    config_dir: Path,
    out_dir: Path,
    candidates_file: Path | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
    write_top_n: int = 10,
    compare_write: bool = True,
) -> int:
    """探针 B：基于候选快照实测 OpenAI 兼容 LLM 打分与写作对比（零副作用，仅输出到 out/）。"""
    from aimorning.llm import run_llm_probe

    exit_code, _ = run_llm_probe(
        target_date=date,
        config_dir=config_dir,
        out_dir=out_dir,
        candidates_file=candidates_file,
        model_override=model_override,
        base_url_override=base_url_override,
        write_top_n=write_top_n,
        compare_write=compare_write,
    )
    return exit_code


def _load_app_config_optional(config_dir: Path) -> Any | None:
    path = config_dir / "settings.yaml"
    if not path.is_file():
        return None
    try:
        from aimorning.config_schema import load_app_config

        return load_app_config(path)
    except ImportError:
        return None


def evaluate_issue_health(
    *,
    historical_events: Sequence[EventRecord],
    corrupted_lines: int,
    source_events: Sequence[SourceChecked],
    enabled_source_ids: frozenset[str],
    enriched_count: int,
    target_date: str,
    is_weekend: bool,
    weekday_min_total: int,
    consecutive_fail_alert: int,
    zero_output_days_alert: int,
    health_days: int,
    elapsed_seconds: int,
) -> tuple[HealthSummary, bool]:
    """纯函数：基于内存实时健康投影与 Enrich 后有效条数，统一生成当期 HealthSummary 与 shortfall 标志。"""
    health_view = project_realtime_health(
        historical_events,
        source_events,
        today=target_date,
        health_days=health_days,
        corrupted_event_lines=corrupted_lines,
    )
    warnings = detect_unhealthy_sources(
        health_view,
        consecutive_fail_alert=consecutive_fail_alert,
        zero_output_days_alert=zero_output_days_alert,
        enabled_ids=enabled_source_ids,
    )
    for ev in source_events:
        if not ev.ok and not any(w.startswith(f"{ev.source_id} 连续 ") for w in warnings):
            msg = f"{ev.source_id} 本次抓取失败"
            if msg not in warnings:
                warnings.append(msg)

    is_shortfall = (not is_weekend) and (enriched_count < weekday_min_total)
    if is_shortfall:
        warnings.append(
            f"工作日有效入选 {enriched_count} 条（低于目标下限 {weekday_min_total} 条）"
        )

    sources_ok = sum(1 for ev in source_events if ev.ok)
    sources_total = len(source_events)
    status_label = (
        "降级" if (is_shortfall or sources_ok < sources_total or bool(warnings)) else "正常"
    )
    summary = HealthSummary(
        status_label=status_label,
        sources_ok=sources_ok,
        sources_total=sources_total,
        critic_fixes=0,
        elapsed_seconds=elapsed_seconds,
        warnings=warnings,
    )
    return summary, is_shortfall


def _run_generate_stage(
    cfg: PipelineConfig,
    *,
    llm_client: Any = None,
    http_transport: Any = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    now: datetime | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    templates_dir: Path | None = None,
) -> int:
    from aimorning.collect import fetch_single_source
    from aimorning.config_schema import load_app_config, load_sources_config
    from aimorning.enrich import enrich_selected_items
    from aimorning.filter import prefilter_and_dedupe
    from aimorning.llm import (
        resolve_llm_api_key,
        resolve_llm_base_url,
        resolve_llm_model,
    )
    from aimorning.llm_router import LLMRouter
    from aimorning.profiles import load_all_profiles
    from aimorning.rank import score_candidates, select_items
    from aimorning.render import render_dry_run_outputs, render_markdown
    from aimorning.summarize import summarize_report

    # Live 幂等守卫：未传 --force 且当日已送达时直接跳过，避免重复调 LLM 与覆写当日归档
    if not cfg.dry_run and not cfg.force:
        sent_state = read_json_or_default(cfg.state_dir / "sent.json", {"days": {}})
        if is_already_delivered(sent_state, cfg.date):
            logger.info(
                "当日 %s 已完成投递（幂等跳过 generate 阶段；如需强制重跑请传 --force）",
                cfg.date,
            )
            return EXIT_OK

    t0 = time.monotonic()
    settings = load_app_config(cfg.config_dir / "settings.yaml")
    sources_cfg = load_sources_config(cfg.config_dir / "sources.yaml")
    enabled_sources = [s for s in sources_cfg.sources if s.enabled]
    if not enabled_sources:
        logger.error("config/sources.yaml 中无任何 enabled: true 的信源")
        return EXIT_GENERATION_FAILED

    current_now = now or now_shanghai()
    fetch_cfg = settings.collection.fetch
    llm_cfg = settings.processing.llm
    health_cfg = settings.runtime.health
    shortfall_cfg = settings.runtime.shortfall
    retention_cfg = settings.runtime.retention
    render_cfg = settings.digest.render
    deliver_cfg = settings.digest.deliver

    max_workers = max(1, fetch_cfg.max_workers)
    github_token = os.environ.get("GITHUB_TOKEN") or None

    # 1. Collect（并发抓取所有已启用信源）
    def _collect_one(src: Any) -> Any:
        return fetch_single_source(
            src,
            settings=settings,
            target_date=cfg.date,
            now=current_now,
            transport=http_transport,
            github_token=github_token,
            probe_enrich=0,
            sleep_fn=sleep_fn,
        )

    with ThreadPoolExecutor(max_workers=min(max_workers, len(enabled_sources))) as pool:
        probe_results = list(pool.map(_collect_one, enabled_sources))

    source_events = [
        SourceChecked(
            source_id=r.source_id,
            ok=r.ok,
            candidates=r.candidates_count,
            latency_ms=r.latency_ms,
            stale=r.stale,
            newest_item_at=r.newest_item_at,
            error=r.error,
        )
        for r in probe_results
    ]
    raw_candidates = [cand for r in probe_results for cand in r.candidates]
    sources_ok = sum(1 for r in probe_results if r.ok)
    sources_total = len(probe_results)

    # 2. Prefilter & Pre-dedupe（dry-run 不读不写 state/seen.json）
    seen_entries: list[dict[str, Any]] = []
    if not cfg.dry_run:
        seen_state = read_json_or_default(cfg.state_dir / "seen.json", {"entries": []})
        seen_entries = list(seen_state.get("entries", []))

    filtered_candidates, filter_stats = prefilter_and_dedupe(
        raw_candidates,
        now=current_now,
        settings=settings,
        seen_entries=seen_entries,
        exclude_seen_date=None if cfg.dry_run else cfg.date,
    )

    run_id = f"{'dry' if cfg.dry_run else 'live'}-{cfg.date}"
    event_file_override = dry_run_event_file(cfg.out_dir, cfg.date) if cfg.dry_run else None
    event_root = cfg.out_dir if cfg.dry_run else cfg.events_dir

    abort_min = shortfall_cfg.abort_min_total_candidates
    if len(filtered_candidates) < abort_min:
        logger.error(
            "预筛有效候选仅 %d 条（低于止损阈值 %d），中止本次生成",
            len(filtered_candidates),
            abort_min,
        )
        for ev in source_events:
            append_event(
                event_root,
                run_id=run_id,
                target_date=cfg.date,
                event=ev,
                file_path=event_file_override,
            )
        return EXIT_GENERATION_FAILED

    # 3. 构造或注入多 Provider LLMRouter
    client = llm_client
    model = resolve_llm_model(llm_cfg)
    base_url = resolve_llm_base_url(llm_cfg)
    if client is None:
        if not resolve_llm_api_key():
            logger.error("缺少环境变量 LLM_API_KEY（或兼容回退 DEEPSEEK_API_KEY）")
            return EXIT_ERROR
        client = LLMRouter.from_llm_config(llm_cfg, sleep_fn=sleep_fn)

    # 4. Pass 0 分桶路由打分与配额选品
    profiles = load_all_profiles()
    source_profiles = {s.id: s.profile for s in enabled_sources if s.profile}
    scored, score_stats = score_candidates(
        client,
        filtered_candidates,
        model=model,
        temperature=llm_cfg.temperature_score,
        max_tokens=llm_cfg.max_tokens_score,
        settings=settings,
        profiles=profiles,
        source_profiles=source_profiles,
    )
    selected, reserves, select_meta = select_items(
        scored,
        target_date=cfg.date,
        settings=settings,
        seen_entries=seen_entries,
        exclude_seen_date=None if cfg.dry_run else cfg.date,
    )
    if not selected:
        logger.error("打分与阈值筛选后无入选条目（qualified=%d），中止生成", select_meta["qualified_count"])
        return EXIT_GENERATION_FAILED

    # 5. Enrich（仅对入围条目并发补全正文/README，不合格条目由三板块候补池顺位替换）
    source_extractors = {s.id: s.extractor for s in enabled_sources if s.extractor}
    enriched_selected, enrich_stats = enrich_selected_items(
        selected,
        now=current_now,
        settings=settings,
        reserves=reserves,
        github_token=github_token,
        transport=http_transport,
        extractor_fn=extractor_fn,
        source_extractors=source_extractors,
        sleep_fn=sleep_fn,
    )
    if not enriched_selected:
        logger.error("Enrich 过滤后无可用入选条目，中止生成")
        return EXIT_GENERATION_FAILED

    # 6. 汇总健康告警（内存态实时投影合入今日事件，不提前写 state/ 或 events/）
    hist_events: list[EventRecord] = []
    corrupted_lines = 0
    if not cfg.dry_run:
        scan_cutoff = (
            date.fromisoformat(cfg.date) - timedelta(days=retention_cfg.scan_days)
        ).isoformat()
        hist_events, corrupted_lines = iter_events(cfg.events_dir, since_date=scan_cutoff)

    health_summary, is_shortfall = evaluate_issue_health(
        historical_events=hist_events,
        corrupted_lines=corrupted_lines,
        source_events=source_events,
        enabled_source_ids=frozenset(s.id for s in enabled_sources),
        enriched_count=len(enriched_selected),
        target_date=cfg.date,
        is_weekend=bool(select_meta.get("is_weekend")),
        weekday_min_total=shortfall_cfg.weekday_min_total,
        consecutive_fail_alert=health_cfg.consecutive_fail_alert,
        zero_output_days_alert=health_cfg.zero_output_days_alert,
        health_days=retention_cfg.health_days,
        elapsed_seconds=max(1, int(time.monotonic() - t0)),
    )
    select_meta["post_enrich_count"] = len(enriched_selected)
    select_meta["shortfall"] = is_shortfall

    site_base = deliver_cfg.site_base_url.rstrip("/")
    page_url = f"{site_base}/posts/{cfg.date}.html" if site_base else None
    fh_count = sum(1 for s in enriched_selected if s.candidate.tier in ("T1", "T2"))
    first_hand_ratio = round(fh_count / len(enriched_selected), 4) if enriched_selected else 0.0

    # 7. Pass 1 写作（single 模式）
    report, write_stats = summarize_report(
        client,
        enriched_selected,
        target_date=cfg.date,
        settings=settings,
        model=model,
        health=health_summary,
        page_url=page_url,
        first_hand_ratio=first_hand_ratio,
    )
    if report.health is not None:
        report.health.elapsed_seconds = max(1, int(time.monotonic() - t0))

    # 8. Event Sourcing 追加事件 + 产物落盘
    md_arch_path, json_arch_path = archive_paths_for_date(cfg.archive_dir, cfg.date)
    snapshot_rel = f"archive/{cfg.date[:7]}/{cfg.date}.json"
    all_events: list[Any] = [
        *source_events,
        IssueGenerated(
            date=cfg.date,
            items_count=report.total_items,
            first_hand_ratio=report.first_hand_ratio,
            critic_fixes=0,
            snapshot_path=snapshot_rel,
        ),
        *[
            ItemPublished(
                canonical_url=item.canonical_url,
                title_original=item.title_original,
                title_zh=item.title_zh,
                section=item.section,
                source_id=item.id.split("#", 1)[0],
                tier=(
                    next(
                        (s.candidate.tier for s in enriched_selected if s.candidate.id == item.id),
                        "T3",
                    )
                ),
                event_cluster=item.event_cluster,
            )
            for item in report.all_items
        ],
    ]

    for ev in all_events:
        append_event(
            event_root,
            run_id=run_id,
            target_date=cfg.date,
            event=ev,
            file_path=event_file_override,
        )

    run_meta = {
        "date": cfg.date,
        "dry_run": cfg.dry_run,
        "base_url": base_url,
        "model": model,
        "sources_ok": sources_ok,
        "sources_total": sources_total,
        "filter": filter_stats,
        "score": score_stats,
        "select": select_meta,
        "enrich": enrich_stats,
        "write": write_stats,
        "elapsed_seconds": report.health.elapsed_seconds if report.health else 0,
    }

    if cfg.dry_run:
        outputs = render_dry_run_outputs(
            report,
            cfg.out_dir,
            run_meta=run_meta,
            locale=settings.digest.locale,
            templates_dir=templates_dir,
            max_bytes=render_cfg.email_max_bytes,
        )
        logger.info(
            "Dry-run 样刊已生成：%s, %s, %s",
            outputs["md"],
            outputs["html"],
            event_file_override,
        )
        return EXIT_OK

    # Live 模式：写强契约归档快照 + Markdown，并由 event_store 单向投影更新 state/
    md_arch_path.parent.mkdir(parents=True, exist_ok=True)
    md_arch_path.write_text(render_markdown(report, locale=settings.digest.locale), encoding="utf-8")
    atomic_write_json(json_arch_path, report.to_dict())
    rebuild_and_write_projections(
        cfg.events_dir,
        cfg.state_dir,
        today=cfg.date,
        scan_days=retention_cfg.scan_days,
        seen_days=retention_cfg.seen_days,
        health_days=retention_cfg.health_days,
    )
    logger.info("Live 成稿已归档至 %s 并重建 state 投影", json_arch_path)
    return EXIT_OK


def _run_render_stage(cfg: PipelineConfig, *, templates_dir: Path | None = None) -> int:
    from aimorning.render import render_site_from_archives

    settings = _load_app_config_optional(cfg.config_dir)
    site_theme = settings.digest.render.site_theme if settings is not None else "site"
    site_base_url = settings.digest.deliver.site_base_url if settings is not None else ""
    generate_rss = settings.digest.render.generate_rss if settings is not None else True
    scan_days = settings.runtime.retention.scan_days if settings is not None else 90

    target_site_dir = (cfg.out_dir / "site") if cfg.dry_run else cfg.site_dir
    stats = render_site_from_archives(
        cfg.archive_dir,
        target_site_dir,
        site_theme=site_theme,
        site_base_url=site_base_url,
        generate_rss=generate_rss,
        scan_days=scan_days,
        today=cfg.date,
        templates_dir=templates_dir,
    )
    logger.info("静态站渲染完成 (%s): %s", target_site_dir, stats)
    return EXIT_OK


def _run_deliver_stage(
    cfg: PipelineConfig,
    *,
    env: dict[str, str] | None = None,
    smtp_factory: Callable[..., Any] = smtplib.SMTP_SSL,
    http_transport: Any = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    templates_dir: Path | None = None,
) -> int:
    if cfg.dry_run:
        logger.info("Dry-run 模式跳过 deliver 阶段 (date=%s)", cfg.date)
        return EXIT_OK

    from aimorning.config_schema import load_app_config
    from aimorning.deliver import deliver_report

    # 只读幂等检查：当日已送达（sent / supplemented）且未传 --force 时跳过发信
    if not cfg.force:
        sent_state = read_json_or_default(cfg.state_dir / "sent.json", {"days": {}})
        if is_already_delivered(sent_state, cfg.date):
            logger.info("当日 %s 已完成投递（幂等跳过 deliver；如需补发请传 --force）", cfg.date)
            return EXIT_OK

    _, json_arch_path = archive_paths_for_date(cfg.archive_dir, cfg.date)
    if not json_arch_path.is_file():
        logger.error("缺少当日成稿快照 %s，无法执行 deliver 阶段", json_arch_path)
        return EXIT_ERROR

    report = DigestReport.from_dict(json.loads(json_arch_path.read_text(encoding="utf-8")))
    settings = load_app_config(cfg.config_dir / "settings.yaml")
    retention_cfg = settings.runtime.retention

    outcome = deliver_report(
        report,
        settings=settings,
        env=env,
        templates_dir=templates_dir,
        smtp_factory=smtp_factory,
        http_transport=http_transport,
        sleep_fn=sleep_fn,
    )

    run_id = f"deliver-{cfg.date}"
    for ev in outcome.events:
        append_event(
            cfg.events_dir,
            run_id=run_id,
            target_date=cfg.date,
            event=ev,
        )
    rebuild_and_write_projections(
        cfg.events_dir,
        cfg.state_dir,
        today=cfg.date,
        scan_days=retention_cfg.scan_days,
        seen_days=retention_cfg.seen_days,
        health_days=retention_cfg.health_days,
    )
    return outcome.exit_code


def run_daily_pipeline(
    cfg: PipelineConfig,
    *,
    llm_client: Any = None,
    http_transport: Any = None,
    smtp_factory: Callable[..., Any] = smtplib.SMTP_SSL,
    env: dict[str, str] | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    now: datetime | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    templates_dir: Path | None = None,
) -> int:
    """每日早报主流水线与单阶段重放入口。"""
    logger.info(
        "执行流水线 (date=%s, stage=%s, dry_run=%s, force=%s)",
        cfg.date,
        cfg.stage,
        cfg.dry_run,
        cfg.force,
    )

    if cfg.stage == "generate":
        return _run_generate_stage(
            cfg,
            llm_client=llm_client,
            http_transport=http_transport,
            extractor_fn=extractor_fn,
            now=now,
            sleep_fn=sleep_fn,
            templates_dir=templates_dir,
        )

    if cfg.stage == "render":
        return _run_render_stage(cfg, templates_dir=templates_dir)

    if cfg.stage == "deliver":
        return _run_deliver_stage(
            cfg,
            env=env,
            smtp_factory=smtp_factory,
            http_transport=http_transport,
            sleep_fn=sleep_fn,
            templates_dir=templates_dir,
        )

    # stage == "full"
    gen_code = _run_generate_stage(
        cfg,
        llm_client=llm_client,
        http_transport=http_transport,
        extractor_fn=extractor_fn,
        now=now,
        sleep_fn=sleep_fn,
        templates_dir=templates_dir,
    )
    if gen_code != EXIT_OK or cfg.dry_run:
        return gen_code
    render_code = _run_render_stage(cfg, templates_dir=templates_dir)
    if render_code != EXIT_OK:
        return render_code
    return _run_deliver_stage(
        cfg,
        env=env,
        smtp_factory=smtp_factory,
        http_transport=http_transport,
        sleep_fn=sleep_fn,
        templates_dir=templates_dir,
    )
