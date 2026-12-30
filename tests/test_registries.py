"""V2-S3 TDD 单测：适配器/抽取器 Protocol 注册表、长文首中尾采样与配置注册表校验。"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.adapters import AdapterResult
from aimorning.collect import fetch_single_source
from aimorning.config_schema import load_app_config, validate_config_dir
from aimorning.enrich import enrich_selected_items
from aimorning.http import create_http_client
from aimorning.models import Candidate, ScoredItem
from aimorning.normalize import get_shanghai_tz
from aimorning.registries import (
    DEFAULT_ADAPTER_REGISTRY,
    DEFAULT_EXTRACTOR_REGISTRY,
    AdapterContext,
    ContentExtractorRegistry,
    ExtractContext,
    ExtractResult,
    SourceAdapterRegistry,
    UnknownAdapterError,
    UnknownExtractorError,
    build_default_adapter_registry,
    build_default_extractor_registry,
)
from aimorning.sampling import clean_and_sample_text, sample_long_text

FIXED_NOW = datetime(2026, 12, 30, 10, 0, 0, tzinfo=get_shanghai_tz())


def _no_sleep(_seconds: float) -> None:
    return None


class _CustomStubAdapter:
    name = "custom_stub"

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        cand = Candidate(
            id=f"{source['id']}#1",
            source_id=str(source["id"]),
            source_name=str(source["name"]),
            tier=source["tier"],
            section_hint=source["section"],
            title="Custom Adapter Candidate",
            url="https://custom.test/item-1",
            canonical_url="https://custom.test/item-1",
            published_at=ctx.now.isoformat(),
            description="Fetched via custom registered adapter",
        )
        return AdapterResult(candidates=[cand], newest_item_at=ctx.now.isoformat())


class _CustomStubExtractor:
    name = "custom_markdown"

    def can_handle(self, candidate: Candidate) -> bool:
        return candidate.source_id == "custom_src"

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult:
        body = "Custom extracted body " * 12
        return ExtractResult(
            source_id=candidate.source_id,
            title=candidate.title,
            url=candidate.canonical_url,
            method=self.name,
            ok=True,
            chars=len(body),
            latency_ms=1,
            preview=body[:100],
            full_text=body if ctx.include_full_text else None,
        )


class TestV2S3RegistriesAndSampling(unittest.TestCase):
    def test_sample_long_text_preserves_head_middle_tail_and_marker(self) -> None:
        head = "CRITICAL_HEAD_MARKER " + ("alpha " * 300)
        middle = " CRITICAL_MIDDLE_MARKER " + ("beta " * 300)
        tail = ("gamma " * 150) + "CRITICAL_TAIL_CONCLUSION"
        long_text = (head + middle + tail).strip()
        self.assertGreater(len(long_text), 4000)

        sampled = sample_long_text(long_text, max_chars=3000)
        self.assertLessEqual(len(sampled), 3000)
        self.assertIn("CRITICAL_HEAD_MARKER", sampled)
        self.assertIn("CRITICAL_MIDDLE_MARKER", sampled)
        self.assertIn("CRITICAL_TAIL_CONCLUSION", sampled)
        self.assertIn(f"[已截断：原文共 {len(long_text)} 字，已保留首/中/尾关键段]", sampled)

        # 短文不得插入截断标记，原样保留
        short_text = "Short clean article without truncation."
        sampled_short = sample_long_text(short_text, max_chars=3000)
        self.assertEqual(sampled_short, short_text)
        self.assertNotIn("[已截断", sampled_short)

        # 极小预算边界仍严格遵守 max_chars
        tiny = sample_long_text(long_text, max_chars=40)
        self.assertLessEqual(len(tiny), 40)

        # HTML 清洗 + 结构化采样同样保留文末关键结论
        html_doc = f"<article><p>{head}</p><script>bad()</script><p>{middle}</p><p>{tail}</p></article>"
        cleaned_sampled = clean_and_sample_text(html_doc, max_chars=1800)
        self.assertLessEqual(len(cleaned_sampled), 1800)
        self.assertNotIn("bad()", cleaned_sampled)
        self.assertIn("CRITICAL_TAIL_CONCLUSION", cleaned_sampled)
        self.assertIn("[已截断：", cleaned_sampled)

    def test_adapter_registry_dispatches_builtin_and_custom_and_rejects_unknown(self) -> None:
        self.assertEqual(
            set(DEFAULT_ADAPTER_REGISTRY.names()),
            {"rss", "hn_algolia", "hf_daily_papers", "github_trending"},
        )
        with self.assertRaises(UnknownAdapterError):
            DEFAULT_ADAPTER_REGISTRY.get("nonexistent_adapter")

        registry: SourceAdapterRegistry = build_default_adapter_registry()
        registry.register(_CustomStubAdapter())
        self.assertTrue(registry.has("custom_stub"))

        settings = load_app_config(ROOT / "config" / "settings.yaml")
        source = {
            "id": "custom_src",
            "name": "Custom Source",
            "tier": "T2",
            "section": "tech",
            "adapter": "custom_stub",
            "url": "https://custom.test/feed",
            "enabled": True,
            "max_candidates": 5,
        }
        res = fetch_single_source(
            source,
            settings=settings,
            target_date="2026-12-30",
            now=FIXED_NOW,
            transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
            adapter_registry=registry,
            sleep_fn=_no_sleep,
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.candidates_count, 1)
        self.assertEqual(res.candidates[0].title, "Custom Adapter Candidate")

        # 未知 adapter 由 fetch_single_source 隔离为 ok=False 并带清晰报错
        bad_res = fetch_single_source(
            {**source, "adapter": "totally_unknown"},
            settings=settings,
            target_date="2026-12-30",
            now=FIXED_NOW,
            transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
            adapter_registry=registry,
            sleep_fn=_no_sleep,
        )
        self.assertFalse(bad_res.ok)
        self.assertIn("totally_unknown", str(bad_res.error))

    def test_collect_py_eliminates_hardcoded_adapter_if_elif_dispatch(self) -> None:
        source_text = (ROOT / "src" / "aimorning" / "collect.py").read_text(encoding="utf-8")
        tree = ast.parse(source_text)
        hardcoded_branches: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                if (
                    isinstance(node.left, ast.Name)
                    and node.left.id == "adapter"
                    and any(
                        isinstance(comp, ast.Constant)
                        and comp.value in {"rss", "hn_algolia", "hf_daily_papers", "github_trending"}
                        for comp in node.comparators
                    )
                ):
                    hardcoded_branches.append(ast.dump(node))
        self.assertEqual(
            hardcoded_branches,
            [],
            "collect.py 必须通过 SourceAdapterRegistry 分发，不得保留 adapter == '...' 硬编码分支",
        )

    def test_extractor_registry_chain_sampling_anti_bot_and_ssrf(self) -> None:
        self.assertEqual(
            DEFAULT_EXTRACTOR_REGISTRY.names(),
            ("api_native", "github_readme", "trafilatura"),
        )
        with self.assertRaises(UnknownExtractorError):
            DEFAULT_EXTRACTOR_REGISTRY.get("unknown_extractor")

        long_tail_article = (
            ("Leading technical details about compiler optimization. " * 60)
            + "CRITICAL_TAIL_CONCLUSION: 3.4x speedup verified on production workloads."
        )
        self.assertGreater(len(long_tail_article), 3200)

        long_readme = (
            "# UltraFast Engine\n"
            + ("Architecture overview and API reference. " * 80)
            + "\n## Benchmarks\nCRITICAL_TAIL_CONCLUSION: Zero-copy latency < 0.2ms."
        )
        self.assertGreater(len(long_readme), 3300)

        js_blocked = (
            "JavaScript is disabled. Please enable JavaScript and cookies to continue reading "
            "this article and verify that you are not a robot accessing from a cloud network."
        )

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "ext.example.org/hn-deep-dive" in u:
                return httpx.Response(200, text="<html><body><article>ok</article></body></html>")
            if "blocked.example.org/post" in u:
                return httpx.Response(200, text="<html><body>blocked</body></html>")
            if "api.github.com/repos/acme/ultrafast/readme" in u:
                return httpx.Response(200, text=long_readme)
            if "api.github.com/repos/acme/ultrafast" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-29T08:00:00Z"})
            return httpx.Response(404)

        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            # 1) HN 外链命中 trafilatura 且保留文末结论 + 截断标记
            hn_ext = Candidate(
                id="hacker_news#1",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Compiler Deep Dive",
                url="https://ext.example.org/hn-deep-dive",
                canonical_url="https://ext.example.org/hn-deep-dive",
                published_at=FIXED_NOW.isoformat(),
            )
            r_hn = DEFAULT_EXTRACTOR_REGISTRY.extract(
                client,
                hn_ext,
                ExtractContext(
                    max_chars=1600,
                    include_full_text=True,
                    extractor_fn=lambda _h: long_tail_article,
                    sleep_fn=_no_sleep,
                ),
            )
            self.assertTrue(r_hn.ok)
            self.assertEqual(r_hn.method, "trafilatura")
            self.assertIsNotNone(r_hn.full_text)
            assert r_hn.full_text is not None
            self.assertLessEqual(len(r_hn.full_text), 1600)
            self.assertIn("CRITICAL_TAIL_CONCLUSION", r_hn.full_text)
            self.assertIn("[已截断：", r_hn.full_text)

            # 2) 反爬假成功短页被拦截
            hn_blocked = Candidate(
                id="hacker_news#2",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Blocked Page",
                url="https://blocked.example.org/post",
                canonical_url="https://blocked.example.org/post",
                published_at=FIXED_NOW.isoformat(),
            )
            r_blk = DEFAULT_EXTRACTOR_REGISTRY.extract(
                client,
                hn_blocked,
                ExtractContext(
                    max_chars=1600,
                    include_full_text=True,
                    extractor_fn=lambda _h: js_blocked,
                    sleep_fn=_no_sleep,
                ),
            )
            self.assertFalse(r_blk.ok)
            self.assertIn("anti_bot_or_js_required", str(r_blk.error))
            self.assertIsNone(r_blk.full_text)

            # 3) SSRF 内网地址在抽取阶段被拦截
            ssrf_cand = Candidate(
                id="hacker_news#3",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Metadata SSRF",
                url="http://169.254.169.254/latest/meta-data/",
                canonical_url="http://169.254.169.254/latest/meta-data/",
                published_at=FIXED_NOW.isoformat(),
            )
            r_ssrf = DEFAULT_EXTRACTOR_REGISTRY.extract(
                client,
                ssrf_cand,
                ExtractContext(max_chars=1600, include_full_text=True, sleep_fn=_no_sleep),
            )
            self.assertFalse(r_ssrf.ok)
            self.assertIsNone(r_ssrf.full_text)

            # 4) GitHub README 抽取保留文末基准结论
            gh_cand = Candidate(
                id="github_trending#1",
                source_id="github_trending",
                source_name="GitHub Trending",
                tier="T3",
                section_hint="github",
                title="acme/ultrafast",
                url="https://github.com/acme/ultrafast",
                canonical_url="https://github.com/acme/ultrafast",
                published_at=FIXED_NOW.isoformat(),
            )
            r_gh = DEFAULT_EXTRACTOR_REGISTRY.extract(
                client,
                gh_cand,
                ExtractContext(max_chars=1800, include_full_text=True, sleep_fn=_no_sleep),
            )
            self.assertTrue(r_gh.ok)
            self.assertEqual(r_gh.method, "github_readme_api")
            self.assertIsNotNone(r_gh.full_text)
            assert r_gh.full_text is not None
            self.assertLessEqual(len(r_gh.full_text), 1800)
            self.assertIn("CRITICAL_TAIL_CONCLUSION", r_gh.full_text)

            # 5) 自定义抽取器注册与显式 preferred_extractor 分发
            custom_reg: ContentExtractorRegistry = build_default_extractor_registry()
            custom_reg.register(_CustomStubExtractor())
            r_custom = custom_reg.extract(
                client,
                hn_ext,
                ExtractContext(
                    max_chars=1600,
                    include_full_text=True,
                    preferred_extractor="custom_markdown",
                    sleep_fn=_no_sleep,
                ),
            )
            self.assertTrue(r_custom.ok)
            self.assertEqual(r_custom.method, "custom_markdown")

    def test_validate_config_checks_registered_adapter_and_extractor(self) -> None:
        settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
        base_source = {
            "id": "demo_src",
            "name": "Demo Source",
            "batch": 1,
            "tier": "T1",
            "section": "ai",
            "adapter": "rss",
            "url": "https://example.com/rss.xml",
            "enabled": True,
        }

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp)
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")

            # 合法已注册 extractor 通过
            (cfg_dir / "sources.yaml").write_text(
                yaml.safe_dump({"sources": [{**base_source, "extractor": "trafilatura"}]}),
                encoding="utf-8",
            )
            ok_report = validate_config_dir(cfg_dir)
            self.assertTrue(ok_report.ok, ok_report.errors)

            # 未注册 extractor 失败
            (cfg_dir / "sources.yaml").write_text(
                yaml.safe_dump({"sources": [{**base_source, "extractor": "ghost_extractor"}]}),
                encoding="utf-8",
            )
            bad_ext_report = validate_config_dir(cfg_dir)
            self.assertFalse(bad_ext_report.ok)
            self.assertTrue(any("ghost_extractor" in e for e in bad_ext_report.errors))

            # 未注册 adapter 失败
            (cfg_dir / "sources.yaml").write_text(
                yaml.safe_dump({"sources": [{**base_source, "adapter": "ghost_adapter"}]}),
                encoding="utf-8",
            )
            bad_adp_report = validate_config_dir(cfg_dir)
            self.assertFalse(bad_adp_report.ok)
            self.assertTrue(any("ghost_adapter" in e for e in bad_adp_report.errors))

    def test_enrich_selected_items_uses_registry_and_preserves_tail(self) -> None:
        settings = load_app_config(ROOT / "config" / "settings.yaml")
        long_body = ("Detailed engineering context. " * 140) + "CRITICAL_TAIL_CONCLUSION"
        self.assertGreater(len(long_body), settings.collection.enrich.max_chars)

        cand = Candidate(
            id="ars_technica#1",
            source_id="ars_technica",
            source_name="Ars Technica",
            tier="T2",
            section_hint="tech",
            title="Long Architecture Essay",
            url="https://arstechnica.example.com/essay",
            canonical_url="https://arstechnica.example.com/essay",
            published_at=FIXED_NOW.isoformat(),
        )
        scored = ScoredItem(
            candidate=cand,
            importance=4.5,
            first_handedness=4.0,
            novelty=4.0,
            relevance=4.5,
            section="tech",
            event_cluster="long-essay",
        )

        out, stats = enrich_selected_items(
            [scored],
            now=FIXED_NOW,
            settings=settings,
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="<html><body>x</body></html>")),
            extractor_fn=lambda _h: long_body,
            sleep_fn=_no_sleep,
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(stats["enriched"], 1)
        self.assertIsNotNone(out[0].candidate.full_text)
        assert out[0].candidate.full_text is not None
        self.assertLessEqual(len(out[0].candidate.full_text), settings.collection.enrich.max_chars)
        self.assertIn("CRITICAL_TAIL_CONCLUSION", out[0].candidate.full_text)
        self.assertIn("[已截断：", out[0].candidate.full_text)

        # 验证 source_extractors 按源覆写指定已注册抽取器
        cand2 = Candidate(
            id="custom_src#2",
            source_id="custom_src",
            source_name="Custom Src",
            tier="T2",
            section_hint="tech",
            title="Custom Extractor Target",
            url="https://custom.example.com/item",
            canonical_url="https://custom.example.com/item",
            published_at=FIXED_NOW.isoformat(),
        )
        scored2 = ScoredItem(
            candidate=cand2,
            importance=4.0,
            first_handedness=4.0,
            novelty=4.0,
            relevance=4.0,
            section="tech",
            event_cluster="custom-ext",
        )
        reg = build_default_extractor_registry()
        reg.register(_CustomStubExtractor())
        out2, stats2 = enrich_selected_items(
            [scored2],
            now=FIXED_NOW,
            settings=settings,
            transport=httpx.MockTransport(lambda _r: httpx.Response(404)),
            source_extractors={"custom_src": "custom_markdown"},
            extractor_registry=reg,
            sleep_fn=_no_sleep,
        )
        self.assertEqual(stats2["enriched"], 1)
        self.assertIn("Custom extracted body", out2[0].candidate.full_text or "")


if __name__ == "__main__":
    unittest.main()
