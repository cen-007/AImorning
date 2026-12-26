"""通用 OpenAI 兼容（OpenCode Go / DeepSeek 等）结构化 JSON 客户端、边界校验解析器与探针 B 编排。"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from aimorning.collect import load_yaml_mapping, probe_enrich_candidate
from aimorning.http import create_http_client
from aimorning.models import Candidate, ScoredItem, Section
from aimorning.state import atomic_write_json

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


DEFAULT_BASE_URL = "https://opencode.ai/zen/go/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"


@dataclass(frozen=True)
class LLMCallResult:
    content: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    used_response_format: bool = True


def resolve_llm_api_key(env: dict[str, str] | None = None) -> str | None:
    """解析 LLM API Key：优先 LLM_API_KEY，兼容回退 DEEPSEEK_API_KEY。"""
    source = env if env is not None else os.environ
    for key in ("LLM_API_KEY", "DEEPSEEK_API_KEY"):
        val = str(source.get(key) or "").strip()
        if val:
            return val
    return None


def resolve_llm_base_url(
    llm_cfg: dict[str, Any],
    *,
    override: str | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """解析 base_url：CLI --base-url > 环境变量 LLM_BASE_URL > settings.yaml > 默认值。"""
    if override and override.strip():
        return override.strip()
    source = env if env is not None else os.environ
    env_val = str(source.get("LLM_BASE_URL") or "").strip()
    if env_val:
        return env_val
    cfg_val = str(llm_cfg.get("base_url") or "").strip()
    return cfg_val or DEFAULT_BASE_URL


def resolve_llm_model(
    llm_cfg: dict[str, Any],
    *,
    override: str | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """解析模型 ID：CLI --model > 环境变量 LLM_MODEL > settings.yaml > 默认值。"""
    if override and override.strip():
        return override.strip()
    source = env if env is not None else os.environ
    env_val = str(source.get("LLM_MODEL") or "").strip()
    if env_val:
        return env_val
    cfg_val = str(llm_cfg.get("model") or "").strip()
    return cfg_val or DEFAULT_MODEL


def is_opencode_base_url(base_url: str) -> bool:
    """严格按 hostname 判断是否为 opencode.ai 或其子域名（防止路径/仿冒域名误命中）。"""
    host = (urlsplit(base_url.strip()).hostname or "").lower()
    return host == "opencode.ai" or host.endswith(".opencode.ai")


def build_default_headers(
    base_url: str,
    *,
    session_id: str | None = None,
) -> dict[str, str]:
    """为 opencode.ai 网关按单次运行生成稳定会话头 x-opencode-session；其余端点返回空字典。"""
    if not is_opencode_base_url(base_url):
        return {}
    raw_sid = (session_id or "").strip()
    if raw_sid:
        sid = raw_sid if raw_sid.startswith("ses_") else f"ses_{raw_sid}"
    else:
        sid = f"ses_{uuid.uuid4().hex}"
    return {"x-opencode-session": sid}


def _is_response_format_unsupported_error(exc: Exception) -> bool:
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


class OpenAICompatibleLLMClient:
    """基于 openai SDK 的通用 OpenAI 兼容 JSON 调用客户端（支持 response_format 自动回退）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 90.0,
        max_retries: int = 1,
        use_response_format: bool = True,
        session_id: str | None = None,
        sdk_client: Any = None,
    ) -> None:
        self.base_url = base_url
        self._use_response_format = use_response_format
        self.default_headers = build_default_headers(base_url, session_id=session_id)
        if sdk_client is not None:
            self._client = sdk_client
        else:
            from openai import OpenAI

            client_kwargs: dict[str, Any] = {
                "api_key": api_key,
                "base_url": base_url,
                "timeout": timeout_seconds,
                "max_retries": max_retries,
            }
            if self.default_headers:
                client_kwargs["default_headers"] = self.default_headers
            self._client = OpenAI(**client_kwargs)

    def _invoke(
        self,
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
        return self._client.chat.completions.create(**kwargs)

    def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> LLMCallResult:
        t0 = time.monotonic()
        used_rf = self._use_response_format
        try:
            resp = self._invoke(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                with_response_format=used_rf,
            )
        except Exception as exc:
            if not (used_rf and _is_response_format_unsupported_error(exc)):
                raise
            logger.warning(
                "网关/模型 (%s @ %s) 不支持 response_format=json_object (%s)，自动回退至纯 Prompt JSON 约束重试",
                model,
                self.base_url,
                exc,
            )
            self._use_response_format = False
            used_rf = False
            resp = self._invoke(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                with_response_format=False,
            )

        latency_ms = int((time.monotonic() - t0) * 1000)
        choice = resp.choices[0]
        usage = resp.usage
        return LLMCallResult(
            content=choice.message.content or "",
            model=str(getattr(resp, "model", model) or model),
            finish_reason=str(choice.finish_reason or "unknown"),
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            latency_ms=latency_ms,
            used_response_format=used_rf,
        )


def load_prompt(name: str) -> str:
    path = _PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8").strip()


def extract_json_object(raw: str) -> dict[str, Any]:
    """解析 LLM 返回的 JSON 对象（兼容 ```json 代码块包裹，拒绝截断或非对象）。"""
    text = raw.strip()
    if not text:
        raise ValueError("Empty LLM response")
    cleaned = _FENCE_RE.sub("", text).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("LLM response does not contain a complete JSON object")
        parsed = json.loads(cleaned[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def _clamp_score(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(5.0, num))


def _coerce_section(raw_section: Any, candidate: Candidate) -> Section:
    if candidate.section_hint == "github":
        return "github"
    val = str(raw_section or "").strip().lower()
    if val in ("ai", "tech"):
        return val  # type: ignore[return-value]
    return "tech" if candidate.section_hint == "tech" else "ai"


def parse_score_response(
    raw_json: dict[str, Any],
    candidates: Sequence[Candidate],
) -> tuple[list[ScoredItem], dict[str, Any]]:
    """将 Pass 0 打分 JSON 校验并转换为强类型 ScoredItem 列表与召回统计。"""
    items_raw = raw_json.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("Score response missing 'items' list")

    by_id = {c.id: c for c in candidates}
    seen_ids: set[str] = set()
    unknown_ids: list[str] = []
    scored: list[ScoredItem] = []

    for row in items_raw:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id", "")).strip()
        if not cid or cid not in by_id:
            if cid:
                unknown_ids.append(cid)
            continue
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        cand = by_id[cid]
        cluster = str(row.get("event_cluster") or cid).strip().lower()
        scored.append(
            ScoredItem(
                candidate=cand,
                importance=_clamp_score(row.get("importance")),
                first_handedness=_clamp_score(row.get("first_handedness")),
                novelty=_clamp_score(row.get("novelty")),
                relevance=_clamp_score(row.get("relevance")),
                section=_coerce_section(row.get("section"), cand),
                event_cluster=cluster,
                keep_with_reason=str(row.get("keep_with_reason") or "").strip(),
            )
        )

    # 统计跨源共振数（同一 event_cluster 覆盖的独立 source_id 数量）
    cluster_sources: dict[str, set[str]] = {}
    for item in scored:
        cluster_sources.setdefault(item.event_cluster, set()).add(item.candidate.source_id)
    for item in scored:
        item.resonance_count = len(cluster_sources.get(item.event_cluster, {item.candidate.source_id}))

    scored.sort(key=lambda s: (s.final_score, s.importance), reverse=True)
    missing_ids = [c.id for c in candidates if c.id not in seen_ids]
    section_counts = {"ai": 0, "tech": 0, "github": 0}
    for item in scored:
        section_counts[item.section] += 1

    input_count = len(candidates)
    stats = {
        "input_count": input_count,
        "returned_count": len(scored),
        "missing_ids": missing_ids,
        "unknown_ids": unknown_ids,
        "recall_ratio": round(len(scored) / input_count, 4) if input_count else 1.0,
        "unique_clusters": len(cluster_sources),
        "multi_source_clusters": sum(1 for srcs in cluster_sources.values() if len(srcs) >= 2),
        "section_counts": section_counts,
    }
    return scored, stats


def parse_write_response(
    raw_json: dict[str, Any],
    selected_ids: Sequence[str],
    *,
    summary_min_chars: int = 40,
    summary_max_chars: int = 180,
    why_max_chars: int = 65,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """校验 Pass 1 写作 JSON（对齐 DigestReport/DigestItem 契约并统计弹性字数合规率）。"""
    items_raw = raw_json.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("Write response missing 'items' list")

    expected = set(selected_ids)
    parsed_items: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    summary_lengths: list[int] = []
    why_lengths: list[int] = []
    guardrail_violations: list[str] = []

    for row in items_raw:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id", "")).strip()
        if not cid or cid not in expected or cid in seen_ids:
            continue
        seen_ids.add(cid)
        title_zh = str(row.get("title_zh") or "").strip()
        summary = str(row.get("summary") or "").strip()
        why = str(row.get("why") or "").strip()
        parsed_items.append({"id": cid, "title_zh": title_zh, "summary": summary, "why": why})

        s_len = len(summary)
        w_len = len(why)
        summary_lengths.append(s_len)
        why_lengths.append(w_len)
        if s_len < summary_min_chars or s_len > summary_max_chars:
            guardrail_violations.append(f"{cid}:summary={s_len}字")
        if w_len == 0 or w_len > why_max_chars:
            guardrail_violations.append(f"{cid}:why={w_len}字")

    brief_raw = raw_json.get("brief")
    brief_items: list[dict[str, str]] = []
    if isinstance(brief_raw, list):
        for b in brief_raw:
            if isinstance(b, dict) and str(b.get("text") or "").strip():
                brief_items.append(
                    {"id": str(b.get("id") or "").strip(), "text": str(b["text"]).strip()}
                )

    trend_raw = raw_json.get("trend")
    trend_obj = trend_raw if isinstance(trend_raw, dict) and trend_raw.get("text") else None

    missing_ids = [cid for cid in selected_ids if cid not in seen_ids]
    total = len(selected_ids)
    stats = {
        "input_count": total,
        "returned_count": len(parsed_items),
        "missing_ids": missing_ids,
        "recall_ratio": round(len(parsed_items) / total, 4) if total else 1.0,
        "summary_min": min(summary_lengths) if summary_lengths else 0,
        "summary_max": max(summary_lengths) if summary_lengths else 0,
        "why_max": max(why_lengths) if why_lengths else 0,
        "guardrail_violations": guardrail_violations,
        "brief_count": len(brief_items),
        "has_trend": trend_obj is not None,
    }
    return {"brief": brief_items, "items": parsed_items, "trend": trend_obj}, stats


def build_score_user_prompt(candidates: Sequence[Candidate]) -> str:
    compact = [
        {
            "id": c.id,
            "source_id": c.source_id,
            "source_name": c.source_name,
            "tier": c.tier,
            "section_hint": c.section_hint,
            "published_at": c.published_at,
            "title": c.title,
            "description": c.description,
            "url": c.canonical_url,
            "native_score": c.native_score,
        }
        for c in candidates
    ]
    return "以下是当天预筛候选条目，请严格按规则输出 JSON：\n\n" + json.dumps(
        {"candidates": compact}, ensure_ascii=False, indent=2
    )


def build_write_user_prompt(
    items: Sequence[ScoredItem],
    *,
    brief_ids: Sequence[str],
    include_trend: bool = True,
) -> str:
    payload_items = [
        {
            "id": s.candidate.id,
            "section": s.section,
            "source_name": s.candidate.source_name,
            "source_type": s.source_type,
            "published_at": s.candidate.published_at,
            "title": s.candidate.title,
            "url": s.candidate.canonical_url,
            "content": s.candidate.full_text or s.candidate.description,
            "content_source": "full_text" if s.candidate.full_text else "description_fallback",
        }
        for s in items
    ]
    body: dict[str, Any] = {
        "brief_target_ids": list(brief_ids),
        "include_trend": include_trend,
        "items": payload_items,
    }
    return "以下是已补全正文/摘要的入围条目，请严格按写作红线输出 JSON：\n\n" + json.dumps(
        body, ensure_ascii=False, indent=2
    )


_build_score_user_prompt = build_score_user_prompt
_build_write_user_prompt = build_write_user_prompt


def _pick_probe_write_subset(scored: Sequence[ScoredItem], top_n: int) -> list[ScoredItem]:
    """在探针 B 写作阶段挑出跨板块均衡的 Top N 去重条目（同簇只取最高分）。"""
    deduped: list[ScoredItem] = []
    seen_clusters: set[str] = set()
    for s in scored:
        if s.event_cluster in seen_clusters:
            continue
        seen_clusters.add(s.event_cluster)
        deduped.append(s)

    by_sec: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    for s in deduped:
        by_sec[s.section].append(s)

    picked: list[ScoredItem] = []
    picked_ids: set[str] = set()
    # 先每板块轮转各取最多 4 条，确保三板块都在写作对比样本中
    for idx in range(top_n):
        for sec in ("ai", "tech", "github"):
            bucket = by_sec[sec]
            if idx < len(bucket) and len(picked) < top_n:
                item = bucket[idx]
                if item.candidate.id not in picked_ids:
                    picked.append(item)
                    picked_ids.add(item.candidate.id)
        if len(picked) >= top_n:
            break
    return picked


def _load_candidates_file(path: Path) -> list[Candidate]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("candidates", []) if isinstance(raw, dict) else raw
    candidates: list[Candidate] = []
    for row in rows:
        if isinstance(row, dict):
            candidates.append(Candidate(**row))
    return candidates


def _run_write_single(
    client: LLMClient,
    *,
    model: str,
    write_prompt: str,
    selected: Sequence[ScoredItem],
    temperature: float,
    max_tokens: int,
    guardrails: dict[str, Any],
) -> dict[str, Any]:
    brief_ids = [s.candidate.id for s in selected[:3]]
    user_prompt = build_write_user_prompt(selected, brief_ids=brief_ids, include_trend=True)
    try:
        call = client.complete_json(
            model=model,
            system_prompt=write_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        parsed_json = extract_json_object(call.content)
        result, stats = parse_write_response(
            parsed_json,
            [s.candidate.id for s in selected],
            summary_min_chars=int(guardrails.get("summary_min_chars", 40)),
            summary_max_chars=int(guardrails.get("summary_max_chars", 180)),
            why_max_chars=int(guardrails.get("why_max_chars", 65)),
        )
        return {
            "mode": "single",
            "ok": True,
            "calls": 1,
            "finish_reasons": [call.finish_reason],
            "latency_ms": call.latency_ms,
            "prompt_tokens": call.prompt_tokens,
            "completion_tokens": call.completion_tokens,
            "stats": stats,
            "result": result,
            "error": None,
        }
    except Exception as exc:
        return {
            "mode": "single",
            "ok": False,
            "calls": 1,
            "finish_reasons": [],
            "latency_ms": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "stats": {},
            "result": {},
            "error": str(exc),
        }


def _run_write_by_section(
    client: LLMClient,
    *,
    model: str,
    write_prompt: str,
    selected: Sequence[ScoredItem],
    temperature: float,
    guardrails: dict[str, Any],
) -> dict[str, Any]:
    grouped: dict[Section, list[ScoredItem]] = {"ai": [], "tech": [], "github": []}
    for s in selected:
        grouped[s.section].append(s)

    total_latency = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    finish_reasons: list[str] = []
    merged_items: list[dict[str, str]] = []
    merged_brief: list[dict[str, str]] = []
    errors: list[str] = []
    calls = 0

    for sec in ("ai", "tech", "github"):
        bucket = grouped[sec]
        if not bucket:
            continue
        calls += 1
        user_prompt = _build_write_user_prompt(
            bucket,
            brief_ids=[bucket[0].candidate.id],
            include_trend=False,
        )
        try:
            call = client.complete_json(
                model=model,
                system_prompt=write_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=4096,
            )
            total_latency += call.latency_ms
            total_prompt_tokens += call.prompt_tokens
            total_completion_tokens += call.completion_tokens
            finish_reasons.append(f"{sec}:{call.finish_reason}")
            parsed_json = extract_json_object(call.content)
            sec_res, _ = parse_write_response(
                parsed_json,
                [s.candidate.id for s in bucket],
                summary_min_chars=int(guardrails.get("summary_min_chars", 40)),
                summary_max_chars=int(guardrails.get("summary_max_chars", 180)),
                why_max_chars=int(guardrails.get("why_max_chars", 65)),
            )
            merged_items.extend(sec_res["items"])
            merged_brief.extend(sec_res["brief"])
        except Exception as exc:
            errors.append(f"{sec}: {exc}")

    merged_raw = {"brief": merged_brief[:3], "items": merged_items, "trend": None}
    final_res, stats = parse_write_response(
        merged_raw,
        [s.candidate.id for s in selected],
        summary_min_chars=int(guardrails.get("summary_min_chars", 40)),
        summary_max_chars=int(guardrails.get("summary_max_chars", 180)),
        why_max_chars=int(guardrails.get("why_max_chars", 65)),
    )
    return {
        "mode": "by_section",
        "ok": len(errors) == 0,
        "calls": calls,
        "finish_reasons": finish_reasons,
        "latency_ms": total_latency,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "stats": stats,
        "result": final_res,
        "error": "; ".join(errors) if errors else None,
    }


def render_llm_probe_markdown(report: dict[str, Any]) -> str:
    score_sec = report.get("score", {})
    rf_mode = (
        "json_object"
        if score_sec.get("used_response_format", True)
        else "prompt_fallback（网关不支持 json_object，已自动降级）"
    )
    lines = [
        f"# AImorning 探针 B（OpenAI 兼容 LLM 实测报告）· {report['date']}",
        "",
        f"- 接口地址：`{report.get('base_url', '-')}`",
        f"- 请求模型：`{report['requested_model']}`（实际返回：`{score_sec.get('actual_model', '-')}`）",
        f"- JSON 约束模式：`{rf_mode}`",
        f"- 输入候选数：**{report['input_candidates']}**",
        "",
        "## 1. Pass 0 全局打分与聚类实测",
        "",
    ]

    if not score_sec.get("ok"):
        lines.append(f"- **状态：FAIL** — `{score_sec.get('error')}`")
        lines.append("")
        return "\n".join(lines)

    s_stats = score_sec["stats"]
    sec_counts = s_stats.get("section_counts", {})
    lines.extend(
        [
            "| 指标 | 实测值 |",
            "|---|---|",
            f"| 状态 / `finish_reason` | OK / `{score_sec['finish_reason']}` |",
            f"| 耗时 / Tokens | {score_sec['latency_ms']} ms / prompt {score_sec['prompt_tokens']} + completion {score_sec['completion_tokens']} |",
            f"| ID 召回率 | {s_stats['returned_count']}/{s_stats['input_count']} ({s_stats['recall_ratio'] * 100:.1f}%) |",
            f"| 板块分布 | AI {sec_counts.get('ai', 0)} / Tech {sec_counts.get('tech', 0)} / GitHub {sec_counts.get('github', 0)} |",
            f"| 聚类与共振 | 共 {s_stats['unique_clusters']} 簇（跨源共振 {s_stats['multi_source_clusters']} 簇） |",
            "",
            "### 高分 Top 5 与低分 Bottom 3 抽查（验证去噪效果）",
            "",
            "| 排名 | ID | 板块 | 综合分 | 事件簇 | 标题 | 理由 |",
            "|---|---|---|---:|---|---|---|",
        ]
    )
    for row in score_sec.get("top_preview", []):
        lines.append(
            f"| Top | `{row['id']}` | `{row['section']}` | {row['final_score']:.2f} "
            f"| `{row['event_cluster']}` | {row['title'].replace('|', '/')} | {row['reason'].replace('|', '/')} |"
        )
    for row in score_sec.get("bottom_preview", []):
        lines.append(
            f"| Low | `{row['id']}` | `{row['section']}` | {row['final_score']:.2f} "
            f"| `{row['event_cluster']}` | {row['title'].replace('|', '/')} | {row['reason'].replace('|', '/')} |"
        )

    writes = report.get("write_runs", [])
    if writes:
        lines.extend(
            [
                "",
                "## 2. Pass 1 写作模式对比（全量单次 vs 分板块）",
                "",
                "| 模式 | 状态 | 调用次数 | `finish_reason` | 总耗时(ms) | Prompt/Completion Tokens | ID 召回 | 字数区间(摘要/why) | 越界数 |",
                "|---|---|---:|---|---:|---|---|---|---|",
            ]
        )
        for w in writes:
            st = w.get("stats", {})
            status = "OK" if w.get("ok") else f"FAIL: {w.get('error')}"
            recall = f"{st.get('returned_count', 0)}/{st.get('input_count', 0)}" if st else "-"
            lens = f"{st.get('summary_min', 0)}–{st.get('summary_max', 0)} / ≤{st.get('why_max', 0)}" if st else "-"
            viols = len(st.get("guardrail_violations", [])) if st else "-"
            lines.append(
                f"| `{w['mode']}` | {status} | {w.get('calls', 0)} | `{', '.join(w.get('finish_reasons', [])) or '-'}` "
                f"| {w.get('latency_ms', 0)} | {w.get('prompt_tokens', 0)} / {w.get('completion_tokens', 0)} "
                f"| {recall} | {lens} | {viols} |"
            )

        # 展示首个成功的中文写作样刊片段（最多 5 条）
        sample_run = next((w for w in writes if w.get("ok") and w.get("result", {}).get("items")), None)
        if sample_run is not None:
            lines.extend(["", f"## 3. 中文样刊片段预览（`{sample_run['mode']}` 模式前 5 条）", ""])
            for item in sample_run["result"]["items"][:5]:
                lines.append(f"### {item['title_zh']} (`{item['id']}`)")
                lines.append(item["summary"])
                lines.append(f"**为什么值得看：** {item['why']}")
                lines.append("")

    lines.append("")
    return "\n".join(lines)


def run_llm_probe(
    *,
    target_date: str,
    config_dir: Path,
    out_dir: Path,
    candidates_file: Path | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
    write_top_n: int = 10,
    compare_write: bool = True,
    llm_client: LLMClient | None = None,
    http_transport: httpx.BaseTransport | None = None,
    extractor_fn: Callable[[str], str | None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, dict[str, Any]]:
    """执行探针 B：基于真实候选实测 OpenAI 兼容 LLM 打分与写作（零副作用，仅输出到 out/）。"""
    settings = load_yaml_mapping(config_dir / "settings.yaml")
    llm_cfg = settings.get("llm", {})
    enrich_cfg = settings.get("enrich", {})
    guardrails = settings.get("write_guardrails", {})

    base_url = resolve_llm_base_url(llm_cfg, override=base_url_override)
    model = resolve_llm_model(llm_cfg, override=model_override)
    max_candidates = int(llm_cfg.get("max_candidates", 70))
    max_tokens_score = int(llm_cfg.get("max_tokens_score", 16384))
    max_tokens_write = int(llm_cfg.get("max_tokens_write", 16384))
    temp_score = float(llm_cfg.get("temperature_score", 0.1))
    temp_write = float(llm_cfg.get("temperature_write", 0.3))

    cand_path = candidates_file or (out_dir / f"candidates-{target_date}.json")
    if not cand_path.is_file():
        logger.error("未找到候选文件 %s，请先运行 `aimorning collect --batch 1 --out %s`", cand_path, out_dir)
        return 1, {}

    candidates = _load_candidates_file(cand_path)[:max_candidates]
    if not candidates:
        logger.error("候选文件 %s 为空，无法执行探针 B", cand_path)
        return 1, {}

    client = llm_client
    if client is None:
        api_key = resolve_llm_api_key()
        if not api_key:
            logger.error("缺少环境变量 LLM_API_KEY（或兼容回退 DEEPSEEK_API_KEY），无法调用 LLM API")
            return 1, {}
        client = OpenAICompatibleLLMClient(
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=float(llm_cfg.get("timeout_seconds", 90)),
            max_retries=int(llm_cfg.get("max_retries", 1)),
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "date": target_date,
        "base_url": base_url,
        "requested_model": model,
        "input_candidates": len(candidates),
        "score": {},
        "write_runs": [],
    }

    # Step 1: Pass 0 全局打分与聚类
    score_prompt = load_prompt("score")
    score_user = _build_score_user_prompt(candidates)
    try:
        score_call = client.complete_json(
            model=model,
            system_prompt=score_prompt,
            user_prompt=score_user,
            temperature=temp_score,
            max_tokens=max_tokens_score,
        )
        score_json = extract_json_object(score_call.content)
        scored, score_stats = parse_score_response(score_json, candidates)
        report["score"] = {
            "ok": True,
            "actual_model": score_call.model,
            "used_response_format": score_call.used_response_format,
            "finish_reason": score_call.finish_reason,
            "latency_ms": score_call.latency_ms,
            "prompt_tokens": score_call.prompt_tokens,
            "completion_tokens": score_call.completion_tokens,
            "stats": score_stats,
            "top_preview": [
                {
                    "id": s.candidate.id,
                    "section": s.section,
                    "final_score": round(s.final_score, 3),
                    "event_cluster": s.event_cluster,
                    "title": s.candidate.title,
                    "reason": s.keep_with_reason,
                }
                for s in scored[:5]
            ],
            "bottom_preview": [
                {
                    "id": s.candidate.id,
                    "section": s.section,
                    "final_score": round(s.final_score, 3),
                    "event_cluster": s.event_cluster,
                    "title": s.candidate.title,
                    "reason": s.keep_with_reason,
                }
                for s in scored[-3:]
            ],
        }
    except Exception as exc:
        logger.error("探针 B Pass 0 打分失败: %s", exc)
        report["score"] = {"ok": False, "error": str(exc)}
        atomic_write_json(out_dir / f"probe-llm-{target_date}.json", report)
        (out_dir / f"probe-llm-{target_date}.md").write_text(
            render_llm_probe_markdown(report), encoding="utf-8"
        )
        return 3, report

    # Step 2: 为选中的 Top N 补全真实正文/README（失败自动降级回 description）
    selected = _pick_probe_write_subset(scored, top_n=max(1, write_top_n))
    github_token = os.environ.get("GITHUB_TOKEN") or None
    enrich_max_chars = int(enrich_cfg.get("max_chars", 3000))
    enrich_timeout = float(enrich_cfg.get("timeout_seconds", 10))
    with create_http_client(read_timeout=enrich_timeout, transport=http_transport) as http_client:
        for s in selected:
            if s.candidate.full_text:
                continue
            kwargs: dict[str, Any] = {
                "max_chars": enrich_max_chars,
                "github_token": github_token,
                "include_full_text": True,
                "sleep_fn": sleep_fn,
            }
            if extractor_fn is not None:
                kwargs["extractor_fn"] = extractor_fn
            probe = probe_enrich_candidate(http_client, s.candidate, **kwargs)
            if probe.get("ok") and probe.get("full_text"):
                s.candidate.full_text = str(probe["full_text"])
                s.candidate.enrich_fallback = False
            else:
                s.candidate.enrich_fallback = True

    # Step 3: Pass 1 写作实测（single 与可选 by_section 对比）
    write_prompt = load_prompt("write")
    write_runs: list[dict[str, Any]] = [
        _run_write_single(
            client,
            model=model,
            write_prompt=write_prompt,
            selected=selected,
            temperature=temp_write,
            max_tokens=max_tokens_write,
            guardrails=guardrails,
        )
    ]
    if compare_write:
        write_runs.append(
            _run_write_by_section(
                client,
                model=model,
                write_prompt=write_prompt,
                selected=selected,
                temperature=temp_write,
                guardrails=guardrails,
            )
        )
    report["write_runs"] = write_runs

    atomic_write_json(out_dir / f"probe-llm-{target_date}.json", report)
    (out_dir / f"probe-llm-{target_date}.md").write_text(
        render_llm_probe_markdown(report), encoding="utf-8"
    )
    logger.info("探针 B 完成，实测报告已输出至 %s", out_dir / f"probe-llm-{target_date}.md")
    any_write_ok = any(w.get("ok") for w in write_runs)
    return (0 if any_write_ok else 3), report
