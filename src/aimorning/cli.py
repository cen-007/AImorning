"""AImorning CLI 入口（遵循 ADR-0001 / v1.2 退出码与分阶段重放契约）。"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Sequence

from aimorning import __version__
from aimorning.envfile import load_env_file
from aimorning.event_store import rebuild_and_write_projections, trace_events
from aimorning.logging_setup import setup_logging
from aimorning.normalize import today_shanghai_str
from aimorning.pipeline import (
    PipelineConfig,
    run_collect_only,
    run_daily_pipeline,
    run_llm_probe_only,
)

# 约定退出码
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DELIVERY_FAILED = 2
EXIT_GENERATION_FAILED = 3

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aimorning",
        description="AImorning — 每天早上的中文 AI、科技创新与 GitHub 精选早报",
    )
    parser.add_argument("--version", action="version", version=f"aimorning {__version__}")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="等价于 `run --dry-run`：仅生成预览产物到 out/，不发信、不写 archive/state",
    )
    parser.add_argument("--date", default=None, help="目标日期 YYYY-MM-DD（默认 Asia/Shanghai 当天）")
    parser.add_argument("--config-dir", default="config", help="配置目录路径（默认 config）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="运行完整早报流水线或单阶段重放")
    run_parser.add_argument("--dry-run", action="store_true", help="仅输出到 out/，零外部副作用")
    run_parser.add_argument(
        "--stage",
        choices=("full", "generate", "render", "deliver"),
        default="full",
        help="执行阶段（支持基于 archive/*.json 快照零成本重放）",
    )
    run_parser.add_argument("--date", default=None, help="目标日期 YYYY-MM-DD")
    run_parser.add_argument("--force", action="store_true", help="忽略当日幂等记录强制重跑（仅手动）")
    run_parser.add_argument("--config-dir", default="config", help="配置目录路径")
    run_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    collect_parser = subparsers.add_parser(
        "collect", help="仅抓取元数据并输出信源验证/巡检表（不调 LLM、不发信）"
    )
    collect_parser.add_argument("--date", default=None, help="目标日期 YYYY-MM-DD")
    collect_parser.add_argument("--source", default=None, help="只抓取指定 source id")
    collect_parser.add_argument("--batch", type=int, default=None, help="只抓取指定敏捷批次（1 或 2）")
    collect_parser.add_argument(
        "--probe-enrich",
        type=int,
        default=0,
        help="每源抽样前 N 条实测正文/README 抽取成功率与字数（默认 0 不抽样）",
    )
    collect_parser.add_argument("--out", default="out", help="验证结果输出目录（默认 out）")
    collect_parser.add_argument("--config-dir", default="config", help="配置目录路径")
    collect_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    probe_llm_parser = subparsers.add_parser(
        "probe-llm", help="探针 B：基于候选快照实测 OpenAI 兼容 LLM 打分与写作（零副作用，仅写 out/）"
    )
    probe_llm_parser.add_argument("--date", default=None, help="目标日期 YYYY-MM-DD")
    probe_llm_parser.add_argument(
        "--candidates",
        default=None,
        help="候选 JSON 路径（默认 out/candidates-YYYY-MM-DD.json）",
    )
    probe_llm_parser.add_argument(
        "--base-url",
        default=None,
        help="覆盖 LLM_BASE_URL 与 settings.yaml 中的接口地址",
    )
    probe_llm_parser.add_argument(
        "--model",
        default=None,
        help="覆盖 LLM_MODEL 与 settings.yaml 中的模型 ID",
    )
    probe_llm_parser.add_argument(
        "--write-top-n",
        type=int,
        default=10,
        help="进入 Pass 1 single 写作实测的条目上限（默认 10）",
    )
    probe_llm_parser.add_argument("--out", default="out", help="输出目录（默认 out）")
    probe_llm_parser.add_argument("--config-dir", default="config", help="配置目录路径")
    probe_llm_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    rebuild_parser = subparsers.add_parser(
        "rebuild-state", help="从不可变 events/**/*.jsonl 确定性重建 state/*.json 派生视图"
    )
    rebuild_parser.add_argument("--date", default=None, help="基准日期 YYYY-MM-DD")
    rebuild_parser.add_argument("--events-dir", default="events", help="事件目录（默认 events）")
    rebuild_parser.add_argument("--state-dir", default="state", help="状态输出目录（默认 state）")
    rebuild_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    trace_parser = subparsers.add_parser(
        "trace", help="按 URL / 关键词 / source_id / event_cluster 检索历史事件溯源记录"
    )
    trace_parser.add_argument("query", help="检索关键词")
    trace_parser.add_argument("--events-dir", default="events", help="事件目录（默认 events）")
    trace_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    validate_parser = subparsers.add_parser(
        "validate-config",
        help="零网络、零 Token 强校验 config/settings.yaml 与 config/sources.yaml",
    )
    validate_parser.add_argument("--config-dir", default="config", help="配置目录路径（默认 config）")
    validate_parser.add_argument(
        "--check-env",
        action="store_true",
        help="同时检查 ${ENV_VAR} 与运行所需凭据（空字符串视为缺失）",
    )
    validate_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="以机器可读 JSON 格式输出校验结果",
    )
    validate_parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 级别日志")

    return parser


def _resolve_configured_log_level(config_dir: Path) -> str:
    """尝试从 settings.yaml 读取 runtime.logging.level；配置未就绪或损坏时安全回退 INFO。"""
    settings_path = config_dir / "settings.yaml"
    if not settings_path.is_file():
        return "INFO"
    try:
        import yaml

        raw = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            runtime = raw.get("runtime")
            if isinstance(runtime, dict):
                log_cfg = runtime.get("logging")
                if isinstance(log_cfg, dict) and isinstance(log_cfg.get("level"), str):
                    return log_cfg["level"]
    except Exception:
        return "INFO"
    return "INFO"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    load_env_file(Path(".env"))
    target_date = getattr(args, "date", None) or today_shanghai_str()
    config_dir = Path(getattr(args, "config_dir", "config"))
    setup_logging(
        level=_resolve_configured_log_level(config_dir),
        verbose=bool(getattr(args, "verbose", False)),
    )

    command = args.command
    if command is None:
        if args.dry_run:
            command = "run"
        else:
            parser.print_help()
            return EXIT_OK

    if command == "collect":
        return run_collect_only(
            date=target_date,
            config_dir=config_dir,
            out_dir=Path(args.out),
            source_id=args.source,
            batch=args.batch,
            probe_enrich=args.probe_enrich,
        )

    if command == "probe-llm":
        return run_llm_probe_only(
            date=target_date,
            config_dir=config_dir,
            out_dir=Path(args.out),
            candidates_file=Path(args.candidates) if args.candidates else None,
            model_override=args.model,
            base_url_override=args.base_url,
            write_top_n=args.write_top_n,
        )

    if command == "rebuild-state":
        rebuild_and_write_projections(
            Path(args.events_dir),
            Path(args.state_dir),
            today=target_date,
        )
        logger.info("已从 %s 重建 state 投影到 %s", args.events_dir, args.state_dir)
        return EXIT_OK

    if command == "trace":
        matches = trace_events(Path(args.events_dir), args.query)
        for evt in matches:
            print(json.dumps(evt.to_dict(), ensure_ascii=False))
        return EXIT_OK

    if command == "validate-config":
        from aimorning.config_schema import validate_config_dir

        report = validate_config_dir(
            config_dir,
            check_env=bool(args.check_env),
        )
        if args.as_json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        elif report.ok:
            print(
                f"CONFIG OK: schema_version={report.schema_version}, locale={report.locale}, "
                f"sources={report.sources_enabled}/{report.sources_total} enabled"
            )
        else:
            for err in report.errors:
                print(f"CONFIG ERROR: {err}")
        return EXIT_OK if report.ok else EXIT_ERROR

    if command == "run":
        cfg = PipelineConfig(
            date=target_date,
            stage=getattr(args, "stage", "full"),
            dry_run=bool(getattr(args, "dry_run", False)),
            force=bool(getattr(args, "force", False)),
            config_dir=config_dir,
        )
        return run_daily_pipeline(cfg)

    parser.print_help()
    return EXIT_ERROR
