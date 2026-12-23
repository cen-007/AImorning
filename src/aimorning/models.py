"""全流水线共享的数据契约（强 schema 序列化，作为 Markdown / 邮件 / 网页的唯一渲染源）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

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


@dataclass
class ScoredItem:
    """全局单次打分与事件聚类结果。"""

    candidate: Candidate
    importance: float
    first_handedness: float
    novelty: float
    relevance: float
    section: Section
    event_cluster: str
    keep_with_reason: str = ""
    resonance_count: int = 1  # 同事件被多少独立源覆盖
    keyword_bonus: float = 0.0
    force_tracked: bool = False

    @property
    def final_score(self) -> float:
        base = (
            0.35 * self.importance
            + 0.25 * self.first_handedness
            + 0.20 * self.novelty
            + 0.20 * self.relevance
        )
        return min(5.0, base + self.keyword_bonus)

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
    evolution_badge: str = ""  # 例如：首发 / 多源共振 / 进展更新
    tags: list[str] = field(default_factory=list)
    topic_id: str | None = None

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
            ai_items=[DigestItem(**item) for item in data.get("ai_items", [])],
            tech_items=[DigestItem(**item) for item in data.get("tech_items", [])],
            github_items=[DigestItem(**item) for item in data.get("github_items", [])],
            trend_text=data.get("trend_text"),
            page_url=data.get("page_url"),
            first_hand_ratio=float(data.get("first_hand_ratio", 0.0)),
            health=HealthSummary(**health_raw) if isinstance(health_raw, dict) else None,
        )
