"""M2 端到端 --dry-run 样刊闭环与 Live generate/render 全离线单测。"""

from __future__ import annotations

import json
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
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import AppConfig, load_app_config
from aimorning.enrich import enrich_selected_items
from aimorning.event_store import iter_events
from aimorning.filter import prefilter_and_dedupe
from aimorning.llm import LLMCallResult
from aimorning.models import Candidate, IssueGenerated, ItemPublished, ScoredItem, SourceChecked
from aimorning.normalize import get_shanghai_tz
from aimorning.pipeline import PipelineConfig, archive_paths_for_date, dry_run_event_file, run_daily_pipeline
from aimorning.rank import score_candidates, select_items
from aimorning.summarize import summarize_report

FIXED_NOW = datetime(2026, 12, 26, 10, 0, 0, tzinfo=get_shanghai_tz())


class _FakeLLM:
    def __init__(self, responses: list[LLMCallResult]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> LLMCallResult:
        self.calls.append({"model": model, "user_prompt": user_prompt, "max_tokens": max_tokens})
        if not self._responses:
            raise RuntimeError("FakeLLM out of responses")
        return self._responses.pop(0)


def _load_default_settings() -> AppConfig:
    return load_app_config(ROOT / "config" / "settings.yaml")


class TestM2Pipeline(unittest.TestCase):
    def test_prefilter_window_seen_and_union_find_dedupe(self) -> None:
        settings = _load_default_settings()
        cands = [
            # T1 24h 内（保留，且应胜过同标题 T3）
            Candidate(
                id="openai_news#1",
                source_id="openai_news",
                source_name="OpenAI News",
                tier="T1",
                section_hint="ai",
                title="Introducing Model Alpha 2",
                url="https://openai.com/news/alpha-2",
                canonical_url="https://openai.com/news/alpha-2",
                published_at="2026-12-26T08:00:00+08:00",
            ),
            # T3 同事件高相似标题（应被并查集折叠掉）
            Candidate(
                id="hacker_news#1",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Introducing Model Alpha 2!",
                url="https://news.ycombinator.com/item?id=1",
                canonical_url="https://news.ycombinator.com/item?id=1",
                published_at="2026-12-26T08:30:00+08:00",
                native_score=300.0,
            ),
            # T1 超过 24h（30h 前）不跨窗，应丢弃
            Candidate(
                id="openai_news#2",
                source_id="openai_news",
                source_name="OpenAI News",
                tier="T1",
                section_hint="ai",
                title="Old T1 Post",
                url="https://openai.com/news/old",
                canonical_url="https://openai.com/news/old",
                published_at="2026-12-25T02:00:00+08:00",
            ),
            # T2 在 24–48h 内应标为 is_supplement=True
            Candidate(
                id="ars_technica#1",
                source_id="ars_technica",
                source_name="Ars Technica",
                tier="T2",
                section_hint="tech",
                title="Solid State Battery Breakthrough",
                url="https://arstechnica.com/battery",
                canonical_url="https://arstechnica.com/battery",
                published_at="2026-12-25T02:00:00+08:00",
            ),
            # 命中 seen.json 应过滤
            Candidate(
                id="mit_tech_review#1",
                source_id="mit_tech_review",
                source_name="MIT Tech Review",
                tier="T2",
                section_hint="tech",
                title="Already Sent Yesterday",
                url="https://mit.test/seen",
                canonical_url="https://mit.test/seen",
                published_at="2026-12-26T06:00:00+08:00",
            ),
        ]
        seen = [
            {"key": "https://mit.test/seen", "title": "Already Sent Yesterday", "date": "2026-12-25"},
            {"key": "https://openai.com/news/alpha-2", "title": "Introducing Model Alpha 2", "date": "2026-12-26"},
        ]
        # 传入 exclude_seen_date="2026-12-26"：同日 seen 不误杀今日条目，昨日 seen 仍正常过滤
        out, stats = prefilter_and_dedupe(
            cands,
            now=FIXED_NOW,
            settings=settings,
            seen_entries=seen,
            exclude_seen_date="2026-12-26",
        )
        self.assertEqual([c.id for c in out], ["openai_news#1", "ars_technica#1"])
        self.assertFalse(out[0].is_supplement)
        self.assertTrue(out[1].is_supplement)
        self.assertEqual(stats["dropped_seen"], 1)
        self.assertEqual(stats["merged_dupes"], 1)

    def test_rank_missing_retry_and_weekend_quota_cap(self) -> None:
        settings = _load_default_settings()
        cands = [
            Candidate(
                id=f"src{i}#1",
                source_id=f"src{i}",
                source_name=f"Src {i}",
                tier="T1" if i < 6 else "T3",
                section_hint="github" if i >= 9 else ("ai" if i < 5 else "tech"),
                title=f"Item {i}",
                url=f"https://example.test/{i}",
                canonical_url=f"https://example.test/{i}",
                published_at="2026-12-26T08:00:00+08:00",
            )
            for i in range(13)
        ]

        # 第一次漏掉最后 1 条，触发 1 次补评
        reply1 = json.dumps(
            {
                "items": [
                    {
                        "id": c.id,
                        "importance": 4,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 4,
                        "section": c.section_hint,
                        "event_cluster": f"cluster-{idx}",
                        "keep_with_reason": "ok",
                    }
                    for idx, c in enumerate(cands[:-1])
                ]
            }
        )
        reply2 = json.dumps(
            {
                "items": [
                    {
                        "id": cands[-1].id,
                        "importance": 5,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 5,
                        "section": "github",
                        "event_cluster": "cluster-12",
                        "keep_with_reason": "top repo",
                    }
                ]
            }
        )
        fake_llm = _FakeLLM(
            [
                LLMCallResult(reply1, "deepseek-v4.1-flash", "stop", 500, 300, 800),
                LLMCallResult(reply2, "deepseek-v4.1-flash", "stop", 100, 60, 200),
            ]
        )
        scored, score_stats = score_candidates(fake_llm, cands, model="deepseek-v4.1-flash")
        self.assertEqual(score_stats["calls"], 2)
        self.assertEqual(len(scored), 13)
        self.assertEqual(fake_llm.calls[0]["max_tokens"], 16384)

        # 2026-12-26 是周六，周末总量上限 <= 10
        selected, reserves, meta = select_items(scored, target_date="2026-12-26", settings=settings)
        self.assertTrue(meta["is_weekend"])
        self.assertLessEqual(len(selected), 10)
        self.assertGreaterEqual(len(reserves["github"]), 1)

    def test_enrich_replaces_stale_github_repo_from_reserve(self) -> None:
        settings = _load_default_settings()
        stale_gh = ScoredItem(
            candidate=Candidate(
                id="github_trending#1",
                source_id="github_trending",
                source_name="GitHub Trending",
                tier="T3",
                section_hint="github",
                title="old/zombie-repo",
                url="https://github.com/old/zombie-repo",
                canonical_url="https://github.com/old/zombie-repo",
                published_at="2026-12-26T08:00:00+08:00",
            ),
            importance=4,
            first_handedness=4,
            novelty=4,
            relevance=4,
            section="github",
            event_cluster="zombie",
        )
        fresh_gh = ScoredItem(
            candidate=Candidate(
                id="github_trending#2",
                source_id="github_trending",
                source_name="GitHub Trending",
                tier="T3",
                section_hint="github",
                title="fresh/active-repo",
                url="https://github.com/fresh/active-repo",
                canonical_url="https://github.com/fresh/active-repo",
                published_at="2026-12-26T08:00:00+08:00",
            ),
            importance=4,
            first_handedness=4,
            novelty=4,
            relevance=4,
            section="github",
            event_cluster="active",
        )

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "old/zombie-repo/readme" in u:
                return httpx.Response(200, text="# Zombie\nUnmaintained project.")
            if "old/zombie-repo" in u:
                return httpx.Response(200, json={"pushed_at": "2024-01-01T00:00:00Z"})
            if "fresh/active-repo/readme" in u:
                return httpx.Response(
                    200,
                    text=(
                        "# Active\n\n"
                        "Actively maintained high-performance developer tool with full architecture overview, "
                        "installation instructions, and reproducible throughput benchmarks."
                    ),
                )
            if "fresh/active-repo" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-25T10:00:00Z"})
            return httpx.Response(404)

        enriched, stats = enrich_selected_items(
            [stale_gh],
            now=FIXED_NOW,
            settings=settings,
            github_reserve=[fresh_gh],
            transport=httpx.MockTransport(handler),
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(stats["github_replaced"], 1)
        self.assertEqual(len(enriched), 1)
        self.assertEqual(enriched[0].candidate.title, "fresh/active-repo")
        self.assertIn("Actively maintained", enriched[0].candidate.full_text or "")

    def test_summarize_rewrites_short_item_and_validates_trend(self) -> None:
        settings = _load_default_settings()
        items = [
            ScoredItem(
                candidate=Candidate(
                    id=f"s#{i}",
                    source_id=f"s{i}",
                    source_name=f"Source {i}",
                    tier="T1" if i == 1 else "T3",
                    section_hint="ai",
                    title=f"Title {i}",
                    url=f"https://example.test/{i}",
                    canonical_url=f"https://example.test/{i}",
                    published_at="2026-12-26T07:30:00+08:00",
                    full_text="Verified detailed content for testing.",
                ),
                importance=5,
                first_handedness=5 if i == 1 else 3,
                novelty=4,
                relevance=5,
                section="ai",
                event_cluster=f"c-{i}",
            )
            for i in (1, 2, 3)
        ]

        # Pass 1 中 s#2 摘要过短（<40字），应仅对 s#2 触发 1 次局部重写
        pass1 = json.dumps(
            {
                "brief": [{"id": "s#1", "text": "核心条目一今日发布。"}],
                "items": [
                    {
                        "id": "s#1",
                        "title_zh": "标题一",
                        "summary": "这是一段长度完全合规的严谨中文摘要内容，详细交代了官方模型发布的核心架构变动、公开评测结果与开发者接入方式。",
                        "why": "直接影响推理成本与开源生态选型。",
                    },
                    {
                        "id": "s#2",
                        "title_zh": "标题二",
                        "summary": "太短了。",
                        "why": "需要重写。",
                    },
                    {
                        "id": "s#3",
                        "title_zh": "标题三",
                        "summary": "这是一段长度完全合规的严谨中文摘要内容，介绍了端侧推理量化方案在消费级显卡上的吞吐提升与内存占用下降。",
                        "why": "降低本地部署门槛。",
                    },
                ],
                "trend": {
                    "text": "近期三项开源与官方进展共同指向低成本高效推理与本地化部署，推理栈优化正从头部实验室快速下沉到开发者日常工具链中，显著压缩企业与个人的试错门槛。",
                    "item_ids": ["s#1", "s#2", "s#3"],
                },
            },
            ensure_ascii=False,
        )
        rewrite = json.dumps(
            {
                "brief": [],
                "items": [
                    {
                        "id": "s#2",
                        "title_zh": "标题二（重写）",
                        "summary": "重写后的严谨中文摘要内容，补充了原文中的关键实验数据、工程落地场景以及对比基线的延迟变化，无任何臆造指标。",
                        "why": "补齐事实细节，提供明确工程参考价值。",
                    }
                ],
                "trend": None,
            },
            ensure_ascii=False,
        )
        fake_llm = _FakeLLM(
            [
                LLMCallResult(pass1, "deepseek-v4.1-flash", "stop", 800, 400, 1000),
                LLMCallResult(rewrite, "deepseek-v4.1-flash", "stop", 300, 150, 400),
            ]
        )
        report, meta = summarize_report(
            fake_llm,
            items,
            target_date="2026-12-26",
            settings=settings,
            model="deepseek-v4.1-flash",
        )
        self.assertEqual(meta["calls"], 2)
        self.assertEqual(meta["rewrites"], 1)
        self.assertEqual(report.total_items, 3)
        self.assertIn("重写后的严谨中文摘要", report.ai_items[1].summary)
        self.assertIsNotNone(report.trend_text)
        self.assertEqual(fake_llm.calls[0]["max_tokens"], 16384)

    def test_end_to_end_dry_run_and_live_generate_render(self) -> None:
        rss_xml = (FIXTURES / "rss_sample.xml").read_text(encoding="utf-8")
        hn_json = (FIXTURES / "hn_algolia.json").read_text(encoding="utf-8")
        hf_json = (FIXTURES / "hf_daily_papers.json").read_text(encoding="utf-8")
        gh_html = (FIXTURES / "github_trending.html").read_text(encoding="utf-8")

        def http_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "mock.test/rss" in u:
                return httpx.Response(200, text=rss_xml)
            if "hn.algolia.com" in u:
                return httpx.Response(200, text=hn_json)
            if "huggingface.co/api/daily_papers" in u:
                return httpx.Response(200, text=hf_json)
            if "github.com/trending" in u:
                return httpx.Response(200, text=gh_html)
            if "api.github.com/repos/" in u and u.endswith("/readme"):
                return httpx.Response(
                    200,
                    text=(
                        "# Repo\n\n"
                        "Detailed README with system architecture, quickstart commands, "
                        "configuration reference, and verified production latency benchmarks."
                    ),
                )
            if "api.github.com/repos/" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-26T01:00:00Z"})
            return httpx.Response(200, text="<html><body><article>Full web body.</article></body></html>")

        def _make_fake_llm() -> _FakeLLM:
            ai_score_json = json.dumps(
                {
                    "items": [
                        {
                            "id": "openai_news#1",
                            "importance": 5,
                            "first_handedness": 5,
                            "novelty": 4,
                            "relevance": 5,
                            "section": "ai",
                            "profile_id": "ai-news",
                            "event_cluster": "new-reasoning",
                            "keep_with_reason": "官方发布",
                        },
                        {
                            "id": "hf_daily_papers#1",
                            "importance": 4,
                            "first_handedness": 5,
                            "novelty": 4,
                            "relevance": 4,
                            "section": "ai",
                            "profile_id": "ai-news",
                            "event_cluster": "sparse-1m",
                            "keep_with_reason": "长上下文稀疏注意力论文",
                        },
                        {
                            "id": "hf_daily_papers#2",
                            "importance": 4,
                            "first_handedness": 5,
                            "novelty": 4,
                            "relevance": 4,
                            "section": "ai",
                            "profile_id": "ai-news",
                            "event_cluster": "vlm-distill",
                            "keep_with_reason": "端侧蒸馏",
                        },
                    ]
                },
                ensure_ascii=False,
            )
            gh_score_json = json.dumps(
                {
                    "items": [
                        {
                            "id": "github_trending#1",
                            "importance": 5,
                            "first_handedness": 5,
                            "novelty": 4,
                            "relevance": 5,
                            "section": "github",
                            "profile_id": "github-repo",
                            "event_cluster": "deepseek-v4",
                            "keep_with_reason": "高星开源推理模型",
                        },
                        {
                            "id": "github_trending#2",
                            "importance": 4,
                            "first_handedness": 5,
                            "novelty": 4,
                            "relevance": 4,
                            "section": "github",
                            "profile_id": "github-repo",
                            "event_cluster": "astral-uv",
                            "keep_with_reason": "极速 Python 工具链",
                        },
                    ]
                },
                ensure_ascii=False,
            )
            mixed_score_json = json.dumps(
                {
                    "items": [
                        {
                            "id": "hacker_news#1",
                            "importance": 4,
                            "first_handedness": 4,
                            "novelty": 4,
                            "relevance": 4,
                            "section": "tech",
                            "profile_id": "tech-deep",
                            "event_cluster": "local-c-llm",
                            "keep_with_reason": "纯 C 本地推理",
                        },
                        {
                            "id": "hacker_news#2",
                            "importance": 3,
                            "first_handedness": 3,
                            "novelty": 3,
                            "relevance": 4,
                            "section": "ai",
                            "profile_id": "ai-news",
                            "event_cluster": "vram-24gb",
                            "keep_with_reason": "社区实践",
                        },
                    ]
                },
                ensure_ascii=False,
            )
            write_json = json.dumps(
                {
                    "brief": [
                        {"id": "openai_news#1", "text": "官方发布全新推理模型并公开评测基准。"},
                        {"id": "github_trending#1", "text": "DeepSeek-V4 开源仓库登顶 GitHub 日榜。"},
                    ],
                    "items": [
                        {
                            "id": cid,
                            "title_zh": f"中文精选标题 {cid}",
                            "summary": f"针对 {cid} 的严谨中文摘要，仅陈述原文与 README 中明确出现的事实数据、技术变化与适用范围，避免任何臆造数字。",
                            "why": f"{cid} 具备明确的一手工程参考价值。",
                        }
                        for cid in (
                            "openai_news#1",
                            "hacker_news#1",
                            "hacker_news#2",
                            "hf_daily_papers#1",
                            "hf_daily_papers#2",
                            "github_trending#1",
                            "github_trending#2",
                        )
                    ],
                    "trend": None,
                },
                ensure_ascii=False,
            )
            return _FakeLLM(
                [
                    LLMCallResult(ai_score_json, "deepseek-v4.1-flash", "stop", 400, 200, 500),
                    LLMCallResult(gh_score_json, "deepseek-v4.1-flash", "stop", 300, 150, 400),
                    LLMCallResult(mixed_score_json, "deepseek-v4.1-flash", "stop", 300, 150, 400),
                    LLMCallResult(write_json, "deepseek-v4.1-flash", "stop", 2200, 800, 2100),
                ]
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            cfg_dir.mkdir()
            settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")
            sources = {
                "sources": [
                    {
                        "id": "openai_news",
                        "name": "OpenAI News",
                        "batch": 1,
                        "tier": "T1",
                        "section": "ai",
                        "adapter": "rss",
                        "url": "https://mock.test/rss",
                        "enabled": True,
                        "max_candidates": 5,
                        "expected_max_stale_days": 14,
                    },
                    {
                        "id": "hacker_news",
                        "name": "Hacker News",
                        "batch": 1,
                        "tier": "T3",
                        "section": "mixed",
                        "adapter": "hn_algolia",
                        "url": "https://hn.algolia.com/api/v1/search",
                        "enabled": True,
                        "max_candidates": 10,
                        "expected_max_stale_days": 2,
                    },
                    {
                        "id": "hf_daily_papers",
                        "name": "HF Daily Papers",
                        "batch": 1,
                        "tier": "T3",
                        "section": "ai",
                        "adapter": "hf_daily_papers",
                        "url": "https://huggingface.co/api/daily_papers",
                        "enabled": True,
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
                        "enabled": True,
                        "max_candidates": 10,
                        "expected_max_stale_days": 2,
                    },
                ]
            }
            (cfg_dir / "sources.yaml").write_text(yaml.safe_dump(sources), encoding="utf-8")

            # 1. Dry-run 端到端验证：产物全落 out/，绝不污染 events/state/archive/site
            dry_cfg = PipelineConfig(
                date="2026-12-26",
                stage="full",
                dry_run=True,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            dry_code = run_daily_pipeline(
                dry_cfg,
                llm_client=_make_fake_llm(),
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full web article content. " * 10,
                now=FIXED_NOW,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(dry_code, 0)
            self.assertTrue((root / "out" / "2026-12-26.md").is_file())
            self.assertTrue((root / "out" / "2026-12-26.html").is_file())
            self.assertTrue((root / "out" / "run-2026-12-26.json").is_file())
            evt_file = dry_run_event_file(root / "out", "2026-12-26")
            self.assertTrue(evt_file.is_file())

            # 零污染断言
            self.assertFalse((root / "events").exists())
            self.assertFalse((root / "state").exists())
            self.assertFalse((root / "archive").exists())
            self.assertFalse((root / "site").exists())

            html_bytes = (root / "out" / "2026-12-26.html").read_bytes()
            self.assertLess(len(html_bytes), 102400)
            self.assertIn("AImorning · 2026-12-26", html_bytes.decode("utf-8"))

            # 验证 dry-run 调试事件流可零损坏重放
            replay_root = root / "replay_check" / "2026-12"
            replay_root.mkdir(parents=True)
            (replay_root / "2026-12-26.jsonl").write_text(evt_file.read_text(encoding="utf-8"), encoding="utf-8")
            recs, corrupted = iter_events(root / "replay_check")
            self.assertEqual(corrupted, 0)
            self.assertTrue(any(isinstance(r.event, SourceChecked) for r in recs))
            self.assertTrue(any(isinstance(r.event, IssueGenerated) for r in recs))
            self.assertTrue(any(isinstance(r.event, ItemPublished) for r in recs))

            # 2. Live generate -> render 端到端验证：归档 + 事件 + state 投影 + 静态站
            live_gen_cfg = PipelineConfig(
                date="2026-12-26",
                stage="generate",
                dry_run=False,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            live_gen_code = run_daily_pipeline(
                live_gen_cfg,
                llm_client=_make_fake_llm(),
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full web article content. " * 10,
                now=FIXED_NOW,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(live_gen_code, 0)
            live_render_cfg = PipelineConfig(
                date="2026-12-26",
                stage="render",
                dry_run=False,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            self.assertEqual(run_daily_pipeline(live_render_cfg, templates_dir=ROOT / "templates"), 0)
            md_arch, json_arch = archive_paths_for_date(root / "archive", "2026-12-26")
            self.assertTrue(md_arch.is_file())
            self.assertTrue(json_arch.is_file())
            self.assertTrue((root / "state" / "seen.json").is_file())
            self.assertTrue((root / "state" / "health.json").is_file())
            self.assertTrue((root / "site" / "index.html").is_file())
            self.assertTrue((root / "site" / "posts" / "2026-12-26.html").is_file())
            self.assertTrue((root / "site" / "feed.xml").is_file())
            self.assertTrue((root / "site" / "style.css").is_file())

            # 3. 验证 A1：同日 --force 重跑不会被刚写入 state/seen.json 的当日记录误杀
            force_cfg = PipelineConfig(
                date="2026-12-26",
                stage="generate",
                dry_run=False,
                force=True,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            force_llm = _make_fake_llm()
            force_code = run_daily_pipeline(
                force_cfg,
                llm_client=force_llm,
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full web article content. " * 10,
                now=FIXED_NOW,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(force_code, 0)
            self.assertEqual(len(force_llm.calls), 4)

            # 4. 验证 A2：当日已送达且未传 --force 时，Live generate 幂等跳过（0 HTTP / 0 LLM）
            from aimorning.event_store import append_event, rebuild_and_write_projections
            from aimorning.models import DeliveryAttempted

            append_event(
                root / "events",
                run_id="del-test",
                target_date="2026-12-26",
                event=DeliveryAttempted(channel="qq_smtp", ok=True),
            )
            rebuild_and_write_projections(root / "events", root / "state", today="2026-12-26")

            http_hits: list[str] = []

            def counting_handler(request: httpx.Request) -> httpx.Response:
                http_hits.append(str(request.url))
                return http_handler(request)

            skip_llm = _FakeLLM([])  # 若被调用将直接抛错
            skip_cfg = PipelineConfig(
                date="2026-12-26",
                stage="generate",
                dry_run=False,
                force=False,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            skip_code = run_daily_pipeline(
                skip_cfg,
                llm_client=skip_llm,
                http_transport=httpx.MockTransport(counting_handler),
                now=FIXED_NOW,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(skip_code, 0)
            self.assertEqual(http_hits, [])
            self.assertEqual(skip_llm.calls, [])

    def test_deliver_stage_missing_snapshot_fails_in_live_but_skips_in_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live_deliver = PipelineConfig(
                date="2026-12-26",
                stage="deliver",
                dry_run=False,
                archive_dir=root / "archive",
                state_dir=root / "state",
            )
            self.assertNotEqual(run_daily_pipeline(live_deliver), 0)

        dry_deliver = PipelineConfig(date="2026-12-26", stage="deliver", dry_run=True)
        self.assertEqual(run_daily_pipeline(dry_deliver), 0)


if __name__ == "__main__":
    unittest.main()
