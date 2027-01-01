"""V2-S2 安全护栏单测：SSRF 防护、跨源重定向剥离敏感头、Prompt 防注入与 Workflow SHA 锁定。"""

from __future__ import annotations

import re
import socket
import sys
import unittest
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.http import create_http_client
from aimorning.security import UNTRUSTED_INPUT_RULE, UnsafeURLError, validate_safe_url

_SHA_PIN_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$")


class TestSecurityGuardrails(unittest.TestCase):
    def test_validate_safe_url_blocks_ssrf_targets_and_allows_public_https(self) -> None:
        unsafe_urls = (
            "http://127.0.0.1/admin",
            "http://localhost:8080/secret",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal",
            "http://172.16.0.5/internal",
            "http://192.168.1.1/router",
            "http://[::1]/loopback",
            "http://[::ffff:127.0.0.1]/mapped",
            "file:///etc/passwd",
            "ftp://example.com/file",
        )
        for bad in unsafe_urls:
            with self.assertRaises(UnsafeURLError, msg=f"Should reject {bad}"):
                validate_safe_url(bad)

        # DNS 解析命中内网 IP 时同样必须拦截
        def fake_dns_private(_host: str, _port: object, *_args: object) -> list[object]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 443))]

        with self.assertRaises(UnsafeURLError):
            validate_safe_url("https://rebind.evil.test/article", resolve_dns=True, resolver=fake_dns_private)

        # 公网 URL 正常放行
        self.assertEqual(validate_safe_url("https://openai.com/news/rss.xml"), "https://openai.com/news/rss.xml")

    def test_cross_origin_redirect_strips_sensitive_headers_and_blocks_internal_redirect(self) -> None:
        seen_headers: dict[str, dict[str, str]] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers[str(request.url)] = {k.lower(): v for k, v in request.headers.items()}
            if request.url.host == "origin.example.com" and request.url.path == "/start":
                return httpx.Response(302, headers={"Location": "https://other.example.org/final"})
            if request.url.host == "origin.example.com" and request.url.path == "/ssrf":
                return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
            return httpx.Response(200, text="ok")

        with create_http_client(transport=httpx.MockTransport(handler)) as client:
            resp = client.get(
                "https://origin.example.com/start",
                headers={
                    "Authorization": "Bearer super-secret",
                    "x-api-key": "key-123",
                    "x-opencode-session": "ses_abc",
                    "Cookie": "sid=xyz",
                    "X-Safe-Trace": "keep-me",
                },
            )
            self.assertEqual(resp.status_code, 200)
            final_hdrs = seen_headers["https://other.example.org/final"]
            self.assertNotIn("authorization", final_hdrs)
            self.assertNotIn("x-api-key", final_hdrs)
            self.assertNotIn("x-opencode-session", final_hdrs)
            self.assertNotIn("cookie", final_hdrs)
            self.assertEqual(final_hdrs.get("x-safe-trace"), "keep-me")

            # 恶意公网站点 302 重定向到云元数据内网地址必须被拦截
            with self.assertRaises(UnsafeURLError):
                client.get("https://origin.example.com/ssrf")

    def test_all_prompts_contain_untrusted_input_rule(self) -> None:
        prompts_dir = SRC / "aimorning" / "prompts"
        prompt_files = sorted(prompts_dir.glob("*.md"))
        self.assertGreaterEqual(len(prompt_files), 2)
        for p in prompt_files:
            content = p.read_text(encoding="utf-8")
            self.assertIn(
                UNTRUSTED_INPUT_RULE,
                content,
                msg=f"Prompt {p.name} 必须包含统一防注入常量 UNTRUSTED_INPUT_RULE",
            )

    def test_all_workflow_actions_are_pinned_to_40_char_commit_sha(self) -> None:
        wf_dir = ROOT / ".github" / "workflows"
        wf_files = sorted(wf_dir.glob("*.yml"))
        self.assertGreaterEqual(len(wf_files), 4)
        checked = 0
        for wf in wf_files:
            for line_no, raw in enumerate(wf.read_text(encoding="utf-8").splitlines(), start=1):
                stripped = raw.strip()
                if stripped.startswith("uses:") or stripped.startswith("- uses:"):
                    spec = stripped.split("uses:", 1)[1].split("#", 1)[0].strip().strip("'\"")
                    checked += 1
                    self.assertRegex(
                        spec,
                        _SHA_PIN_RE,
                        msg=f"{wf.name}:{line_no} Action '{spec}' 未 Pin 到 40 位 Commit SHA",
                    )
        self.assertGreaterEqual(checked, 10)


if __name__ == "__main__":
    unittest.main()
