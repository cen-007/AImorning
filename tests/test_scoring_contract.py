"""V2-S4 严格打分契约（堵死软化点 A & B）与省钱两级批量路由单测。"""

from __future__ import annotations

import json
import math
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import AppConfig, load_app_config
from aimorning.llm import LLMCallResult, parse_score_response, parse_strict_score
from aimorning.models import Candidate, ScoredItem
from aimorning.profiles import load_all_profiles
from aimorning.rank import (
    ScoringFailedError,
    passes_score_threshold,
    route_candidates_to_buckets,
    score_candidates,
    select_items,
)


class _RecordingLLM:
    """记录每次批量调用的 system_prompt/user_prompt，并按预设函数动态返回响应。"""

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
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        content = self._responder(idx, system_prompt, user_prompt)
        return LLMCallResult(content, model, "stop", 300, 150, 200)


def _cand(cid: str, source_id: str, section_hint: str, tier: str = "T1") -> Candidate:
    return Candidate(
        id=cid,
        source_id=source_id,
        source_name=source_id,
        tier=tier,  # type: ignore[arg-type]
        section_hint=section_hint,  # type: ignore[arg-type]
        title=f"Title for {cid}",
        url=f"https://example.test/{cid}",
        canonical_url=f"https://example.test/{cid}",
        published_at="2026-12-30T08:00:00+08:00",
        description=f"Metadata snippet for {cid}",
    )


