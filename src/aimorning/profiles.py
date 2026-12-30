"""Processing Profiles 加载器、强 Schema 校验与路径穿越防护（Python >=3.10）。

设计契约：
1. 每套 Profile 位于 profiles/<id>/，包含 profile.json、analysis.md、enrichment.md；
2. profile.json 使用 Pydantic v2 extra="forbid" + frozen=True 强校验，权重和必须等于 1.0；
3. 所有提示词文件加载强制校验 path.resolve().is_relative_to(profile_dir.resolve()) 防路径穿越；
4. resolve_profiles_dir() 优先基于包相对路径解析，不依赖 Path.cwd()（避开异目录运行找不到 Profile 的坑）。
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from aimorning.models import Section
from aimorning.security import ensure_untrusted_input_rule

BUILTIN_PROFILE_IDS: tuple[str, ...] = ("ai-news", "tech-deep", "github-repo")

SECTION_TO_DEFAULT_PROFILE: dict[Section, str] = {
    "ai": "ai-news",
    "tech": "tech-deep",
    "github": "github-repo",
}

_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class ProfileValidationError(ValueError):
    """Profile Schema 或文件内容不合法时抛出。"""


class ProfileSecurityError(ValueError):
    """Profile 提示词路径试图穿越 Profile 根目录时抛出。"""


class _StrictProfileModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScoreWeights(_StrictProfileModel):
    importance: float = Field(ge=0.0, le=1.0)
    first_handedness: float = Field(ge=0.0, le=1.0)
    novelty: float = Field(ge=0.0, le=1.0)
    relevance: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_sum_equals_one(self) -> ScoreWeights:
        total = self.importance + self.first_handedness + self.novelty + self.relevance
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"ScoreWeights 总和必须等于 1.0，当前为 {total:.6f}")
        return self

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.importance, self.first_handedness, self.novelty, self.relevance)


class ProfileSamplingConfig(_StrictProfileModel):
    max_chars: int = Field(default=3000, ge=200, le=20000)
    strategy: Literal["head_middle_tail", "head_only"] = "head_middle_tail"


class EnrichmentBlockSpec(_StrictProfileModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    min_chars: int = Field(default=0, ge=0, le=2000)
    max_chars: int = Field(default=160, ge=1, le=5000)
    required: bool = True

    @model_validator(mode="after")
    def _check_bounds(self) -> EnrichmentBlockSpec:
        if self.max_chars < self.min_chars:
            raise ValueError(f"enrichment_block {self.id!r}: max_chars 必须 >= min_chars")
        return self


class ProfileSpec(_StrictProfileModel):
    id: str = Field(min_length=1)
    section: Section
    display_name: str = Field(min_length=1)
    default_weights: ScoreWeights
    default_topic_dedup: bool = True
    sampling: ProfileSamplingConfig = Field(default_factory=ProfileSamplingConfig)
    enrichment_blocks: list[EnrichmentBlockSpec] = Field(min_length=1)
    analysis_prompt: str = Field(default="analysis.md", min_length=1)
    enrichment_prompt: str = Field(default="enrichment.md", min_length=1)

    @field_validator("id")
    @classmethod
    def _check_id_format(cls, v: str) -> str:
        if not _PROFILE_ID_RE.match(v):
            raise ValueError(f"非法 profile id {v!r}，仅允许小写字母、数字和连字符")
        return v

    @model_validator(mode="after")
    def _check_unique_block_ids(self) -> ProfileSpec:
        ids = [b.id for b in self.enrichment_blocks]
        if len(ids) != len(set(ids)):
            raise ValueError(f"profile {self.id!r} 的 enrichment_blocks 存在重复 id: {ids}")
        return self


@dataclass(frozen=True)
class ProcessingProfile:
    """已校验并附带安全加载提示词文本的运行时 Profile 对象。"""

    spec: ProfileSpec
    profile_dir: Path
    analysis_prompt_text: str
    enrichment_prompt_text: str

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def section(self) -> Section:
        return self.spec.section

    @property
    def display_name(self) -> str:
        return self.spec.display_name

    @property
    def default_weights(self) -> ScoreWeights:
        return self.spec.default_weights

    @property
    def default_topic_dedup(self) -> bool:
        return self.spec.default_topic_dedup

    @property
    def sampling(self) -> ProfileSamplingConfig:
        return self.spec.sampling

    @property
    def enrichment_blocks(self) -> list[EnrichmentBlockSpec]:
        return self.spec.enrichment_blocks


def resolve_profiles_dir(base_dir: Path | None = None) -> Path:
    """解析 profiles 目录：优先显式路径 -> 包内置 -> 仓库根目录 -> wheel data-files -> 当前目录。"""
    if base_dir is not None:
        return base_dir.resolve()

    pkg_dir = Path(__file__).resolve().parent / "profiles"
    if pkg_dir.is_dir():
        return pkg_dir

    repo_dir = Path(__file__).resolve().parents[2] / "profiles"
    if repo_dir.is_dir():
        return repo_dir

    shared_dir = Path(sys.prefix) / "share" / "aimorning" / "profiles"
    if shared_dir.is_dir():
        return shared_dir

    return (Path.cwd() / "profiles").resolve()


def load_profile_prompt(profile_dir: Path, relative_path: str) -> str:
    """安全加载 Profile 内的提示词文件，严格防路径穿越并确保含防注入规则。"""
    root_resolved = profile_dir.resolve()
    rel = str(relative_path or "").strip()
    if not rel:
        raise ProfileValidationError("Profile 提示词路径不能为空")

    candidate = Path(rel)
    if candidate.is_absolute():
        raise ProfileSecurityError(f"禁止绝对路径加载 Profile 提示词: {rel!r}")

    target_resolved = (root_resolved / candidate).resolve()
    if not target_resolved.is_relative_to(root_resolved):
        raise ProfileSecurityError(
            f"检测到路径穿越风险: {rel!r} 解析后越出 Profile 目录 {root_resolved}"
        )
    if not target_resolved.is_file():
        raise ProfileValidationError(f"Profile 提示词文件不存在: {target_resolved}")

    text = target_resolved.read_text(encoding="utf-8").strip()
    if not text:
        raise ProfileValidationError(f"Profile 提示词文件为空: {target_resolved}")
    return ensure_untrusted_input_rule(text)


def load_profile(profile_dir: Path) -> ProcessingProfile:
    """加载并强校验单个 Profile 目录（profile.json + analysis.md + enrichment.md）。"""
    resolved_dir = profile_dir.resolve()
    spec_path = resolved_dir / "profile.json"
    if not spec_path.is_file():
        raise ProfileValidationError(f"缺少 profile.json: {spec_path}")

    try:
        raw = json.loads(spec_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProfileValidationError(f"{spec_path} JSON 语法错误: {exc}") from exc

    if not isinstance(raw, dict):
        raise ProfileValidationError(f"{spec_path} 必须为 JSON 对象")

    try:
        spec = ProfileSpec.model_validate(raw)
    except ValidationError as exc:
        raise ProfileValidationError(f"{spec_path} Schema 校验失败:\n{exc}") from exc

    if spec.id != resolved_dir.name:
        raise ProfileValidationError(
            f"profile.json 的 id={spec.id!r} 与目录名 {resolved_dir.name!r} 不一致"
        )

    analysis_text = load_profile_prompt(resolved_dir, spec.analysis_prompt)
    enrichment_text = load_profile_prompt(resolved_dir, spec.enrichment_prompt)

    return ProcessingProfile(
        spec=spec,
        profile_dir=resolved_dir,
        analysis_prompt_text=analysis_text,
        enrichment_prompt_text=enrichment_text,
    )


def load_all_profiles(base_dir: Path | None = None) -> dict[str, ProcessingProfile]:
    """扫描并加载目录下全部合法 Profile，返回 {profile_id: ProcessingProfile}。"""
    root = resolve_profiles_dir(base_dir)
    if not root.is_dir():
        raise ProfileValidationError(f"profiles 目录不存在: {root}")

    profiles: dict[str, ProcessingProfile] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        profile = load_profile(entry)
        profiles[profile.id] = profile

    if not profiles:
        raise ProfileValidationError(f"profiles 目录下未找到任何有效 Profile: {root}")
    return profiles


def resolve_effective_weights(
    profile: ProcessingProfile | None,
    *,
    overrides: Mapping[str, object] | None = None,
) -> tuple[float, float, float, float]:
    """解析某条目的有效四维权重：settings.yaml 覆写 > profile.default_weights > 全局默认。"""
    if profile is not None and overrides and profile.id in overrides:
        ov = overrides[profile.id]
        ov_weights = getattr(ov, "weights", None)
        if ov_weights is not None:
            return ov_weights.as_tuple()
    if profile is not None:
        return profile.default_weights.as_tuple()
    return (0.35, 0.25, 0.20, 0.20)
