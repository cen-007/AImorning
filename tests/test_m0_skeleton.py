"""M0 骨架离线单元测试与 Golden 模板门禁（兼容 pytest 与 unittest，零网络依赖）。"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.envfile import parse_env_lines
from aimorning.event_store import (
    append_event,
    event_file_for_date,
    iter_events,
    rebuild_projections,
    trace_events,
    write_projections,
)
from aimorning.logging_setup import SecretRedactingFilter
from aimorning.models import (
    Candidate,
    DeliveryAttempted,
    DigestItem,
    DigestReport,
    HealthSummary,
    IssueGenerated,
    ItemPublished,
    ScoredItem,
    SourceChecked,
)
from aimorning.normalize import canonicalize_url, normalize_title, to_shanghai_iso
from aimorning.pipeline import archive_paths_for_date, dry_run_event_file
from aimorning.state import (
    atomic_write_json,
    detect_unhealthy_sources,
    is_already_delivered,
    read_json_or_default,
)


def _golden_report() -> DigestReport:
    """含极端边界数据（XSS 字符、超长标题、告警提示）的标准测试快照。"""
    item = DigestItem(
        id="openai_news#1",
        section="ai",
        title_zh="模型发布 <script>alert(1)</script> & 极端测试",
        title_original="Super Long Model Release Title With Special Chars <tag> & Quotes",
        lang="en",
        source_name="OpenAI News",
        source_type="一手",
        published_at_display="2026-12-26 07:00",
        summary="这是一段包含特殊符号 <b> & 换行测试的中文摘要，用于验证自动转义与排版稳定性。",
        why="验证邮件模板与网页模板彻底解耦且绝不出现未转义 HTML。",
        canonical_url="https://openai.com/news/test",
        event_cluster="openai-test-launch",
    )
    return DigestReport(
        date="2026-12-26",
        brief=["极端边界测试：验证转义、解耦模板与 100KB 体积门禁。"],
        ai_items=[item],
        tech_items=[],
        github_items=[],
        trend_text=None,
        page_url="https://cen-007.github.io/AImorning/posts/2026-12-26.html",
        first_hand_ratio=1.0,
        health=HealthSummary(
            status_label="降级",
            sources_ok=14,
            sources_total=16,
            critic_fixes=1,
            elapsed_seconds=42,
            warnings=["demo_src 连续 3 天抓取失败"],
        ),
    )


class TestM0Skeleton(unittest.TestCase):
    def test_cli_help_and_stage_flags(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(SRC)}
        proc = subprocess.run(
            [sys.executable, "-m", "aimorning", "--help"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("rebuild-state", proc.stdout)
        self.assertIn("trace", proc.stdout)
        self.assertIn("validate-config", proc.stdout)

        proc_run = subprocess.run(
            [sys.executable, "-m", "aimorning", "run", "--stage", "render", "--dry-run"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc_run.returncode, 0, msg=proc_run.stderr)
        self.assertIn("stage=render", proc_run.stderr)

    def test_envfile_parser(self) -> None:
        sample = """
        # comment
        DEEPSEEK_API_KEY="sk-test-123"
        QQ_SMTP_PORT=465
        EMPTY_VAL=
        QUOTED='hello=world'
        """
        parsed = parse_env_lines(sample)
        self.assertEqual(parsed["DEEPSEEK_API_KEY"], "sk-test-123")
        self.assertEqual(parsed["QQ_SMTP_PORT"], "465")
        self.assertEqual(parsed["EMPTY_VAL"], "")
        self.assertEqual(parsed["QUOTED"], "hello=world")

    def test_secret_redacting_filter(self) -> None:
        flt = SecretRedactingFilter(secrets=["sk-secret-xyz", "tok-999"])
        rec = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="calling api with %s and %s",
            args=("sk-secret-xyz", "tok-999"),
            exc_info=None,
        )
        self.assertTrue(flt.filter(rec))
        self.assertNotIn("sk-secret-xyz", rec.getMessage())
        self.assertNotIn("tok-999", rec.getMessage())
        self.assertIn("***", rec.getMessage())

    def test_canonicalize_url_and_title_normalize(self) -> None:
        raw = "HTTPS://Example.COM:443/blog/post/?utm_source=hn&b=2&a=1&fbclid=xyz#top"
        self.assertEqual(canonicalize_url(raw), "https://example.com/blog/post?a=1&b=2")
        self.assertEqual(
            normalize_title("The Launch of GPT-5: A New Era!"),
            "launch gpt 5 new era",
        )
        ts = to_shanghai_iso(datetime(2026, 12, 25, 23, 0, 0, tzinfo=timezone.utc))
        self.assertTrue(ts.startswith("2026-12-26T07:00:00+08:00"))

    def test_archive_and_dry_run_paths(self) -> None:
        md_path, json_path = archive_paths_for_date(Path("archive"), "2026-12-26")
        self.assertEqual(md_path, Path("archive") / "2026-12" / "2026-12-26.md")
        self.assertEqual(json_path, Path("archive") / "2026-12" / "2026-12-26.json")
        self.assertEqual(
            dry_run_event_file(Path("out"), "2026-12-26"),
            Path("out") / "events-2026-12-26.jsonl",
        )

    def test_models_scoring_and_json_roundtrip(self) -> None:
        cand = Candidate(
            id="openai_news#1",
            source_id="openai_news",
            source_name="OpenAI News",
            tier="T1",
            section_hint="ai",
            title="Introducing X",
            url="https://openai.com/news/x",
            canonical_url="https://openai.com/news/x",
            published_at="2026-12-26T07:00:00+08:00",
        )
        scored = ScoredItem(
            candidate=cand,
            importance=5,
            first_handedness=5,
            novelty=4,
            relevance=4,
            section="ai",
            event_cluster="openai-x",
        )
        self.assertAlmostEqual(scored.final_score, 4.6)
        self.assertEqual(scored.source_type, "一手")

        report = _golden_report()
        raw = json.dumps(report.to_dict(), ensure_ascii=False)
        restored = DigestReport.from_dict(json.loads(raw))
        self.assertEqual(restored.date, report.date)
        self.assertEqual(restored.total_items, 1)
        self.assertEqual(restored.ai_items[0].event_cluster, "openai-test-launch")
        assert restored.health is not None
        self.assertEqual(restored.health.warnings, ["demo_src 连续 3 天抓取失败"])

    def test_event_sourcing_corrupted_line_rebuild_and_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            events_dir = Path(tmp) / "events"
            state_dir = Path(tmp) / "state"

            append_event(
                events_dir,
                run_id="r1",
                target_date="2026-12-25",
                event=SourceChecked(source_id="openai_news", ok=True, candidates=3, latency_ms=420),
            )
            append_event(
                events_dir,
                run_id="r1",
                target_date="2026-12-25",
                event=ItemPublished(
                    canonical_url="https://deepseek.com/v4-preview",
                    title_original="DeepSeek V4 Preview",
                    title_zh="DeepSeek 发布 V4 预览",
                    section="ai",
                    source_id="openai_news",
                    tier="T1",
                    event_cluster="deepseek-v4",
                ),
            )
            append_event(
                events_dir,
                run_id="r2",
                target_date="2026-12-26",
                event=IssueGenerated(
                    date="2026-12-26",
                    items_count=1,
                    first_hand_ratio=1.0,
                    critic_fixes=0,
                    snapshot_path="archive/2026-12/2026-12-26.json",
                ),
            )
            append_event(
                events_dir,
                run_id="r2",
                target_date="2026-12-26",
                event=ItemPublished(
                    canonical_url="https://deepseek.com/v4-weights",
                    title_original="DeepSeek V4 Open Weights",
                    title_zh="DeepSeek 正式开源 V4 权重",
                    section="ai",
                    source_id="openai_news",
                    tier="T1",
                    event_cluster="deepseek-v4",
                ),
            )
            append_event(
                events_dir,
                run_id="r2",
                target_date="2026-12-26",
                event=DeliveryAttempted(channel="qq_smtp", ok=True),
            )
            # 模拟异常中断产生的末尾半截损坏行，验证容错不崩
            evt_file = event_file_for_date(events_dir, "2026-12-26")
            with evt_file.open("a", encoding="utf-8") as fh:
                fh.write('{"event_id": "broken_truncated_json"\n')

            loaded_events, corrupted = iter_events(events_dir)
            self.assertEqual(len(loaded_events), 5)
            self.assertEqual(corrupted, 1)

            projections = rebuild_projections(events_dir, today="2026-12-26")
            write_projections(state_dir, projections)

            self.assertEqual(set(projections.keys()), {"seen", "sent", "health"})
            self.assertTrue(is_already_delivered(projections["sent"], "2026-12-26"))
            self.assertEqual(len(projections["seen"]["entries"]), 2)
            self.assertEqual(projections["health"]["corrupted_event_lines"], 1)
            self.assertTrue((state_dir / "seen.json").is_file())
            self.assertTrue((state_dir / "sent.json").is_file())
            self.assertTrue((state_dir / "health.json").is_file())

            traced = trace_events(events_dir, "v4-weights")
            self.assertEqual(len(traced), 1)
            self.assertEqual(traced[0].type, "issue.item_published")

    def test_state_atomic_and_health_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sent.json"
            data = {"version": 1, "days": {"2026-12-26": {"status": "sent"}}}
            atomic_write_json(p, data)
            loaded = read_json_or_default(p, {})
            self.assertTrue(is_already_delivered(loaded, "2026-12-26"))

        health = {
            "sources": {
                "broken_src": [
                    {"date": "2026-12-24", "ok": False, "stale": False, "candidates": 0},
                    {"date": "2026-12-25", "ok": False, "stale": False, "candidates": 0},
                    {"date": "2026-12-26", "ok": False, "stale": False, "candidates": 0},
                ],
                "stale_src": [
                    {"date": "2026-12-26", "ok": True, "stale": True, "candidates": 1},
                ],
                "silent_src": [
                    {"date": f"2026-12-{d:02d}", "ok": True, "stale": False, "candidates": 0}
                    for d in range(20, 27)
                ],
            }
        }
        warnings = detect_unhealthy_sources(health)
        self.assertEqual(len(warnings), 3)
        self.assertTrue(any("broken_src" in w for w in warnings))
        self.assertTrue(any("stale_src" in w and "停更" in w for w in warnings))
        self.assertTrue(any("silent_src" in w and "零产出" in w for w in warnings))

    def test_golden_email_and_site_templates_decoupled_and_safe(self) -> None:
        report = _golden_report()

        # 1. 邮件模板门禁：强制转义、禁止 <script>、禁止外链 stylesheet、体积 < 100KB
        email_env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(ROOT / "templates")),
            autoescape=True,
        )
        email_html = email_env.get_template("email.html.j2").render(report=report)
        self.assertNotIn("<script>", email_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", email_html)
        self.assertNotIn('rel="stylesheet"', email_html)
        self.assertLess(len(email_html.encode("utf-8")), 102400)
        self.assertIn("系统状态：降级", email_html)

        # 2. 独立网页主题模板渲染（post / index / feed.xml）
        site_env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(ROOT / "templates" / "site")),
            autoescape=True,
        )
        post_html = site_env.get_template("post.html.j2").render(report=report)
        self.assertNotIn("<script>", post_html)
        self.assertIn("style.css", post_html)
        self.assertNotIn("admin.html", post_html)
        self.assertNotIn("topics.html", post_html)

        index_html = site_env.get_template("index.html.j2").render(
            issues=[{"date": "2026-12-26", "meta": "共 1 条"}]
        )
        self.assertIn("posts/2026-12-26.html", index_html)

        feed_xml = site_env.get_template("feed.xml.j2").render(
            site_base_url="https://cen-007.github.io/AImorning",
            updated_iso="2026-12-26T07:00:00+08:00",
            entries=[{"date": "2026-12-26", "updated_iso": "2026-12-26T07:00:00+08:00", "summary": "速览"}],
        )
        self.assertIn("<feed xmlns=", feed_xml)

    def test_required_project_files_exist_and_retired_removed(self) -> None:
        expected = [
            ROOT / "pyproject.toml",
            ROOT / ".gitignore",
            ROOT / ".env.example",
            ROOT / "config" / "settings.yaml",
            ROOT / "config" / "sources.yaml",
            ROOT / "templates" / "email.html.j2",
            ROOT / "templates" / "site" / "base.html.j2",
            ROOT / "templates" / "site" / "post.html.j2",
            ROOT / "templates" / "site" / "index.html.j2",
            ROOT / "templates" / "site" / "feed.xml.j2",
            ROOT / "templates" / "site" / "style.css",
            ROOT / ".github" / "workflows" / "ci.yml",
            ROOT / ".github" / "workflows" / "daily.yml",
            ROOT / ".github" / "workflows" / "probe-sources.yml",
            ROOT / "tests" / "test_architecture_guard.py",
        ]
        for path in expected:
            self.assertTrue(path.is_file(), msg=f"Missing required file: {path}")

        retired = [
            ROOT / "templates" / "site" / "admin.html",
            ROOT / "templates" / "site" / "topics.html.j2",
            ROOT / "src" / "aimorning" / "keywords.py",
            ROOT / "config" / "keywords.yaml",
            ROOT / "docs" / "review-prep.md",
        ]
        for path in retired:
            self.assertFalse(path.exists(), msg=f"Retired file should be removed: {path}")


if __name__ == "__main__":
    unittest.main()
