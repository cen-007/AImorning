"""长文结构化采样（Head + Middle + Tail）与网页正文低质/反爬检测纯函数。"""

from __future__ import annotations

import html
import re

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

# 反爬/JS 禁用/付费墙假成功页特征（仅在短文本 <800 字时触发，避免误杀讨论此类话题的长技术文）
LOW_QUALITY_EXTRACT_MARKERS: tuple[str, ...] = (
    "javascript is disabled",
    "please enable javascript",
    "javascript is required",
    "enable javascript and cookies",
    "checking if the site connection is secure",
    "verify you are human",
    "just a moment",
    "subscribe to continue reading",
    "access to this page has been denied",
)
LOW_QUALITY_CHECK_MAX_CHARS = 800


def strip_html_and_whitespace(raw: str | None) -> str:
    """清除 HTML 脚本/样式与标签、反转义实体并压缩空白（不截断）。"""
    if not raw:
        return ""
    no_script = _SCRIPT_STYLE_RE.sub(" ", raw)
    no_tags = _TAG_RE.sub(" ", no_script)
    return _WS_RE.sub(" ", html.unescape(no_tags)).strip()


def sample_long_text(
    text: str,
    max_chars: int = 3000,
    *,
    head_ratio: float = 0.50,
    middle_ratio: float = 0.25,
) -> str:
    """Head + Middle + Tail 结构化长文采样。

    - 短文（len <= max_chars）原样返回，不插入截断标记；
    - 长文保留首段（默认 50%）、中段（25%）与尾段（25%），并附带显式截断提示，
      保证总长度严格 <= max_chars，根治前段截断丢失文末基准/结论的盲区。
    """
    cleaned = text.strip()
    if max_chars <= 0 or not cleaned:
        return ""

    orig_len = len(cleaned)
    if orig_len <= max_chars:
        return cleaned

    marker = f"[已截断：原文共 {orig_len} 字，已保留首/中/尾关键段]"
    sep = "\n...\n"
    overhead = len(sep) * 2 + 1 + len(marker)

    if max_chars <= overhead + 30:
        return cleaned[:max_chars]

    budget = max_chars - overhead
    head_len = max(1, int(budget * head_ratio))
    mid_len = max(1, int(budget * middle_ratio))
    tail_len = max(1, budget - head_len - mid_len)

    mid_center = orig_len // 2
    max_mid_start = max(head_len, orig_len - tail_len - mid_len)
    mid_start = max(head_len, min(mid_center - mid_len // 2, max_mid_start))

    head_part = cleaned[:head_len].rstrip()
    mid_part = cleaned[mid_start : mid_start + mid_len].strip()
    tail_part = cleaned[orig_len - tail_len :].lstrip()

    result = f"{head_part}{sep}{mid_part}{sep}{tail_part}\n{marker}"
    return result[:max_chars]


def clean_and_sample_text(raw: str | None, max_chars: int = 3000) -> str:
    """先清洗 HTML/实体/空白，再对长文做 Head+Middle+Tail 结构化采样。"""
    cleaned = strip_html_and_whitespace(raw)
    return sample_long_text(cleaned, max_chars=max_chars)


def detect_low_quality_extract(text: str) -> str | None:
    """检测抽取出的网页正文是否为过短文本或反爬/JS 禁用假成功页，返回失败原因或 None。"""
    cleaned = text.strip()
    if len(cleaned) < 120:
        return "extracted_too_short_or_empty"
    if len(cleaned) < LOW_QUALITY_CHECK_MAX_CHARS:
        lowered = cleaned.lower()
        for marker in LOW_QUALITY_EXTRACT_MARKERS:
            if marker in lowered:
                return f"anti_bot_or_js_required:{marker}"
    return None
