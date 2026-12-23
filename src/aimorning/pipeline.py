"""AImorning v1.2 端到端流水线编排骨架（事件溯源 + 分阶段重放 + 三级容错）。

M0 阶段固定各阶段契约与 CLI 调用入口；M1+M2 按敏捷首批 8 源逐步填充真实实现：
  stage=generate:
    1. Collect    — 并发抓元数据 + 单源熔断半开 + 停更检测 + 同板块 backup 自动唤醒 + 大面积(<50%)熔断重试
    2. Normalize  — 时区、canonical URL、标题归一、GitHub 时间特例
    3. Prefilter  — 时间窗、个人关键词 (+/!/track/@)、预聚类、seen.json 去重
    4. Rank       — deepseek-flash 单次全局打分聚类 + Techmeme 雷达共振 + 配额选品
    5. Enrich     — 仅对入围 16–20 条抓前 3000 字正文(trafilatura)/GitHub README
    6. Summarize  — 基于真实正文写中文摘要 + tags + 热点前情脉络 + 弹性字数验收
    7. Critic     — 单编单审（Two-Pass Critic，可选 deepseek-v4-pro）终审
    8. Persist    — 追加 events/YYYY-MM/YYYY-MM-DD.jsonl + 写入 archive/YYYY-MM/YYYY-MM-DD.{md,json} + 重建 state/
  stage=render:
    9. Render     — 从 archive/**/*.json 强契约快照全量渲染 templates/site/ (posts/index/topics/feed.xml/admin.html)
  stage=deliver:
   10. Deliver    — Pages 上线后发邮件（templates/email.html.j2，QQ SMTP / Resend）；失败推 PushPlus 1 条卡片；
                    追加 delivery 事件 + 重建 sent.json + Ping Healthchecks.io
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

Stage = Literal["full", "generate", "render", "deliver"]


@dataclass(frozen=True)
class PipelineConfig:
    date: str
    stage: Stage = "full"
    dry_run: bool = False
    force: bool = False
    config_dir: Path = Path("config")
    events_dir: Path = Path("events")
    state_dir: Path = Path("state")
    archive_dir: Path = Path("archive")
    site_dir: Path = Path("site")
    out_dir: Path = Path("out")


def run_collect_only(
    *,
    date: str,
    config_dir: Path,
    out_dir: Path,
    source_id: str | None = None,
    batch: int | None = None,
) -> int:
    """M1 入口占位：仅抓取元数据并输出信源验证/巡检表（不调 LLM、不发信）。"""
    logger.info(
        "M0 骨架占位：collect 尚未接入网络适配器 (date=%s, config_dir=%s, out_dir=%s, source=%s, batch=%s)",
        date,
        config_dir,
        out_dir,
        source_id,
        batch,
    )
    return 0


def run_daily_pipeline(cfg: PipelineConfig) -> int:
    """完整每日流水线与单阶段重放入口占位（将在 M1+M2 敏捷闭环接入真实模块）。"""
    logger.info(
        "M0 骨架占位：run 流水线尚未接入业务模块 (date=%s, stage=%s, dry_run=%s, force=%s)",
        cfg.date,
        cfg.stage,
        cfg.dry_run,
        cfg.force,
    )
    return 0
