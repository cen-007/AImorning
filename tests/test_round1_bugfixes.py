"""Round 1 (B1–B7) 真 Bug 回归单测与选品提质 TDD 套件（零外网依赖）。"""

from __future__ import annotations

import json
import socket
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

from aimorning.adapters import fetch_github_trending, fetch_hf_daily_papers
from aimorning.collect import fetch_single_source
from aimorning.config_schema import AppConfig, load_app_config
from aimorning.deliver import build_pushplus_card_markdown
from aimorning.enrich import enrich_selected_items
from aimorning.event_store import append_event, rebuild_and_write_projections
from aimorning.filter import prefilter_and_dedupe
from aimorning.http import create_http_client, get_with_retry
from aimorning.llm import LLMCallResult
from aimorning.models import (
    Candidate,
    DigestItem,
    DigestReport,
    ScoredItem,
    SourceChecked,
)
from aimorning.normalize import get_shanghai_tz
from aimorning.pipeline import PipelineConfig, run_daily_pipeline
from aimorning.profiles import load_all_profiles
from aimorning.rank import passes_score_threshold, score_candidates, select_items
from aimorning.registries import DEFAULT_EXTRACTOR_REGISTRY, ExtractContext
from aimorning.security import UnsafeURLError


def _no_sleep(_seconds: float) -> None:
    return None


def _load_settings() -> AppConfig:
    return load_app_config(ROOT / "config" / "settings.yaml")


