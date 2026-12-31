"""全流水线共享的数据契约与强类型事件定义（Python >=3.10 兼容）。"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields
from typing import Any, ClassVar, Literal

Tier = Literal["T1", "T2", "T3", "T4"]
Section = Literal["ai", "tech", "github"]
SectionHint = Literal["ai", "tech", "mixed", "github"]

SCHEMA_VERSION = 1

TIER_TO_SOURCE_TYPE: dict[str, str] = {
    "T1": "一手",
    "T2": "分析",
    "T3": "社区",
    "T4": "中文补漏",
}


def _filter_known_fields(cls: type[Any], data: dict[str, Any]) -> dict[str, Any]:
    """过滤掉未知多余字段，确保历史/未来版本反序列化向后兼容。"""
    known = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in known}


# ==================== 强类型不可变事件契约（Event Sourcing） ====================


class BaseEvent:
    """所有不可变事实事件的基类，强制具备注册事件名与 schema_version。"""

    event_type: ClassVar[str]
    schema_version: int

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)  # type: ignore[arg-type]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> BaseEvent:
        if not isinstance(payload, dict):
            raise TypeError(f"Event payload must be a dict, got {type(payload).__name__}")
        filtered = _filter_known_fields(cls, payload)
        return cls(**filtered)


@dataclass(frozen=True)
class SourceChecked(BaseEvent):
    """单次信源抓取/新鲜度检查事实。"""

    event_type: ClassVar[str] = "source.checked"

    source_id: str
    ok: bool
    candidates: int = 0
    latency_ms: int = 0
    stale: bool = False
    newest_item_at: str | None = None
    error: str | None = None
    schema_version: int = SCHEMA_VERSION


@dataclass(frozen=True)
class IssueGenerated(BaseEvent):
    """单期早报成稿与快照落盘事实。"""

    event_type: ClassVar[str] = "issue.generated"

    date: str
    items_count: int
    first_hand_ratio: float
    critic_fixes: int = 0
    snapshot_path: str = ""
    schema_version: int = SCHEMA_VERSION


@dataclass(frozen=True)
class ItemPublished(BaseEvent):
    """单条入选内容发布事实（用于去重与溯源）。"""

    event_type: ClassVar[str] = "issue.item_published"

    canonical_url: str
    title_original: str
    title_zh: str
    section: Section
    source_id: str
    tier: Tier
    event_cluster: str = ""
    schema_version: int = SCHEMA_VERSION


@dataclass(frozen=True)
class DeliveryAttempted(BaseEvent):
    """单次投递通道（邮件/PushPlus）尝试事实。"""

    event_type: ClassVar[str] = "delivery.attempted"

    channel: str
    ok: bool
    error: str | None = None
    schema_version: int = SCHEMA_VERSION


EVENT_TYPE_MAP: dict[str, type[BaseEvent]] = {
    SourceChecked.event_type: SourceChecked,
    IssueGenerated.event_type: IssueGenerated,
    ItemPublished.event_type: ItemPublished,
    DeliveryAttempted.event_type: DeliveryAttempted,
}


def parse_event_payload(event_type: str, payload: dict[str, Any]) -> BaseEvent:
    """按注册表反序列化事件载荷：忽略未知多余字段、缺失可选字段补默认、拒绝未注册类型。"""
    event_cls = EVENT_TYPE_MAP.get(event_type)
    if event_cls is None:
        raise ValueError(f"Unregistered event type: {event_type!r}")
    return event_cls.from_payload(payload)


@dataclass(frozen=True)
class EventRecord:
    """JSONL 中的完整事件信封记录。"""

    event_id: str
    run_id: str
    date: str
    ts: str
    type: str
    event: BaseEvent
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "date": self.date,
            "ts": self.ts,
            "type": self.type,
            "schema_version": self.schema_version,
            "payload": self.event.to_payload(),
        }


# ==================== 流水线业务数据契约 ====================


@dataclass
class Candidate:
    """采集与归一化后的候选元数据。"""

    id: str
    source_id: str
    source_name: str
    tier: Tier
    section_hint: SectionHint
    title: str
    url: str
    canonical_url: str
    published_at: str  # Asia/Shanghai ISO-8601
    description: str = ""  # 纯文本 <= 400 字
    full_text: str | None = None  # Enrich 阶段补全 <= 3000 字
    enrich_fallback: bool = False
    native_score: float | None = None
    collected_at: str = ""
    lang: str = "en"
    is_supplement: bool = False
    source_weight: float = 1.0


def _is_valid_finite_score(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    num = float(value)
    return not (math.isnan(num) or math.isinf(num))


@dataclass
class ScoredItem:
    """全局/分桶打分与事件聚类结果（严格区分 0.0 有效低分与 None 解析失败）。"""

    candidate: Candidate
    importance: float | None
    first_handedness: float | None
    novelty: float | None
    relevance: float | None
    section: Section
    event_cluster: str
    keep_with_reason: str = ""
    resonance_count: int = 1  # 同事件被多少独立源覆盖
    profile_id: str = ""
    weights: tuple[float, float, float, float] | None = None
    parse_failed: bool = False

    @property
    def final_score(self) -> float | None:
        if self.parse_failed:
            return None
        dims = (self.importance, self.first_handedness, self.novelty, self.relevance)
        if any(not _is_valid_finite_score(d) for d in dims):
            return None
        w_imp, w_fh, w_nov, w_rel = self.weights or (0.35, 0.25, 0.20, 0.20)
        base = (
            w_imp * float(self.importance)  # type: ignore[arg-type]
            + w_fh * float(self.first_handedness)  # type: ignore[arg-type]
            + w_nov * float(self.novelty)  # type: ignore[arg-type]
            + w_rel * float(self.relevance)  # type: ignore[arg-type]
        )
        return max(0.0, min(5.0, base))

    @property
    def ranking_score(self) -> float | None:
        """过线候选排序分：仅用于阈值通过后的优先级微调，绝不污染 final_score 0-5 质量分物理含义。"""
        score = self.final_score
        if score is None:
            return None
        raw_w = self.candidate.source_weight
        weight = float(raw_w) if (_is_valid_finite_score(raw_w) and float(raw_w) > 0.0) else 1.0
        return score * weight

    @property
    def source_type(self) -> str:
        return TIER_TO_SOURCE_TYPE.get(self.candidate.tier, "社区")


@dataclass
class DigestItem:
    """最终成稿条目（供 Markdown / 邮件 / 网页独立主题渲染）。"""

    id: str
    section: Section
    title_zh: str
    title_original: str
    lang: str
    source_name: str
    source_type: str
    published_at_display: str
    summary: str
    why: str
    canonical_url: str
    is_supplement: bool = False
    event_cluster: str = ""

    @property
    def display_title(self) -> str:
        if self.lang == "zh" or not self.title_original:
            return self.title_zh or self.title_original
        return f"{self.title_zh}（{self.title_original}）"


@dataclass
class HealthSummary:
    """每期文末 1 行系统自检摘要。"""

    status_label: str = "正常"
    sources_ok: int = 0
    sources_total: int = 0
    critic_fixes: int = 0
    elapsed_seconds: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class DigestReport:
    """单期完整早报对象（对应 archive/YYYY-MM/YYYY-MM-DD.json 强契约快照）。"""

    date: str
    schema_version: int = SCHEMA_VERSION
    brief: list[str] = field(default_factory=list)
    ai_items: list[DigestItem] = field(default_factory=list)
    tech_items: list[DigestItem] = field(default_factory=list)
    github_items: list[DigestItem] = field(default_factory=list)
    trend_text: str | None = None
    page_url: str | None = None
    first_hand_ratio: float = 0.0
    health: HealthSummary | None = None

    @property
    def total_items(self) -> int:
        return len(self.ai_items) + len(self.tech_items) + len(self.github_items)

    @property
    def all_items(self) -> list[DigestItem]:
        return [*self.ai_items, *self.tech_items, *self.github_items]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DigestReport:
        health_raw = data.get("health")
        return cls(
            date=str(data["date"]),
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            brief=list(data.get("brief", [])),
            ai_items=[
                DigestItem(**_filter_known_fields(DigestItem, item))
                for item in data.get("ai_items", [])
            ],
            tech_items=[
                DigestItem(**_filter_known_fields(DigestItem, item))
                for item in data.get("tech_items", [])
            ],
            github_items=[
                DigestItem(**_filter_known_fields(DigestItem, item))
                for item in data.get("github_items", [])
            ],
            trend_text=data.get("trend_text"),
            page_url=data.get("page_url"),
            first_hand_ratio=float(data.get("first_hand_ratio", 0.0)),
            health=(
                HealthSummary(**_filter_known_fields(HealthSummary, health_raw))
                if isinstance(health_raw, dict)
                else None
            ),
        )
