"""信源适配器与正文抽取器 Protocol 注册表（解耦采集与抽取分发）。"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

import httpx

from aimorning.adapters import (
    AdapterResult,
    fetch_github_trending,
    fetch_hf_daily_papers,
    fetch_hn_algolia,
    fetch_rss,
)
from aimorning.http import get_with_retry
from aimorning.models import Candidate
from aimorning.sampling import (
    clean_and_sample_text,
    detect_low_quality_extract,
    sample_long_text,
)
from aimorning.security import validate_safe_url

_GITHUB_REPO_URL_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/?#]+)")
MIN_GITHUB_README_CHARS = 120


class UnknownAdapterError(ValueError):
    """请求的信源适配器未注册。"""


class UnknownExtractorError(ValueError):
    """请求的正文抽取器未注册。"""


# ==================== 上下文与结果契约 ====================


@dataclass(frozen=True)
class AdapterContext:
    now: datetime
    target_date: str
    window_hours: int = 48
    description_max_chars: int = 400
    enrich_max_chars: int = 3000
    hn_top_n: int = 30
    hn_min_points: int = 100
    hf_daily_top_n: int = 20
    github_daily_top_n: int = 10
    github_weekly_top_n: int = 10
    github_token: str | None = None
    tracking_params: frozenset[str] | set[str] | None = None
    sleep_fn: Callable[[float], None] = time.sleep


@dataclass(frozen=True)
class ExtractContext:
    max_chars: int = 3000
    github_token: str | None = None
    include_full_text: bool = False
    extractor_fn: Callable[[str], str | None] | None = None
    sleep_fn: Callable[[float], None] = time.sleep
    preferred_extractor: str | None = None


@dataclass(frozen=True)
class ExtractResult:
    source_id: str
    title: str
    url: str
    method: str
    ok: bool
    chars: int = 0
    latency_ms: int = 0
    preview: str = ""
    error: str | None = None
    full_text: str | None = None
    pushed_at: str | None = None
    status_code: int | None = None

    def to_probe_dict(self, *, include_full_text: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_id": self.source_id,
            "title": self.title,
            "url": self.url,
            "method": self.method,
            "ok": self.ok,
            "chars": self.chars,
            "latency_ms": self.latency_ms,
            "preview": self.preview,
            "error": self.error,
        }
        if self.pushed_at is not None:
            payload["pushed_at"] = self.pushed_at
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        if include_full_text and self.ok and self.full_text:
            payload["full_text"] = self.full_text
        return payload


# ==================== Protocol 定义 ====================


@runtime_checkable
class SourceAdapter(Protocol):
    name: str

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult: ...


@runtime_checkable
class ContentExtractor(Protocol):
    name: str

    def can_handle(self, candidate: Candidate) -> bool: ...

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult: ...


# ==================== 内置适配器实现 ====================


class RssSourceAdapter:
    name = "rss"

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        return fetch_rss(
            client,
            source,
            now=ctx.now,
            window_hours=ctx.window_hours,
            description_max_chars=ctx.description_max_chars,
            tracking_params=ctx.tracking_params,
            sleep_fn=ctx.sleep_fn,
        )


class HnAlgoliaSourceAdapter:
    name = "hn_algolia"

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        return fetch_hn_algolia(
            client,
            source,
            now=ctx.now,
            window_hours=ctx.window_hours,
            hn_top_n=ctx.hn_top_n,
            hn_min_points=ctx.hn_min_points,
            description_max_chars=ctx.description_max_chars,
            enrich_max_chars=ctx.enrich_max_chars,
            tracking_params=ctx.tracking_params,
            sleep_fn=ctx.sleep_fn,
        )


class HfDailyPapersSourceAdapter:
    name = "hf_daily_papers"

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        return fetch_hf_daily_papers(
            client,
            source,
            now=ctx.now,
            target_date=ctx.target_date,
            window_hours=ctx.window_hours,
            hf_daily_top_n=ctx.hf_daily_top_n,
            description_max_chars=ctx.description_max_chars,
            enrich_max_chars=ctx.enrich_max_chars,
            tracking_params=ctx.tracking_params,
            sleep_fn=ctx.sleep_fn,
        )


class GitHubTrendingSourceAdapter:
    name = "github_trending"

    def fetch(
        self,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        return fetch_github_trending(
            client,
            source,
            now=ctx.now,
            github_daily_top_n=ctx.github_daily_top_n,
            github_weekly_top_n=ctx.github_weekly_top_n,
            description_max_chars=ctx.description_max_chars,
            github_token=ctx.github_token,
            tracking_params=ctx.tracking_params,
            sleep_fn=ctx.sleep_fn,
        )


# ==================== 内置正文抽取器实现 ====================


def default_trafilatura_extract(html_text: str) -> str | None:
    import trafilatura

    return trafilatura.extract(html_text, include_comments=False)


class ApiNativeExtractor:
    """复用原生 API 已自带的正文（HF Daily Papers abstract / HN 站内帖 story_text）。"""

    name = "api_native"

    def can_handle(self, candidate: Candidate) -> bool:
        return bool(candidate.full_text and candidate.full_text.strip())

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult:
        del client
        t0 = time.monotonic()
        raw_text = (candidate.full_text or "").strip()
        method = "api_story_text" if candidate.source_id == "hacker_news" else "api_abstract"
        if not raw_text:
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method=method,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error="empty_native_full_text",
            )
        sampled = sample_long_text(raw_text, max_chars=ctx.max_chars)
        return ExtractResult(
            source_id=candidate.source_id,
            title=candidate.title,
            url=candidate.canonical_url,
            method=method,
            ok=True,
            chars=len(sampled),
            latency_ms=int((time.monotonic() - t0) * 1000),
            preview=sampled[:100],
            full_text=sampled if ctx.include_full_text else None,
        )


class GitHubReadmeExtractor:
    """通过 GitHub REST API 抓取仓库活跃时间与 README 并执行结构化长文采样。"""

    name = "github_readme"

    def can_handle(self, candidate: Candidate) -> bool:
        return candidate.section_hint == "github" and bool(
            _GITHUB_REPO_URL_RE.match(candidate.canonical_url)
        )

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult:
        t0 = time.monotonic()
        gh_match = _GITHUB_REPO_URL_RE.match(candidate.canonical_url)
        if not gh_match:
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method="github_readme_api",
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error="not_a_github_repo_url",
            )

        owner, repo = gh_match.group(1), gh_match.group(2)
        headers = {"Accept": "application/vnd.github+json"}
        if ctx.github_token:
            headers["Authorization"] = f"Bearer {ctx.github_token}"

        pushed_at: str | None = None
        try:
            meta_resp = get_with_retry(
                client,
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers,
                max_retries=1,
                sleep_fn=ctx.sleep_fn,
            )
            pushed_at = meta_resp.json().get("pushed_at")
            readme_headers = {**headers, "Accept": "application/vnd.github.raw+json"}
            readme_resp = get_with_retry(
                client,
                f"https://api.github.com/repos/{owner}/{repo}/readme",
                headers=readme_headers,
                max_retries=1,
                sleep_fn=ctx.sleep_fn,
            )
            cleaned = clean_and_sample_text(readme_resp.text, max_chars=ctx.max_chars)
            ok = len(cleaned) >= MIN_GITHUB_README_CHARS
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method="github_readme_api",
                status_code=readme_resp.status_code,
                ok=ok,
                chars=len(cleaned),
                pushed_at=pushed_at,
                latency_ms=int((time.monotonic() - t0) * 1000),
                preview=cleaned[:100],
                error=None if ok else "readme_too_short_or_empty",
                full_text=cleaned if (ctx.include_full_text and ok) else None,
            )
        except Exception as exc:
            status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method="github_readme_api",
                status_code=status_code,
                ok=False,
                chars=0,
                pushed_at=pushed_at,
                latency_ms=int((time.monotonic() - t0) * 1000),
                preview="",
                error=str(exc),
            )


class TrafilaturaExtractor:
    """常规网页正文抽取（内置 SSRF 校验、首中尾长文采样与反爬假成功拦截）。"""

    name = "trafilatura"

    def can_handle(self, candidate: Candidate) -> bool:
        del candidate
        return True

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult:
        t0 = time.monotonic()
        extract_fn = ctx.extractor_fn or default_trafilatura_extract
        try:
            safe_url = validate_safe_url(
                candidate.canonical_url,
                resolve_dns=bool(getattr(client, "resolve_dns", False)),
                resolver=getattr(client, "dns_resolver", None),
            )
            resp = get_with_retry(client, safe_url, max_retries=1, sleep_fn=ctx.sleep_fn)
            extracted = extract_fn(resp.text) or ""
            cleaned = clean_and_sample_text(extracted, max_chars=ctx.max_chars)
            quality_err = detect_low_quality_extract(cleaned)
            ok = quality_err is None
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method="trafilatura",
                status_code=resp.status_code,
                ok=ok,
                chars=len(cleaned),
                latency_ms=int((time.monotonic() - t0) * 1000),
                preview=cleaned[:100],
                error=quality_err,
                full_text=cleaned if (ctx.include_full_text and ok) else None,
            )
        except Exception as exc:
            return ExtractResult(
                source_id=candidate.source_id,
                title=candidate.title,
                url=candidate.canonical_url,
                method="trafilatura",
                ok=False,
                chars=0,
                latency_ms=int((time.monotonic() - t0) * 1000),
                preview="",
                error=str(exc),
            )


# ==================== 注册表实现 ====================


class SourceAdapterRegistry:
    """信源适配器注册表：新增适配器无需修改 collect.py 主流程。"""

    def __init__(self) -> None:
        self._adapters: dict[str, SourceAdapter] = {}

    def register(self, adapter: SourceAdapter, *, overwrite: bool = False) -> None:
        key = str(adapter.name).strip()
        if not key:
            raise ValueError("SourceAdapter.name must be non-empty")
        if key in self._adapters and not overwrite:
            raise ValueError(f"SourceAdapter already registered: {key!r}")
        self._adapters[key] = adapter

    def has(self, name: str) -> bool:
        return name in self._adapters

    def names(self) -> tuple[str, ...]:
        return tuple(self._adapters.keys())

    def get(self, name: str) -> SourceAdapter:
        adapter = self._adapters.get(name)
        if adapter is None:
            registered = ", ".join(self.names())
            raise UnknownAdapterError(
                f"Unsupported adapter: {name!r} (registered: {registered})"
            )
        return adapter

    def fetch(
        self,
        adapter_name: str,
        client: httpx.Client,
        source: dict[str, Any],
        ctx: AdapterContext,
    ) -> AdapterResult:
        adapter = self.get(adapter_name)
        return adapter.fetch(client, source, ctx)


class ContentExtractorRegistry:
    """有序正文抽取链注册表（默认顺序：api_native → github_readme → trafilatura）。"""

    def __init__(self) -> None:
        self._extractors: dict[str, ContentExtractor] = {}

    def register(self, extractor: ContentExtractor, *, overwrite: bool = False) -> None:
        key = str(extractor.name).strip()
        if not key:
            raise ValueError("ContentExtractor.name must be non-empty")
        if key in self._extractors and not overwrite:
            raise ValueError(f"ContentExtractor already registered: {key!r}")
        self._extractors[key] = extractor

    def has(self, name: str) -> bool:
        return name in self._extractors

    def names(self) -> tuple[str, ...]:
        return tuple(self._extractors.keys())

    def get(self, name: str) -> ContentExtractor:
        extractor = self._extractors.get(name)
        if extractor is None:
            registered = ", ".join(self.names())
            raise UnknownExtractorError(
                f"Unsupported extractor: {name!r} (registered: {registered})"
            )
        return extractor

    def extract(
        self,
        client: httpx.Client,
        candidate: Candidate,
        ctx: ExtractContext,
    ) -> ExtractResult:
        if ctx.preferred_extractor:
            extractor = self.get(ctx.preferred_extractor)
            return extractor.extract(client, candidate, ctx)
        for extractor in self._extractors.values():
            if extractor.can_handle(candidate):
                return extractor.extract(client, candidate, ctx)
        raise UnknownExtractorError(
            f"No registered ContentExtractor can handle candidate {candidate.id!r}"
        )


def build_default_adapter_registry() -> SourceAdapterRegistry:
    registry = SourceAdapterRegistry()
    registry.register(RssSourceAdapter())
    registry.register(HnAlgoliaSourceAdapter())
    registry.register(HfDailyPapersSourceAdapter())
    registry.register(GitHubTrendingSourceAdapter())
    return registry


def build_default_extractor_registry() -> ContentExtractorRegistry:
    registry = ContentExtractorRegistry()
    registry.register(ApiNativeExtractor())
    registry.register(GitHubReadmeExtractor())
    registry.register(TrafilaturaExtractor())
    return registry


DEFAULT_ADAPTER_REGISTRY = build_default_adapter_registry()
DEFAULT_EXTRACTOR_REGISTRY = build_default_extractor_registry()
