"""M3 投递闭环全离线单测（假 SMTP / MockTransport / Event Sourcing 幂等与退出码契约）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aimorning.config_schema import AppConfig, load_app_config
from aimorning.deliver import (
    EXIT_DELIVERY_FAILED,
    EXIT_OK,
    build_pushplus_card_markdown,
    deliver_report,
    resolve_email_provider,
)
from aimorning.event_store import iter_events
from aimorning.models import DeliveryAttempted, DigestItem, DigestReport, HealthSummary
from aimorning.pipeline import PipelineConfig, archive_paths_for_date, run_daily_pipeline
from aimorning.state import atomic_write_json, read_json_or_default


class _FakeSMTP:
    """记录登录与发信行为的离线假 SMTP_SSL 客户端。"""

    def __init__(self, *, fail_on_send: Exception | None = None) -> None:
        self.fail_on_send = fail_on_send
        self.connections: list[tuple[str, int, float]] = []
        self.logins: list[tuple[str, str]] = []
        self.sent_messages: list[Any] = []

    def factory(self, host: str, port: int, *, timeout: float = 25) -> _FakeSMTP:
        self.connections.append((host, port, timeout))
        return self

    def __enter__(self) -> _FakeSMTP:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        self.logins.append((user, password))

    def send_message(self, msg: Any) -> None:
        if self.fail_on_send is not None:
            raise self.fail_on_send
        self.sent_messages.append(msg)


def _sample_report(*, item_count: int = 12) -> DigestReport:
    ai_items = [
        DigestItem(
            id=f"ai#{i}",
            section="ai",
            title_zh=f"AI 进展条目 {i}",
            title_original=f"AI Progress Item {i}",
            lang="en",
            source_name="OpenAI News",
            source_type="一手",
            published_at_display="2026-12-26 07:00",
            summary=f"这是 AI 条目 {i} 的严谨中文摘要，只描述原文中明确出现的事实与数据。",
            why=f"AI 关键影响 {i}",
            canonical_url=f"https://openai.com/news/item-{i}",
            event_cluster=f"ai-{i}",
        )
        for i in range(1, min(6, item_count + 1))
    ]
    tech_items = [
        DigestItem(
            id=f"tech#{i}",
            section="tech",
            title_zh=f"科技创新条目 {i}",
            title_original=f"Tech Innovation {i}",
            lang="en",
            source_name="MIT Technology Review",
            source_type="分析",
            published_at_display="2026-12-26 07:10",
            summary=f"这是科技条目 {i} 的严谨中文摘要，交代技术路线与工程落地边界。",
            why=f"科技突破价值 {i}",
            canonical_url=f"https://technologyreview.com/item-{i}",
            event_cluster=f"tech-{i}",
        )
        for i in range(1, max(1, min(5, item_count - len(ai_items) + 1)))
    ]
    gh_count = max(0, item_count - len(ai_items) - len(tech_items))
    github_items = [
        DigestItem(
            id=f"gh#{i}",
            section="github",
            title_zh=f"开源项目 {i}",
            title_original=f"acme/repo-{i}",
            lang="en",
            source_name="GitHub Trending",
            source_type="社区",
            published_at_display="2026-12-26 07:20",
            summary=f"这是 GitHub 项目 {i} 的摘要，基于仓库 README 提取核心能力与适用场景。",
            why=f"开源实用价值 {i}",
            canonical_url=f"https://github.com/acme/repo-{i}",
            event_cluster=f"gh-{i}",
        )
        for i in range(1, gh_count + 1)
    ]
    return DigestReport(
        date="2026-12-26",
        brief=["速览一：AI 模型迭代。", "速览二：固态电池突破。", "速览三：开源推理加速。"],
        ai_items=ai_items,
        tech_items=tech_items,
        github_items=github_items,
        page_url="https://cen-007.github.io/AImorning/posts/2026-12-26.html",
        first_hand_ratio=0.75,
        health=HealthSummary(
            status_label="正常",
            sources_ok=8,
            sources_total=8,
            critic_fixes=0,
            elapsed_seconds=35,
        ),
    )


def _load_settings() -> AppConfig:
    return load_app_config(ROOT / "config" / "settings.yaml")


class TestDeliverClosure(unittest.TestCase):
    def test_pushplus_self_contained_card_format_and_top10_cap(self) -> None:
        report = _sample_report(item_count=12)
        card = build_pushplus_card_markdown(report, max_items=10)
        self.assertIn("今日速览", card)
        self.assertIn("速览一：AI 模型迭代。", card)
        self.assertIn("核心精选（Top 10）", card)
        self.assertIn("1. **[AI] AI 进展条目 1**", card)
        self.assertIn("AI 关键影响 1", card)
        self.assertIn("10. ", card)
        self.assertNotIn("11. ", card)
        self.assertIn("https://cen-007.github.io/AImorning/posts/2026-12-26.html", card)

    def test_qq_smtp_success_and_heartbeat_failure_non_blocking(self) -> None:
        settings = _load_settings()
        fake_smtp = _FakeSMTP()
        hb_hits: list[str] = []

        def http_handler(request: httpx.Request) -> httpx.Response:
            hb_hits.append(str(request.url))
            return httpx.Response(503)  # 模拟 Healthchecks 暂时故障

        env = {
            "QQ_SMTP_USER": "demo@qq.com",
            "QQ_SMTP_AUTH_CODE": "auth-code-123",
            "MAIL_TO": "reader@qq.com",
            "HEALTHCHECKS_PING_URL": "https://hc-ping.test/uuid",
        }
        outcome = deliver_report(
            _sample_report(item_count=4),
            settings=settings,
            env=env,
            templates_dir=ROOT / "templates",
            smtp_factory=fake_smtp.factory,
            http_transport=httpx.MockTransport(http_handler),
        )
        self.assertEqual(outcome.exit_code, EXIT_OK)
        self.assertEqual(outcome.delivered_channel, "qq_smtp")
        self.assertFalse(outcome.heartbeat_ok)  # 心跳失败仅记录 warning，不阻断退出 0
        self.assertEqual(len(hb_hits), 1)
        self.assertEqual(fake_smtp.connections[0][:2], ("smtp.qq.com", 465))
        self.assertEqual(fake_smtp.logins, [("demo@qq.com", "auth-code-123")])
        self.assertEqual(len(fake_smtp.sent_messages), 1)
        msg = fake_smtp.sent_messages[0]
        self.assertEqual(msg["Subject"], "AImorning · 2026-12-26")
        self.assertEqual(msg["To"], "reader@qq.com")
        self.assertEqual(len(outcome.events), 1)
        self.assertEqual(outcome.events[0], DeliveryAttempted(channel="qq_smtp", ok=True))

    def test_resend_provider_switch_via_env(self) -> None:
        settings = _load_settings()
        self.assertEqual(resolve_email_provider(settings.digest.deliver, env={"EMAIL_PROVIDER": "resend"}), "resend")

        captured: list[dict[str, Any]] = []

        def http_handler(request: httpx.Request) -> httpx.Response:
            if "api.resend.com" in str(request.url):
                captured.append(
                    {
                        "auth": request.headers.get("authorization"),
                        "body": json.loads(request.content.decode("utf-8")),
                    }
                )
                return httpx.Response(200, json={"id": "re_msg_1"})
            return httpx.Response(200, text="ok")

        outcome = deliver_report(
            _sample_report(item_count=3),
            settings=settings,
            env={
                "EMAIL_PROVIDER": "resend",
                "RESEND_API_KEY": "re_test_key",
                "MAIL_TO": "reader@qq.com",
                "HEALTHCHECKS_PING_URL": "https://hc-ping.test/uuid",
            },
            templates_dir=ROOT / "templates",
            http_transport=httpx.MockTransport(http_handler),
        )
        self.assertEqual(outcome.exit_code, EXIT_OK)
        self.assertEqual(outcome.delivered_channel, "resend")
        self.assertTrue(outcome.heartbeat_ok)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["auth"], "Bearer re_test_key")
        self.assertEqual(captured[0]["body"]["to"], ["reader@qq.com"])
        self.assertIn("AImorning · 2026-12-26", captured[0]["body"]["html"])

    def test_primary_fail_pushplus_fallback_and_dual_failure_exit_2(self) -> None:
        settings = _load_settings()
        broken_smtp = _FakeSMTP(fail_on_send=RuntimeError("550 SMTP rejected"))

        # 场景 1：QQ SMTP 失败 -> PushPlus 单条补发成功（退出 0 + 记两条事件）
        pp_payloads: list[dict[str, Any]] = []
        hb_calls: list[str] = []

        def pp_ok_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "pushplus.plus" in u:
                pp_payloads.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(200, json={"code": 200, "msg": "请求成功"})
            hb_calls.append(u)
            return httpx.Response(200, text="ok")

        env = {
            "QQ_SMTP_USER": "demo@qq.com",
            "QQ_SMTP_AUTH_CODE": "auth-code",
            "PUSHPLUS_TOKEN": "pp-tok-123",
            "HEALTHCHECKS_PING_URL": "https://hc-ping.test/uuid",
        }
        res_fb = deliver_report(
            _sample_report(item_count=12),
            settings=settings,
            env=env,
            templates_dir=ROOT / "templates",
            smtp_factory=broken_smtp.factory,
            http_transport=httpx.MockTransport(pp_ok_handler),
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(res_fb.exit_code, EXIT_OK)
        self.assertEqual(res_fb.delivered_channel, "pushplus")
        self.assertEqual(len(pp_payloads), 1)  # 固定只发 1 条，绝不刷屏
        self.assertIn("核心精选（Top 10）", pp_payloads[0]["content"])
        self.assertEqual(len(hb_calls), 1)
        self.assertEqual([e.channel for e in res_fb.events], ["qq_smtp", "pushplus"])
        self.assertEqual([e.ok for e in res_fb.events], [False, True])

        # 场景 2：PushPlus 返回 HTTP 200 但业务码 code=900（坏样本）-> 双失败退出码 2 且不 Ping 心跳
        hb_calls_fail: list[str] = []

        def pp_bad_code_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "pushplus.plus" in u:
                return httpx.Response(200, json={"code": 900, "msg": "token无效"})
            hb_calls_fail.append(u)
            return httpx.Response(200, text="ok")

        res_dual = deliver_report(
            _sample_report(item_count=4),
            settings=settings,
            env=env,
            templates_dir=ROOT / "templates",
            smtp_factory=broken_smtp.factory,
            http_transport=httpx.MockTransport(pp_bad_code_handler),
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(res_dual.exit_code, EXIT_DELIVERY_FAILED)
        self.assertIsNone(res_dual.delivered_channel)
        self.assertEqual(hb_calls_fail, [])
        self.assertEqual([e.ok for e in res_dual.events], [False, False])
        self.assertIn("code=900", res_dual.events[1].error or "")

    def test_pipeline_deliver_event_sourcing_idempotency_and_failed_retry(self) -> None:
        settings = _load_settings()
        report = _sample_report(item_count=5)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            cfg_dir.mkdir()
            settings_raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            (cfg_dir / "settings.yaml").write_text(yaml.safe_dump(settings_raw), encoding="utf-8")

            _, json_arch = archive_paths_for_date(root / "archive", "2026-12-26")
            atomic_write_json(json_arch, report.to_dict())

            base_cfg = PipelineConfig(
                date="2026-12-26",
                stage="deliver",
                dry_run=False,
                force=False,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            env = {
                "QQ_SMTP_USER": "demo@qq.com",
                "QQ_SMTP_AUTH_CODE": "auth-code",
                "PUSHPLUS_TOKEN": "pp-tok",
            }

            # 1. 双失败 -> 返回 2，但失败事件必须落入 events/ 且 state/sent.json 投影为 failed
            broken_smtp = _FakeSMTP(fail_on_send=RuntimeError("smtp timeout"))
            bad_pp = httpx.MockTransport(lambda _r: httpx.Response(500))
            code_fail = run_daily_pipeline(
                base_cfg,
                env=env,
                smtp_factory=broken_smtp.factory,
                http_transport=bad_pp,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(code_fail, EXIT_DELIVERY_FAILED)
            sent_after_fail = read_json_or_default(root / "state" / "sent.json", {})
            self.assertEqual(sent_after_fail["days"]["2026-12-26"]["status"], "failed")

            # 2. 上次是 failed -> 不传 --force 也允许重跑并成功补发（status=supplemented）
            ok_pp = httpx.MockTransport(
                lambda _r: httpx.Response(200, json={"code": 200, "msg": "ok"})
            )
            code_supp = run_daily_pipeline(
                base_cfg,
                env=env,
                smtp_factory=broken_smtp.factory,
                http_transport=ok_pp,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(code_supp, EXIT_OK)
            sent_after_supp = read_json_or_default(root / "state" / "sent.json", {})
            self.assertEqual(sent_after_supp["days"]["2026-12-26"]["status"], "supplemented")

            # 3. 已是 supplemented 且不传 --force -> 幂等跳过（0 SMTP 调用）
            ok_smtp = _FakeSMTP()
            code_skip = run_daily_pipeline(
                base_cfg,
                env=env,
                smtp_factory=ok_smtp.factory,
                http_transport=ok_pp,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(code_skip, EXIT_OK)
            self.assertEqual(len(ok_smtp.sent_messages), 0)

            # 4. 传 --force -> 强制通过主通道重发（status 升级为 sent）
            force_cfg = PipelineConfig(
                date="2026-12-26",
                stage="deliver",
                dry_run=False,
                force=True,
                config_dir=cfg_dir,
                events_dir=root / "events",
                state_dir=root / "state",
                archive_dir=root / "archive",
                site_dir=root / "site",
                out_dir=root / "out",
            )
            code_force = run_daily_pipeline(
                force_cfg,
                env=env,
                smtp_factory=ok_smtp.factory,
                http_transport=ok_pp,
                sleep_fn=lambda _s: None,
                templates_dir=ROOT / "templates",
            )
            self.assertEqual(code_force, EXIT_OK)
            self.assertEqual(len(ok_smtp.sent_messages), 1)
            sent_final = read_json_or_default(root / "state" / "sent.json", {})
            self.assertEqual(sent_final["days"]["2026-12-26"]["status"], "sent")

            # 校验所有事件均通过强类型 Event Sourcing 落库且零损坏行
            recs, corrupted = iter_events(root / "events")
            self.assertEqual(corrupted, 0)
            self.assertEqual(len(recs), 5)  # 2(fail) + 2(supp) + 1(force sent)
            self.assertTrue(all(isinstance(r.event, DeliveryAttempted) for r in recs))


if __name__ == "__main__":
    unittest.main()