class _ScriptedLLM:
    def __init__(self, responder: Any) -> None:
        self._responder = responder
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
        idx = len(self.calls)
        self.calls.append(
            {
                "model": model,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        return LLMCallResult(
            self._responder(idx, system_prompt, user_prompt),
            model,
            "stop",
            300,
            150,
            200,
        )


class TestRound1BugFixes(unittest.TestCase):
    def test_b1_hf_daily_papers_weekend_multi_day_lookback_and_listed_at_timestamp(self) -> None:
        """B1: 周日能回退 2 天命中周五榜单；周一新榜含数日前 arXiv publishedAt 不误报 stale 也不被时间窗误丢。"""
        settings = _load_settings()
        old_arxiv_json = (FIXTURES / "hf_daily_papers_old_arxiv.json").read_text(encoding="utf-8")
        friday_json = (FIXTURES / "hf_daily_papers.json").read_text(encoding="utf-8")

        queried_dates: list[str] = []

        def sunday_handler(request: httpx.Request) -> httpx.Response:
            d = request.url.params.get("date", "")
            queried_dates.append(d)
            # 周日(12-27)与周六(12-26)均为空，周五(12-25)有榜单
            if d in ("2026-12-27", "2026-12-26"):
                return httpx.Response(200, text="[]")
            if d == "2026-12-25":
                return httpx.Response(200, text=friday_json)
            return httpx.Response(200, text="[]")

        hf_source = {
            "id": "hf_daily_papers",
            "name": "Hugging Face Daily Papers",
            "tier": "T3",
            "weight": 0.85,
            "section": "ai",
            "adapter": "hf_daily_papers",
            "url": "https://huggingface.co/api/daily_papers",
            "enabled": True,
            "max_candidates": 8,
            "expected_max_stale_days": 4,
        }
        sunday_now = datetime(2026, 12, 27, 10, 0, 0, tzinfo=get_shanghai_tz())
        with create_http_client(transport=httpx.MockTransport(sunday_handler)) as client:
            res_sun = fetch_hf_daily_papers(
                client,
                hf_source,
                now=sunday_now,
                target_date="2026-12-27",
                sleep_fn=_no_sleep,
            )
        self.assertEqual(queried_dates, ["2026-12-27", "2026-12-26", "2026-12-25"])
        self.assertEqual(len(res_sun.candidates), 2)
        self.assertIsNotNone(res_sun.fallback_used)

        # 周一(12-28) 新榜：论文 arXiv publishedAt 是 12-22 / 12-23（5-6 天前），但今日才登上 12-28 HF 榜单
        monday_now = datetime(2026, 12, 28, 7, 30, 0, tzinfo=get_shanghai_tz())
        probe_mon = fetch_single_source(
            hf_source,
            settings=settings,
            target_date="2026-12-28",
            now=monday_now,
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=old_arxiv_json)),
            sleep_fn=_no_sleep,
        )
        self.assertTrue(probe_mon.ok)
        self.assertFalse(probe_mon.stale, "刚登上当日 HF 榜单的论文不得因 arXiv 初稿日期误报 stale")
        self.assertEqual(probe_mon.candidates_count, 2)

        kept, stats = prefilter_and_dedupe(
            probe_mon.candidates,
            now=monday_now,
            settings=settings,
        )
        self.assertEqual(len(kept), 2, f"当日上榜 HF 论文不应在时间窗预筛被丢弃: {stats}")
        self.assertTrue(all(not c.is_supplement for c in kept))

    def test_b2_enrich_replaces_404_or_short_github_readme_and_empty_hn_external_shell(self) -> None:
        """B2: GitHub 404/短壳 README 触发替换（保留 pushed_at）；HN 外链失败空壳由 AI 候补池替换，RSS 长摘要允许降级保留。"""
        settings = _load_settings()
        now = datetime(2026, 12, 28, 9, 0, 0, tzinfo=get_shanghai_tz())

        def _gh_scored(idx: int, repo: str) -> ScoredItem:
            return ScoredItem(
                candidate=Candidate(
                    id=f"github_trending#{idx}",
                    source_id="github_trending",
                    source_name="GitHub Trending",
                    tier="T3",
                    section_hint="github",
                    title=repo,
                    url=f"https://github.com/{repo}",
                    canonical_url=f"https://github.com/{repo}",
                    published_at="2026-12-28T08:00:00+08:00",
                    description="Short tagline.",
                ),
                importance=4.0,
                first_handedness=4.0,
                novelty=4.0,
                relevance=4.0,
                section="github",
                event_cluster=f"gh-{idx}",
            )

        gh_404 = _gh_scored(1, "org/no-readme-404")
        gh_short = _gh_scored(2, "org/badge-shell")
        gh_backup_1 = _gh_scored(3, "org/healthy-engine")
        gh_backup_2 = _gh_scored(4, "org/healthy-compiler")

        # AI 板块：1 条 HN 外链(Reddit 403)仅剩点数前缀；1 条官方 RSS 外链超时但自带 >=80 字实质摘要；候补池 1 条健康文章
        hn_dead_shell = ScoredItem(
            candidate=Candidate(
                id="hacker_news#1",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Ask Reddit: Secret GPU Cluster Leak",
                url="https://www.reddit.com/r/LocalLLaMA/comments/xyz",
                canonical_url="https://www.reddit.com/r/LocalLLaMA/comments/xyz",
                published_at="2026-12-28T07:00:00+08:00",
                description="HN points: 1526, comments: 484.",
            ),
            importance=4.5,
            first_handedness=3.0,
            novelty=4.0,
            relevance=4.5,
            section="ai",
            event_cluster="gpu-leak",
        )
        hn_dead_no_reserve = ScoredItem(
            candidate=Candidate(
                id="hacker_news#2",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="X Thread on Kernel Trick",
                url="https://x.com/dev/status/12345",
                canonical_url="https://x.com/dev/status/12345",
                published_at="2026-12-28T07:10:00+08:00",
                description="HN points: 620, comments: 112.",
            ),
            importance=4.2,
            first_handedness=3.0,
            novelty=4.0,
            relevance=4.0,
            section="tech",
            event_cluster="x-kernel-thread",
        )
        rss_rich_summary = ScoredItem(
            candidate=Candidate(
                id="openai_news#1",
                source_id="openai_news",
                source_name="OpenAI News",
                tier="T1",
                section_hint="ai",
                title="System Card Addendum for Frontier Safety",
                url="https://openai.com/news/system-card-addendum",
                canonical_url="https://openai.com/news/system-card-addendum",
                published_at="2026-12-28T06:30:00+08:00",
                description=(
                    "OpenAI published the full frontier safety evaluation results covering automated "
                    "cybersecurity benchmarks, biological risk thresholds, and deployment mitigations across API tiers."
                ),
            ),
            importance=4.5,
            first_handedness=5.0,
            novelty=4.0,
            relevance=4.5,
            section="ai",
            event_cluster="openai-safety-card",
        )
        ai_healthy_backup = ScoredItem(
            candidate=Candidate(
                id="deepmind_blog#1",
                source_id="deepmind_blog",
                source_name="Google DeepMind Blog",
                tier="T1",
                section_hint="ai",
                title="AlphaFold Server Adds Multi-Chain Ligand Docking",
                url="https://deepmind.google/blog/alphafold-ligand",
                canonical_url="https://deepmind.google/blog/alphafold-ligand",
                published_at="2026-12-28T06:00:00+08:00",
                description="Official blog post.",
            ),
            importance=4.0,
            first_handedness=5.0,
            novelty=4.0,
            relevance=4.0,
            section="ai",
            event_cluster="alphafold-ligand",
        )

        healthy_readme = (
            "# Production Inference Engine\n\n"
            "High-throughput Rust & CUDA serving runtime supporting continuous batching, "
            "paged KV cache, speculative decoding, and zero-copy tensor parallelism on consumer GPUs."
        )
        healthy_article_body = (
            "DeepMind introduces multi-chain covalent and non-covalent ligand docking benchmarks "
            "with open evaluation datasets and reproducible accuracy metrics across PoseBusters."
        )

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "api.github.com/repos/org/no-readme-404/readme" in u:
                return httpx.Response(404, json={"message": "Not Found"})
            if "api.github.com/repos/org/no-readme-404" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-28T02:00:00Z"})
            if "api.github.com/repos/org/badge-shell/readme" in u:
                return httpx.Response(200, text="# BadgeShell\nAwesome repo coming soon!")
            if "api.github.com/repos/org/badge-shell" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-28T02:00:00Z"})
            if "api.github.com/repos/org/healthy-" in u and u.endswith("/readme"):
                return httpx.Response(200, text=healthy_readme)
            if "api.github.com/repos/org/healthy-" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-28T02:00:00Z"})
            if "reddit.com" in u or "x.com" in u or "openai.com" in u:
                return httpx.Response(403, text="Forbidden")
            if "deepmind.google" in u:
                return httpx.Response(200, text="<html><body><article>ok</article></body></html>")
            return httpx.Response(404)

        # 验证 404 README 抽取时依然保留 repo meta 里的 pushed_at
        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            res_404 = DEFAULT_EXTRACTOR_REGISTRY.extract(
                client,
                gh_404.candidate,
                ExtractContext(include_full_text=True, sleep_fn=_no_sleep),
            )
            self.assertFalse(res_404.ok)
            self.assertEqual(res_404.pushed_at, "2026-12-28T02:00:00Z")

        enriched, stats = enrich_selected_items(
            [hn_dead_shell, rss_rich_summary, hn_dead_no_reserve, gh_404, gh_short],
            now=now,
            settings=settings,
            reserves={
                "ai": [ai_healthy_backup],
                "tech": [],
                "github": [gh_backup_1, gh_backup_2],
            },
            transport=httpx.MockTransport(handler),
            extractor_fn=lambda _h: healthy_article_body,
            sleep_fn=_no_sleep,
        )

        kept_ids = [item.candidate.id for item in enriched]
        # hn_dead_shell 被 deepmind_blog#1 替换；rss_rich_summary 因自身有充足官方摘要被保留；
        # hn_dead_no_reserve 无证据且 tech 无候补被安全跳过；gh_404 与 gh_short 均被健康候补替换
        self.assertEqual(
            kept_ids,
            ["deepmind_blog#1", "openai_news#1", "github_trending#3", "github_trending#4"],
        )
        self.assertEqual(stats["github_replaced"], 2)

    def test_b3_cross_bucket_event_cluster_merges_divergent_slugs_and_entity_anchors(self) -> None:
        """B3: 分桶打分产出不同 event_cluster slug 时，跨桶确定性归并同事件/同 GitHub 仓/同 arXiv 论文并保留高优源。"""
        settings = _load_settings()
        profiles = load_all_profiles()

        cands = [
            Candidate(
                id="deepmind_blog#1",
                source_id="deepmind_blog",
                source_name="Google DeepMind Blog",
                tier="T1",
                section_hint="ai",
                title="Introducing safeguards against Gemini misuse in cryptanalysis",
                url="https://deepmind.google/blog/gemini-cryptanalysis-safeguards",
                canonical_url="https://deepmind.google/blog/gemini-cryptanalysis-safeguards",
                published_at="2026-12-28T07:00:00+08:00",
                source_weight=1.0,
            ),
            Candidate(
                id="hacker_news#1",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Google DeepMind bans Gemini users from automated cryptanalysis",
                url="https://arstechnica.com/ai/deepmind-bans-gemini-crypto",
                canonical_url="https://arstechnica.com/ai/deepmind-bans-gemini-crypto",
                published_at="2026-12-28T08:00:00+08:00",
                source_weight=0.85,
            ),
            Candidate(
                id="github_trending#1",
                source_id="github_trending",
                source_name="GitHub Trending",
                tier="T3",
                section_hint="github",
                title="deepseek-ai/DeepSeek-V4",
                url="https://github.com/deepseek-ai/DeepSeek-V4",
                canonical_url="https://github.com/deepseek-ai/DeepSeek-V4",
                published_at="2026-12-28T08:00:00+08:00",
                source_weight=0.9,
            ),
            Candidate(
                id="hacker_news#2",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Show HN: Official repository for DeepSeek V4 inference weights",
                url="https://github.com/deepseek-ai/DeepSeek-V4",
                canonical_url="https://github.com/deepseek-ai/DeepSeek-V4",
                published_at="2026-12-28T08:30:00+08:00",
                source_weight=0.85,
            ),
            Candidate(
                id="hf_daily_papers#1",
                source_id="hf_daily_papers",
                source_name="HF Daily Papers",
                tier="T3",
                section_hint="ai",
                title="Sparse Attention at 1M Context",
                url="https://huggingface.co/papers/2612.01234",
                canonical_url="https://huggingface.co/papers/2612.01234",
                published_at="2026-12-28T07:30:00+08:00",
                source_weight=0.85,
            ),
            Candidate(
                id="hacker_news#3",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Paper discussion on long-context scaling",
                url="https://arxiv.org/abs/2612.01234v1",
                canonical_url="https://arxiv.org/abs/2612.01234v1",
                published_at="2026-12-28T08:40:00+08:00",
                source_weight=0.85,
            ),
        ]

        slug_by_id = {
            "deepmind_blog#1": ("gemini-cryptanalysis-safeguards", "ai", "ai-news"),
            "hacker_news#1": ("deepmind-bans-gemini-cryptanalysis", "ai", "ai-news"),
            "github_trending#1": ("gh-deepseek-v4", "github", "github-repo"),
            "hacker_news#2": ("hn-open-weights-repo", "ai", "ai-news"),
            "hf_daily_papers#1": ("sparse-attn-1m", "ai", "ai-news"),
            "hacker_news#3": ("arxiv-scaling-discussion", "ai", "ai-news"),
        }

        def responder(_idx: int, _sys: str, user_prompt: str) -> str:
            payload = json.loads(user_prompt.split("\n\n", 1)[1])
            items = []
            for row in payload["candidates"]:
                cid = row["id"]
                slug, sec, pid = slug_by_id[cid]
                items.append(
                    {
                        "id": cid,
                        "importance": 4.5,
                        "first_handedness": 4.5,
                        "novelty": 4.5,
                        "relevance": 4.5,
                        "section": sec,
                        "profile_id": pid,
                        "event_cluster": slug,
                        "keep_with_reason": "ok",
                    }
                )
            return json.dumps({"items": items})

        llm = _ScriptedLLM(responder)
        scored, score_stats = score_candidates(
            llm,
            cands,
            model="deepseek-v4.1-flash",
            settings=settings,
            profiles=profiles,
            source_profiles={
                "deepmind_blog": "ai-news",
                "hf_daily_papers": "ai-news",
                "github_trending": "github-repo",
            },
        )
        selected, _, _ = select_items(scored, target_date="2026-12-28", settings=settings)
        selected_ids = [s.candidate.id for s in selected]

        self.assertEqual(len(selected_ids), 3, f"3 组跨桶同事件必须归并为 3 条唯一入选: {selected_ids}")
        self.assertIn("deepmind_blog#1", selected_ids)
        self.assertNotIn("hacker_news#1", selected_ids)
        self.assertIn("github_trending#1", selected_ids)
        self.assertNotIn("hacker_news#2", selected_ids)
        self.assertGreaterEqual(score_stats["multi_source_clusters"], 3)

    def test_b4_github_interleave_source_weight_and_per_source_cap_with_water_filling(self) -> None:
        """B4: 日/周榜交替防截断；source_weight 只调过线排序不冤杀阈值；非 GitHub 单源 3/2 上限 + 不足 min 保底回填。"""
        settings = _load_settings()
        now = datetime(2026, 12, 30, 8, 0, 0, tzinfo=get_shanghai_tz())

        # 1) GitHub Trending 日榜 10 条全部在昨日 seen 中时，周榜交替编排能保留高星项目不断粮
        daily_repos = [
            "alpha-ai/tensor-core",
            "beta-sys/zero-copy-bus",
            "gamma-ml/quant-engine",
            "delta-dev/wasm-sandbox",
            "epsilon-db/columnar-store",
            "zeta-net/quic-proxy",
            "eta-ops/ebpf-profiler",
            "theta-sec/ capability-guard",
            "iota-ui/canvas-grid",
            "kappa-lang/bytecode-vm",
        ]
        daily_repos[7] = "theta-sec/capability-guard"
        weekly_repos = [
            "astral-sh/uv-workspace",
            "vllm-project/paged-kernel",
            "pydantic/strict-agents",
            "huggingface/micro-smol",
            "zed-industries/gpui-kit",
            "oven-sh/fast-bundler",
            "ggerganov/ggml-vulkan",
            "duckdb/parquet-stream",
            "tokio-rs/async-uring",
            "ruff-labs/type-checker",
        ]

        def _trending_html_from_repos(repos: list[str]) -> str:
            rows = [
                f'<article class="Box-row"><h2><a href="/{repo}">{repo}</a></h2>'
                f'<p>Production library for {repo}</p>'
                f'<span class="float-sm-right">{1200 - idx * 15} stars</span></article>'
                for idx, repo in enumerate(repos)
            ]
            return "<html><body>" + "".join(rows) + "</body></html>"

        daily_html = _trending_html_from_repos(daily_repos)
        weekly_html = _trending_html_from_repos(weekly_repos)

        def gh_handler(request: httpx.Request) -> httpx.Response:
            if request.url.params.get("since") == "weekly":
                return httpx.Response(200, text=weekly_html)
            return httpx.Response(200, text=daily_html)

        gh_src = {
            "id": "github_trending",
            "name": "GitHub Trending",
            "tier": "T3",
            "weight": 0.9,
            "section": "github",
            "adapter": "github_trending",
            "url": "https://github.com/trending",
            "max_candidates": 16,
        }
        with create_http_client(transport=httpx.MockTransport(gh_handler)) as client:
            gh_res = fetch_github_trending(client, gh_src, now=now, sleep_fn=_no_sleep)

        seen_yesterday = [
            {
                "key": f"https://github.com/{repo}",
                "title": repo,
                "date": "2026-12-29",
            }
            for repo in daily_repos
        ]
        gh_kept, _ = prefilter_and_dedupe(
            gh_res.candidates,
            now=now,
            settings=settings,
            seen_entries=seen_yesterday,
            exclude_seen_date="2026-12-30",
        )
        self.assertEqual(len(gh_kept), 8, "日榜 10 条与昨日重合时，16 条交替编排应保留 8 条周榜高星项目")
        self.assertEqual([c.title for c in gh_kept], weekly_repos[:8])
        self.assertAlmostEqual(gh_kept[0].source_weight, 0.9)

        # 2) source_weight 不污染 final_score（3.2 分 * 0.85 = 2.72，仍须通过 min_final_score=3.0）
        low_weight_item = ScoredItem(
            candidate=Candidate(
                id="hacker_news#edge",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="ai",
                title="Edge Threshold Story",
                url="https://example.org/edge",
                canonical_url="https://example.org/edge",
                published_at="2026-12-30T07:00:00+08:00",
                source_weight=0.85,
            ),
            importance=3.2,
            first_handedness=3.2,
            novelty=3.2,
            relevance=3.2,
            section="ai",
            event_cluster="edge-story",
        )
        self.assertAlmostEqual(low_weight_item.final_score or 0.0, 3.2, places=4)
        self.assertTrue(
            passes_score_threshold(low_weight_item, min_final_score=3.0, min_importance=3.0)
        )

        # 同为 4.0 分且同 Tier 时，高 weight 信源（1.0）排序高于低 weight 信源（0.85）
        t2_high_w = ScoredItem(
            candidate=Candidate(
                id="mit_tech_review#1",
                source_id="mit_tech_review",
                source_name="MIT Technology Review",
                tier="T2",
                section_hint="ai",
                title="MIT Deep Tech Analysis",
                url="https://technologyreview.com/a",
                canonical_url="https://technologyreview.com/a",
                published_at="2026-12-30T08:00:00+08:00",
                source_weight=0.95,
            ),
            importance=4.0,
            first_handedness=4.0,
            novelty=4.0,
            relevance=4.0,
            section="ai",
            event_cluster="mit-topic-a",
        )
        t2_low_w = ScoredItem(
            candidate=Candidate(
                id="techcrunch#1",
                source_id="techcrunch",
                source_name="TechCrunch",
                tier="T2",
                section_hint="ai",
                title="TechCrunch Funding Note",
                url="https://techcrunch.com/b",
                canonical_url="https://techcrunch.com/b",
                published_at="2026-12-30T06:00:00+08:00",  # 发布更早，旧逻辑会排在前面
                source_weight=0.80,
            ),
            importance=4.0,
            first_handedness=4.0,
            novelty=4.0,
            relevance=4.0,
            section="ai",
            event_cluster="tc-topic-b",
        )
        sel_w, _, _ = select_items([t2_low_w, t2_high_w], target_date="2026-12-30", settings=settings)
        self.assertEqual([s.candidate.id for s in sel_w], ["mit_tech_review#1", "techcrunch#1"])

        # 3) 单源防霸榜：工作日(12-30 周三) HN 有 8 条 4.9 分，其他 6 个信源各有充足 3.8 分候选 -> HN 最多进 3 条（周末最多 2 条）
        hn_flood = [
            ScoredItem(
                candidate=Candidate(
                    id=f"hacker_news#{i}",
                    source_id="hacker_news",
                    source_name="Hacker News",
                    tier="T3",
                    section_hint="mixed",
                    title=f"HN High Point Item {i}",
                    url=f"https://hn.example.org/{i}",
                    canonical_url=f"https://hn.example.org/{i}",
                    published_at="2026-12-30T07:00:00+08:00",
                    source_weight=0.85,
                ),
                importance=4.9,
                first_handedness=4.9,
                novelty=4.9,
                relevance=4.9,
                section="ai" if i % 2 == 0 else "tech",
                event_cluster=f"hn-unique-{i}",
            )
            for i in range(1, 9)
        ]
        diverse_pool = [
            ScoredItem(
                candidate=Candidate(
                    id=f"src_{sec}_{j}#1",
                    source_id=f"src_{sec}_{j}",
                    source_name=f"Source {sec} {j}",
                    tier="T1",
                    section_hint=sec,  # type: ignore[arg-type]
                    title=f"Official {sec} Release {j}",
                    url=f"https://{sec}-{j}.example.com/post",
                    canonical_url=f"https://{sec}-{j}.example.com/post",
                    published_at="2026-12-30T07:30:00+08:00",
                    source_weight=1.0,
                ),
                importance=3.8,
                first_handedness=4.0,
                novelty=3.8,
                relevance=3.8,
                section=sec,  # type: ignore[arg-type]
                event_cluster=f"official-{sec}-{j}",
            )
            for sec in ("ai", "tech")
            for j in range(1, 7)
        ]

        sel_weekday, _, _ = select_items(
            [*hn_flood, *diverse_pool],
            target_date="2026-12-30",  # 周三
            settings=settings,
        )
        hn_weekday_count = sum(1 for s in sel_weekday if s.candidate.source_id == "hacker_news")
        self.assertLessEqual(hn_weekday_count, 3)

        sel_weekend, _, _ = select_items(
            [*hn_flood, *diverse_pool],
            target_date="2026-12-27",  # 周日
            settings=settings,
        )
        hn_weekend_count = sum(1 for s in sel_weekend if s.candidate.source_id == "hacker_news")
        self.assertLessEqual(hn_weekend_count, 2)

        # 4) 两阶段水填充保底弹性：当 AI 板块其他信源只有 2 条（不足工作日 min=6）时，允许暂缓的 HN 回填至 min=6（不超 6）
        ai_hn_only = [s for s in hn_flood if s.section == "ai"] + [
            ScoredItem(
                candidate=Candidate(
                    id=f"hacker_news#extra_{k}",
                    source_id="hacker_news",
                    source_name="Hacker News",
                    tier="T3",
                    section_hint="ai",
                    title=f"HN Extra AI {k}",
                    url=f"https://hn.example.org/extra-{k}",
                    canonical_url=f"https://hn.example.org/extra-{k}",
                    published_at="2026-12-30T07:00:00+08:00",
                    source_weight=0.85,
                ),
                importance=4.2,
                first_handedness=4.0,
                novelty=4.0,
                relevance=4.2,
                section="ai",
                event_cluster=f"hn-extra-ai-{k}",
            )
            for k in (1, 2)
        ]  # 共 6 条 AI HN
        two_official_ai = [s for s in diverse_pool if s.section == "ai"][:2]
        sel_waterfill, _, _ = select_items(
            [*ai_hn_only, *two_official_ai],
            target_date="2026-12-30",
            settings=settings,
        )
        self.assertEqual(
            len(sel_waterfill),
            6,
            "当其他源不足板块 min=6 时，Two-Pass 水填充应补足至 min=6 且不超过 min",
        )

    def test_b5_realtime_health_projection_reflects_today_and_silences_disabled_sources(self) -> None:
        """B5: 文末健康条合入今日实时投影（昨日 stale 今日恢复即消警、第 3 天失败当天即报、禁用源静默、Enrich 后 shortfall 入告警）。"""
        now = datetime(2026, 12, 28, 10, 0, 0, tzinfo=get_shanghai_tz())
        rss_xml = (FIXTURES / "rss_sample.xml").read_text(encoding="utf-8").replace(
            "26 Dec 2026", "28 Dec 2026"
        )
        hf_json = (FIXTURES / "hf_daily_papers_old_arxiv.json").read_text(encoding="utf-8")
        gh_html = (FIXTURES / "github_trending.html").read_text(encoding="utf-8")

        healthy_readme = (
            "# DeepSeek-V4 Open Inference Architecture\n\n"
            "Complete model card, multi-token prediction benchmarks, FP8 kernel implementation, "
            "and production deployment recipes for distributed GPU clusters."
        )

        def http_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "recovered.test/rss" in u:
                return httpx.Response(200, text=rss_xml)
            if "day3broken.test/rss" in u:
                return httpx.Response(403, text="Forbidden")
            if "huggingface.co/api/daily_papers" in u:
                return httpx.Response(200, text=hf_json)
            if "github.com/trending" in u:
                return httpx.Response(200, text=gh_html)
            if "api.github.com/repos/" in u and u.endswith("/readme"):
                return httpx.Response(200, text=healthy_readme)
            if "api.github.com/repos/" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-28T01:00:00Z"})
            return httpx.Response(200, text="<html><body><article>ok</article></body></html>")

        def llm_responder(_idx: int, _sys: str, user_prompt: str) -> str:
            if '"candidates"' in user_prompt:
                payload = json.loads(user_prompt.split("\n\n", 1)[1])
                return json.dumps(
                    {
                        "items": [
                            {
                                "id": row["id"],
                                "importance": 4.5,
                                "first_handedness": 4.5,
                                "novelty": 4.5,
                                "relevance": 4.5,
                                "section": "github" if row["section_hint"] == "github" else "ai",
                                "event_cluster": f"evt-{row['id']}",
                                "keep_with_reason": "ok",
                            }
                            for row in payload["candidates"]
                        ]
                    }
                )
            payload = json.loads(user_prompt.split("\n\n", 1)[1])
            return json.dumps(
                {
                    "brief": [{"id": payload["items"][0]["id"], "text": "核心进展速览。"}],
                    "items": [
                        {
                            "id": row["id"],
                            "title_zh": f"标题 {row['id']}",
                            "summary": "这是一段严格依据输入正文生成的中文摘要，完整包含关键事实、架构调整以及实际工程评测边界。",
                            "why": "直接参考价值明确。",
                        }
                        for row in payload["items"]
                    ],
                    "trend": None,
                },
                ensure_ascii=False,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            events_dir = root / "events"
            state_dir = root / "state"
            cfg_dir.mkdir()

            settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            settings_raw["runtime"]["shortfall"]["abort_min_total_candidates"] = 3
            settings_raw["runtime"]["shortfall"]["weekday_min_total"] = 12
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")

            sources_raw = {
                "sources": [
                    {
                        "id": "recovered_src",
                        "name": "Recovered Official Blog",
                        "batch": 1,
                        "tier": "T1",
                        "section": "ai",
                        "adapter": "rss",
                        "url": "https://recovered.test/rss",
                        "enabled": True,
                        "max_candidates": 5,
                        "expected_max_stale_days": 7,
                    },
                    {
                        "id": "day3_broken_src",
                        "name": "Day3 Broken Feed",
                        "batch": 1,
                        "tier": "T2",
                        "section": "tech",
                        "adapter": "rss",
                        "url": "https://day3broken.test/rss",
                        "enabled": True,
                        "max_candidates": 5,
                        "expected_max_stale_days": 5,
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
                        "max_candidates": 16,
                        "expected_max_stale_days": 2,
                    },
                    {
                        "id": "disabled_ghost_src",
                        "name": "Disabled Ghost Source",
                        "batch": 2,
                        "tier": "T2",
                        "section": "tech",
                        "adapter": "rss",
                        "url": "https://disabled.test/rss",
                        "enabled": False,
                        "max_candidates": 5,
                        "expected_max_stale_days": 3,
                    },
                ]
            }
            (cfg_dir / "sources.yaml").write_text(yaml.safe_dump(sources_raw), encoding="utf-8")

            # 写入前两天的历史事件并投影出截止昨天的旧 state/health.json
            append_event(
                events_dir,
                run_id="live-2026-12-27",
                target_date="2026-12-27",
                event=SourceChecked(source_id="recovered_src", ok=True, candidates=0, stale=True),
            )
            for d in ("2026-12-26", "2026-12-27"):
                append_event(
                    events_dir,
                    run_id=f"live-{d}",
                    target_date=d,
                    event=SourceChecked(source_id="day3_broken_src", ok=False, error="403"),
                )
            for d in ("2026-12-25", "2026-12-26", "2026-12-27"):
                append_event(
                    events_dir,
                    run_id=f"live-{d}",
                    target_date=d,
                    event=SourceChecked(source_id="disabled_ghost_src", ok=False, stale=True, error="dead"),
                )
            rebuild_and_write_projections(events_dir, state_dir, today="2026-12-27")

            live_cfg = PipelineConfig(
                date="2026-12-28",  # 周一（工作日）
                stage="generate",
                dry_run=False,
                config_dir=cfg_dir,
                events_dir=events_dir,
                state_dir=state_dir,
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            code = run_daily_pipeline(
                live_cfg,
                llm_client=_ScriptedLLM(llm_responder),
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full web article content with concrete benchmarks. " * 6,
                now=now,
                sleep_fn=_no_sleep,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(code, 0)

            snap = json.loads((root / "archive" / "2026-12" / "2026-12-28.json").read_text(encoding="utf-8"))
            health = snap["health"]
            warnings: list[str] = health["warnings"]

            self.assertEqual(health["status_label"], "降级")
            self.assertFalse(
                any("recovered_src" in w and "停更" in w for w in warnings),
                f"昨日 stale 今日已恢复的信源不应再报停更: {warnings}",
            )
            self.assertTrue(
                any("day3_broken_src" in w and "连续 3 天抓取失败" in w for w in warnings),
                f"第 3 天连续失败应在当期立即告警: {warnings}",
            )
            self.assertFalse(
                any("disabled_ghost_src" in w for w in warnings),
                f"已禁用信源不应产生幽灵告警: {warnings}",
            )
            self.assertTrue(
                any("低于目标下限" in w for w in warnings),
                f"工作日 Enrich 后不足下限应写入 warnings 说明原因: {warnings}",
            )

    def test_b6_pushplus_card_balances_all_three_sections_when_over_10_items(self) -> None:
        """B6: 工作日满额 19 条（8 AI + 6 Tech + 5 GitHub）时，PushPlus Top 10 必须均衡覆盖 GitHub 板块。"""
        def _mk(sec: str, count: int, label: str) -> list[DigestItem]:
            return [
                DigestItem(
                    id=f"{sec}#{i}",
                    section=sec,  # type: ignore[arg-type]
                    title_zh=f"{label}精选 {i}",
                    title_original=f"{label} Item {i}",
                    lang="en",
                    source_name="Demo",
                    source_type="一手",
                    published_at_display="2026-12-30 07:00",
                    summary="严谨摘要。",
                    why=f"{label}价值 {i}",
                    canonical_url=f"https://example.com/{sec}/{i}",
                )
                for i in range(1, count + 1)
            ]

        report = DigestReport(
            date="2026-12-30",
            brief=["速览一", "速览二", "速览三"],
            ai_items=_mk("ai", 8, "AI"),
            tech_items=_mk("tech", 6, "科技"),
            github_items=_mk("github", 5, "开源"),
            page_url="https://cen-007.github.io/AImorning/posts/2026-12-30.html",
            first_hand_ratio=0.68,
        )
        card = build_pushplus_card_markdown(report, max_items=10)
        self.assertIn("核心精选（Top 10）", card)
        self.assertIn("[AI]", card)
        self.assertIn("[科技]", card)
        self.assertIn("[GitHub]", card, "满额工作日补发卡片不得把 GitHub 板块 100% 截断")
        self.assertIn("10. ", card)
        self.assertNotIn("11. ", card)

    def test_b7_ssrf_dns_default_on_in_production_and_cross_day_seen_jaccard_and_cluster(self) -> None:
        """B7: 生产 SafeHTTPClient 默认开启 DNS SSRF 校验；跨日 seen 去重消费 token_jaccard 与 event_cluster。"""
        settings = _load_settings()
        now = datetime(2026, 12, 30, 9, 0, 0, tzinfo=get_shanghai_tz())

        # 1) 生产模式 create_http_client()（不传 MockTransport）默认 resolve_dns=True
        with create_http_client() as prod_client:
            self.assertTrue(
                getattr(prod_client, "resolve_dns", False),
                "生产 HTTP 客户端必须默认开启 resolve_dns=True 防 DNS Rebinding SSRF",
            )

        # 离线测试注入 MockTransport 时默认自动关闭外网 DNS 解析
        with create_http_client(transport=httpx.MockTransport(lambda _r: httpx.Response(200))) as mock_client:
            self.assertFalse(getattr(mock_client, "resolve_dns", True))

        # 当域名经 DNS 解析指向云元数据/内网 IP 时，get_with_retry 与 TrafilaturaExtractor 必须拦截且不发包
        transport_called = False

        def unexpected_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal transport_called
            transport_called = True
            return httpx.Response(200, text="should never reach network")

        def evil_dns(_host: str, _port: object, *_args: object) -> list[object]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]

        with create_http_client(
            transport=httpx.MockTransport(unexpected_handler),
            resolve_dns=True,
            dns_resolver=evil_dns,
        ) as guarded_client:
            with self.assertRaises(UnsafeURLError):
                get_with_retry(guarded_client, "https://rebind.attacker.example/feed.xml", sleep_fn=_no_sleep)
            self.assertFalse(transport_called)

            rebind_cand = Candidate(
                id="hacker_news#9",
                source_id="hacker_news",
                source_name="Hacker News",
                tier="T3",
                section_hint="mixed",
                title="Evil Rebind Link",
                url="https://rebind.attacker.example/post",
                canonical_url="https://rebind.attacker.example/post",
                published_at=now.isoformat(),
            )
            ext_res = DEFAULT_EXTRACTOR_REGISTRY.extract(
                guarded_client,
                rebind_cand,
                ExtractContext(include_full_text=True, sleep_fn=_no_sleep),
            )
            self.assertFalse(ext_res.ok)
            self.assertFalse(transport_called)

        # 公网 URL 302 重定向到 DNS Rebinding 内网域名时同样必须在重定向阶段拦截
        redirect_hits: list[str] = []

        def redirect_to_rebind_handler(req: httpx.Request) -> httpx.Response:
            redirect_hits.append(str(req.url))
            if req.url.host == "public.safe.example":
                return httpx.Response(302, headers={"Location": "https://rebind.attacker.example/metadata"})
            return httpx.Response(200, text="leaked internal metadata")

        def mixed_dns(host: str, _port: object, *_args: object) -> list[object]:
            ip = "93.184.216.34" if host == "public.safe.example" else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]

        with create_http_client(
            transport=httpx.MockTransport(redirect_to_rebind_handler),
            resolve_dns=True,
            dns_resolver=mixed_dns,
        ) as redir_client:
            with self.assertRaises(UnsafeURLError):
                get_with_retry(redir_client, "https://public.safe.example/go", sleep_fn=_no_sleep)
        self.assertEqual(redirect_hits, ["https://public.safe.example/go"])

        # 2) L1 跨日 token_jaccard 去重（词序颠倒使 SequenceMatcher < 0.88，但 token_jaccard == 1.0 >= 0.75）
        seen_entries = [
            {
                "key": "https://openai.com/news/gpt5-bench",
                "title": "OpenAI GPT-5 Reasoning Benchmark Results",
                "event_cluster": "openai-gpt5-benchmark",
                "date": "2026-12-29",
            }
        ]
        reordered_repost = Candidate(
            id="hacker_news#1",
            source_id="hacker_news",
            source_name="Hacker News",
            tier="T3",
            section_hint="mixed",
            title="Benchmark Results for OpenAI GPT-5 Reasoning",
            url="https://blog.example.org/repost-gpt5",
            canonical_url="https://blog.example.org/repost-gpt5",
            published_at="2026-12-30T08:00:00+08:00",
        )
        kept, stats = prefilter_and_dedupe(
            [reordered_repost],
            now=now,
            settings=settings,
            seen_entries=seen_entries,
            exclude_seen_date="2026-12-30",
        )
        self.assertEqual(kept, [], f"跨日同词元重排标题应被 seen token_jaccard 拦截: {stats}")
        self.assertEqual(stats["dropped_seen"], 1)

        # 3) L3 跨日 event_cluster 二次拦截（不同标题/不同 URL 跟进炒冷饭，但打分归入昨日已发布 event_cluster）
        followup_same_cluster = ScoredItem(
            candidate=Candidate(
                id="ars_technica#2",
                source_id="ars_technica",
                source_name="Ars Technica",
                tier="T2",
                section_hint="ai",
                title="Why yesterday's reasoning evaluation matters for developers",
                url="https://arstechnica.com/ai/take-on-eval",
                canonical_url="https://arstechnica.com/ai/take-on-eval",
                published_at="2026-12-30T08:15:00+08:00",
            ),
            importance=4.0,
            first_handedness=4.0,
            novelty=3.5,
            relevance=4.0,
            section="ai",
            event_cluster="openai-gpt5-benchmark",
        )
        fresh_item = ScoredItem(
            candidate=Candidate(
                id="openai_news#2",
                source_id="openai_news",
                source_name="OpenAI News",
                tier="T1",
                section_hint="ai",
                title="New Realtime Audio Codec Open Sourced",
                url="https://openai.com/news/audio-codec",
                canonical_url="https://openai.com/news/audio-codec",
                published_at="2026-12-30T08:30:00+08:00",
            ),
            importance=4.5,
            first_handedness=5.0,
            novelty=4.5,
            relevance=4.5,
            section="ai",
            event_cluster="openai-audio-codec",
        )
        sel_after_seen, _, sel_meta = select_items(
            [followup_same_cluster, fresh_item],
            target_date="2026-12-30",
            settings=settings,
            seen_entries=seen_entries,
            exclude_seen_date="2026-12-30",
        )
        self.assertEqual([s.candidate.id for s in sel_after_seen], ["openai_news#2"])
        self.assertEqual(sel_meta.get("dropped_seen_cluster"), 1)


if __name__ == "__main__":
    unittest.main()
