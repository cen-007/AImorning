"""M1 采集适配器与信源探针离线单测（httpx.MockTransport + 坏样本回归）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.adapters import (
    fetch_github_trending,
    fetch_hf_daily_papers,
    fetch_hn_algolia,
    fetch_rss,
    parse_timestamp,
)
from aimorning.collect import (
    probe_enrich_candidate,
    run_collect_probe,
)
from aimorning.sampling import detect_low_quality_extract
from aimorning.event_store import iter_events
from aimorning.http import create_http_client, get_with_retry
from aimorning.models import Candidate, SourceChecked
from aimorning.normalize import get_shanghai_tz

FIXED_NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=get_shanghai_tz())


def _no_sleep(_seconds: float) -> None:
    return None


class TestCollectAdaptersAndProbe(unittest.TestCase):
    def test_http_retry_on_429_and_503_but_not_403(self) -> None:
        calls = {"flaky": 0, "forbidden": 0}
        slept: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/flaky":
                calls["flaky"] += 1
                if calls["flaky"] == 1:
                    return httpx.Response(429, headers={"Retry-After": "1.5"})
                if calls["flaky"] == 2:
                    return httpx.Response(503)
                return httpx.Response(200, text="ok")
            if request.url.path == "/forbidden":
                calls["forbidden"] += 1
                return httpx.Response(403)
            return httpx.Response(404)

        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            resp = get_with_retry(
                client,
                "https://mock.test/flaky",
                max_retries=2,
                sleep_fn=slept.append,
            )
            self.assertEqual(resp.text, "ok")
            self.assertEqual(calls["flaky"], 3)
            self.assertEqual(slept, [1.5, 2.0])

            with self.assertRaises(httpx.HTTPStatusError):
                get_with_retry(
                    client,
                    "https://mock.test/forbidden",
                    max_retries=2,
                    sleep_fn=slept.append,
                )
            self.assertEqual(calls["forbidden"], 1)

    def test_parse_timestamp_python310_z_suffix(self) -> None:
        dt = parse_timestamp("2026-12-25T23:00:00Z")
        self.assertIsNotNone(dt)
        assert dt is not None
        self.assertEqual(dt.strftime("%Y-%m-%d %H:%M"), "2026-12-26 07:00")

    def test_fetch_rss_standard_and_cloudflare_bad_sample(self) -> None:
        rss_xml = (FIXTURES / "rss_sample.xml").read_text(encoding="utf-8")
        block_html = (FIXTURES / "rss_cloudflare_block.html").read_text(encoding="utf-8")

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/rss.xml":
                return httpx.Response(200, text=rss_xml)
            return httpx.Response(200, text=block_html)

        source = {
            "id": "demo_rss",
            "name": "Demo RSS",
            "tier": "T1",
            "section": "ai",
            "adapter": "rss",
            "url": "https://mock.test/rss.xml",
            "max_candidates": 5,
            "lang": "en",
        }
        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            res = fetch_rss(client, source, now=FIXED_NOW, window_hours=48, sleep_fn=_no_sleep)
            self.assertEqual(len(res.candidates), 1)
            cand = res.candidates[0]
            self.assertEqual(cand.canonical_url, "https://example.com/blog/new-model")
            self.assertNotIn("bad()", cand.description)
            self.assertIn("benchmarks & open weights", cand.description)
            self.assertTrue(cand.published_at.startswith("2026-12-26T10:00:00+08:00"))

            bad_source = {**source, "id": "blocked_rss", "url": "https://mock.test/blocked"}
            with self.assertRaises(ValueError):
                fetch_rss(client, bad_source, now=FIXED_NOW, window_hours=48, sleep_fn=_no_sleep)

    def test_fetch_hn_algolia_and_hf_daily_papers_fallback(self) -> None:
        hn_json = (FIXTURES / "hn_algolia.json").read_text(encoding="utf-8")
        hf_json = (FIXTURES / "hf_daily_papers.json").read_text(encoding="utf-8")
        hf_dates: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if "hn.algolia.com" in str(request.url):
                return httpx.Response(200, text=hn_json)
            if "huggingface.co/api/daily_papers" in str(request.url):
                req_date = request.url.params.get("date", "")
                hf_dates.append(req_date)
                if req_date == "2026-12-26":
                    return httpx.Response(200, text="[]")
                return httpx.Response(200, text=hf_json)
            return httpx.Response(404)

        hn_source = {
            "id": "hacker_news",
            "name": "Hacker News",
            "tier": "T3",
            "section": "mixed",
            "adapter": "hn_algolia",
            "url": "https://hn.algolia.com/api/v1/search",
            "max_candidates": 10,
        }
        hf_source = {
            "id": "hf_daily_papers",
            "name": "HF Daily Papers",
            "tier": "T3",
            "section": "ai",
            "adapter": "hf_daily_papers",
            "url": "https://huggingface.co/api/daily_papers",
            "max_candidates": 8,
        }
        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            hn_res = fetch_hn_algolia(client, hn_source, now=FIXED_NOW, sleep_fn=_no_sleep)
            self.assertEqual(len(hn_res.candidates), 2)
            self.assertEqual(hn_res.candidates[0].canonical_url, "https://example.org/llm-c")
            self.assertEqual(
                hn_res.candidates[1].canonical_url,
                "https://news.ycombinator.com/item?id=420002",
            )

            hf_res = fetch_hf_daily_papers(
                client,
                hf_source,
                now=FIXED_NOW,
                target_date="2026-12-26",
                sleep_fn=_no_sleep,
            )
            self.assertEqual(hf_dates, ["2026-12-26", "2026-12-25"])
            self.assertEqual(hf_res.fallback_used, "lookback:2026-12-25")
            self.assertEqual(len(hf_res.candidates), 2)
            self.assertEqual(hf_res.candidates[0].native_score, 94.0)
            self.assertIsNotNone(hf_res.candidates[0].full_text)

    def test_fetch_github_trending_and_search_api_fallback(self) -> None:
        trending_html = (FIXTURES / "github_trending.html").read_text(encoding="utf-8")
        search_json = (FIXTURES / "github_search_fallback.json").read_text(encoding="utf-8")

        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=trending_html)

        def fallback_handler(request: httpx.Request) -> httpx.Response:
            if "api.github.com/search/repositories" in str(request.url):
                return httpx.Response(200, text=search_json)
            # 模拟 GitHub Trending HTML 改版返回空壳
            return httpx.Response(200, text="<html><body>empty</body></html>")

        gh_source = {
            "id": "github_trending",
            "name": "GitHub Trending",
            "tier": "T3",
            "section": "github",
            "adapter": "github_trending",
            "url": "https://github.com/trending",
            "max_candidates": 10,
        }
        with create_http_client(transport=httpx.MockTransport(ok_handler)) as client:
            res = fetch_github_trending(client, gh_source, now=FIXED_NOW, sleep_fn=_no_sleep)
            self.assertIsNone(res.fallback_used)
            self.assertEqual([c.title for c in res.candidates], ["deepseek-ai/DeepSeek-V4", "astral-sh/uv"])
            self.assertEqual(res.candidates[0].native_score, 1280.0)

        with create_http_client(transport=httpx.MockTransport(fallback_handler)) as client:
            res_fb = fetch_github_trending(client, gh_source, now=FIXED_NOW, sleep_fn=_no_sleep)
            self.assertEqual(res_fb.fallback_used, "github_search_api")
            self.assertEqual(len(res_fb.candidates), 1)
            self.assertEqual(res_fb.candidates[0].title, "acme-labs/nano-agent")

    def test_run_collect_probe_end_to_end_stale_enrich_and_events(self) -> None:
        rss_xml = (FIXTURES / "rss_sample.xml").read_text(encoding="utf-8")
        hf_json = (FIXTURES / "hf_daily_papers.json").read_text(encoding="utf-8")
        trending_html = (FIXTURES / "github_trending.html").read_text(encoding="utf-8")
        stale_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Stale</title>
        <item><title>Ancient Post</title><link>https://stale.test/1</link>
        <pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item>
        </channel></rss>"""

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "rss.test/fresh" in u:
                return httpx.Response(200, text=rss_xml)
            if "rss.test/stale" in u:
                return httpx.Response(200, text=stale_rss)
            if "example.com/blog/new-model" in u:
                return httpx.Response(200, text="<html><body><article>Full article body.</article></body></html>")
            if "huggingface.co/api/daily_papers" in u:
                return httpx.Response(200, text=hf_json)
            if "github.com/trending" in u:
                return httpx.Response(200, text=trending_html)
            if "api.github.com/repos/deepseek-ai/DeepSeek-V4/readme" in u:
                return httpx.Response(
                    200,
                    text=(
                        "# DeepSeek V4\n\n"
                        "Full README content with multi-token prediction architecture, "
                        "FP8 training recipes, long-context evaluation benchmarks, and deployment usage."
                    ),
                )
            if "api.github.com/repos/deepseek-ai/DeepSeek-V4" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-26T01:00:00Z"})
            return httpx.Response(404)

        def fake_extractor(_html: str) -> str:
            return "A" * 260

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            out_dir = Path(tmp) / "out"
            cfg_dir.mkdir()

            settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
            sources = {
                "sources": [
                    {
                        "id": "fresh_rss",
                        "name": "Fresh RSS",
                        "batch": 1,
                        "tier": "T1",
                        "section": "ai",
                        "adapter": "rss",
                        "url": "https://rss.test/fresh",
                        "enabled": False,
                        "max_candidates": 5,
                        "expected_max_stale_days": 7,
                    },
                    {
                        "id": "stale_rss",
                        "name": "Stale RSS",
                        "batch": 1,
                        "tier": "T2",
                        "section": "tech",
                        "adapter": "rss",
                        "url": "https://rss.test/stale",
                        "enabled": False,
                        "max_candidates": 5,
                        "expected_max_stale_days": 7,
                    },
                    {
                        "id": "hf_daily_papers",
                        "name": "HF Daily Papers",
                        "batch": 1,
                        "tier": "T3",
                        "section": "ai",
                        "adapter": "hf_daily_papers",
                        "url": "https://huggingface.co/api/daily_papers",
                        "enabled": False,
                        "max_candidates": 8,
                        "expected_max_stale_days": 4,
                    },
                    {
                        "id": "github_trending",
                        "name": "GitHub Trending",
                        "batch": 1,
                        "tier": "T3",
                        "section": "github",
                        "adapter": "github_trending",
                        "url": "https://github.com/trending",
                        "enabled": False,
                        "max_candidates": 10,
                        "expected_max_stale_days": 2,
                    },
                ]
            }
            (cfg_dir / "sources.yaml").write_text(yaml.safe_dump(sources), encoding="utf-8")

            code, results = run_collect_probe(
                target_date="2026-12-26",
                config_dir=cfg_dir,
                out_dir=out_dir,
                batch=1,
                probe_enrich=1,
                now=FIXED_NOW,
                transport=httpx.MockTransport(handler),
                extractor_fn=fake_extractor,
                sleep_fn=_no_sleep,
            )

            self.assertEqual(code, 0)
            self.assertEqual(len(results), 4)
            by_id = {r.source_id: r for r in results}
            self.assertTrue(by_id["fresh_rss"].ok and not by_id["fresh_rss"].stale)
            self.assertTrue(by_id["stale_rss"].ok and by_id["stale_rss"].stale)
            self.assertEqual(by_id["fresh_rss"].enrich_samples[0]["method"], "trafilatura")
            self.assertTrue(by_id["fresh_rss"].enrich_samples[0]["ok"])
            self.assertEqual(by_id["hf_daily_papers"].enrich_samples[0]["method"], "api_abstract")
            self.assertEqual(by_id["github_trending"].enrich_samples[0]["method"], "github_readme_api")
            self.assertTrue(by_id["github_trending"].enrich_samples[0]["ok"])

            # 产物文件齐全，且不创建正式 events/ 与 state/
            self.assertTrue((out_dir / "validation-2026-12-26.json").is_file())
            self.assertTrue((out_dir / "validation-2026-12-26.md").is_file())
            self.assertTrue((out_dir / "candidates-2026-12-26.json").is_file())
            self.assertTrue((out_dir / "events-collect-2026-12-26.jsonl").is_file())
            self.assertFalse((Path(tmp) / "events").exists())
            self.assertFalse((Path(tmp) / "state").exists())

            md_text = (out_dir / "validation-2026-12-26.md").read_text(encoding="utf-8")
            self.assertIn("正文 / README 抽取抽样", md_text)
            self.assertIn("`stale_rss`", md_text)

            # 验证调试事件流符合强类型 SourceChecked 契约
            event_lines = (out_dir / "events-collect-2026-12-26.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(event_lines), 4)
            for line in event_lines:
                obj = json.loads(line)
                self.assertEqual(obj["type"], SourceChecked.event_type)

            # 确认把该文件放入标准分片目录后可被 iter_events 零损坏读取
            replay_dir = Path(tmp) / "replay_events" / "2026-12"
            replay_dir.mkdir(parents=True)
            (replay_dir / "2026-12-26.jsonl").write_text("\n".join(event_lines) + "\n", encoding="utf-8")
            recs, corrupted = iter_events(Path(tmp) / "replay_events")
            self.assertEqual(corrupted, 0)
            self.assertEqual(len(recs), 4)
            self.assertTrue(all(isinstance(r.event, SourceChecked) for r in recs))

    def test_probe_a_bad_samples_js_disabled_and_tell_hn_story_text(self) -> None:
        # 坏样本 1：293 字左右的 JavaScript is disabled 假成功页必须判 DEGRADED
        js_html = (FIXTURES / "enrich_js_disabled.html").read_text(encoding="utf-8")
        extracted_js = (
            "JavaScript is disabled. JavaScript is disabled in your browser. "
            "Please enable JavaScript and cookies to continue reading this article "
            "and verify that you are not an automated robot accessing our servers "
            "from a cloud network. If you believe this is an error, refresh the page."
        )
        self.assertGreater(len(extracted_js), 200)
        self.assertIsNotNone(detect_low_quality_extract(extracted_js))

        # 防误杀：超过 800 字的正经技术文章即使提到 "JavaScript is disabled" 也不误判
        long_article = (
            "Deep dive into progressive enhancement when JavaScript is disabled in browsers. "
            + ("Technical benchmark and architecture details. " * 25)
        )
        self.assertGreater(len(long_article), 800)
        self.assertIsNone(detect_low_quality_extract(long_article))

        def js_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=js_html)

        cand_js = Candidate(
            id="hacker_news#1",
            source_id="hacker_news",
            source_name="Hacker News",
            tier="T3",
            section_hint="mixed",
            title="Blocked External Article",
            url="https://blocked.test/article",
            canonical_url="https://blocked.test/article",
            published_at="2026-12-26T10:00:00+08:00",
        )
        with create_http_client(transport=httpx.MockTransport(js_handler)) as client:
            probe_res = probe_enrich_candidate(
                client,
                cand_js,
                include_full_text=True,
                extractor_fn=lambda _h: extracted_js,
                sleep_fn=_no_sleep,
            )
            self.assertFalse(probe_res["ok"])
            self.assertIn("anti_bot_or_js_required", str(probe_res["error"]))
            self.assertNotIn("full_text", probe_res)

        # 坏样本 2：Tell HN 站内帖优先复用 Algolia story_text，零额外网页抓取、不混入 HN 导航栏噪音
        tell_hn_json = (FIXTURES / "hn_tell_hn.json").read_text(encoding="utf-8")
        requested_urls: list[str] = []

        def hn_handler(request: httpx.Request) -> httpx.Response:
            requested_urls.append(str(request.url))
            return httpx.Response(200, text=tell_hn_json)

        hn_source = {
            "id": "hacker_news",
            "name": "Hacker News",
            "tier": "T3",
            "section": "mixed",
            "adapter": "hn_algolia",
            "url": "https://hn.algolia.com/api/v1/search",
            "max_candidates": 10,
        }
        with create_http_client(transport=httpx.MockTransport(hn_handler)) as client:
            hn_res = fetch_hn_algolia(client, hn_source, now=FIXED_NOW, sleep_fn=_no_sleep)
            self.assertEqual(len(hn_res.candidates), 1)
            tell_cand = hn_res.candidates[0]
            self.assertEqual(tell_cand.canonical_url, "https://news.ycombinator.com/item?id=420099")
            self.assertIsNotNone(tell_cand.full_text)
            assert tell_cand.full_text is not None
            self.assertIn("38 tokens/sec", tell_cand.full_text)

            before_calls = len(requested_urls)
            enrich_res = probe_enrich_candidate(
                client,
                tell_cand,
                include_full_text=True,
                sleep_fn=_no_sleep,
            )
            self.assertEqual(len(requested_urls), before_calls)  # 0 次额外 HTTP 请求
            self.assertEqual(enrich_res["method"], "api_story_text")
            self.assertTrue(enrich_res["ok"])
            self.assertIn("38 tokens/sec", enrich_res["full_text"])


if __name__ == "__main__":
    unittest.main()
