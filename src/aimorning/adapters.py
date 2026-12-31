"""轻量级多源元数据采集适配器（rss / hn_algolia / hf_daily_papers / github_trending）。"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any

import feedparser
import httpx

from aimorning.http import get_with_retry
from aimorning.models import Candidate, SectionHint, Tier
from aimorning.normalize import canonicalize_url, get_shanghai_tz, to_shanghai_iso
from aimorning.sampling import clean_and_sample_text, strip_html_and_whitespace

logger = logging.getLogger(__name__)

_REPO_HREF_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")
_INT_RE = re.compile(r"[\d,]+")


@dataclass(frozen=True)
class AdapterResult:
    candidates: list[Candidate] = field(default_factory=list)
    newest_item_at: str | None = None
    fallback_used: str | None = None


def clean_description(raw: str | None, max_chars: int = 400) -> str:
    """清除 HTML 标签、反转义实体、压缩空白并截断至 max_chars。"""
    text = strip_html_and_whitespace(raw)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def parse_timestamp(value: Any) -> datetime | None:
    """将常见时间戳（struct_time / ISO-8601 / RFC2822 / Unix 秒）统一解析为 Asia/Shanghai datetime。"""
    if value is None:
        return None
    tz = get_shanghai_tz()

    if isinstance(value, time.struct_time):
        dt = datetime(*value[:6], tzinfo=timezone.utc)
        return dt.astimezone(tz)

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).astimezone(tz)

    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        # Python 3.10 的 datetime.fromisoformat 不支持结尾 'Z'
        iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            dt = datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(tz)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(tz)
        except (TypeError, ValueError):
            return None

    return None


def _entry_description(entry: Any) -> str:
    for key in ("summary", "description"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val
    content_list = entry.get("content")
    if isinstance(content_list, list) and content_list:
        first = content_list[0]
        if isinstance(first, dict) and isinstance(first.get("value"), str):
            return first["value"]
    return ""


def _entry_timestamp(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "published", "updated", "created"):
        dt = parse_timestamp(entry.get(key))
        if dt is not None:
            return dt
    return None


def _is_http_url(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def _resolve_source_weight(source: Mapping[str, Any]) -> float:
    raw = source.get("weight", 1.0)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return val if val > 0.0 else 1.0


def fetch_rss(
    client: httpx.Client,
    source: dict[str, Any],
    *,
    now: datetime,
    window_hours: int = 48,
    description_max_chars: int = 400,
    tracking_params: frozenset[str] | set[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AdapterResult:
    """抓取并解析标准 RSS / Atom feed。"""
    resp = get_with_retry(client, str(source["url"]), sleep_fn=sleep_fn)
    feed = feedparser.parse(resp.text)
    entries = list(feed.entries or [])
    version = str(getattr(feed, "version", "") or "").strip()
    if not entries and (getattr(feed, "bozo", False) or not version):
        raise ValueError(
            f"Not a valid RSS/Atom feed (version={version!r}, bozo={getattr(feed, 'bozo_exception', None)})"
        )

    cutoff = now - timedelta(hours=window_hours)
    collected_iso = to_shanghai_iso(now)
    newest_dt: datetime | None = None
    dated_items: list[tuple[datetime, Candidate]] = []

    source_id = str(source["id"])
    source_name = str(source["name"])
    tier: Tier = source["tier"]
    section_hint: SectionHint = source["section"]
    lang = str(source.get("lang", "en"))
    max_candidates = int(source.get("max_candidates", 5))
    source_weight = _resolve_source_weight(source)

    for idx, entry in enumerate(entries, start=1):
        title = clean_description(str(entry.get("title", "")), max_chars=240)
        raw_url = str(entry.get("link", "")).strip()
        if not title or not _is_http_url(raw_url):
            continue

        dt = _entry_timestamp(entry)
        if dt is None:
            continue

        if newest_dt is None or dt > newest_dt:
            newest_dt = dt
        if dt < cutoff:
            continue

        canon = (
            canonicalize_url(raw_url, tracking_params=tracking_params)
            if tracking_params is not None
            else canonicalize_url(raw_url)
        )
        desc = clean_description(_entry_description(entry), max_chars=description_max_chars)
        dated_items.append(
            (
                dt,
                Candidate(
                    id=f"{source_id}#{idx}",
                    source_id=source_id,
                    source_name=source_name,
                    tier=tier,
                    section_hint=section_hint,
                    title=title,
                    url=raw_url,
                    canonical_url=canon,
                    published_at=to_shanghai_iso(dt),
                    description=desc,
                    collected_at=collected_iso,
                    lang=lang,
                    source_weight=source_weight,
                ),
            )
        )

    dated_items.sort(key=lambda pair: pair[0], reverse=True)
    candidates = [cand for _, cand in dated_items[:max_candidates]]
    return AdapterResult(
        candidates=candidates,
        newest_item_at=to_shanghai_iso(newest_dt) if newest_dt is not None else None,
    )


def fetch_hn_algolia(
    client: httpx.Client,
    source: dict[str, Any],
    *,
    now: datetime,
    window_hours: int = 48,
    hn_top_n: int = 30,
    hn_min_points: int = 100,
    description_max_chars: int = 400,
    enrich_max_chars: int = 3000,
    tracking_params: frozenset[str] | set[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AdapterResult:
    """通过 Algolia JSON API 抓取 Hacker News（含 Show HN）热门条目。"""
    window_start_ts = int((now - timedelta(hours=window_hours)).timestamp())
    resp = get_with_retry(
        client,
        str(source["url"]),
        params={
            "tags": "story",
            "numericFilters": f"created_at_i>{window_start_ts}",
            "hitsPerPage": 100,
        },
        sleep_fn=sleep_fn,
    )
    payload = resp.json()
    hits = payload.get("hits", [])
    if not isinstance(hits, list):
        raise ValueError("HN Algolia response missing hits list")

    collected_iso = to_shanghai_iso(now)
    newest_dt: datetime | None = None
    scored_hits: list[tuple[int, datetime, dict[str, Any]]] = []

    for hit in hits:
        if not isinstance(hit, dict):
            continue
        title = clean_description(str(hit.get("title", "")), max_chars=240)
        if not title:
            continue
        dt = parse_timestamp(hit.get("created_at_i") or hit.get("created_at"))
        if dt is None:
            continue
        if newest_dt is None or dt > newest_dt:
            newest_dt = dt
        points = int(hit.get("points") or 0)
        scored_hits.append((points, dt, hit))

    scored_hits.sort(key=lambda row: (row[0], row[1]), reverse=True)
    selected: list[tuple[int, datetime, dict[str, Any]]] = []
    for rank_idx, row in enumerate(scored_hits):
        if rank_idx < hn_top_n or row[0] >= hn_min_points:
            selected.append(row)

    source_id = str(source["id"])
    source_name = str(source["name"])
    tier: Tier = source["tier"]
    section_hint: SectionHint = source["section"]
    lang = str(source.get("lang", "en"))
    max_candidates = min(hn_top_n, int(source.get("max_candidates", 10)))
    source_weight = _resolve_source_weight(source)

    candidates: list[Candidate] = []
    for idx, (points, dt, hit) in enumerate(selected[:max_candidates], start=1):
        object_id = str(hit.get("objectID", idx))
        raw_url = str(hit.get("url") or "").strip()
        is_hn_self_post = (not _is_http_url(raw_url)) or raw_url.startswith(
            "https://news.ycombinator.com/item"
        )
        if not _is_http_url(raw_url):
            raw_url = f"https://news.ycombinator.com/item?id={object_id}"
        canon = (
            canonicalize_url(raw_url, tracking_params=tracking_params)
            if tracking_params is not None
            else canonicalize_url(raw_url)
        )
        comments = int(hit.get("num_comments") or 0)
        raw_story_text = hit.get("story_text")
        full_story_text = (
            clean_and_sample_text(raw_story_text, max_chars=enrich_max_chars)
            if is_hn_self_post and raw_story_text
            else ""
        )
        story_text = clean_description(raw_story_text, max_chars=max(120, description_max_chars - 60))
        meta_line = f"HN points: {points}, comments: {comments}."
        desc = f"{meta_line} {story_text}".strip() if story_text else meta_line
        desc = clean_description(desc, max_chars=description_max_chars)
        candidates.append(
            Candidate(
                id=f"{source_id}#{idx}",
                source_id=source_id,
                source_name=source_name,
                tier=tier,
                section_hint=section_hint,
                title=clean_description(str(hit.get("title", "")), max_chars=240),
                url=raw_url,
                canonical_url=canon,
                published_at=to_shanghai_iso(dt),
                description=desc,
                full_text=full_story_text or None,
                native_score=float(points),
                collected_at=collected_iso,
                lang=lang,
                source_weight=source_weight,
            )
        )

    return AdapterResult(
        candidates=candidates,
        newest_item_at=to_shanghai_iso(newest_dt) if newest_dt is not None else None,
    )


def _resolve_hf_listed_at(
    item: Mapping[str, Any],
    paper: Mapping[str, Any],
    *,
    batch_date: str,
    now: datetime,
) -> datetime:
    """解析论文登上 HF Daily Papers 的有效时间（避免误用数日前的 arXiv 初稿提交时间）。"""
    tz = get_shanghai_tz()
    batch_utc_start = datetime.fromisoformat(f"{batch_date}T00:00:00+00:00").astimezone(tz)
    for raw in (item.get("submittedOnDailyAt"), paper.get("submittedOnDailyAt")):
        dt = parse_timestamp(raw)
        if dt is not None and dt >= batch_utc_start:
            return min(dt, now)
    batch_anchor = datetime.fromisoformat(f"{batch_date}T12:00:00+00:00").astimezone(tz)
    return min(batch_anchor, now)


def fetch_hf_daily_papers(
    client: httpx.Client,
    source: dict[str, Any],
    *,
    now: datetime,
    target_date: str,
    window_hours: int = 48,
    max_lookback_days: int = 3,
    hf_daily_top_n: int = 20,
    description_max_chars: int = 400,
    enrich_max_chars: int = 3000,
    tracking_params: frozenset[str] | set[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AdapterResult:
    """抓取 Hugging Face Daily Papers 官方 JSON API（跨周末最多回退 3 天，按实际上榜时间过滤窗口）。"""
    url = str(source["url"])
    base_date = date.fromisoformat(target_date)
    effective_batch_date = target_date
    fallback_used: str | None = None
    items: list[Any] = []

    for offset in range(0, max(0, max_lookback_days) + 1):
        query_date = (base_date - timedelta(days=offset)).isoformat()
        resp = get_with_retry(client, url, params={"date": query_date}, sleep_fn=sleep_fn)
        payload = resp.json()
        if not isinstance(payload, list):
            raise ValueError("HF Daily Papers response must be a JSON list")
        if payload:
            items = payload
            effective_batch_date = query_date
            if offset > 0:
                fallback_used = f"lookback:{query_date}"
            break

    cutoff = now - timedelta(hours=window_hours)
    collected_iso = to_shanghai_iso(now)
    newest_dt: datetime | None = None
    parsed_rows: list[tuple[int, datetime, str, str, str]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        paper = item.get("paper") if isinstance(item.get("paper"), dict) else item
        paper_id = str(paper.get("id") or "").strip()
        title = clean_description(str(item.get("title") or paper.get("title") or ""), max_chars=240)
        if not paper_id or not title:
            continue
        dt = _resolve_hf_listed_at(
            item,
            paper,
            batch_date=effective_batch_date,
            now=now,
        )
        if newest_dt is None or dt > newest_dt:
            newest_dt = dt
        if dt < cutoff:
            continue
        upvotes = int(paper.get("upvotes") or item.get("upvotes") or 0)
        abstract = str(paper.get("summary") or item.get("summary") or "").strip()
        parsed_rows.append((upvotes, dt, paper_id, title, abstract))

    parsed_rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
    source_id = str(source["id"])
    source_name = str(source["name"])
    tier: Tier = source["tier"]
    section_hint: SectionHint = source["section"]
    lang = str(source.get("lang", "en"))
    max_candidates = min(hf_daily_top_n, int(source.get("max_candidates", 8)))
    source_weight = _resolve_source_weight(source)

    candidates: list[Candidate] = []
    for idx, (upvotes, dt, paper_id, title, abstract) in enumerate(parsed_rows[:max_candidates], start=1):
        raw_url = f"https://huggingface.co/papers/{paper_id}"
        canon = (
            canonicalize_url(raw_url, tracking_params=tracking_params)
            if tracking_params is not None
            else canonicalize_url(raw_url)
        )
        full_abstract = clean_and_sample_text(abstract, max_chars=enrich_max_chars)
        candidates.append(
            Candidate(
                id=f"{source_id}#{idx}",
                source_id=source_id,
                source_name=source_name,
                tier=tier,
                section_hint=section_hint,
                title=title,
                url=raw_url,
                canonical_url=canon,
                published_at=to_shanghai_iso(dt),
                description=clean_description(abstract, max_chars=description_max_chars),
                full_text=full_abstract or None,
                native_score=float(upvotes),
                collected_at=collected_iso,
                lang=lang,
                source_weight=source_weight,
            )
        )

    return AdapterResult(
        candidates=candidates,
        newest_item_at=to_shanghai_iso(newest_dt) if newest_dt is not None else None,
        fallback_used=fallback_used,
    )


class _GitHubTrendingParser(HTMLParser):
    """零依赖 HTMLParser 提取 GitHub Trending 页面中的仓库条目。"""

    def __init__(self) -> None:
        super().__init__()
        self.repos: list[dict[str, Any]] = []
        self._in_article = False
        self._article_depth = 0
        self._in_h2 = False
        self._in_p = False
        self._in_span_stars = False
        self._current: dict[str, Any] = {}
        self._desc_parts: list[str] = []
        self._star_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""

        if tag == "article" and "Box-row" in cls.split():
            self._in_article = True
            self._article_depth = 1
            self._current = {"repo": None, "description": "", "stars_delta": None}
            self._desc_parts = []
            self._star_parts = []
            return

        if not self._in_article:
            return

        if tag == "article":
            self._article_depth += 1
        elif tag == "h2":
            self._in_h2 = True
        elif tag == "a" and self._in_h2 and not self._current["repo"]:
            href = (attr_map.get("href") or "").strip()
            m = _REPO_HREF_RE.match(href)
            if m:
                self._current["repo"] = f"{m.group(1)}/{m.group(2)}"
        elif tag == "p":
            self._in_p = True
        elif tag == "span" and "float-sm-right" in cls:
            self._in_span_stars = True

    def handle_endtag(self, tag: str) -> None:
        if not self._in_article:
            return
        if tag == "h2":
            self._in_h2 = False
        elif tag == "p":
            self._in_p = False
        elif tag == "span" and self._in_span_stars:
            self._in_span_stars = False
            stars_text = "".join(self._star_parts)
            m = _INT_RE.search(stars_text)
            if m:
                self._current["stars_delta"] = int(m.group(0).replace(",", ""))
        elif tag == "article":
            self._article_depth -= 1
            if self._article_depth <= 0:
                self._in_article = False
                if self._current.get("repo"):
                    self._current["description"] = " ".join(self._desc_parts).strip()
                    self.repos.append(self._current)

    def handle_data(self, data: str) -> None:
        if not self._in_article:
            return
        if self._in_p:
            self._desc_parts.append(data)
        elif self._in_span_stars:
            self._star_parts.append(data)


def parse_github_trending_html(page_html: str) -> list[dict[str, Any]]:
    parser = _GitHubTrendingParser()
    parser.feed(page_html)
    return parser.repos


def _fetch_github_search_fallback(
    client: httpx.Client,
    *,
    now: datetime,
    limit: int,
    github_token: str | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    since_date = (now.date() - timedelta(days=7)).isoformat()
    headers = {"Accept": "application/vnd.github+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    resp = get_with_retry(
        client,
        "https://api.github.com/search/repositories",
        headers=headers,
        params={
            "q": f"created:>{since_date}",
            "sort": "stars",
            "order": "desc",
            "per_page": limit,
        },
        sleep_fn=sleep_fn,
    )
    items = resp.json().get("items", [])
    if not isinstance(items, list):
        return []
    repos: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("full_name"):
            continue
        repos.append(
            {
                "repo": str(item["full_name"]),
                "description": str(item.get("description") or ""),
                "stars_delta": int(item.get("stargazers_count") or 0),
                "bucket": "search_fallback",
            }
        )
    return repos


def _interleave_unique_repos(
    daily_rows: Sequence[dict[str, Any]],
    weekly_rows: Sequence[dict[str, Any]],
    *,
    limit: int,
) -> list[dict[str, Any]]:
    """日榜与周榜去重交替编排，避免日榜与昨日 seen 重合时周榜高质项目被前置 [:limit] 全截断。"""
    if limit <= 0:
        return []
    merged: dict[str, dict[str, Any]] = {}
    max_len = max(len(daily_rows), len(weekly_rows), 0)
    for i in range(max_len):
        if i < len(daily_rows):
            row = daily_rows[i]
            merged.setdefault(str(row["repo"]), {**row, "bucket": "daily"})
            if len(merged) >= limit:
                break
        if i < len(weekly_rows):
            row = weekly_rows[i]
            merged.setdefault(str(row["repo"]), {**row, "bucket": "weekly"})
            if len(merged) >= limit:
                break
    return list(merged.values())[:limit]


def fetch_github_trending(
    client: httpx.Client,
    source: dict[str, Any],
    *,
    now: datetime,
    github_daily_top_n: int = 10,
    github_weekly_top_n: int = 10,
    description_max_chars: int = 400,
    github_token: str | None = None,
    tracking_params: frozenset[str] | set[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AdapterResult:
    """抓取 GitHub Trending 日榜 + 周榜交替编排；均失败或为空时自动回退 GitHub Search API。"""
    base_url = str(source["url"]).rstrip("/")
    max_candidates = int(source.get("max_candidates", 16))
    daily_rows: list[dict[str, Any]] = []
    weekly_rows: list[dict[str, Any]] = []
    fallback_used: str | None = None

    try:
        daily_resp = get_with_retry(client, base_url, sleep_fn=sleep_fn)
        daily_rows = parse_github_trending_html(daily_resp.text)[:github_daily_top_n]
    except Exception as exc:
        logger.warning("GitHub Trending 日榜抓取失败（%s）", exc)

    try:
        weekly_resp = get_with_retry(client, f"{base_url}?since=weekly", sleep_fn=sleep_fn)
        weekly_rows = parse_github_trending_html(weekly_resp.text)[:github_weekly_top_n]
    except Exception as exc:
        logger.warning("GitHub Trending 周榜抓取失败（%s）", exc)

    selected_rows = _interleave_unique_repos(
        daily_rows,
        weekly_rows,
        limit=max_candidates,
    )
    if not selected_rows:
        fallback_used = "github_search_api"
        fallback_map: dict[str, dict[str, Any]] = {}
        for row in _fetch_github_search_fallback(
            client,
            now=now,
            limit=max_candidates,
            github_token=github_token,
            sleep_fn=sleep_fn,
        ):
            fallback_map.setdefault(str(row["repo"]), row)
        selected_rows = list(fallback_map.values())[:max_candidates]

    collected_iso = to_shanghai_iso(now)
    source_id = str(source["id"])
    source_name = str(source["name"])
    tier: Tier = source["tier"]
    section_hint: SectionHint = source["section"]
    lang = str(source.get("lang", "en"))
    source_weight = _resolve_source_weight(source)

    candidates: list[Candidate] = []
    for idx, row in enumerate(selected_rows[:max_candidates], start=1):
        repo = str(row["repo"])
        raw_url = f"https://github.com/{repo}"
        canon = (
            canonicalize_url(raw_url, tracking_params=tracking_params)
            if tracking_params is not None
            else canonicalize_url(raw_url)
        )
        desc = clean_description(str(row.get("description") or ""), max_chars=description_max_chars)
        stars = row.get("stars_delta")
        candidates.append(
            Candidate(
                id=f"{source_id}#{idx}",
                source_id=source_id,
                source_name=source_name,
                tier=tier,
                section_hint=section_hint,
                title=repo,
                url=raw_url,
                canonical_url=canon,
                published_at=collected_iso,
                description=desc,
                native_score=float(stars) if stars is not None else None,
                collected_at=collected_iso,
                lang=lang,
                source_weight=source_weight,
            )
        )

    return AdapterResult(
        candidates=candidates,
        newest_item_at=collected_iso if candidates else None,
        fallback_used=fallback_used,
    )
