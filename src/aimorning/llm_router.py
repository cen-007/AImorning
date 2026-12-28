"""多 Provider 去依赖化 LLMRouter（单层错误分类、单次运行熔断防放大、声明式 Header 模板）。"""

from __future__ import annotations

import logging
import os
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from aimorning.config_schema import LLMConfig, LLMProviderConfig
from aimorning.security import ensure_untrusted_input_rule

logger = logging.getLogger(__name__)

_HARD_FAIL_STATUS_CODES = frozenset({401, 402, 403})
_TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


class ProviderUnavailableError(RuntimeError):
    """单个或多个 LLM Provider 因鉴权失败、余额不足或连续故障触发熔断时抛出。"""


@dataclass(frozen=True)
class LLMCallResult:
    content: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    used_response_format: bool = True
    provider_name: str = ""


class LLMClient(Protocol):
    def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> LLMCallResult: ...


def is_response_format_unsupported_error(exc: Exception) -> bool:
    """判断异常是否因网关/模型不支持 response_format=json_object 引起（仅对 400/422 触发回退）。"""
    status = getattr(exc, "status_code", None)
    if status is not None and status not in (400, 422):
        return False
    msg = str(exc).lower()
    if "response_format" in msg or "json_object" in msg:
        return True
    if "json mode" in msg and ("not support" in msg or "unsupported" in msg or "invalid" in msg):
        return True
    return False


def _is_transient_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status in _TRANSIENT_STATUS_CODES
    cls_name = type(exc).__name__.lower()
    return any(tok in cls_name for tok in ("timeout", "connection", "network", "protocol"))


def _resolve_provider_api_key(
    provider: LLMProviderConfig,
    env: Mapping[str, str],
) -> str | None:
    for key_name in (provider.api_key_env, *provider.fallback_api_key_envs):
        val = str(env.get(key_name) or "").strip()
        if val:
            return val
    return None


def _default_sdk_factory(**kwargs: Any) -> Any:
    from openai import OpenAI

    return OpenAI(**kwargs)