class TestStrictScoringContract(unittest.TestCase):
    def test_parse_strict_score_rejects_bool_nan_inf_and_accepts_zero(self) -> None:
        # 严禁 bool 混充 1.0/0.0，严禁 NaN/Inf/非数值
        for bad in (True, False, float("nan"), float("inf"), float("-inf"), "nan", "inf", "true", "", None, [], {}):
            self.assertIsNone(parse_strict_score(bad), msg=f"Should reject {bad!r}")

        # 0.0 是合法低分，绝不等同于 None
        self.assertEqual(parse_strict_score(0), 0.0)
        self.assertEqual(parse_strict_score(0.0), 0.0)
        self.assertEqual(parse_strict_score("3.5"), 3.5)
        self.assertEqual(parse_strict_score(7.2), 5.0)
        self.assertEqual(parse_strict_score(-1.0), 0.0)

    def test_parse_score_response_marks_invalid_rows_as_parse_failed_and_never_passes_threshold(self) -> None:
        cands = [
            _cand("openai_news#1", "openai_news", "ai"),
            _cand("openai_news#2", "openai_news", "ai"),
            _cand("openai_news#3", "openai_news", "ai"),
            _cand("openai_news#4", "openai_news", "ai"),
        ]
        raw = {
            "items": [
                {
                    "id": "openai_news#1",
                    "importance": True,  # bool 必须判解析失败
                    "first_handedness": 5,
                    "novelty": 4,
                    "relevance": 5,
                    "section": "ai",
                    "event_cluster": "c1",
                },
                {
                    "id": "openai_news#2",
                    "importance": float("nan"),  # NaN 必须判解析失败
                    "first_handedness": 5,
                    "novelty": 4,
                    "relevance": 5,
                    "section": "ai",
                    "event_cluster": "c2",
                },
                {
                    "id": "openai_news#3",
                    "importance": 0,  # 合法 0 分，不是解析失败
                    "first_handedness": 0,
                    "novelty": 0,
                    "relevance": 0,
                    "section": "ai",
                    "event_cluster": "c3",
                },
                {
                    "id": "openai_news#4",
                    "importance": 4,
                    "first_handedness": 5,
                    "novelty": 4,
                    "relevance": 5,
                    "section": "ai",
                    "event_cluster": "c4",
                },
            ]
        }

        scored, stats = parse_score_response(raw, cands)
        by_id = {s.candidate.id: s for s in scored}

        self.assertTrue(by_id["openai_news#1"].parse_failed)
        self.assertIsNone(by_id["openai_news#1"].final_score)
        self.assertTrue(by_id["openai_news#2"].parse_failed)
        self.assertIsNone(by_id["openai_news#2"].final_score)

        # 0.0 是有效分数
        self.assertFalse(by_id["openai_news#3"].parse_failed)
        self.assertEqual(by_id["openai_news#3"].final_score, 0.0)
        self.assertFalse(by_id["openai_news#4"].parse_failed)
        self.assertIsNotNone(by_id["openai_news#4"].final_score)

        self.assertEqual(sorted(stats["parse_failed_ids"]), ["openai_news#1", "openai_news#2"])

        # 核心红线：即使 min_final_score=None 且 min_importance=None，parse_failed / score=None 绝不放行
        self.assertFalse(
            passes_score_threshold(by_id["openai_news#1"], min_final_score=None, min_importance=None)
        )
        self.assertFalse(
            passes_score_threshold(by_id["openai_news#2"], min_final_score=None, min_importance=None)
        )
        # 合法 0.0 分在无阈值下可放行，有阈值 3.0 时被拦下
        self.assertTrue(
            passes_score_threshold(by_id["openai_news#3"], min_final_score=None, min_importance=None)
        )
        self.assertFalse(
            passes_score_threshold(by_id["openai_news#3"], min_final_score=3.0, min_importance=3.0)
        )

        # select_items 同样绝不放行 parse_failed 条目
        settings = load_app_config(ROOT / "config" / "settings.yaml")
        selected, _, _ = select_items(scored, target_date="2026-12-30", settings=settings)
        self.assertEqual([s.candidate.id for s in selected], ["openai_news#4"])

    def test_all_candidates_parse_failed_raises_scoring_failed_error(self) -> None:
        cands = [_cand("openai_news#1", "openai_news", "ai"), _cand("openai_news#2", "openai_news", "ai")]

        def bad_responder(_idx: int, _sys: str, _user: str) -> str:
            return json.dumps(
                {
                    "items": [
                        {
                            "id": "openai_news#1",
                            "importance": True,
                            "first_handedness": "bad",
                            "novelty": 4,
                            "relevance": 4,
                            "section": "ai",
                            "event_cluster": "c1",
                        },
                        {
                            "id": "openai_news#2",
                            "importance": None,
                            "first_handedness": 4,
                            "novelty": 4,
                            "relevance": 4,
                            "section": "ai",
                            "event_cluster": "c2",
                        },
                    ]
                }
            )

        llm = _RecordingLLM(bad_responder)
        profiles = load_all_profiles()
        with self.assertRaises(ScoringFailedError):
            score_candidates(
                llm,
                cands,
                model="deepseek-v4.1-flash",
                profiles=profiles,
                source_profiles={"openai_news": "ai-news"},
            )

    def test_two_tier_routing_zero_token_static_and_profile_weights(self) -> None:
        profiles = load_all_profiles()
        settings = load_app_config(ROOT / "config" / "settings.yaml")
        cands = [
            _cand("openai_news#1", "openai_news", "ai", "T1"),
            _cand("deepmind_blog#1", "deepmind_blog", "ai", "T1"),
            _cand("nature_news#1", "nature_news", "tech", "T1"),
            _cand("github_trending#1", "github_trending", "github", "T3"),
            _cand("hacker_news#1", "hacker_news", "mixed", "T3"),
            _cand("ars_technica#1", "ars_technica", "mixed", "T2"),
        ]
        source_profiles = {
            "openai_news": "ai-news",
            "deepmind_blog": "ai-news",
            "nature_news": "tech-deep",
            "github_trending": "github-repo",
        }

        buckets = route_candidates_to_buckets(cands, source_profiles=source_profiles)
        self.assertEqual([c.id for c in buckets["ai-news"]], ["openai_news#1", "deepmind_blog#1"])
        self.assertEqual([c.id for c in buckets["tech-deep"]], ["nature_news#1"])
        self.assertEqual([c.id for c in buckets["github-repo"]], ["github_trending#1"])
        self.assertEqual([c.id for c in buckets["mixed"]], ["hacker_news#1", "ars_technica#1"])

        # 同一组非对称四维分 (importance=5, first_handedness=2, novelty=3, relevance=4)，
        # 验证不同 Profile 使用独立权重算出的 final_score 精确匹配各自权重
        def responder(_idx: int, _sys: str, user_prompt: str) -> str:
            payload = json.loads(user_prompt.split("\n\n", 1)[1])
            out_items = []
            for row in payload["candidates"]:
                cid = row["id"]
                item: dict[str, Any] = {
                    "id": cid,
                    "importance": 5,
                    "first_handedness": 2,
                    "novelty": 3,
                    "relevance": 4,
                    "event_cluster": f"cluster-{cid}",
                    "keep_with_reason": "ok",
                }
                if cid == "hacker_news#1":
                    item["profile_id"] = "tech-deep"
                    item["section"] = "tech"
                elif cid == "ars_technica#1":
                    item["profile_id"] = "ai-news"
                    item["section"] = "ai"
                else:
                    item["section"] = row["section_hint"]
                out_items.append(item)
            return json.dumps({"items": out_items}, ensure_ascii=False)

        llm = _RecordingLLM(responder)
        scored, stats = score_candidates(
            llm,
            cands,
            model="deepseek-v4.1-flash",
            settings=settings,
            profiles=profiles,
            source_profiles=source_profiles,
        )

        # 6 条候选涵盖 3 个静态桶 + 1 个 mixed 桶，总调用次数严格 <= 4（绝不逐条调用）
        self.assertEqual(stats["calls"], 4)
        self.assertEqual(len(llm.calls), 4)
        self.assertEqual(len(scored), 6)

        by_id = {s.candidate.id: s for s in scored}
        self.assertEqual(by_id["openai_news#1"].profile_id, "ai-news")
        self.assertEqual(by_id["nature_news#1"].profile_id, "tech-deep")
        self.assertEqual(by_id["github_trending#1"].profile_id, "github-repo")
        self.assertEqual(by_id["hacker_news#1"].profile_id, "tech-deep")
        self.assertEqual(by_id["hacker_news#1"].section, "tech")
        self.assertEqual(by_id["ars_technica#1"].profile_id, "ai-news")
        self.assertEqual(by_id["ars_technica#1"].section, "ai")

        # 核对各 Profile 独立权重计算结果
        for pid, sample_id in (
            ("ai-news", "openai_news#1"),
            ("tech-deep", "nature_news#1"),
            ("github-repo", "github_trending#1"),
        ):
            w = profiles[pid].default_weights
            expected = 5 * w.importance + 2 * w.first_handedness + 3 * w.novelty + 4 * w.relevance
            actual = by_id[sample_id].final_score
            self.assertIsNotNone(actual)
            assert actual is not None
            self.assertAlmostEqual(actual, expected, places=5)

        # 确认三套 Profile 权重确实有区分度（不是同一个固定公式）
        self.assertNotAlmostEqual(
            by_id["openai_news#1"].final_score or 0.0,
            by_id["github_trending#1"].final_score or 0.0,
            places=3,
        )

    def test_settings_profile_weight_and_threshold_overrides_take_effect(self) -> None:
        profiles = load_all_profiles()
        base_raw = load_app_config(ROOT / "config" / "settings.yaml").model_dump()
        base_raw["processing"]["profiles"]["ai-news"] = {
            "min_final_score": 4.2,
            "min_importance": 4.0,
            "topic_dedup": True,
            "weights": {
                "importance": 0.70,
                "first_handedness": 0.10,
                "novelty": 0.10,
                "relevance": 0.10,
            },
        }
        custom_settings = AppConfig.from_raw_dict(base_raw)

        cands = [
            _cand("openai_news#1", "openai_news", "ai", "T1"),
            _cand("openai_news#2", "openai_news", "ai", "T1"),
        ]

        def responder(_idx: int, _sys: str, _user: str) -> str:
            return json.dumps(
                {
                    "items": [
                        {
                            "id": "openai_news#1",
                            "importance": 5,
                            "first_handedness": 3,
                            "novelty": 3,
                            "relevance": 3,
                            "section": "ai",
                            "event_cluster": "c1",
                        },
                        {
                            "id": "openai_news#2",
                            "importance": 3,
                            "first_handedness": 5,
                            "novelty": 5,
                            "relevance": 5,
                            "section": "ai",
                            "event_cluster": "c2",
                        },
                    ]
                }
            )

        llm = _RecordingLLM(responder)
        scored, _ = score_candidates(
            llm,
            cands,
            model="deepseek-v4.1-flash",
            settings=custom_settings,
            profiles=profiles,
            source_profiles={"openai_news": "ai-news"},
        )
        by_id = {s.candidate.id: s for s in scored}
        # 5*0.7 + 3*0.3 = 4.4 >= 4.2 且 importance=5 >= 4.0 -> 入选
        self.assertAlmostEqual(by_id["openai_news#1"].final_score or 0.0, 4.4, places=5)
        # 3*0.7 + 5*0.3 = 3.6 < 4.2 且 importance=3 < 4.0 -> 淘汰
        self.assertAlmostEqual(by_id["openai_news#2"].final_score or 0.0, 3.6, places=5)

        selected, _, _ = select_items(scored, target_date="2026-12-30", settings=custom_settings)
        self.assertEqual([s.candidate.id for s in selected], ["openai_news#1"])


if __name__ == "__main__":
    unittest.main()
