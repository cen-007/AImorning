"""Round 2 & 3 (C1–C6) 配置/Profile 去膨胀、logging.level 接通与 probe_llm 拆分 TDD 单测。"""

from __future__ import annotations

import json
import logging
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
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import aimorning.config_schema as config_schema
from aimorning.cli import build_parser, main
from aimorning.config_schema import (
    AppConfig,
    ConfigValidationError,
    SourcesConfig,
    load_app_config,
)
from aimorning.llm import LLMCallResult, load_prompt
from aimorning.logging_setup import setup_logging
from aimorning.models import Candidate
from aimorning.profiles import ProfileValidationError, load_all_profiles, load_profile
from aimorning.security import UNTRUSTED_INPUT_RULE


class _RecordingProbeLLM:
    def __init__(self) -> None:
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
            }
        )
        if '"candidates"' in user_prompt:
            payload = json.loads(user_prompt.split("\n\n", 1)[1])
            items = [
                {
                    "id": row["id"],
                    "importance": 4.5,
                    "first_handedness": 4.5,
                    "novelty": 4.5,
                    "relevance": 4.5,
                    "section": "github" if row["section_hint"] == "github" else "ai",
                    "profile_id": "github-repo" if row["section_hint"] == "github" else "ai-news",
                    "event_cluster": f"evt-{row['id']}",
                    "keep_with_reason": "具备明确一手工程价值",
                }
                for row in payload["candidates"]
            ]
            return LLMCallResult(json.dumps({"items": items}), model, "stop", 300, 120, 200)

        payload = json.loads(user_prompt.split("\n\n", 1)[1])
        written = {
            "brief": [{"id": payload["items"][0]["id"], "text": "核心条目今日更新。"}],
            "items": [
                {
                    "id": row["id"],
                    "title_zh": f"中文标题 {row['id']}",
                    "summary": "这是一段严格依据输入正文生成的中文摘要，完整包含关键事实、架构变动、开源协议以及实际工程落地边界。",
                    "why": "直接辅助开发者技术选型。",
                }
                for row in payload["items"]
            ],
            "trend": None,
        }
        return LLMCallResult(
            json.dumps(written, ensure_ascii=False),
            model,
            "stop",
            600,
            240,
            400,
        )