class LLMRouter:
    """按配置顺序路由至多个 OpenAI 兼容 Provider，强制 SDK max_retries=0 防请求放大。"""

    def __init__(
        self,
        *,
        providers: Sequence[LLMProviderConfig],
        env: Mapping[str, str] | None = None,
        circuit_breaker_threshold: int = 2,
        max_retries_per_provider: int = 1,
        session_id: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        sdk_factory: Callable[..., Any] = _default_sdk_factory,
    ) -> None:
        if not providers:
            raise ValueError("LLMRouter requires at least one configured provider")
        self._providers = list(providers)
        self._env = dict(env) if env is not None else dict(os.environ)
        self._cb_threshold = max(1, circuit_breaker_threshold)
        self._max_retries = max(0, max_retries_per_provider)
        self._sleep = sleep_fn
        self._sdk_factory = sdk_factory

        raw_sid = (session_id or "").strip()
        if raw_sid:
            self.run_session_id = raw_sid if raw_sid.startswith("ses_") else f"ses_{raw_sid}"
        else:
            self.run_session_id = f"ses_{uuid.uuid4().hex}"

        self._clients: dict[str, Any] = {}
        self._resolved_headers: dict[str, dict[str, str]] = {}
        self._tripped: set[str] = set()
        self._consecutive_failures: dict[str, int] = {}
        self._use_json_object: dict[str, bool] = {
            p.name: (p.supports_json_object != "false") for p in self._providers
        }

        for p in self._providers:
            self._resolved_headers[p.name] = self._build_headers(p)

    def _build_headers(self, provider: LLMProviderConfig) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for h_key, h_val in provider.headers.items():
            val = h_val.replace("${RUN_SESSION_ID}", self.run_session_id).strip()
            if val:
                resolved[h_key] = val
        return resolved

    def resolved_headers_for(self, provider_name: str) -> dict[str, str]:
        return dict(self._resolved_headers.get(provider_name, {}))

    @property
    def tripped_providers(self) -> frozenset[str]:
        return frozenset(self._tripped)

    def _get_or_create_sdk(self, provider: LLMProviderConfig) -> Any | None:
        if provider.name in self._clients:
            return self._clients[provider.name]
        api_key = _resolve_provider_api_key(provider, self._env)
        if not api_key:
            return None
        kwargs: dict[str, Any] = {
            "api_key": api_key,
            "base_url": provider.base_url,
            "timeout": provider.timeout_seconds,
            # 铁律：SDK 内层强制关闭重试，所有重试/熔断收口在 LLMRouter 单层，防 4x~12x 放大
            "max_retries": 0,
        }
        headers = self._resolved_headers.get(provider.name)
        if headers:
            kwargs["default_headers"] = headers
        client = self._sdk_factory(**kwargs)
        self._clients[provider.name] = client
        return client

    def _invoke_once(
        self,
        sdk: Any,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        with_response_format: bool,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if with_response_format:
            kwargs["response_format"] = {"type": "json_object"}
        return sdk.chat.completions.create(**kwargs)

    def _model_for_provider(self, provider: LLMProviderConfig, requested_model: str, idx: int) -> str:
        # 首位 Provider 允许调用方显式指定模型（如 --model 或 critic_model）；切到备选 Provider 时改用其自身配置的模型
        if idx == 0 and requested_model.strip():
            return requested_model.strip()
        return provider.model

    def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> LLMCallResult:
        safe_system = ensure_untrusted_input_rule(system_prompt)
        errors: list[str] = []

        for idx, provider in enumerate(self._providers):
            if provider.name in self._tripped:
                continue
            sdk = self._get_or_create_sdk(provider)
            if sdk is None:
                errors.append(f"{provider.name}: 缺少 API Key ({provider.api_key_env})")
                self._tripped.add(provider.name)
                continue

            active_model = self._model_for_provider(provider, model, idx)
            for attempt in range(self._max_retries + 1):
                used_rf = self._use_json_object.get(provider.name, True)
                t0 = time.monotonic()
                try:
                    resp = self._invoke_once(
                        sdk,
                        model=active_model,
                        system_prompt=safe_system,
                        user_prompt=user_prompt,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        with_response_format=used_rf,
                    )
                except Exception as exc:
                    status = getattr(exc, "status_code", None)

                    # 1. 401/402/403：0 重试，立即熔断切备
                    if status in _HARD_FAIL_STATUS_CODES:
                        logger.warning(
                            "Provider %s 返回 HTTP %s (%s)，0 重试立即熔断并切换下一备选",
                            provider.name,
                            status,
                            exc,
                        )
                        self._tripped.add(provider.name)
                        errors.append(f"{provider.name}(HTTP {status}): {exc}")
                        break

                    # 2. 400/422 仅 response_format=json_object 不支持：记忆降级重试 1 次
                    if (
                        used_rf
                        and provider.supports_json_object == "auto"
                        and is_response_format_unsupported_error(exc)
                    ):
                        logger.warning(
                            "Provider %s 不支持 response_format=json_object，降级纯 Prompt JSON 重试",
                            provider.name,
                        )
                        self._use_json_object[provider.name] = False
                        used_rf = False
                        try:
                            resp = self._invoke_once(
                                sdk,
                                model=active_model,
                                system_prompt=safe_system,
                                user_prompt=user_prompt,
                                temperature=temperature,
                                max_tokens=max_tokens,
                                with_response_format=False,
                            )
                        except Exception as fallback_exc:
                            self._record_failure(provider.name)
                            errors.append(f"{provider.name}(fallback): {fallback_exc}")
                            if provider.name in self._tripped:
                                break
                            continue
                    # 3. 429/5xx/Timeout/Network：单层最多重试 max_retries_per_provider 次，达阈值熔断切备
                    elif _is_transient_error(exc):
                        self._record_failure(provider.name)
                        errors.append(f"{provider.name}(transient): {exc}")
                        if provider.name in self._tripped or attempt >= self._max_retries:
                            break
                        self._sleep(float(attempt + 1))
                        continue
                    # 4. 其它非预期 4xx：不重试该 provider，切下一备选或抛出
                    else:
                        self._record_failure(provider.name)
                        errors.append(f"{provider.name}: {exc}")
                        break

                latency_ms = int((time.monotonic() - t0) * 1000)
                self._consecutive_failures[provider.name] = 0
                choice = resp.choices[0]
                usage = resp.usage
                return LLMCallResult(
                    content=choice.message.content or "",
                    model=str(getattr(resp, "model", active_model) or active_model),
                    finish_reason=str(choice.finish_reason or "unknown"),
                    prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                    completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                    latency_ms=latency_ms,
                    used_response_format=used_rf,
                    provider_name=provider.name,
                )

        raise ProviderUnavailableError(
            "所有已配置 LLM Provider 均不可用或已熔断: " + ("; ".join(errors) or "no active providers")
        )

    def _record_failure(self, provider_name: str) -> None:
        count = self._consecutive_failures.get(provider_name, 0) + 1
        self._consecutive_failures[provider_name] = count
        if count >= self._cb_threshold:
            logger.warning(
                "Provider %s 连续失败 %d 次（达阈值 %d），本次运行熔断切备",
                provider_name,
                count,
                self._cb_threshold,
            )
            self._tripped.add(provider_name)

    @classmethod
    def from_llm_config(
        cls,
        llm_cfg: LLMConfig,
        *,
        base_url_override: str | None = None,
        model_override: str | None = None,
        env: Mapping[str, str] | None = None,
        session_id: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        sdk_factory: Callable[..., Any] = _default_sdk_factory,
    ) -> LLMRouter:
        """从强类型 LLMConfig 构建路由器，保留 LLM_BASE_URL / LLM_MODEL / CLI 覆盖首位 Provider 兼容。"""
        source_env = dict(env) if env is not None else dict(os.environ)
        providers = list(llm_cfg.providers)
        first = providers[0]
        eff_base = (
            (base_url_override or "").strip()
            or str(source_env.get("LLM_BASE_URL") or "").strip()
            or first.base_url
        )
        eff_model = (
            (model_override or "").strip()
            or str(source_env.get("LLM_MODEL") or "").strip()
            or first.model
        )
        if eff_base != first.base_url or eff_model != first.model:
            providers[0] = first.model_copy(update={"base_url": eff_base, "model": eff_model})

        return cls(
            providers=providers,
            env=source_env,
            circuit_breaker_threshold=llm_cfg.circuit_breaker_threshold,
            max_retries_per_provider=llm_cfg.max_retries_per_provider,
            session_id=session_id,
            sleep_fn=sleep_fn,
            sdk_factory=sdk_factory,
        )
