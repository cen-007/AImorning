"""AImorning v1.2 收敛版流水线编排骨架（极简强类型事件溯源 + 分阶段重放）。

阶段与持久化契约：
  stage=generate:
    1. Collect    — 并发抓取元数据，追加 SourceChecked 强类型事件（单源失败记录并跳过）
    2. Normalize  — 时区、canonical URL、标题归一、GitHub 时间特例
    3. Prefilter  — 24h/48h 时间窗、预聚类、读取 state/seen.json 去重
    4. Rank       — DeepSeek 全局打分聚类 + 配额选品
    5. Enrich     — 仅对入围 16–20 条并发抓前 3000 字正文(trafilatura)/GitHub README
    6. Summarize  — 基于真实正文写作 + 弹性字数验收（Pass 2 Critic 由 llm.critic_enabled 控制）
    7. Persist    — live 模式：追加 events/YYYY-MM/YYYY-MM-DD.jsonl，写入
                    archive/YYYY-MM/YYYY-MM-DD.{md,json}，调用 event_store 重建 state/；
                    dry-run 模式：绝不污染 events/、archive/、state/，
                    预览产物写 out/，调试事件流统一写 out/events-YYYY-MM-DD.jsonl
  stage=render:
    8. Render     — 从 archive/YYYY-MM/YYYY-MM-DD.json 强契约快照渲染 templates/site/
  stage=deliver:
    9. Deliver    — Pages 上线后发邮件（templates/email.html.j2，QQ SMTP / Resend）；
                    失败时 PushPlus 发 1 条补发卡片；追加 DeliveryAttempted 事件并重建 state/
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


def archive_paths_for_date(archive_dir: Path, target_date: str) -> tuple[Path, Path]:
    """返回指定日期的归档路径 (markdown_path, json_snapshot_path)。"""
    month_dir = archive_dir / target_date[:7]
    return month_dir / f"{target_date}.md", month_dir / f"{target_date}.json"


def dry_run_event_file(out_dir: Path, target_date: str) -> Path:
    """dry-run 调试事件流输出路径（与正式 events/ 彻底隔离）。"""
    return out_dir / f"events-{target_date}.jsonl"


def run_collect_only(
    *,
    date: str,
    config_dir: Path,
    out_dir: Path,
    source_id: str | None = None,
    batch: int | None = None,
    probe_enrich: int = 0,
) -> int:
    """M1 信源探针：抓取元数据与可选正文抽样，输出验证表与候选快照（不调 LLM、不发信）。"""
    from aimorning.collect import run_collect_probe

    exit_code, _ = run_collect_probe(
        target_date=date,
        config_dir=config_dir,
        out_dir=out_dir,
        source_id=source_id,
        batch=batch,
        probe_enrich=probe_enrich,
    )
    return exit_code


def run_llm_probe_only(
    *,
    date: str,
    config_dir: Path,
    out_dir: Path,
    candidates_file: Path | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
    write_top_n: int = 10,
    compare_write: bool = True,
) -> int:
    """探针 B：基于候选快照实测 OpenAI 兼容 LLM 打分与写作对比（零副作用，仅输出到 out/）。"""
    from aimorning.llm import run_llm_probe

    exit_code, _ = run_llm_probe(
        target_date=date,
        config_dir=config_dir,
        out_dir=out_dir,
        candidates_file=candidates_file,
        model_override=model_override,
        base_url_override=base_url_override,
        write_top_n=write_top_n,
        compare_write=compare_write,
    )
    return exit_code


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
