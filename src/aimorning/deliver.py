"""M3 投递模块（QQ SMTP / Resend 主邮件 + 免梯子自包含 PushPlus 单条补发 + Healthchecks 心跳）。

单向数据流约束：
- 本模块不直接写入 state/*.json 或 events/*.jsonl；
- 所有投递尝试以不可变 DeliveryAttempted 事件列表返回，由 pipeline.py 经 event_store 追加并投影。
"""

from __future__ import annotations

import logging
import os
import smtplib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from typing import Any

import httpx

from aimorning.config_schema import AppConfig, DeliverConfig
from aimorning.http import create_http_client
from aimorning.models import DeliveryAttempted, DigestItem, DigestReport
from aimorning.render import render_email_html, render_markdown

logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_DELIVERY_FAILED = 2


@dataclass(frozen=True)
class DeliverOutcome:
    exit_code: int
    skipped: bool = False
    delivered_channel: str | None = None
    events: list[DeliveryAttempted] = field(default_factory=list)
    heartbeat_ok: bool | None = None


def resolve_email_provider(
    deliver_cfg: DeliverConfig,
    env: dict[str, str] | None = None,
) -> str:
    """解析主邮件通道：环境变量 EMAIL_PROVIDER > config/settings.yaml > qq_smtp。"""
    source = env if env is not None else os.environ
    env_val = str(source.get("EMAIL_PROVIDER") or "").strip().lower()
    if env_val:
        return env_val
    return deliver_cfg.email_provider.strip().lower()


def select_pushplus_highlights(
    report: DigestReport,
    *,
    max_items: int = 10,
) -> list[DigestItem]:
    """按 AI / 科技 / GitHub 三板块轮转均衡抽取 Top N 精选，保持原板块分组阅读顺序输出。"""
    if max_items <= 0:
        return []
    all_items = report.all_items
    if len(all_items) <= max_items:
        return all_items

    pools = (report.ai_items, report.tech_items, report.github_items)
    picked_ids: set[int] = set()
    idx = 0
    while len(picked_ids) < max_items:
        progressed = False
        for pool in pools:
            if idx < len(pool):
                picked_ids.add(id(pool[idx]))
                progressed = True
                if len(picked_ids) >= max_items:
                    break
        if not progressed:
            break
        idx += 1
    return [item for item in all_items if id(item) in picked_ids]


def build_pushplus_card_markdown(report: DigestReport, *, max_items: int = 10) -> str:
    """构造免梯子自包含 PushPlus 单条补发卡片：今日速览(3) + 三板块均衡 Top 10 + Pages 链接。"""
    lines = [
        f"## AImorning · {report.date}（主邮件失败补发）",
        "",
        f"共 **{report.total_items}** 条 · 一手/分析占比 **{report.first_hand_ratio * 100:.0f}%**",
        "",
    ]

    if report.brief:
        lines.append("### 今日速览")
        for b in report.brief[:3]:
            lines.append(f"- {b}")
        lines.append("")

    section_labels = {"ai": "AI", "tech": "科技", "github": "GitHub"}
    top_items: list[DigestItem] = select_pushplus_highlights(report, max_items=max_items)
    if top_items:
        lines.append(f"### 核心精选（Top {len(top_items)}）")
        for idx, item in enumerate(top_items, start=1):
            sec = section_labels.get(item.section, item.section)
            title = item.title_zh or item.title_original
            lines.append(f"{idx}. **[{sec}] {title}**")
            lines.append(f"   - {item.why}")
        lines.append("")

    if report.page_url:
        lines.append(f"[查看完整网页版（含全部摘要与原文链接）]({report.page_url})")
    else:
        lines.append("完整内容已同步存档至 GitHub 仓库 `archive/`。")

    return "\n".join(lines)


