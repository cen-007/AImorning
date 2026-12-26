"""统一 HTTP 客户端工厂与 GET 退避重试封装（Python >=3.10 兼容）。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "AImorningBot/0.1 (+https://github.com/cen-007/AImorning)"
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 10.0


def create_http_client(
    *,
    connect_timeout: float = 5.0,
    read_timeout: float = 10.0,
    user_agent: str = DEFAULT_USER_AGENT,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    """创建同步 httpx.Client 实例，支持测试注入 MockTransport。"""
    return httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        headers={"User-Agent": user_agent},
        transport=transport,
    )


def _retry_delay_seconds(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                parsed = float(raw.strip())
                return max(0.0, min(parsed, MAX_RETRY_AFTER_SECONDS))
            except ValueError:
                pass
    # 退避 1s, 2s
    return float(min(2**attempt, MAX_RETRY_AFTER_SECONDS))


def get_with_retry(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_retries: int = 2,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """执行 GET 请求，仅对网络/超时错误、429 与 5xx 退避重试，非重试错误立即抛出。"""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.get(url, headers=headers, params=params)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise
            delay = _retry_delay_seconds(None, attempt)
            logger.debug("GET %s 网络异常 (%s)，%.1fs 后第 %d 次重试", url, exc, delay, attempt + 1)
            sleep_fn(delay)
            continue

        if resp.status_code in RETRYABLE_STATUS_CODES:
            if attempt >= max_retries:
                resp.raise_for_status()
            delay = _retry_delay_seconds(resp, attempt)
            logger.debug("GET %s 返回 HTTP %d，%.1fs 后第 %d 次重试", url, resp.status_code, delay, attempt + 1)
            sleep_fn(delay)
            continue

        resp.raise_for_status()
        return resp

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Unexpected retry loop exit for {url}")
