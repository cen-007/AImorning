"""渲染引擎：Markdown 存档、邮件专用内联 HTML（解耦）与静态站全量构建。"""

from __future__ import annotations

import json
import logging
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import jinja2

from aimorning.models import DigestReport
from aimorning.normalize import now_shanghai
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)


def _default_templates_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "templates"


def render_markdown(report: DigestReport, *, locale: str = "zh-CN") -> str:
    """将 DigestReport 渲染为标准存档/预览 Markdown（由 digest.locale 锁死固定文案）。"""
    from aimorning.config_schema import get_locale_labels

    labels = get_locale_labels(locale)
    lines = [
        f"# AImorning · {report.date}",
        "",
        f"> 共 {report.total_items} 条 · 一手/分析占比 {report.first_hand_ratio * 100:.0f}%"
        + (f" · [{labels.web_archive_label}]({report.page_url})" if report.page_url else ""),
        "",
    ]

    if report.brief:
        lines.append(f"> **{labels.brief_title}**")
        for item_line in report.brief:
            lines.append(f"> - {item_line}")
        lines.append("")

    for section_title, items in (
        (labels.section_ai, report.ai_items),
        (labels.section_tech, report.tech_items),
        (labels.section_github, report.github_items),
    ):
        if not items:
            continue
        lines.append(f"## {section_title}")
        lines.append("")
        for item in items:
            meta_parts = [f"`{item.source_type}`"]
            if item.is_supplement:
                meta_parts.append(f"`{labels.supplement_badge}`")
            meta_parts.append(f"来源：{item.source_name}")
            meta_parts.append(item.published_at_display)
            lines.extend(
                [
                    f"### {item.display_title}",
                    " · ".join(meta_parts),
                    "",
                    item.summary,
                    "",
                    f"**{labels.why_label}** {item.why}",
                    "",
                    f"[{labels.original_link_label}]({item.canonical_url})",
                    "",
                ]
            )

    if report.trend_text:
        lines.extend([f"## {labels.trend_title}", "", report.trend_text, ""])

    if report.health:
        h = report.health
        lines.extend(
            [
                "---",
                (
                    f"系统状态：{h.status_label} · 信源 {h.sources_ok}/{h.sources_total} · "
                    f"入选 {report.total_items} · 一手占比 {report.first_hand_ratio * 100:.0f}% · "
                    f"审校修正 {h.critic_fixes} · 耗时 {h.elapsed_seconds}s"
                ),
            ]
        )
        if h.warnings:
            lines.append(f"信源提醒：{'；'.join(h.warnings)}")
        lines.append("")

    return "\n".join(lines)


def render_email_html(
    report: DigestReport,
    *,
    templates_dir: Path | None = None,
    max_bytes: int = 102400,
) -> str:
    """使用保守内联邮件模板渲染 HTML，并检查 100KB 体积门禁。"""
    tpl_root = templates_dir or _default_templates_dir()
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(tpl_root)),
        autoescape=True,
    )
    html_text = env.get_template("email.html.j2").render(report=report)
    size = len(html_text.encode("utf-8"))
    if size > max_bytes:
        logger.warning("邮件 HTML 体积 %d bytes 超过门禁 %d bytes", size, max_bytes)
    return html_text


def render_dry_run_outputs(
    report: DigestReport,
    out_dir: Path,
    *,
    run_meta: dict[str, Any],
    locale: str = "zh-CN",
    templates_dir: Path | None = None,
    max_bytes: int = 102400,
) -> dict[str, Path]:
    """将 dry-run 样刊写入 out/YYYY-MM-DD.{md,html} 与 out/run-YYYY-MM-DD.json。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{report.date}.md"
    html_path = out_dir / f"{report.date}.html"
    run_path = out_dir / f"run-{report.date}.json"

    md_text = render_markdown(report, locale=locale)
    html_text = render_email_html(report, templates_dir=templates_dir, max_bytes=max_bytes)

    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")
    atomic_write_json(
        run_path,
        {
            **run_meta,
            "email_html_bytes": len(html_text.encode("utf-8")),
            "total_items": report.total_items,
        },
    )
    return {"md": md_path, "html": html_path, "run": run_path}


def render_site_from_archives(
    archive_dir: Path,
    site_dir: Path,
    *,
    site_theme: str = "site",
    site_base_url: str = "",
    generate_rss: bool = True,
    scan_days: int = 90,
    today: str | None = None,
    templates_dir: Path | None = None,
) -> dict[str, int]:
    """从 archive/YYYY-MM/YYYY-MM-DD.json 强契约快照全量渲染独立网页主题到 site/。"""
    tpl_root = (templates_dir or _default_templates_dir()) / site_theme
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(tpl_root)),
        autoescape=True,
    )
    site_dir.mkdir(parents=True, exist_ok=True)
    posts_dir = site_dir / "posts"
    posts_dir.mkdir(parents=True, exist_ok=True)

    css_src = tpl_root / "style.css"
    if css_src.is_file():
        shutil.copyfile(css_src, site_dir / "style.css")

    reports: list[DigestReport] = []
    if archive_dir.is_dir():
        for snap_path in sorted(archive_dir.glob("*/*.json"), reverse=True):
            try:
                data = json.loads(snap_path.read_text(encoding="utf-8"))
                reports.append(DigestReport.from_dict(data))
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("跳过损坏归档快照 %s (%s)", snap_path, exc)

    post_tpl = env.get_template("post.html.j2")
    for rep in reports:
        html_text = post_tpl.render(report=rep)
        (posts_dir / f"{rep.date}.html").write_text(html_text, encoding="utf-8")

    ref_date = date.fromisoformat(today) if today else now_shanghai().date()
    cutoff = (ref_date - timedelta(days=scan_days)).isoformat()
    recent_reports = [r for r in reports if r.date >= cutoff]

    issues = [
        {
            "date": r.date,
            "meta": f"共 {r.total_items} 条 · 一手/分析 {r.first_hand_ratio * 100:.0f}%",
        }
        for r in recent_reports
    ]
    index_html = env.get_template("index.html.j2").render(issues=issues)
    (site_dir / "index.html").write_text(index_html, encoding="utf-8")

    rss_entries = 0
    if generate_rss and (tpl_root / "feed.xml.j2").is_file():
        updated_iso = now_shanghai().isoformat(timespec="seconds")
        entries = [
            {
                "date": r.date,
                "updated_iso": f"{r.date}T07:00:00+08:00",
                "summary": "；".join(r.brief) if r.brief else f"AImorning · {r.date} 共 {r.total_items} 条",
            }
            for r in recent_reports[:20]
        ]
        rss_entries = len(entries)
        feed_xml = env.get_template("feed.xml.j2").render(
            site_base_url=site_base_url.rstrip("/"),
            updated_iso=updated_iso,
            entries=entries,
        )
        (site_dir / "feed.xml").write_text(feed_xml, encoding="utf-8")

    return {"posts": len(reports), "index_issues": len(issues), "rss_entries": rss_entries}
