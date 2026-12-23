"""个人关键词偏好规则引擎（+ 加权 / ! 硬排除 / track 热点追踪 / @ 主题上限）。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class KeywordRules:
    boost: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    track: tuple[str, ...] = ()
    topic_max_items: int = 2
    boost_bonus: float = 0.35

    @classmethod
    def from_dict(cls, data: dict) -> KeywordRules:
        return cls(
            boost=tuple(str(x).strip() for x in data.get("boost", []) if str(x).strip()),
            exclude=tuple(str(x).strip() for x in data.get("exclude", []) if str(x).strip()),
            track=tuple(str(x).strip() for x in data.get("track", []) if str(x).strip()),
            topic_max_items=int(data.get("topic_max_items", 2)),
            boost_bonus=float(data.get("boost_bonus", 0.35)),
        )


@dataclass(frozen=True)
class KeywordEvaluation:
    excluded: bool = False
    excluded_by: str | None = None
    boosted_by: list[str] = field(default_factory=list)
    tracked_by: list[str] = field(default_factory=list)
    score_bonus: float = 0.0


def evaluate_text(text: str, rules: KeywordRules) -> KeywordEvaluation:
    """对标题+摘要文本应用个人关键词规则（大小写不敏感）。"""
    lowered = text.lower()
    for term in rules.exclude:
        if term.lower() in lowered:
            return KeywordEvaluation(excluded=True, excluded_by=term)

    boosted = [term for term in rules.boost if term.lower() in lowered]
    tracked = [term for term in rules.track if term.lower() in lowered]
    bonus = rules.boost_bonus if boosted else 0.0
    return KeywordEvaluation(
        excluded=False,
        boosted_by=boosted,
        tracked_by=tracked,
        score_bonus=bonus,
    )