class TestRound2And3DebloatAndSlim(unittest.TestCase):
    def test_c1_c2_c5_dead_configs_and_preburied_helpers_are_removed(self) -> None:
        """C1/C2/C5: 未消费的死配置键、抢跑 Critic 字段与预埋写配置辅助函数必须彻底清退。"""
        base = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
        # 仓库 settings.yaml 自身必须合法通过
        AppConfig.from_raw_dict(base)

        retired_mutations: list[tuple[str, Any]] = [
            ("total_timeout_seconds", lambda d: d["collection"]["fetch"].update({"total_timeout_seconds": 90})),
            ("lobsters_top_n", lambda d: d["collection"]["signals"].update({"lobsters_top_n": 15})),
            ("techmeme_top_n", lambda d: d["collection"]["signals"].update({"techmeme_top_n": 20})),
            ("per_source_max_candidates", lambda d: d["collection"]["signals"].update({"per_source_max_candidates": 5})),
            ("critic_enabled", lambda d: d["processing"]["llm"].update({"critic_enabled": False})),
            ("critic_model", lambda d: d["processing"]["llm"].update({"critic_model": "deepseek-v4.1-flash"})),
            ("temperature_critic", lambda d: d["processing"]["llm"].update({"temperature_critic": 0.1})),
            ("topic_dedup", lambda d: d["processing"]["profiles"]["ai-news"].update({"topic_dedup": True})),
            ("repo_slug", lambda d: d["digest"]["deliver"].update({"repo_slug": "cen-007/AImorning"})),
            ("mode", lambda d: d["digest"]["deliver"]["pushplus"].update({"mode": "summary_link"})),
        ]
        for key_name, mutate in retired_mutations:
            sample = yaml.safe_load(yaml.safe_dump(base))
            mutate(sample)
            with self.assertRaises(
                ConfigValidationError,
                msg=f"已清退的死配置键 {key_name!r} 必须被 extra='forbid' 拒绝",
            ):
                AppConfig.from_raw_dict(sample)

        # SourceConfig.role 死字段同样必须被拒绝
        sources_raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
        sources_raw["sources"][0]["role"] = "radar"
        with self.assertRaises(Exception):
            SourcesConfig.model_validate(sources_raw)

        # 未接消费端的 critic.md 与 collect_env_refs/restore_env_refs 预埋函数已退回蓝图
        self.assertFalse((SRC / "aimorning" / "prompts" / "critic.md").exists())
        self.assertFalse(hasattr(config_schema, "collect_env_refs"))
        self.assertFalse(hasattr(config_schema, "restore_env_refs"))

    def test_c3_enrichment_wisdom_merged_into_write_prompt_and_profiles_slimmed(self) -> None:
        """C3: write.md 吸收三板块事实核查要求与 AI Slop 禁词表立即生效；profiles/ 收敛为纯粹 Pass 0 分桶契约。"""
        write_prompt = load_prompt("write")
        self.assertIn(UNTRUSTED_INPUT_RULE, write_prompt)
        for keyword in ("颠覆性", "划时代", "黑科技", "神器", "实验室", "开源协议"):
            self.assertIn(keyword, write_prompt, f"prompts/write.md 必须吸收禁词与分板块事实规范: {keyword}")

        profiles = load_all_profiles()
        self.assertEqual(set(profiles.keys()), {"ai-news", "tech-deep", "github-repo"})
        for pid, prof in profiles.items():
            self.assertFalse((prof.profile_dir / "enrichment.md").exists())
            self.assertFalse(hasattr(prof, "enrichment_blocks"))
            self.assertFalse(hasattr(prof, "enrichment_prompt_text"))
            self.assertIn(UNTRUSTED_INPUT_RULE, prof.analysis_prompt_text)

        # profile.json 若仍残留已清退的 enrichment_blocks / sampling 字段必须被 extra='forbid' 拦截
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "ai-news"
            pdir.mkdir()
            (pdir / "analysis.md").write_text(f"# test\n{UNTRUSTED_INPUT_RULE}", encoding="utf-8")
            (pdir / "profile.json").write_text(
                json.dumps(
                    {
                        "id": "ai-news",
                        "section": "ai",
                        "display_name": "AI",
                        "default_weights": {
                            "importance": 0.35,
                            "first_handedness": 0.30,
                            "novelty": 0.20,
                            "relevance": 0.15,
                        },
                        "sampling": {"max_chars": 3000, "strategy": "head_middle_tail"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ProfileValidationError):
                load_profile(pdir)

    def test_c4_runtime_logging_level_wired_to_setup_logging_and_cli(self) -> None:
        """C4: runtime.logging.level 正式驱动根日志级别，且 CLI -v 覆写为 DEBUG。"""
        root_logger = logging.getLogger()
        try:
            setup_logging(level="WARNING", verbose=False)
            self.assertEqual(root_logger.level, logging.WARNING)

            setup_logging(level="ERROR", verbose=True)
            self.assertEqual(root_logger.level, logging.DEBUG)

            with tempfile.TemporaryDirectory() as tmp:
                cfg_dir = Path(tmp) / "config"
                cfg_dir.mkdir()
                settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
                settings_raw["runtime"]["logging"]["level"] = "ERROR"
                (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")
                (cfg_dir / "sources.yaml").write_text(
                    (ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )

                code = main(["validate-config", "--config-dir", str(cfg_dir), "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(root_logger.level, logging.ERROR)

                code_v = main(["validate-config", "--config-dir", str(cfg_dir), "--json", "-v"])
                self.assertEqual(code_v, 0)
                self.assertEqual(root_logger.level, logging.DEBUG)
        finally:
            setup_logging(level="INFO", verbose=False)

    def test_c6_probe_llm_extracted_uses_bucketed_scoring_and_drops_by_section(self) -> None:
        """C6: 探针 B 独立至 probe_llm.py，走真实分桶打分 + single 写作链路，移除淘汰的 by_section 与 --no-compare-write。"""
        from aimorning.probe_llm import run_llm_probe

        # CLI 不再暴露已淘汰的 --no-compare-write
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["probe-llm", "--no-compare-write"])

        cands = [
            Candidate(
                id="openai_news#1",
                source_id="openai_news",
                source_name="OpenAI News",
                tier="T1",
                section_hint="ai",
                title="Reasoning API Update",
                url="https://openai.com/news/reasoning-api",
                canonical_url="https://openai.com/news/reasoning-api",
                published_at="2026-12-30T08:00:00+08:00",
                description="Official update.",
            ),
            Candidate(
                id="github_trending#1",
                source_id="github_trending",
                source_name="GitHub Trending",
                tier="T3",
                section_hint="github",
                title="acme/fast-kernel",
                url="https://github.com/acme/fast-kernel",
                canonical_url="https://github.com/acme/fast-kernel",
                published_at="2026-12-30T08:10:00+08:00",
                description="CUDA kernel toolkit.",
            ),
        ]
        healthy_readme = (
            "# fast-kernel\n\n"
            "Zero-overhead CUDA & Triton kernel library providing fused attention, "
            "FP8 matmul primitives, and reproducible benchmark harnesses on Ampere/Hopper GPUs."
        )

        def http_handler(req: httpx.Request) -> httpx.Response:
            u = str(req.url)
            if "api.github.com/repos/acme/fast-kernel/readme" in u:
                return httpx.Response(200, text=healthy_readme)
            if "api.github.com/repos/acme/fast-kernel" in u:
                return httpx.Response(200, json={"pushed_at": "2026-12-30T01:00:00Z"})
            return httpx.Response(200, text="<html><body><article>ok</article></body></html>")

        fake_llm = _RecordingProbeLLM()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            out_dir = Path(tmp) / "out"
            cfg_dir.mkdir()
            out_dir.mkdir()
            (cfg_dir / "settings.yaml").write_text(
                (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (cfg_dir / "sources.yaml").write_text(
                (ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (out_dir / "candidates-2026-12-30.json").write_text(
                json.dumps(
                    {
                        "date": "2026-12-30",
                        "count": len(cands),
                        "candidates": [asdict(c) for c in cands],
                    }
                ),
                encoding="utf-8",
            )

            code, report = run_llm_probe(
                target_date="2026-12-30",
                config_dir=cfg_dir,
                out_dir=out_dir,
                write_top_n=2,
                llm_client=fake_llm,
                http_transport=httpx.MockTransport(http_handler),
                extractor_fn=lambda _h: "Verified detailed engineering article body. " * 8,
                sleep_fn=lambda _s: None,
            )

            self.assertEqual(code, 0)
            self.assertTrue(report["score"]["ok"])
            # 2 个不同静态桶（ai-news + github-repo）分桶打分 2 次 + single 写作 1 次 = 3 次调用（无 by_section）
            self.assertEqual(len(fake_llm.calls), 3)
            self.assertEqual(len(report["write_runs"]), 1)
            self.assertEqual(report["write_runs"][0]["mode"], "single")

        # 验证 llm.py 已瘦身（剥离 300+ 行探针代码）
        llm_lines = len((SRC / "aimorning" / "llm.py").read_text(encoding="utf-8").splitlines())
        self.assertLess(llm_lines, 420, f"llm.py 拆分后应保持精炼（当前 {llm_lines} 行）")


if __name__ == "__main__":
    unittest.main()
