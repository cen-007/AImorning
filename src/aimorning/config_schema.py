"""AImorning v2 四段式配置强校验 Schema（Pydantic v2, extra="forbid", Python >=3.10）。

设计契约：
1. config/settings.yaml 顶层严格收敛为 schema_version=2 + collection/processing/digest/runtime；
2. 所有配置模型启用 extra="forbid"，拼错键名或残留 v1 废弃顶层键立即报明确错误；
3. ${ENV_VAR} 展开将未定义与空字符串 ""（含纯空白）统一判为缺失；提供 restore_env_refs 防止明文写盘；
4. digest.locale 统一归口简体中文 zh-CN，锁死固定界面文案。
"""

from __future__ import annotations

import copy
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

CONFIG_SCHEMA_VERSION = 2

DEPRECATED_V1_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {
        "timezone",
        "llm",
        "weekday",
        "weekend",
        "windows",
        "collect",
        "enrich",
        "signals",
        "select",
        "health",
        "shortfall",
        "retention",
        "dedupe",
        "write_guardrails",
        "render",
        "deliver",
        "smtp",
        "resend",
        "pushplus",
        "logging",
    }
)

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

# 运行时由 LLMRouter 动态填充的模板占位符（非系统环境变量，expand_env_vars 不判缺失）
RUNTIME_PLACEHOLDERS: frozenset[str] = frozenset({"RUN_SESSION_ID"})

_ZH_LOCALE_ALIASES: frozenset[str] = frozenset(
    {"zh", "zh-cn", "zh_cn", "zh-hans", "zh_hans", "zh-hans-cn", "zh_hans_cn"}
)


class ConfigValidationError(ValueError):
    """配置文件不满足 v2 强 Schema 契约时抛出的清晰异常。"""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ==================== Locale 归一化与固定文案锁死 ====================


@dataclass(frozen=True)
class LocaleLabels:
    locale: str = "zh-CN"
    brief_title: str = "今日速览"
    section_ai: str = "AI"
    section_tech: str = "科技创新"
    section_github: str = "GitHub"
    trend_title: str = "趋势观察"
    why_label: str = "为什么值得看："
    original_link_label: str = "原文"
    web_archive_label: str = "网页版存档"
    supplement_badge: str = "补位"


_ZH_CN_LABELS = LocaleLabels()


def normalize_locale(raw: str) -> Literal["zh-CN"]:
    """将 zh / zh-CN / zh-Hans 统一归口为简体中文 zh-CN；拒绝未支持语言。"""
    cleaned = str(raw or "").strip().lower()
    if cleaned in _ZH_LOCALE_ALIASES:
        return "zh-CN"
    raise ValueError(
        f"Unsupported digest.locale={raw!r}; v2 当前仅支持简体中文 (zh / zh-CN / zh-Hans)"
    )


def get_locale_labels(locale: str = "zh-CN") -> LocaleLabels:
    normalize_locale(locale)
    return _ZH_CN_LABELS


# ==================== ${ENV_VAR} 展开与占位符还原 ====================


