"""V2-S1 四段式配置 Schema 强校验、环境变量展开/还原、locale 锁死与 validate-config 单测。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import (
    AppConfig,
    ConfigValidationError,
    collect_env_refs,
    expand_env_vars,
    get_locale_labels,
    load_app_config,
    load_sources_config,
    normalize_locale,
    restore_env_refs,
    validate_config_dir,
)
from aimorning.llm import LLMCallResult
from aimorning.models import Candidate, DigestItem, DigestReport, ScoredItem
from aimorning.render import render_markdown
from aimorning.summarize import summarize_report


def _valid_v2_settings_dict() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "collection": {
            "windows": {"primary_hours": 24, "supplement_hours": 48},
            "fetch": {
                "per_source_timeout_seconds": 15,
                "total_timeout_seconds": 90,
                "max_workers": 6,
                "description_max_chars": 400,
            },
            "signals": {
                "hn_top_n": 30,
                "hn_min_points": 100,
                "lobsters_top_n": 15,
                "techmeme_top_n": 20,
                "hf_daily_top_n": 20,
                "github_daily_top_n": 10,
                "github_weekly_top_n": 10,
                "per_source_max_candidates": 5,
            },
            "enrich": {"max_chars": 3000, "timeout_seconds": 10, "github_stale_days": 180},
        },
        "processing": {
            "llm": {
                "providers": [
                    {
                        "name": "opencode_go",
                        "base_url": "https://opencode.ai/zen/go/v1",
                        "model": "deepseek-v4.1-flash",
                        "api_key_env": "LLM_API_KEY",
                        "fallback_api_key_envs": ["DEEPSEEK_API_KEY"],
                        "headers": {"x-opencode-session": "${RUN_SESSION_ID}"},
                        "supports_json_object": "auto",
                        "timeout_seconds": 90,
                    }
                ],
                "critic_enabled": False,
                "critic_model": "deepseek-v4.1-flash",
                "max_candidates": 70,
                "max_tokens_score": 16384,
                "max_tokens_write": 16384,
                "temperature_score": 0.1,
                "temperature_write": 0.3,
                "temperature_critic": 0.1,
                "circuit_breaker_threshold": 2,
                "max_retries_per_provider": 1,
            },
            "dedupe": {
                "title_similarity": 0.88,
                "token_jaccard": 0.75,
                "tracking_params": ["utm_source", "fbclid"],
            },
            "select": {
                "min_final_score": 3.0,
                "min_importance": 3.0,
                "t4_max_per_day": 2,
                "supplement_tiers": ["T2", "T3"],
                "first_handedness_target": 0.60,
                "weekday": {
                    "ai": {"min": 6, "max": 8},
                    "tech": {"min": 5, "max": 7},
                    "github": {"count": 5},
                },
                "weekend": {"per_section": {"min": 3, "max": 5}, "total_max": 10},
            },
            "write_guardrails": {
                "summary_min_chars": 40,
                "summary_max_chars": 180,
                "why_max_chars": 65,
            },
        },
        "digest": {
            "locale": "zh-CN",
            "synthesis": {"brief_mode": "extractive_llm", "trend_mode": "auto"},
            "render": {"site_theme": "site", "email_max_bytes": 102400, "generate_rss": True},
            "deliver": {
                "email_provider": "qq_smtp",
                "site_base_url": "https://cen-007.github.io/AImorning",
                "repo_slug": "cen-007/AImorning",
                "smtp": {"host": "smtp.qq.com", "port": 465, "timeout_seconds": 25},
                "resend": {
                    "endpoint": "https://api.resend.com/emails",
                    "from_address": "AImorning <onboarding@resend.dev>",
                },
                "pushplus": {
                    "endpoint": "https://www.pushplus.plus/send",
                    "mode": "summary_link",
                    "retry": 2,
                },
            },
        },
        "runtime": {
            "timezone": "Asia/Shanghai",
            "health": {"consecutive_fail_alert": 3, "zero_output_days_alert": 7},
            "shortfall": {"weekday_min_total": 12, "abort_min_total_candidates": 5},
            "retention": {"scan_days": 90, "seen_days": 7, "health_days": 7},
            "logging": {"level": "INFO"},
        },
    }


class _FakeLLM:
    def __init__(self, content: str) -> None:
        self._content = content
        self.prompts: list[str] = []

    def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> LLMCallResult:
        self.prompts.append(user_prompt)
        return LLMCallResult(self._content, model, "stop", 500, 300, 600)


class TestConfigSchemaV2(unittest.TestCase):
    def test_repo_settings_and_sources_pass_strict_v2_schema(self) -> None:
        app_cfg = load_app_config(ROOT / "config" / "settings.yaml")
        self.assertIsInstance(app_cfg, AppConfig)
        self.assertEqual(app_cfg.schema_version, 2)
        self.assertEqual(app_cfg.digest.locale, "zh-CN")
        self.assertEqual(app_cfg.processing.llm.max_tokens_score, 16384)
        self.assertEqual(app_cfg.processing.llm.max_tokens_write, 16384)
        self.assertEqual(app_cfg.runtime.timezone, "Asia/Shanghai")

        sources_cfg = load_sources_config(ROOT / "config" / "sources.yaml")
        self.assertGreaterEqual(len(sources_cfg.sources), 16)
        self.assertEqual(len([s for s in sources_cfg.sources if s.enabled]), 8)

    def test_rejects_unknown_key_and_deprecated_v1_top_level_keys(self) -> None:
        # 1. 拼错键名（extra="forbid" 必须精准报错）
        bad_typo = _valid_v2_settings_dict()
        bad_typo["processing"]["llm"]["modle_typo"] = "oops"
        with self.assertRaises(ConfigValidationError) as ctx_typo:
            AppConfig.from_raw_dict(bad_typo)
        self.assertIn("modle_typo", str(ctx_typo.exception))

        # 2. 残留 v1 旧顶层键（必须给出明确迁移提示）
        legacy_v1 = {
            "timezone": "Asia/Shanghai",
            "weekday": {"ai": {"min": 6, "max": 8}},
            "windows": {"primary_hours": 24, "supplement_hours": 48},
        }
        with self.assertRaises(ConfigValidationError) as ctx_v1:
            AppConfig.from_raw_dict(legacy_v1)
        msg = str(ctx_v1.exception)
        self.assertIn("v1", msg.lower())
        self.assertIn("weekday", msg)

    def test_env_expansion_treats_empty_string_as_missing_and_restores_refs(self) -> None:
        raw = {
            "base_url": "${LLM_BASE_URL}",
            "nested": [{"token": "${EMPTY_SECRET}"}, {"kept": "prefix-${SET_VAR}-suffix"}],
        }
        refs = collect_env_refs(raw)
        expanded, missing = expand_env_vars(
            raw,
            env={"LLM_BASE_URL": "https://example.test/v1", "EMPTY_SECRET": "   ", "SET_VAR": "ok"},
        )
        self.assertEqual(expanded["base_url"], "https://example.test/v1")
        self.assertEqual(expanded["nested"][1]["kept"], "prefix-ok-suffix")
        self.assertEqual(missing, ["EMPTY_SECRET"])

        # 写回时还原 ${ENV_VAR} 占位符，绝不把明文落盘
        restored = restore_env_refs(expanded, refs)
        self.assertEqual(restored["base_url"], "${LLM_BASE_URL}")
        self.assertEqual(restored["nested"][0]["token"], "${EMPTY_SECRET}")
        self.assertEqual(restored["nested"][1]["kept"], "prefix-${SET_VAR}-suffix")

    def test_locale_normalization_and_identical_zh_rendering(self) -> None:
        for variant in ("zh", "zh-CN", "zh_cn", "zh-Hans", "ZH-HANS-CN"):
            self.assertEqual(normalize_locale(variant), "zh-CN")

        with self.assertRaises(ConfigValidationError):
            bad = _valid_v2_settings_dict()
            bad["digest"]["locale"] = "en-US"
            AppConfig.from_raw_dict(bad)

        labels_zh = get_locale_labels("zh")
        labels_cn = get_locale_labels("zh-CN")
        labels_hans = get_locale_labels("zh-Hans")
        self.assertEqual(labels_zh, labels_cn)
        self.assertEqual(labels_cn, labels_hans)
        self.assertEqual(labels_cn.section_ai, "AI")
        self.assertEqual(labels_cn.section_tech, "科技创新")
        self.assertEqual(labels_cn.section_github, "GitHub")

        report = DigestReport(
            date="2026-12-28",
            brief=["速览一"],
            ai_items=[
                DigestItem(
                    id="openai_news#1",
                    section="ai",
                    title_zh="示例标题",
                    title_original="Demo Title",
                    lang="en",
                    source_name="OpenAI News",
                    source_type="一手",
                    published_at_display="2026-12-28 07:00",
                    summary="这是一段符合长度要求的中文摘要测试内容，交代核心变化与工程影响。",
                    why="具有直接参考价值。",
                    canonical_url="https://openai.com/news/demo",
                )
            ],
        )
        self.assertEqual(
            render_markdown(report, locale="zh"),
            render_markdown(report, locale="zh-CN"),
        )
        self.assertEqual(
            render_markdown(report, locale="zh-CN"),
            render_markdown(report, locale="zh-Hans"),
        )

    def test_synthesis_brief_and_trend_off_modes_take_effect(self) -> None:
        cfg_dict = _valid_v2_settings_dict()
        cfg_dict["digest"]["synthesis"]["brief_mode"] = "off"
        cfg_dict["digest"]["synthesis"]["trend_mode"] = "off"
        app_cfg = AppConfig.from_raw_dict(cfg_dict)

        scored = [
            ScoredItem(
                candidate=Candidate(
                    id=f"s#{i}",
                    source_id=f"s{i}",
                    source_name=f"Src {i}",
                    tier="T1",
                    section_hint="ai",
                    title=f"Title {i}",
                    url=f"https://example.test/{i}",
                    canonical_url=f"https://example.test/{i}",
                    published_at="2026-12-28T07:00:00+08:00",
                    full_text="Verified detailed content.",
                ),
                importance=5,
                first_handedness=5,
                novelty=4,
                relevance=5,
                section="ai",
                event_cluster=f"c-{i}",
            )
            for i in (1, 2, 3)
        ]

        # 即使 LLM 硬塞了 brief 和 trend，brief_mode=off / trend_mode=off 也必须强制关闭输出
        llm_json = json.dumps(
            {
                "brief": [{"id": "s#1", "text": "不应出现的速览"}],
                "items": [
                    {
                        "id": f"s#{i}",
                        "title_zh": f"标题 {i}",
                        "summary": "这是一段符合长度要求的严谨中文摘要，只陈述输入正文里明确出现的关键事实与影响。",
                        "why": "直接影响开发者技术选型。",
                    }
                    for i in (1, 2, 3)
                ],
                "trend": {
                    "text": "这是一段长度超过六十个字的趋势观察内容，但在 trend_mode 关闭时绝不应该被写入最终早报对象之中，必须被确定性裁剪。",
                    "item_ids": ["s#1", "s#2", "s#3"],
                },
            },
            ensure_ascii=False,
        )
        fake = _FakeLLM(llm_json)
        report, meta = summarize_report(
            fake,
            scored,
            target_date="2026-12-28",
            settings=app_cfg,
            model="deepseek-v4.1-flash",
        )
        self.assertEqual(report.brief, [])
        self.assertIsNone(report.trend_text)
        self.assertFalse(meta["trend_included"])
        self.assertIn('"include_trend": false', fake.prompts[0])

    def test_validate_config_dir_check_env_and_cli_json(self) -> None:
        # 1. check_env 将空字符串 "" 判为缺失
        res_missing = validate_config_dir(
            ROOT / "config",
            check_env=True,
            env={"LLM_API_KEY": "", "DEEPSEEK_API_KEY": "", "QQ_SMTP_USER": "u@qq.com"},
        )
        self.assertFalse(res_missing.ok)
        self.assertIn("LLM_API_KEY", res_missing.missing_env)
        self.assertIn("QQ_SMTP_AUTH_CODE", res_missing.missing_env)
        self.assertIn("PUSHPLUS_TOKEN", res_missing.missing_env)

        # 2. 凭据齐全时通过
        res_ok = validate_config_dir(
            ROOT / "config",
            check_env=True,
            env={
                "LLM_API_KEY": "sk-live-test",
                "QQ_SMTP_USER": "u@qq.com",
                "QQ_SMTP_AUTH_CODE": "auth-123",
                "PUSHPLUS_TOKEN": "pp-123",
            },
        )
        self.assertTrue(res_ok.ok, msg=res_ok.errors)
        self.assertEqual(res_ok.missing_env, [])

        # 3. CLI `aimorning validate-config --json` 正常退出 0 且输出合法 JSON
        env = {**os.environ, "PYTHONPATH": str(SRC)}
        proc = subprocess.run(
            [sys.executable, "-m", "aimorning", "validate-config", "--json"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["schema_version"], 2)
        self.assertEqual(parsed["locale"], "zh-CN")

        # 4. 非法配置目录 -> CLI 返回非 0
        with tempfile.TemporaryDirectory() as tmp:
            bad_dir = Path(tmp)
            (bad_dir / "settings.yaml").write_text(
                yaml.safe_dump({"schema_version": 2, "unknown_root": 1}),
                encoding="utf-8",
            )
            (bad_dir / "sources.yaml").write_text(
                (ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            proc_bad = subprocess.run(
                [sys.executable, "-m", "aimorning", "validate-config", "--config-dir", str(bad_dir), "--json"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertNotEqual(proc_bad.returncode, 0)
            bad_json = json.loads(proc_bad.stdout)
            self.assertFalse(bad_json["ok"])
            self.assertTrue(bad_json["errors"])


if __name__ == "__main__":
    unittest.main()
