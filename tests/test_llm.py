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

from aimorning.config_schema import LLMConfig
from aimorning.llm import (
    LLMCallResult,
    OpenAICompatibleLLMClient,
    build_default_headers,
    extract_json_object,
    parse_score_response,
    parse_write_response,
    resolve_llm_api_key,
    resolve_llm_base_url,
    resolve_llm_model,
    run_llm_probe,
)
from aimorning.models import Candidate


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
        cfg = LLMConfig(base_url="https://opencode.ai/zen/go/v1", model="deepseek-v4.1-flash")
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

    def test_opencode_session_header_injection_and_scope(self) -> None:
        # 1. opencode.ai 端点自动注入 x-opencode-session: ses_<unique>，同实例稳定、跨实例不同
        c1 = OpenAICompatibleLLMClient(
            api_key="test-key",
            base_url="https://opencode.ai/zen/go/v1",
        )
        c2 = OpenAICompatibleLLMClient(
            api_key="test-key",
            base_url="https://opencode.ai/zen/go/v1",
        )
        sid1 = c1.default_headers.get("x-opencode-session", "")
        sid2 = c2.default_headers.get("x-opencode-session", "")
        self.assertTrue(sid1.startswith("ses_") and len(sid1) > 10)
        self.assertTrue(sid2.startswith("ses_") and len(sid2) > 10)
        self.assertNotEqual(sid1, sid2)
        # 真实 OpenAI SDK 客户端 default_headers 已注入该稳定会话头
        self.assertEqual(c1._client.default_headers.get("x-opencode-session"), sid1)
        self.assertEqual(c1._client.default_headers.get("x-opencode-session"), sid1)

        # 子域名也支持
        sub_headers = build_default_headers("https://api.opencode.ai/v1")
        self.assertTrue(sub_headers.get("x-opencode-session", "").startswith("ses_"))

        # 2. 非 opencode.ai 端点及仿冒域名绝不注入该头
        for other_url in (
            "https://api.deepseek.com",
            "https://api.openai.com/v1",
            "https://evil-opencode.ai/v1",
            "https://example.com/opencode.ai/v1",
        ):
            self.assertEqual(build_default_headers(other_url), {})
            other_client = OpenAICompatibleLLMClient(api_key="test-key", base_url=other_url)
            self.assertEqual(other_client.default_headers, {})
            self.assertNotIn("x-opencode-session", other_client._client.default_headers)

    def test_openai_client_response_format_fallback_and_sticky_disable(self) -> None:
        from types import SimpleNamespace

        class _BadRequestError(Exception):
            def __init__(self, msg: str, status_code: int = 400) -> None:
                super().__init__(msg)
                self.status_code = status_code

        recorded_kwargs: list[dict[str, Any]] = []

        def _fake_create(**kwargs: Any) -> Any:
            recorded_kwargs.append(kwargs)
            if "response_format" in kwargs:
                raise _BadRequestError("Invalid parameter: response_format json_object is not supported", 400)
            return SimpleNamespace(
                model=kwargs["model"],
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'), finish_reason="stop")],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
            )

        fake_sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_fake_create)))
        client = OpenAICompatibleLLMClient(
            api_key="test-key",
            base_url="https://opencode.ai/zen/go/v1",
            sdk_client=fake_sdk,
        )

        # 第一次调用先带 response_format 失败后自动去掉重试成功
        r1 = client.complete_json(
            model="deepseek-v4.1-flash",
            system_prompt="sys",
            user_prompt="user",
            temperature=0.1,
            max_tokens=128,
        )
        self.assertFalse(r1.used_response_format)
        self.assertEqual(r1.content, '{"ok": true}')
        self.assertEqual(len(recorded_kwargs), 2)
        self.assertIn("response_format", recorded_kwargs[0])
        self.assertNotIn("response_format", recorded_kwargs[1])

        # 第二次调用应记住网关不支持，直接省略 response_format（不再浪费一次 400 请求）
        r2 = client.complete_json(
            model="deepseek-v4.1-flash",
            system_prompt="sys",
            user_prompt="user2",
            temperature=0.1,
            max_tokens=128,
        )
        self.assertFalse(r2.used_response_format)
        self.assertEqual(len(recorded_kwargs), 3)
        self.assertNotIn("response_format", recorded_kwargs[2])

        # 非 response_format 引起的 401 鉴权错误不得吞掉，必须直接抛出
        def _auth_fail(**_kwargs: Any) -> Any:
            raise _BadRequestError("Unauthorized: invalid api key", 401)

        auth_sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_auth_fail)))
        auth_client = OpenAICompatibleLLMClient(api_key="bad", sdk_client=auth_sdk)
        with self.assertRaises(_BadRequestError):
            auth_client.complete_json(
                model="deepseek-v4.1-flash",
                system_prompt="sys",
                user_prompt="user",
                temperature=0.1,
                max_tokens=128,
            )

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

    def test_run_llm_probe_end_to_end_compare_write_and_isolation(self) -> None:
        cands = _sample_candidates()

        score_reply = json.dumps(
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
                    },
                    {
                        "id": "ars_technica#1",
                        "importance": 4,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 4,
                        "section": "tech",
                        "event_cluster": "solid-state-battery",
                        "keep_with_reason": "电池能量密度突破",
                    },
                    {
                        "id": "github_trending#1",
                        "importance": 4,
                        "first_handedness": 4,
                        "novelty": 4,
                        "relevance": 5,
                        "section": "github",
                        "event_cluster": "nano-vllm",
                        "keep_with_reason": "轻量本地推理引擎",
                    },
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
                # 1. Pass 0 score
                LLMCallResult(score_reply, "deepseek-flash", "stop", 900, 260, 1200),
                # 2. Pass 1 single write (all 3)
                LLMCallResult(
                    _make_write_json(["openai_news#1", "ars_technica#1", "github_trending#1"]),
                    "deepseek-flash",
                    "stop",
                    1800,
                    520,
                    2100,
                ),
                # 3. Pass 1 by_section: ai / tech / github
                LLMCallResult(_make_write_json(["openai_news#1"]), "deepseek-flash", "stop", 600, 180, 700),
                LLMCallResult(_make_write_json(["ars_technica#1"]), "deepseek-flash", "stop", 600, 180, 750),
                LLMCallResult(_make_write_json(["github_trending#1"]), "deepseek-flash", "stop", 600, 180, 680),
            ]
        )

        def http_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "api.github.com/repos/acme/nano-vllm/readme" in u:
                return httpx.Response(200, text="# nano-vllm\nA fast local inference server with paged attention.")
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
                compare_write=True,
                llm_client=fake_llm,
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified full article body text. " * 10,
                sleep_fn=lambda _s: None,
            )

            self.assertEqual(code, 0)
            self.assertTrue(report["score"]["ok"])
            self.assertEqual(len(report["write_runs"]), 2)
            self.assertEqual([w["mode"] for w in report["write_runs"]], ["single", "by_section"])
            self.assertTrue(all(w["ok"] for w in report["write_runs"]))

            # 确认 Pass 1 写作确实拿到了完整正文（full_text），而非退化摘要
            single_write_prompt = fake_llm.calls[1]["user_prompt"]
            self.assertIn("Verified full article body text.", single_write_prompt)
            self.assertIn("paged attention", single_write_prompt)

            self.assertTrue((out_dir / "probe-llm-2026-12-26.json").is_file())
            self.assertTrue((out_dir / "probe-llm-2026-12-26.md").is_file())
            self.assertFalse((Path(tmp) / "events").exists())
            self.assertFalse((Path(tmp) / "state").exists())

            md = (out_dir / "probe-llm-2026-12-26.md").read_text(encoding="utf-8")
            self.assertIn("Pass 1 写作模式对比", md)
            self.assertIn("中文样刊片段预览", md)


if __name__ == "__main__":
    unittest.main()
