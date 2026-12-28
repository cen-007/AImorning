"""V2-S2 多 Provider LLMRouter、单层熔断防放大与声明式 Header 注入单测。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import LLMProviderConfig
from aimorning.llm_router import LLMRouter, ProviderUnavailableError


class _FakeHTTPError(Exception):
    def __init__(self, msg: str, status_code: int) -> None:
        super().__init__(msg)
        self.status_code = status_code


def _ok_response(model: str, content: str = '{"ok": true}') -> Any:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
    )


class TestLLMRouter(unittest.TestCase):
    def test_primary_503_trips_circuit_and_10_calls_stay_within_12_http_requests(self) -> None:
        providers = [
            LLMProviderConfig(
                name="primary_gw",
                base_url="https://primary.test/v1",
                model="m-primary",
                api_key_env="PRIMARY_KEY",
            ),
            LLMProviderConfig(
                name="backup_gw",
                base_url="https://backup.test/v1",
                model="m-backup",
                api_key_env="BACKUP_KEY",
            ),
        ]
        sdk_init_kwargs: list[dict[str, Any]] = []
        http_calls: list[str] = []

        def sdk_factory(**kwargs: Any) -> Any:
            sdk_init_kwargs.append(kwargs)
            base_url = kwargs["base_url"]

            def _create(**req: Any) -> Any:
                http_calls.append(base_url)
                if "primary.test" in base_url:
                    raise _FakeHTTPError("Service Unavailable", 503)
                return _ok_response(req["model"])

            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))

        router = LLMRouter(
            providers=providers,
            env={"PRIMARY_KEY": "k1", "BACKUP_KEY": "k2"},
            circuit_breaker_threshold=2,
            max_retries_per_provider=1,
            sleep_fn=lambda _s: None,
            sdk_factory=sdk_factory,
        )

        # 连续 10 次逻辑调用：主失败 2 次熔断切备，后续 9 次直接走备，总 HTTP 次数必须 <= 12
        for _ in range(10):
            res = router.complete_json(
                model="m-primary",
                system_prompt="sys",
                user_prompt="user",
                temperature=0.1,
                max_tokens=128,
            )
            self.assertEqual(res.provider_name, "backup_gw")
            self.assertEqual(res.model, "m-backup")

        self.assertLessEqual(len(http_calls), 12)
        self.assertEqual(sum(1 for u in http_calls if "primary.test" in u), 2)
        self.assertEqual(sum(1 for u in http_calls if "backup.test" in u), 10)
        # 强制防放大铁律：传给 OpenAI SDK 的 max_retries 必须为 0
        self.assertTrue(all(kw.get("max_retries") == 0 for kw in sdk_init_kwargs))

    def test_402_zero_retry_failover_and_all_down_raises_unavailable(self) -> None:
        providers = [
            LLMProviderConfig(
                name="primary_gw",
                base_url="https://primary.test/v1",
                model="m-primary",
                api_key_env="PRIMARY_KEY",
            ),
            LLMProviderConfig(
                name="backup_gw",
                base_url="https://backup.test/v1",
                model="m-backup",
                api_key_env="BACKUP_KEY",
            ),
        ]
        calls_by_host: dict[str, int] = {"primary": 0, "backup": 0}

        def sdk_factory(**kwargs: Any) -> Any:
            is_primary = "primary.test" in kwargs["base_url"]

            def _create(**req: Any) -> Any:
                if is_primary:
                    calls_by_host["primary"] += 1
                    raise _FakeHTTPError("Insufficient Balance", 402)
                calls_by_host["backup"] += 1
                return _ok_response(req["model"])

            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))

        router = LLMRouter(
            providers=providers,
            env={"PRIMARY_KEY": "k1", "BACKUP_KEY": "k2"},
            sleep_fn=lambda _s: None,
            sdk_factory=sdk_factory,
        )
        res = router.complete_json(
            model="m-primary",
            system_prompt="sys",
            user_prompt="u",
            temperature=0.1,
            max_tokens=64,
        )
        # 402 必须 0 重试即切备（主只被调 1 次）
        self.assertEqual(calls_by_host["primary"], 1)
        self.assertEqual(calls_by_host["backup"], 1)
        self.assertEqual(res.provider_name, "backup_gw")

        # 主备全挂 -> 立刻抛 ProviderUnavailableError
        def all_down_factory(**kwargs: Any) -> Any:
            def _create(**_req: Any) -> Any:
                raise _FakeHTTPError("Unauthorized", 401)

            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))

        dead_router = LLMRouter(
            providers=providers,
            env={"PRIMARY_KEY": "k1", "BACKUP_KEY": "k2"},
            sleep_fn=lambda _s: None,
            sdk_factory=all_down_factory,
        )
        with self.assertRaises(ProviderUnavailableError):
            dead_router.complete_json(
                model="m-primary",
                system_prompt="sys",
                user_prompt="u",
                temperature=0.1,
                max_tokens=64,
            )

    def test_declarative_run_session_id_header_only_for_configured_provider(self) -> None:
        providers = [
            LLMProviderConfig(
                name="opencode_go",
                base_url="https://opencode.ai/zen/go/v1",
                model="deepseek-v4.1-flash",
                api_key_env="LLM_API_KEY",
                headers={"x-opencode-session": "${RUN_SESSION_ID}"},
            ),
            LLMProviderConfig(
                name="deepseek_official",
                base_url="https://api.deepseek.com",
                model="deepseek-chat",
                api_key_env="DEEPSEEK_API_KEY",
                headers={},
            ),
        ]
        captured_headers: dict[str, dict[str, str]] = {}

        def sdk_factory(**kwargs: Any) -> Any:
            captured_headers[kwargs["base_url"]] = dict(kwargs.get("default_headers") or {})

            def _create(**req: Any) -> Any:
                return _ok_response(req["model"])

            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))

        r1 = LLMRouter(
            providers=providers,
            env={"LLM_API_KEY": "k1", "DEEPSEEK_API_KEY": "k2"},
            sdk_factory=sdk_factory,
        )
        r2 = LLMRouter(
            providers=providers,
            env={"LLM_API_KEY": "k1", "DEEPSEEK_API_KEY": "k2"},
            sdk_factory=sdk_factory,
        )
        h_oc_1 = r1.resolved_headers_for("opencode_go")
        h_oc_2 = r2.resolved_headers_for("opencode_go")
        h_ds_1 = r1.resolved_headers_for("deepseek_official")

        self.assertTrue(h_oc_1["x-opencode-session"].startswith("ses_"))
        self.assertTrue(h_oc_2["x-opencode-session"].startswith("ses_"))
        self.assertNotEqual(h_oc_1["x-opencode-session"], h_oc_2["x-opencode-session"])
        self.assertEqual(h_ds_1, {})

    def test_response_format_400_fallback_is_sticky_per_provider(self) -> None:
        providers = [
            LLMProviderConfig(
                name="gw1",
                base_url="https://gw1.test/v1",
                model="m1",
                api_key_env="K1",
                supports_json_object="auto",
            )
        ]
        req_log: list[dict[str, Any]] = []

        def sdk_factory(**_kwargs: Any) -> Any:
            def _create(**req: Any) -> Any:
                req_log.append(req)
                if "response_format" in req:
                    raise _FakeHTTPError("response_format json_object not supported", 400)
                return _ok_response(req["model"])

            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))

        router = LLMRouter(providers=providers, env={"K1": "secret"}, sdk_factory=sdk_factory)
        res1 = router.complete_json(
            model="m1", system_prompt="s", user_prompt="u1", temperature=0.1, max_tokens=64
        )
        res2 = router.complete_json(
            model="m1", system_prompt="s", user_prompt="u2", temperature=0.1, max_tokens=64
        )
        self.assertFalse(res1.used_response_format)
        self.assertFalse(res2.used_response_format)
        self.assertEqual(len(req_log), 3)
        self.assertIn("response_format", req_log[0])
        self.assertNotIn("response_format", req_log[1])
        self.assertNotIn("response_format", req_log[2])


if __name__ == "__main__":
    unittest.main()