def collect_env_refs(
    raw: Any,
    _path: tuple[str | int, ...] = (),
) -> dict[tuple[str | int, ...], str]:
    """记录原始配置树中所有包含 ${ENV_VAR} 占位符的叶子路径与原文。"""
    refs: dict[tuple[str | int, ...], str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            refs.update(collect_env_refs(v, (*_path, str(k))))
    elif isinstance(raw, list):
        for idx, item in enumerate(raw):
            refs.update(collect_env_refs(item, (*_path, idx)))
    elif isinstance(raw, str) and _ENV_VAR_RE.search(raw):
        refs[_path] = raw
    return refs


def expand_env_vars(
    raw: Any,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[Any, list[str]]:
    """递归展开 ${ENV_VAR}；未设置或空字符串/纯空白均记录为缺失变量。"""
    source = env if env is not None else os.environ
    missing: set[str] = set()

    def _walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [_walk(item) for item in node]
        if isinstance(node, str) and _ENV_VAR_RE.search(node):
            def _replace(match: re.Match[str]) -> str:
                var_name = match.group(1)
                if var_name in RUNTIME_PLACEHOLDERS:
                    return match.group(0)
                val = str(source.get(var_name) or "").strip()
                if not val:
                    missing.add(var_name)
                    return match.group(0)
                return val

            return _ENV_VAR_RE.sub(_replace, node)
        return node

    return _walk(raw), sorted(missing)


def restore_env_refs(
    data: Any,
    env_refs: Mapping[tuple[str | int, ...], str],
) -> Any:
    """写回配置文件前按原路径还原 ${ENV_VAR} 占位符，防止明文密钥落盘。"""
    restored = copy.deepcopy(data)
    for path, original_expr in env_refs.items():
        if not path:
            continue
        cursor: Any = restored
        valid = True
        for step in path[:-1]:
            if isinstance(cursor, dict) and step in cursor:
                cursor = cursor[step]
            elif isinstance(cursor, list) and isinstance(step, int) and 0 <= step < len(cursor):
                cursor = cursor[step]
            else:
                valid = False
                break
        if not valid:
            continue
        last = path[-1]
        if isinstance(cursor, dict) and last in cursor:
            cursor[last] = original_expr
        elif isinstance(cursor, list) and isinstance(last, int) and 0 <= last < len(cursor):
            cursor[last] = original_expr
    return restored


# ==================== 四段式 settings.yaml Schema ====================


class WindowsConfig(_StrictModel):
    primary_hours: int = Field(default=24, ge=1, le=168)
    supplement_hours: int = Field(default=48, ge=1, le=336)

    @model_validator(mode="after")
    def _check_window_order(self) -> WindowsConfig:
        if self.supplement_hours < self.primary_hours:
            raise ValueError("supplement_hours must be >= primary_hours")
        return self


class FetchConfig(_StrictModel):
    per_source_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    total_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    max_workers: int = Field(default=6, ge=1, le=32)
    description_max_chars: int = Field(default=400, ge=50, le=4000)


class SignalsConfig(_StrictModel):
    hn_top_n: int = Field(default=30, ge=1, le=100)
    hn_min_points: int = Field(default=100, ge=0)
    lobsters_top_n: int = Field(default=15, ge=1, le=100)
    techmeme_top_n: int = Field(default=20, ge=1, le=100)
    hf_daily_top_n: int = Field(default=20, ge=1, le=100)
    github_daily_top_n: int = Field(default=10, ge=1, le=50)
    github_weekly_top_n: int = Field(default=10, ge=1, le=50)
    per_source_max_candidates: int = Field(default=5, ge=1, le=50)


class EnrichConfig(_StrictModel):
    max_chars: int = Field(default=3000, ge=200, le=20000)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    github_stale_days: int = Field(default=180, ge=1, le=3650)


class CollectionConfig(_StrictModel):
    windows: WindowsConfig = Field(default_factory=WindowsConfig)
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    signals: SignalsConfig = Field(default_factory=SignalsConfig)
    enrich: EnrichConfig = Field(default_factory=EnrichConfig)


class LLMProviderConfig(_StrictModel):
    name: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    api_key_env: str = Field(default="LLM_API_KEY", min_length=1)
    fallback_api_key_envs: tuple[str, ...] = ()
    headers: dict[str, str] = Field(default_factory=dict)
    supports_json_object: Literal["auto", "true", "false"] = "auto"
    timeout_seconds: float = Field(default=90.0, gt=0, le=600)

    @field_validator("supports_json_object", mode="before")
    @classmethod
    def _norm_supports_json(cls, v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v).strip().lower()


def _default_providers() -> list[LLMProviderConfig]:
    return [
        LLMProviderConfig(
            name="opencode_go",
            base_url="https://opencode.ai/zen/go/v1",
            model="deepseek-v4.1-flash",
            api_key_env="LLM_API_KEY",
            fallback_api_key_envs=("DEEPSEEK_API_KEY",),
            headers={"x-opencode-session": "${RUN_SESSION_ID}"},
            supports_json_object="auto",
            timeout_seconds=90.0,
        )
    ]


class LLMConfig(_StrictModel):
    providers: list[LLMProviderConfig] = Field(default_factory=_default_providers, min_length=1)
    critic_enabled: bool = False
    critic_model: str = Field(default="deepseek-v4.1-flash", min_length=1)
    max_candidates: int = Field(default=70, ge=5, le=300)
    max_tokens_score: int = Field(default=16384, ge=512, le=65536)
    max_tokens_write: int = Field(default=16384, ge=512, le=65536)
    temperature_score: float = Field(default=0.1, ge=0.0, le=2.0)
    temperature_write: float = Field(default=0.3, ge=0.0, le=2.0)
    temperature_critic: float = Field(default=0.1, ge=0.0, le=2.0)
    circuit_breaker_threshold: int = Field(default=2, ge=1, le=5)
    max_retries_per_provider: int = Field(default=1, ge=0, le=2)

    @model_validator(mode="after")
    def _check_unique_provider_names(self) -> LLMConfig:
        names = [p.name for p in self.providers]
        if len(names) != len(set(names)):
            raise ValueError(f"processing.llm.providers 存在重复名称: {names}")
        return self

    @property
    def primary_provider(self) -> LLMProviderConfig:
        return self.providers[0]


class DedupeConfig(_StrictModel):
    title_similarity: float = Field(default=0.88, ge=0.5, le=1.0)
    token_jaccard: float = Field(default=0.75, ge=0.3, le=1.0)
    tracking_params: tuple[str, ...] = (
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "igshid",
    )


class MinMaxQuota(_StrictModel):
    min: int = Field(ge=0, le=50)
    max: int = Field(ge=1, le=50)

    @model_validator(mode="after")
    def _check_bounds(self) -> MinMaxQuota:
        if self.max < self.min:
            raise ValueError("quota max must be >= min")
        return self


class GitHubQuota(_StrictModel):
    count: int = Field(default=5, ge=0, le=30)


class WeekdayQuotaConfig(_StrictModel):
    ai: MinMaxQuota = Field(default_factory=lambda: MinMaxQuota(min=6, max=8))
    tech: MinMaxQuota = Field(default_factory=lambda: MinMaxQuota(min=5, max=7))
    github: GitHubQuota = Field(default_factory=GitHubQuota)


class WeekendQuotaConfig(_StrictModel):
    per_section: MinMaxQuota = Field(default_factory=lambda: MinMaxQuota(min=3, max=5))
    total_max: int = Field(default=10, ge=1, le=30)


class SelectConfig(_StrictModel):
    min_final_score: float = Field(default=3.0, ge=0.0, le=5.0)
    min_importance: float = Field(default=3.0, ge=0.0, le=5.0)
    t4_max_per_day: int = Field(default=2, ge=0, le=10)
    per_source_max_weekday: int = Field(default=3, ge=1, le=20)
    per_source_max_weekend: int = Field(default=2, ge=1, le=20)
    supplement_tiers: tuple[Literal["T1", "T2", "T3", "T4"], ...] = ("T2", "T3")
    first_handedness_target: float = Field(default=0.60, ge=0.0, le=1.0)
    weekday: WeekdayQuotaConfig = Field(default_factory=WeekdayQuotaConfig)
    weekend: WeekendQuotaConfig = Field(default_factory=WeekendQuotaConfig)


class WriteGuardrailsConfig(_StrictModel):
    summary_min_chars: int = Field(default=40, ge=10, le=300)
    summary_max_chars: int = Field(default=180, ge=40, le=1000)
    why_max_chars: int = Field(default=65, ge=15, le=300)

    @model_validator(mode="after")
    def _check_summary_bounds(self) -> WriteGuardrailsConfig:
        if self.summary_max_chars < self.summary_min_chars:
            raise ValueError("summary_max_chars must be >= summary_min_chars")
        return self


from aimorning.profiles import ScoreWeights


class ProfileOverrideConfig(_StrictModel):
    min_final_score: float | None = Field(default=None, ge=0.0, le=5.0)
    min_importance: float | None = Field(default=None, ge=0.0, le=5.0)
    topic_dedup: bool | None = None
    weights: ScoreWeights | None = None


class ProcessingConfig(_StrictModel):
    llm: LLMConfig = Field(default_factory=LLMConfig)
    dedupe: DedupeConfig = Field(default_factory=DedupeConfig)
    select: SelectConfig = Field(default_factory=SelectConfig)
    write_guardrails: WriteGuardrailsConfig = Field(default_factory=WriteGuardrailsConfig)
    profiles: dict[str, ProfileOverrideConfig] = Field(default_factory=dict)


class SynthesisConfig(_StrictModel):
    brief_mode: Literal["extractive_llm", "off"] = "extractive_llm"
    trend_mode: Literal["auto", "always", "off"] = "auto"


class RenderConfig(_StrictModel):
    site_theme: str = Field(default="site", min_length=1)
    email_max_bytes: int = Field(default=102400, ge=10240, le=524288)
    generate_rss: bool = True


class SmtpConfig(_StrictModel):
    host: str = Field(default="smtp.qq.com", min_length=1)
    port: int = Field(default=465, ge=1, le=65535)
    timeout_seconds: float = Field(default=25.0, gt=0, le=120)


class ResendConfig(_StrictModel):
    endpoint: str = Field(default="https://api.resend.com/emails", min_length=1)
    from_address: str = Field(default="AImorning <onboarding@resend.dev>", min_length=1)


class PushPlusConfig(_StrictModel):
    endpoint: str = Field(default="https://www.pushplus.plus/send", min_length=1)
    mode: Literal["summary_link"] = "summary_link"
    retry: int = Field(default=2, ge=0, le=5)


class DeliverConfig(_StrictModel):
    email_provider: Literal["qq_smtp", "resend"] = "qq_smtp"
    site_base_url: str = ""
    repo_slug: str = ""
    smtp: SmtpConfig = Field(default_factory=SmtpConfig)
    resend: ResendConfig = Field(default_factory=ResendConfig)
    pushplus: PushPlusConfig = Field(default_factory=PushPlusConfig)


class DigestConfig(_StrictModel):
    locale: Literal["zh-CN"] = "zh-CN"
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)
    render: RenderConfig = Field(default_factory=RenderConfig)
    deliver: DeliverConfig = Field(default_factory=DeliverConfig)

    @field_validator("locale", mode="before")
    @classmethod
    def _norm_locale(cls, v: Any) -> str:
        return normalize_locale(str(v))


class HealthConfig(_StrictModel):
    consecutive_fail_alert: int = Field(default=3, ge=1, le=30)
    zero_output_days_alert: int = Field(default=7, ge=1, le=60)


class ShortfallConfig(_StrictModel):
    weekday_min_total: int = Field(default=12, ge=1, le=50)
    abort_min_total_candidates: int = Field(default=5, ge=1, le=50)


class RetentionConfig(_StrictModel):
    scan_days: int = Field(default=90, ge=7, le=3650)
    seen_days: int = Field(default=7, ge=1, le=90)
    health_days: int = Field(default=7, ge=1, le=90)


class LoggingConfig(_StrictModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class RuntimeConfig(_StrictModel):
    timezone: str = Field(default="Asia/Shanghai", min_length=1)
    health: HealthConfig = Field(default_factory=HealthConfig)
    shortfall: ShortfallConfig = Field(default_factory=ShortfallConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


class AppConfig(_StrictModel):
    """AImorning v2 顶层强类型配置模型（四段式，禁止任何未知键或废弃 v1 键）。"""

    schema_version: Literal[2] = CONFIG_SCHEMA_VERSION
    collection: CollectionConfig
    processing: ProcessingConfig
    digest: DigestConfig
    runtime: RuntimeConfig

    @classmethod
    def from_raw_dict(
        cls,
        raw: Any,
        *,
        env: Mapping[str, str] | None = None,
    ) -> AppConfig:
        if not isinstance(raw, dict) or not raw:
            raise ConfigValidationError("settings.yaml 必须为非空 YAML 映射对象")

        legacy_keys = sorted(k for k in raw.keys() if k in DEPRECATED_V1_TOP_LEVEL_KEYS)
        if legacy_keys:
            raise ConfigValidationError(
                f"检测到已废弃的 v1 顶层配置键: {', '.join(legacy_keys)}。"
                "请迁移至 schema_version: 2 的四段式结构（collection / processing / digest / runtime）。"
            )

        expanded, _ = expand_env_vars(raw, env=env)
        try:
            return cls.model_validate(expanded)
        except ValidationError as exc:
            raise ConfigValidationError(f"settings.yaml Schema 校验失败:\n{exc}") from exc


# ==================== sources.yaml Schema ====================


class SourceConfig(_StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    batch: int | None = Field(default=None, ge=1, le=10)
    tier: Literal["T1", "T2", "T3", "T4"]
    weight: float = Field(default=1.0, gt=0.0, le=5.0)
    section: Literal["ai", "tech", "mixed", "github"]
    adapter: str = Field(min_length=1)
    extractor: str | None = Field(default=None, min_length=1)
    profile: str | None = Field(default=None, min_length=1)
    url: str = Field(min_length=1)
    enabled: bool = False
    max_candidates: int = Field(default=5, ge=1, le=50)
    expected_max_stale_days: int | None = Field(default=None, ge=1, le=365)
    lang: str = Field(default="en", min_length=1)
    verified_at: str | None = None
    role: Literal["radar"] | None = None

    @field_validator("adapter")
    @classmethod
    def _check_registered_adapter(cls, v: str) -> str:
        from aimorning.registries import DEFAULT_ADAPTER_REGISTRY

        if not DEFAULT_ADAPTER_REGISTRY.has(v):
            registered = ", ".join(DEFAULT_ADAPTER_REGISTRY.names())
            raise ValueError(
                f"source adapter {v!r} 未注册（可用: {registered}）"
            )
        return v

    @field_validator("extractor")
    @classmethod
    def _check_registered_extractor(cls, v: str | None) -> str | None:
        if v is None:
            return None
        from aimorning.registries import DEFAULT_EXTRACTOR_REGISTRY

        if not DEFAULT_EXTRACTOR_REGISTRY.has(v):
            registered = ", ".join(DEFAULT_EXTRACTOR_REGISTRY.names())
            raise ValueError(
                f"source extractor {v!r} 未注册（可用: {registered}）"
            )
        return v

    @field_validator("url")
    @classmethod
    def _check_http_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError(f"source url must start with http:// or https://, got {v!r}")
        return v


class SourcesConfig(_StrictModel):
    sources: list[SourceConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_unique_ids(self) -> SourcesConfig:
        seen: set[str] = set()
        dups: list[str] = []
        for s in self.sources:
            if s.id in seen:
                dups.append(s.id)
            seen.add(s.id)
        if dups:
            raise ValueError(f"sources.yaml 存在重复的信源 id: {', '.join(sorted(set(dups)))}")
        return self


# ==================== 加载与 validate-config 统一入口 ====================


def _read_yaml_raw(path: Path) -> Any:
    if not path.is_file():
        raise ConfigValidationError(f"配置文件不存在: {path}")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigValidationError(f"{path} YAML 语法错误: {exc}") from exc


def load_app_config(
    path: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> AppConfig:
    raw = _read_yaml_raw(path)
    return AppConfig.from_raw_dict(raw, env=env)


def load_sources_config(
    path: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> SourcesConfig:
    raw = _read_yaml_raw(path)
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"{path} 必须为 YAML 映射对象")
    expanded, _ = expand_env_vars(raw, env=env)
    try:
        return SourcesConfig.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigValidationError(f"sources.yaml Schema 校验失败:\n{exc}") from exc


@dataclass(frozen=True)
class ConfigValidationReport:
    ok: bool
    schema_version: int | None = None
    locale: str | None = None
    sources_total: int = 0
    sources_enabled: int = 0
    missing_env: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _check_runtime_credentials(
    app_cfg: AppConfig,
    env: Mapping[str, str],
) -> list[str]:
    missing: list[str] = []

    def _has(key: str) -> bool:
        return bool(str(env.get(key) or "").strip())

    has_any_llm_key = any(
        _has(key)
        for p in app_cfg.processing.llm.providers
        for key in (p.api_key_env, *p.fallback_api_key_envs)
    )
    if not has_any_llm_key:
        missing.append(app_cfg.processing.llm.primary_provider.api_key_env)

    provider = str(env.get("EMAIL_PROVIDER") or app_cfg.digest.deliver.email_provider).strip().lower()
    if provider == "qq_smtp":
        if not _has("QQ_SMTP_USER"):
            missing.append("QQ_SMTP_USER")
        if not _has("QQ_SMTP_AUTH_CODE"):
            missing.append("QQ_SMTP_AUTH_CODE")
    elif provider == "resend":
        if not _has("RESEND_API_KEY"):
            missing.append("RESEND_API_KEY")
        if not (_has("MAIL_TO") or _has("QQ_SMTP_USER")):
            missing.append("MAIL_TO")

    if not _has("PUSHPLUS_TOKEN"):
        missing.append("PUSHPLUS_TOKEN")

    return missing


def validate_config_dir(
    config_dir: Path,
    *,
    check_env: bool = False,
    env: Mapping[str, str] | None = None,
    profiles_dir: Path | None = None,
) -> ConfigValidationReport:
    """零网络、零 Token 强校验 config/settings.yaml、config/sources.yaml 与 profiles/。"""
    source_env = env if env is not None else os.environ
    errors: list[str] = []
    missing_env: list[str] = []
    app_cfg: AppConfig | None = None
    sources_cfg: SourcesConfig | None = None

    settings_path = config_dir / "settings.yaml"
    sources_path = config_dir / "sources.yaml"

    try:
        raw_settings = _read_yaml_raw(settings_path)
        _, missing_in_settings = expand_env_vars(raw_settings, env=source_env)
        if check_env:
            missing_env.extend(missing_in_settings)
        app_cfg = AppConfig.from_raw_dict(raw_settings, env=source_env)
    except ConfigValidationError as exc:
        errors.append(str(exc))

    try:
        raw_sources = _read_yaml_raw(sources_path)
        expanded_sources, missing_in_sources = expand_env_vars(raw_sources, env=source_env)
        if check_env:
            missing_env.extend(missing_in_sources)
        if not isinstance(expanded_sources, dict):
            raise ConfigValidationError(f"{sources_path} 必须为 YAML 映射对象")
        sources_cfg = SourcesConfig.model_validate(expanded_sources)
    except (ConfigValidationError, ValidationError) as exc:
        errors.append(f"sources.yaml Schema 校验失败: {exc}")

    # 校验 Processing Profiles 自身以及 settings.yaml / sources.yaml 对 profile_id 的引用
    from aimorning.profiles import ProfileSecurityError, ProfileValidationError, load_all_profiles

    loaded_profiles = None
    try:
        loaded_profiles = load_all_profiles(profiles_dir)
    except (ProfileValidationError, ProfileSecurityError) as exc:
        errors.append(f"profiles 校验失败: {exc}")

    if loaded_profiles is not None:
        if app_cfg is not None:
            for pid in sorted(app_cfg.processing.profiles.keys()):
                if pid not in loaded_profiles:
                    errors.append(
                        f"settings.yaml processing.profiles 引用了不存在的 profile: {pid!r}"
                    )
        if sources_cfg is not None:
            for src in sources_cfg.sources:
                if src.profile is None:
                    continue
                if src.profile not in loaded_profiles:
                    errors.append(
                        f"sources.yaml 信源 {src.id!r} 引用了不存在的 profile: {src.profile!r}"
                    )
                elif src.section != "mixed" and loaded_profiles[src.profile].section != src.section:
                    errors.append(
                        f"sources.yaml 信源 {src.id!r} (section={src.section}) "
                        f"与 profile {src.profile!r} (section={loaded_profiles[src.profile].section}) 板块冲突"
                    )

    if check_env and app_cfg is not None:
        missing_env.extend(_check_runtime_credentials(app_cfg, source_env))

    missing_unique = sorted(set(missing_env))
    if check_env and missing_unique:
        errors.append(f"缺少必需环境变量（含空字符串）: {', '.join(missing_unique)}")

    return ConfigValidationReport(
        ok=len(errors) == 0,
        schema_version=app_cfg.schema_version if app_cfg is not None else None,
        locale=app_cfg.digest.locale if app_cfg is not None else None,
        sources_total=len(sources_cfg.sources) if sources_cfg is not None else 0,
        sources_enabled=sum(1 for s in sources_cfg.sources if s.enabled) if sources_cfg is not None else 0,
        missing_env=missing_unique,
        errors=errors,
    )
