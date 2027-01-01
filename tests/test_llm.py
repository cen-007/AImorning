"""探针 B（DeepSeek 结构化打分与写作对比）全离线单测（FakeLLMClient + 坏样本回归）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import LLMConfig, LLMProviderConfig
from aimorning.llm import (
    LLMCallResult,
    extract_json_object,
    parse_score_response,
    parse_write_response,
    resolve_llm_api_key,
    resolve_llm_base_url,
    resolve_llm_model,
)
from aimorning.models import Candidate
from aimorning.probe_llm import run_llm_probe


class FakeLLMClient:
    """按顺序返回预设 JSON 响应的离线替身，并记录收到的每次调用参数。"""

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
        self.calls.append(
            {
                "model": model,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        if not self._responses:
            raise RuntimeError("FakeLLMClient ran out of preset responses")
        return self._responses.pop(0)


def _sample_candidates() -> list[Candidate]:
    return [
        Candidate(
            id="openai_news#1",
            source_id="openai_news",
            source_name="OpenAI News",
            tier="T1",
            section_hint="ai",
            title="Introducing Reasoning Model R2",
            url="https://openai.com/news/r2",
            canonical_url="https://openai.com/news/r2",
            published_at="2026-12-26T08:00:00+08:00",
            description="Official launch of R2 reasoning model.",
        ),
        Candidate(
            id="ars_technica#1",
            source_id="ars_technica",
            source_name="Ars Technica",
            tier="T2",
            section_hint="mixed",
            title="New Solid-State Battery Reaches 500 Wh/kg",
            url="https://arstechnica.com/science/battery",
            canonical_url="https://arstechnica.com/science/battery",
            published_at="2026-12-26T07:30:00+08:00",
            description="Peer-reviewed breakthrough in energy density.",
        ),
        Candidate(
            id="github_trending#1",
            source_id="github_trending",
            source_name="GitHub Trending",
            tier="T3",
            section_hint="github",
            title="acme/nano-vllm",
            url="https://github.com/acme/nano-vllm",
            canonical_url="https://github.com/acme/nano-vllm",
            published_at="2026-12-26T09:00:00+08:00",
            description="Lightweight local inference server.",
        ),
    ]


class TestLLMProbe(unittest.TestCase):
    def test_resolve_api_key_base_url_and_model_precedence(self) -> None:
        # 1. API Key: LLM_API_KEY > DEEPSEEK_API_KEY > None
        self.assertEqual(
            resolve_llm_api_key({"LLM_API_KEY": "k-generic", "DEEPSEEK_API_KEY": "k-ds"}),
            "k-generic",
        )
        self.assertEqual(
            resolve_llm_api_key({"LLM_API_KEY": "  ", "DEEPSEEK_API_KEY": "k-ds"}),
            "k-ds",
        )
        self.assertIsNone(resolve_llm_api_key({}))

        # 2. base_url: CLI override > LLM_BASE_URL > settings.yaml > default
        cfg = LLMConfig(
            providers=[
                LLMProviderConfig(
                    name="opencode_go",
                    base_url="https://opencode.ai/zen/go/v1",
                    model="deepseek-v4.1-flash",
                )
            ]
        )
        self.assertEqual(
            resolve_llm_base_url(
                cfg,
                override="https://override.test/v1",
                env={"LLM_BASE_URL": "https://env.test/v1"},
            ),
            "https://override.test/v1",
        )
        self.assertEqual(
            resolve_llm_base_url(cfg, env={"LLM_BASE_URL": "https://env.test/v1"}),
            "https://env.test/v1",
        )
        self.assertEqual(resolve_llm_base_url(cfg, env={}), "https://opencode.ai/zen/go/v1")

        # 3. model: CLI override > LLM_MODEL > settings.yaml > default
        self.assertEqual(
            resolve_llm_model(cfg, override="m-cli", env={"LLM_MODEL": "m-env"}),
            "m-cli",
        )
        self.assertEqual(resolve_llm_model(cfg, env={"LLM_MODEL": "m-env"}), "m-env")
        self.assertEqual(resolve_llm_model(cfg, env={}), "deepseek-v4.1-flash")

    def test_extract_json_fenced_and_truncated_bad_sample(self) -> None:
        fenced = '```json\n{"items": [{"id": "a#1"}]}\n```'
        self.assertEqual(extract_json_object(fenced), {"items": [{"id": "a#1"}]})

        truncated = (FIXTURES / "llm_truncated_score.txt").read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            extract_json_object(truncated)

    def test_parse_score_response_clamps_and_enforces_sections(self) -> None:
        cands = _sample_candidates()
        raw = {
            "items": [
                {
                    "id": "openai_news#1",
                    "importance": 7,  # 超上界应 clamp 到 5
                    "first_handedness": 5,
                    "novelty": 4,
                    "relevance": 5,
                    "section": "github",  # 非 github 源禁止归入 github
                    "event_cluster": "r2-launch",
                    "keep_with_reason": "一手发布",
                },
                {
                    "id": "github_trending#1",
                    "importance": 4,
                    "first_handedness": 4,
                    "novelty": 4,
                    "relevance": 4,
                    "section": "ai",  # github 源必须强制回 github
                    "event_cluster": "nano-vllm",
                    "keep_with_reason": "开源推理",
                },
                {"id": "hallucinated#99", "importance": 5, "section": "ai"},
            ]
        }
        scored, stats = parse_score_response(raw, cands)
        self.assertEqual(len(scored), 2)
        by_id = {s.candidate.id: s for s in scored}
        self.assertEqual(by_id["openai_news#1"].importance, 5.0)
        self.assertEqual(by_id["openai_news#1"].section, "ai")
        self.assertEqual(by_id["github_trending#1"].section, "github")
        self.assertEqual(stats["missing_ids"], ["ars_technica#1"])
        self.assertEqual(stats["unknown_ids"], ["hallucinated#99"])

    def test_parse_write_response_guardrails(self) -> None:
        raw = {
            "brief": [{"id": "openai_news#1", "text": "OpenAI 发布新一代推理模型 R2。"}],
            "items": [
                {
                    "id": "openai_news#1",
                    "title_zh": "OpenAI 发布 R2 推理模型",
                    "summary": "OpenAI 正式发布 R2 推理模型，公开了核心基准数据与 API 接入方案，面向开发者开放按量计费调用并支持长上下文工具协作。",
                    "why": "头部模型迭代，直接影响推理成本与 Agent 编排上限。",
                },
                {
                    "id": "ars_technica#1",
                    "title_zh": "过短摘要测试",
                    "summary": "太短了。",
                    "why": "测试越界统计。",
                },
            ],
            "trend": None,
        }
        res, stats = parse_write_response(raw, ["openai_news#1", "ars_technica#1"])
        self.assertEqual(len(res["items"]), 2)
        self.assertEqual(stats["recall_ratio"], 1.0)
        self.assertEqual(len(stats["guardrail_violations"]), 1)
        self.assertIn("ars_technica#1:summary=", stats["guardrail_violations"][0])

    def test_run_llm_probe_end_to_end_bucketed_score_single_write_and_isolation(self) -> None:
        cands = _sample_candidates()

        ai_score = json.dumps(
            {
                "items": [
                    {
                        "id": "openai_news#1",
                        "importance": 5,
                        "first_handedness": 5,
                        "novelty": 4,
                        "relevance": 5,
                        "section": "ai",
                        "event_cluster": "openai-r2",
                        "keep_with_reason": "官方发布 R2 模型",
                    }
                ]
            },
            ensure_ascii=False,
        )
        gh_score = json.dumps(
            {
                "items": [
                    {
                        "id": "github_trending#1",
                        "importance": 4,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 5,
                        "section": "github",
                        "event_cluster": "nano-vllm",
                        "keep_with_reason": "轻量本地推理引擎",
                    }
                ]
            },
            ensure_ascii=False,
        )
        mixed_score = json.dumps(
            {
                "items": [
                    {
                        "id": "ars_technica#1",
                        "importance": 4,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 4,
                        "section": "tech",
                        "profile_id": "tech-deep",
                        "event_cluster": "solid-state-battery",
                        "keep_with_reason": "电池能量密度突破",
                    }
                ]
            },
            ensure_ascii=False,
        )

        def _make_write_json(ids: list[str]) -> str:
            return json.dumps(
                {
                    "brief": [{"id": ids[0], "text": f"{ids[0]} 今日重点更新。"}],
                    "items": [
                        {
                            "id": cid,
                            "title_zh": f"中文标题 {cid}",
                            "summary": f"这是针对 {cid} 的严谨中文摘要内容，严格基于输入正文事实陈述关键技术变化、性能表现与实际工程适用范围，不添加任何未提及参数。",
                            "why": f"{cid} 对开发者选型与工程实践具有直接参考价值。",
                        }
                        for cid in ids
                    ],
                    "trend": None,
                },
                ensure_ascii=False,
            )

        fake_llm = FakeLLMClient(
            [
                # 1. Pass 0 分桶打分: ai-news -> github-repo -> mixed
                LLMCallResult(ai_score, "deepseek-flash", "stop", 300, 100, 400),
                LLMCallResult(gh_score, "deepseek-flash", "stop", 300, 100, 400),
                LLMCallResult(mixed_score, "deepseek-flash", "stop", 300, 100, 400),
                # 2. Pass 1 single write (all 3)
                LLMCallResult(
                    _make_write_json(["openai_news#1", "ars_technica#1", "github_trending#1"]),
                    "deepseek-flash",
                    "stop",
                    1800,
                    520,
                    2100,
                ),
            ]
        )

        def http_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "api.github.com/repos/acme/nano-vllm/readme" in u:
                return httpx.Response(
                    200,
                    text=(
                        "# nano-vllm\n\n"
                        "A fast local inference server with paged attention, continuous batching, "
                        "prefix caching, and OpenAI-compatible streaming endpoints for consumer GPUs."
                    ),
                )
            if "api.github.com/repos/acme/nano-vllm" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-26T01:00:00Z"})
            return httpx.Response(200, text="<html><body><article>Full article text.</article></body></html>")

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            out_dir = Path(tmp) / "out"
            cfg_dir.mkdir()
            out_dir.mkdir()

            settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
            (out_dir / "candidates-2026-12-26.json").write_text(
                json.dumps({"date": "2026-12-26", "count": len(cands), "candidates": [asdict(c) for c in cands]}),
                encoding="utf-8",
            )

            code, report = run_llm_probe(
                target_date="2026-12-26",
                config_dir=cfg_dir,
                out_dir=out_dir,
                write_top_n=3,
                llm_client=fake_llm,
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full article body text. " * 10,
                sleep_fn=lambda _s: None,
            )

            self.assertEqual(code, 0)
            self.assertTrue(report["score"]["ok"])
            self.assertEqual(len(report["write_runs"]), 1)
            self.assertEqual(report["write_runs"][0]["mode"], "single")
            self.assertTrue(report["write_runs"][0]["ok"])

            # 确认 Pass 1 写作确实拿到了完整正文（full_text），而非退化摘要
            single_write_prompt = fake_llm.calls[3]["user_prompt"]
            self.assertIn("Verified full article body text.", single_write_prompt)
            self.assertIn("paged attention", single_write_prompt)

            self.assertTrue((out_dir / "probe-llm-2026-12-26.json").is_file())
            self.assertTrue((out_dir / "probe-llm-2026-12-26.md").is_file())
            self.assertFalse((Path(tmp) / "events").exists())
            self.assertFalse((Path(tmp) / "state").exists())

            md = (out_dir / "probe-llm-2026-12-26.md").read_text(encoding="utf-8")
            self.assertIn("Pass 1 全量单次写作实测", md)
            self.assertIn("中文样刊片段预览", md)


if __name__ == "__main__":
    unittest.main()