def send_email_qq_smtp(
    *,
    subject: str,
    plain_text: str,
    html_text: str,
    settings: AppConfig,
    env: dict[str, str] | None = None,
    smtp_factory: Callable[..., Any] = smtplib.SMTP_SSL,
) -> None:
    """通过 QQ 邮箱 SMTP_SSL (465) 发送纯文本 + HTML 邮件。"""
    source = env if env is not None else os.environ
    smtp_cfg = settings.digest.deliver.smtp
    user = str(source.get("QQ_SMTP_USER") or "").strip()
    auth_code = str(source.get("QQ_SMTP_AUTH_CODE") or "").strip()
    mail_to = str(source.get("MAIL_TO") or user).strip()
    host = str(source.get("QQ_SMTP_HOST") or smtp_cfg.host).strip()
    port = int(source.get("QQ_SMTP_PORT") or smtp_cfg.port)
    timeout = smtp_cfg.timeout_seconds

    if not user or not auth_code:
        raise ValueError("缺少 QQ_SMTP_USER 或 QQ_SMTP_AUTH_CODE 凭据")
    if not mail_to:
        raise ValueError("缺少收件人 MAIL_TO（或 QQ_SMTP_USER）")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("AImorning", user))
    msg["To"] = mail_to
    msg.set_content(plain_text, subtype="plain", charset="utf-8")
    msg.add_alternative(html_text, subtype="html", charset="utf-8")

    with smtp_factory(host, port, timeout=timeout) as server:
        server.login(user, auth_code)
        server.send_message(msg)


def send_email_resend(
    *,
    subject: str,
    plain_text: str,
    html_text: str,
    settings: AppConfig,
    env: dict[str, str] | None = None,
    http_transport: httpx.BaseTransport | None = None,
) -> None:
    """通过 Resend HTTP API 发送 HTML 邮件（免域名 onboarding@resend.dev 可直投注册本人邮箱）。"""
    source = env if env is not None else os.environ
    resend_cfg = settings.digest.deliver.resend
    api_key = str(source.get("RESEND_API_KEY") or "").strip()
    mail_to = str(source.get("MAIL_TO") or source.get("QQ_SMTP_USER") or "").strip()
    endpoint = resend_cfg.endpoint.strip()
    from_addr = resend_cfg.from_address.strip()

    if not api_key:
        raise ValueError("缺少 RESEND_API_KEY 凭据")
    if not mail_to:
        raise ValueError("缺少收件人 MAIL_TO")

    with create_http_client(read_timeout=20.0, transport=http_transport) as client:
        resp = client.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "from": from_addr,
                "to": [mail_to],
                "subject": subject,
                "html": html_text,
                "text": plain_text,
            },
        )
        resp.raise_for_status()


