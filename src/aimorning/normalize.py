"""URL 规范化、标题归一化与 Asia/Shanghai 时区工具。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TRACKING_PARAMS: frozenset[str] = frozenset(
    {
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
    }
)

EN_STOPWORDS: frozenset[str] = frozenset(
    {"a", "an", "the", "and", "or", "of", "to", "in", "for", "on", "with"}
)

_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def get_shanghai_tz():
    """获取 Asia/Shanghai 时区；Windows 缺少 tzdata 时安全回退至 UTC+8。"""
    try:
        return ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=8))


def now_shanghai() -> datetime:
    return datetime.now(tz=get_shanghai_tz())


def today_shanghai_str() -> str:
    return now_shanghai().strftime("%Y-%m-%d")


def to_shanghai_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(get_shanghai_tz()).isoformat(timespec="seconds")


def canonicalize_url(
    url: str,
    tracking_params: frozenset[str] | set[str] = DEFAULT_TRACKING_PARAMS,
) -> str:
    """规范化 URL：去 fragment、去 tracking 参数、query 排序、host 小写、去默认端口与尾斜杠。"""
    raw = url.strip()
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    kept_query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in tracking_params
    )
    query = urlencode(kept_query, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_title(title: str) -> str:
    """小写、去标点、压缩空白、去英文常见停用词，供预聚类相似度比较。"""
    cleaned = _PUNCT_RE.sub(" ", title.lower()).strip()
    tokens = [tok for tok in cleaned.split() if tok not in EN_STOPWORDS]
    return " ".join(tokens)
