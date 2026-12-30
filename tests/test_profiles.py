"""V2-S4 Processing Profiles 契约、路径安全、异目录解析与 validate-config 集成单测。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import validate_config_dir
from aimorning.profiles import (
    BUILTIN_PROFILE_IDS,
    ProfileSecurityError,
    ProfileValidationError,
    load_all_profiles,
    load_profile,
    load_profile_prompt,
    resolve_profiles_dir,
)
from aimorning.security import UNTRUSTED_INPUT_RULE


class TestProcessingProfiles(unittest.TestCase):
    def test_builtin_profiles_load_and_satisfy_strict_schema(self) -> None:
        profiles = load_all_profiles()
        self.assertEqual(set(profiles.keys()), set(BUILTIN_PROFILE_IDS))
        self.assertEqual(profiles["ai-news"].section, "ai")
        self.assertEqual(profiles["tech-deep"].section, "tech")
        self.assertEqual(profiles["github-repo"].section, "github")

        for pid, profile in profiles.items():
            self.assertEqual(profile.id, pid)
            self.assertTrue(profile.display_name)
            total_w = (
                profile.default_weights.importance
                + profile.default_weights.first_handedness
                + profile.default_weights.novelty
                + profile.default_weights.relevance
            )
            self.assertAlmostEqual(total_w, 1.0, places=6)
            self.assertGreaterEqual(profile.sampling.max_chars, 500)
            self.assertGreaterEqual(len(profile.enrichment_blocks), 2)

            # 所有 analysis.md 必须包含防注入常量与“仅元数据禁止因细节不足扣分”声明
            self.assertIn(UNTRUSTED_INPUT_RULE, profile.analysis_prompt_text)
            self.assertIn("元数据", profile.analysis_prompt_text)
            self.assertIn("细节不足", profile.analysis_prompt_text)

            # 所有 enrichment.md 必须包含防注入常量与 AI Slop 禁词规范
            self.assertIn(UNTRUSTED_INPUT_RULE, profile.enrichment_prompt_text)
            self.assertTrue(
                ("禁词" in profile.enrichment_prompt_text)
                or ("AI Slop" in profile.enrichment_prompt_text),
                msg=f"{pid}/enrichment.md 必须声明 AI Slop 禁词规范",
            )

    def test_rejects_unknown_fields_and_invalid_weight_sum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "bad-profile"
            pdir.mkdir()
            (pdir / "analysis.md").write_text(f"# test\n{UNTRUSTED_INPUT_RULE}", encoding="utf-8")
            (pdir / "enrichment.md").write_text(f"# test\n{UNTRUSTED_INPUT_RULE}", encoding="utf-8")

            # 1. 未知字段被 extra="forbid" 拒绝
            bad_extra = {
                "id": "bad-profile",
                "section": "ai",
                "display_name": "Bad Profile",
                "default_weights": {
                    "importance": 0.4,
                    "first_handedness": 0.2,
                    "novelty": 0.2,
                    "relevance": 0.2,
                },
                "default_topic_dedup": True,
                "sampling": {"max_chars": 3000, "strategy": "head_middle_tail"},
                "enrichment_blocks": [
                    {"id": "facts", "title": "核心事实", "min_chars": 40, "max_chars": 160, "required": True}
                ],
                "unexpected_key": 123,
            }
            (pdir / "profile.json").write_text(json.dumps(bad_extra), encoding="utf-8")
            with self.assertRaises(ProfileValidationError) as ctx_extra:
                load_profile(pdir)
            self.assertIn("unexpected_key", str(ctx_extra.exception))

            # 2. 权重和不为 1.0 被拒绝
            bad_weights = dict(bad_extra)
            bad_weights.pop("unexpected_key")
            bad_weights["default_weights"] = {
                "importance": 0.5,
                "first_handedness": 0.5,
                "novelty": 0.5,
                "relevance": 0.5,
            }
            (pdir / "profile.json").write_text(json.dumps(bad_weights), encoding="utf-8")
            with self.assertRaises(ProfileValidationError):
                load_profile(pdir)

    def test_blocks_path_traversal_in_profile_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = root / "secret.txt"
            secret.write_text("TOP_SECRET", encoding="utf-8")

            pdir = root / "profiles" / "evil-profile"
            pdir.mkdir(parents=True)
            (pdir / "enrichment.md").write_text(f"# ok\n{UNTRUSTED_INPUT_RULE}", encoding="utf-8")

            # 直接调用 load_profile_prompt 拦截 ../../ 路径穿越
            with self.assertRaises(ProfileSecurityError):
                load_profile_prompt(pdir, "../../secret.txt")

            # profile.json 中声明越界 analysis_prompt 也必须拦截
            spec = {
                "id": "evil-profile",
                "section": "ai",
                "display_name": "Evil",
                "default_weights": {
                    "importance": 0.35,
                    "first_handedness": 0.25,
                    "novelty": 0.20,
                    "relevance": 0.20,
                },
                "default_topic_dedup": True,
                "sampling": {"max_chars": 3000, "strategy": "head_middle_tail"},
                "enrichment_blocks": [
                    {"id": "facts", "title": "核心事实", "min_chars": 40, "max_chars": 160, "required": True}
                ],
                "analysis_prompt": "../../secret.txt",
            }
            (pdir / "profile.json").write_text(json.dumps(spec), encoding="utf-8")
            with self.assertRaises(ProfileSecurityError):
                load_profile(pdir)

    def test_resolves_builtin_profiles_from_unrelated_cwd(self) -> None:
        old_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                resolved = resolve_profiles_dir()
                self.assertTrue(resolved.is_dir())
                profiles = load_all_profiles()
                self.assertEqual(set(profiles.keys()), set(BUILTIN_PROFILE_IDS))
            finally:
                os.chdir(old_cwd)

    def test_validate_config_checks_profile_references_and_section_alignment(self) -> None:
        # 1. 仓库真实配置必须通过校验
        rep_ok = validate_config_dir(ROOT / "config")
        self.assertTrue(rep_ok.ok, msg=rep_ok.errors)

        # 2. settings.yaml 引用不存在的 profile_id 必须报错
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp)
            settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            sources_raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
            settings_raw["processing"]["profiles"] = {"nonexistent-profile": {"min_final_score": 3.5}}
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")
            (cfg_dir / "sources.yaml").write_text(yaml.safe_dump(sources_raw), encoding="utf-8")
            rep_bad_settings = validate_config_dir(cfg_dir)
            self.assertFalse(rep_bad_settings.ok)
            self.assertTrue(any("nonexistent-profile" in e for e in rep_bad_settings.errors))

        # 3. sources.yaml 中 profile 不存在或与非 mixed 板块冲突必须报错
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp)
            settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            sources_raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
            sources_raw["sources"][0]["profile"] = "github-repo"  # openai_news 是 section: ai
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")
            (cfg_dir / "sources.yaml").write_text(yaml.safe_dump(sources_raw), encoding="utf-8")
            rep_mismatch = validate_config_dir(cfg_dir)
            self.assertFalse(rep_mismatch.ok)
            self.assertTrue(any("github-repo" in e for e in rep_mismatch.errors))


if __name__ == "__main__":
    unittest.main()