def send_pushplus_card(
    *,
    title: str,
    content_markdown: str,
    settings: AppConfig,
    env: dict[str, str] | None = None,
    http_transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """向 PushPlus 固定发送 1 条自包含 Markdown 补发卡片，校验 HTTP 与 JSON code == 200。"""
    source = env if env is not None else os.environ
    pp_cfg = settings.digest.deliver.pushplus
    token = str(source.get("PUSHPLUS_TOKEN") or "").strip()
    endpoint = pp_cfg.endpoint.strip()
    max_retries = max(0, pp_cfg.retry)

    if not token:
        raise ValueError("缺少 PUSHPLUS_TOKEN 凭据")

    payload = {
        "token": token,
        "title": title,
        "content": content_markdown,
        "template": "markdown",
    }

    last_exc: Exception | None = None
    with create_http_client(read_timeout=15.0, transport=http_transport) as client:
        for attempt in range(max_retries + 1):
            try:
                resp = client.post(endpoint, json=payload)
                resp.raise_for_status()
                body = resp.json()
                code = body.get("code")
                if code != 200:
                    raise RuntimeError(f"PushPlus API error code={code}: {body.get('msg')}")
                return
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise
                sleep_fn(float(attempt + 1))

    if last_exc is not None:
        raise last_exc


def ping_healthchecks(
    *,
    env: dict[str, str] | None = None,
    http_transport: httpx.BaseTransport | None = None,
) -> bool | None:
    """成功投递后 Ping Healthchecks.io 死人开关；未配置返回 None，失败仅记 warning 不抛错。"""
    source = env if env is not None else os.environ
    url = str(source.get("HEALTHCHECKS_PING_URL") or "").strip()
    if not url:
        return None
    try:
        with create_http_client(read_timeout=10.0, transport=http_transport) as client:
            resp = client.get(url)
            resp.raise_for_status()
        logger.info("Healthchecks.io 心跳发送成功")
        return True
    except Exception as exc:
        logger.warning("Healthchecks.io 心跳发送失败（不阻断主流程）: %s", exc)
        return False


def deliver_report(
    report: DigestReport,
    *,
    settings: AppConfig,
    env: dict[str, str] | None = None,
    templates_dir: Path | None = None,
    smtp_factory: Callable[..., Any] = smtplib.SMTP_SSL,
    http_transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> DeliverOutcome:
    """执行主邮件投递 -> 失败则 PushPlus 单条补发 -> 成功则 Ping 心跳，返回事件与退出码。"""
    deliver_cfg = settings.digest.deliver
    render_cfg = settings.digest.render
    provider = resolve_email_provider(deliver_cfg, env=env)
    subject = f"AImorning · {report.date}"
    plain_text = render_markdown(report, locale=settings.digest.locale)
    html_text = render_email_html(
        report,
        templates_dir=templates_dir,
        max_bytes=render_cfg.email_max_bytes,
    )

    events: list[DeliveryAttempted] = []

    # 1. 主邮件通道（qq_smtp | resend）
    try:
        if provider == "qq_smtp":
            send_email_qq_smtp(
                subject=subject,
                plain_text=plain_text,
                html_text=html_text,
                settings=settings,
                env=env,
                smtp_factory=smtp_factory,
            )
        elif provider == "resend":
            send_email_resend(
                subject=subject,
                plain_text=plain_text,
                html_text=html_text,
                settings=settings,
                env=env,
                http_transport=http_transport,
            )
        else:
            raise ValueError(f"Unsupported email_provider: {provider}")

        events.append(DeliveryAttempted(channel=provider, ok=True))
        logger.info("主邮件通道 (%s) 发送成功：%s", provider, subject)
        hb = ping_healthchecks(env=env, http_transport=http_transport)
        return DeliverOutcome(
            exit_code=EXIT_OK,
            delivered_channel=provider,
            events=events,
            heartbeat_ok=hb,
        )
    except Exception as exc:
        logger.warning("主邮件通道 (%s) 发送失败，切换 PushPlus 单条补发: %s", provider, exc)
        events.append(DeliveryAttempted(channel=provider, ok=False, error=str(exc)))

    # 2. 主通道失败 -> PushPlus 免梯子自包含单条卡片补发
    try:
        card_md = build_pushplus_card_markdown(report)
        send_pushplus_card(
            title=f"AImorning · {report.date}（微信速览补发）",
            content_markdown=card_md,
            settings=settings,
            env=env,
            http_transport=http_transport,
            sleep_fn=sleep_fn,
        )
        events.append(DeliveryAttempted(channel="pushplus", ok=True))
        logger.info("PushPlus 单条补发成功：%s", report.date)
        hb = ping_healthchecks(env=env, http_transport=http_transport)
        return DeliverOutcome(
            exit_code=EXIT_OK,
            delivered_channel="pushplus",
            events=events,
            heartbeat_ok=hb,
        )
    except Exception as exc:
        logger.error("PushPlus 补发亦失败，双通道投递失败: %s", exc)
        events.append(DeliveryAttempted(channel="pushplus", ok=False, error=str(exc)))
        return DeliverOutcome(
            exit_code=EXIT_DELIVERY_FAILED,
            delivered_channel=None,
            events=events,
            heartbeat_ok=None,
        )
