"""统一 HTTP 客户端工厂与 GET 退避重试封装（含跨源重定向敏感头剥离与 SSRF 校验）。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from aimorning.security import SENSITIVE_HEADER_NAMES, is_cross_origin, validate_safe_url

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "AImorningBot/0.1 (+https://github.com/cen-007/AImorning)"
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 10.0


class SafeHTTPClient(httpx.Client):
    """在 httpx.Client 基础上增加跨源重定向敏感头剥离与重定向目标 SSRF 校验。

    生产环境（未注入自定义 MockTransport）默认开启 DNS 解析校验防 DNS Rebinding；
    离线单测注入 transport 时默认免外网 DNS 查询，亦可通过 resolve_dns=True + dns_resolver 显式测试。
    """

    def __init__(
        self,
        *args: Any,
        resolve_dns: bool | None = None,
        dns_resolver: Callable[..., list[Any]] | None = None,
        **kwargs: Any,
    ) -> None:
        transport = kwargs.get("transport")
        self.resolve_dns: bool = (transport is None) if resolve_dns is None else bool(resolve_dns)
        self.dns_resolver: Callable[..., list[Any]] | None = dns_resolver
        super().__init__(*args, **kwargs)

    def _build_redirect_request(
        self,
        request: httpx.Request,
        response: httpx.Response,
    ) -> httpx.Request:
        redirect_req = super()._build_redirect_request(request, response)
        target_url = str(redirect_req.url)
        validate_safe_url(
            target_url,
            resolve_dns=self.resolve_dns,
            resolver=self.dns_resolver,
        )
        if is_cross_origin(str(request.url), target_url):
            for header_name in list(redirect_req.headers.keys()):
                if header_name.lower() in SENSITIVE_HEADER_NAMES:
                    del redirect_req.headers[header_name]
        return redirect_req


def create_http_client(
    *,
    connect_timeout: float = 5.0,
    read_timeout: float = 10.0,
    user_agent: str = DEFAULT_USER_AGENT,
    transport: httpx.BaseTransport | None = None,
    resolve_dns: bool | None = None,
    dns_resolver: Callable[..., list[Any]] | None = None,
) -> httpx.Client:
    """创建同步 SafeHTTPClient 实例，生产默认开启 SSRF DNS 校验，支持测试注入 MockTransport。"""
    return SafeHTTPClient(
        follow_redirects=True,
        timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        headers={"User-Agent": user_agent},
        transport=transport,
        resolve_dns=resolve_dns,
        dns_resolver=dns_resolver,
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
    """执行 GET 请求（先做安全 URL 校验），仅对网络/超时、429 与 5xx 退避重试。"""
    validate_safe_url(
        url,
        resolve_dns=bool(getattr(client, "resolve_dns", False)),
        resolver=getattr(client, "dns_resolver", None),
    )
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
