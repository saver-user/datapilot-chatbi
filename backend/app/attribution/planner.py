"""通用归因槽位解析器：支持零模型确定性解析 + LLM 结构化 JSON 槽位解析与白名单二次校验。"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.attribution.spec import AttributionSpec

logger = logging.getLogger(__name__)

_MONTH_RE = re.compile(r"(20\d{2})(?:年|[-/])(0?[1-9]|1[0-2])(?:月)?(?!\d)")
_DATE_RANGE_RE = re.compile(
    r"(20\d{2}[-/]\d{1,2}[-/]\d{1,2})\s*(?:至|到|~|-)\s*(20\d{2}[-/]\d{1,2}[-/]\d{1,2})"
)


class ClarificationNeeded(ValueError):
    """问题缺少必要归因槽位或存在歧义，返回面向用户的结构化澄清提示与快捷选项。"""

    def __init__(self, message: str, *, options: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.options = options or []


@dataclass(frozen=True)
class AttributionPlan:
    spec_id: str
    current_start: date
    current_end: date  # 左闭右开
    baseline_start: date
    baseline_end: date  # 左闭右开
    compare_mode: str = "mom"  # mom | yoy | wow | custom
    filters: dict[str, str] = field(default_factory=dict)
    requested_dimensions: tuple[str, ...] = ()
    enable_drilldown: bool = True


def _month_shift(value: date, offset: int) -> date:
    index = value.year * 12 + value.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def _parse_iso_date(raw: str) -> date:
    parts = [int(p) for p in re.split(r"[-/]", raw.strip())]
    return date(parts[0], parts[1], parts[2])


def _default_today() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def match_spec(question: str, specs: list[AttributionSpec]) -> AttributionSpec:
    """按指标名与别名最长匹配归因 Spec；多 Spec 均未命中时抛出结构化澄清。"""
    if not specs:
        raise ClarificationNeeded("当前工作空间尚未配置任何归因模板，请先在控制面配置 AttributionSpec。")
    lowered = question.lower()
    best: tuple[int, AttributionSpec] | None = None
    for spec in specs:
        for alias in (spec.metric_name, *spec.metric_aliases):
            needle = alias.strip().lower()
            if needle and needle in lowered:
                if best is None or len(needle) > best[0]:
                    best = (len(needle), spec)
    if best is not None:
        return best[1]
    if len(specs) == 1:
        return specs[0]
    names = [s.metric_name for s in specs]
    raise ClarificationNeeded(
        f"请明确需要归因的指标，当前支持：{'、'.join(names)}。",
        options=[f"分析上月 {n} 变化原因" for n in names],
    )


def parse_period_window(
    question: str,
    *,
    today: date | None = None,
    allowed_modes: tuple[str, ...] = ("mom", "yoy", "wow", "custom"),
) -> tuple[date, date, date, date, str]:
    """解析归因对比区间，返回 (cur_start, cur_end, base_start, base_end, compare_mode)。"""
    today = today or _default_today()
    q = question.replace("上个月", "上月")
    is_yoy = "同比" in q or "去年同期" in q

    # 1. 显式日期区间（如 2026-10-01 至 2026-10-15）
    range_match = _DATE_RANGE_RE.search(q)
    if range_match:
        if "custom" not in allowed_modes:
            raise ClarificationNeeded("当前归因模板暂不支持自定义日期区间，请指定完整自然月。")
        start = _parse_iso_date(range_match.group(1))
        end_inclusive = _parse_iso_date(range_match.group(2))
        if end_inclusive < start:
            raise ClarificationNeeded("结束日期不能早于开始日期，请检查时间范围。")
        cur_end = end_inclusive + timedelta(days=1)
        span_days = (cur_end - start).days
        if is_yoy:
            base_start = date(start.year - 1, start.month, start.day)
            base_end = base_start + timedelta(days=span_days)
            return start, cur_end, base_start, base_end, "yoy"
        base_end = start
        base_start = start - timedelta(days=span_days)
        return start, cur_end, base_start, base_end, "custom"

    # 2. 上周（周环比，周一为一周起始）
    if "上周" in q:
        if "wow" not in allowed_modes:
            raise ClarificationNeeded("当前归因模板暂不支持周环比，请指定完整自然月。")
        this_week_start = today - timedelta(days=today.weekday())
        cur_start = this_week_start - timedelta(days=7)
        cur_end = this_week_start
        base_start = cur_start - timedelta(days=7)
        base_end = cur_start
        return cur_start, cur_end, base_start, base_end, "wow"

    # 3. 明确自然月或「上月」
    months = _MONTH_RE.findall(q)
    if len(months) > 1 or (months and "上月" in q):
        raise ClarificationNeeded(
            "请只指定一个待分析月份，基期会按环比/同比自动计算。",
            options=["分析上月环比变化", "分析上月同比变化"],
        )
    if months:
        cur_start = date(int(months[0][0]), int(months[0][1]), 1)
    elif "上月" in q and "上上月" not in q:
        cur_start = _month_shift(today.replace(day=1), -1)
    else:
        last_month = _month_shift(today.replace(day=1), -1)
        example_month = f"{last_month.year}年{last_month.month}月"
        raise ClarificationNeeded(
            f"请明确待分析的时间范围（如「{example_month}」「上月」或「上周」）。",
            options=[f"{example_month}环比归因", f"{example_month}同比归因", "上周周环比归因"],
        )

    cur_end = _month_shift(cur_start, 1)
    if cur_end > today:
        raise ClarificationNeeded("待分析月份尚未结束，请选择一个已结束的自然月。")

    if is_yoy:
        if "yoy" not in allowed_modes:
            raise ClarificationNeeded("当前归因模板暂不支持同比，请改为环比归因。")
        base_start = date(cur_start.year - 1, cur_start.month, 1)
        base_end = _month_shift(base_start, 1)
        return cur_start, cur_end, base_start, base_end, "yoy"

    base_start = _month_shift(cur_start, -1)
    base_end = cur_start
    return cur_start, cur_end, base_start, base_end, "mom"


def _extract_filters_deterministic(question: str, spec: AttributionSpec) -> dict[str, str]:
    filters: dict[str, str] = {}
    lowered = question.lower()
    for fname, fspec in spec.filters.items():
        if not fspec.allowed_values:
            continue
        hits = [val for val in fspec.allowed_values if val.lower() in lowered]
        all_hit = any(alias.lower() in lowered for alias in fspec.all_aliases)
        if len(hits) > 1 or (hits and all_hit):
            raise ClarificationNeeded(
                f"筛选条件「{fspec.label}」一次只能选择一个值，或不指定以分析整体。",
                options=[f"只看{v}" for v in fspec.allowed_values[:4]],
            )
        if hits:
            filters[fname] = hits[0]
    return filters


def _extract_requested_dimensions(question: str, spec: AttributionSpec) -> tuple[str, ...]:
    lowered = question.lower()
    matched = [
        d.name
        for d in spec.dimensions
        if d.name.lower() in lowered or d.label.lower() in lowered
    ]
    return tuple(matched)


def parse_plan_deterministic(
    question: str,
    specs: list[AttributionSpec],
    *,
    today: date | None = None,
) -> tuple[AttributionSpec, AttributionPlan]:
    """零模型确定性槽位解析，适配任意配置化的 AttributionSpec。"""
    spec = match_spec(question, specs)
    cur_start, cur_end, base_start, base_end, mode = parse_period_window(
        question, today=today, allowed_modes=spec.supports_compare_modes
    )
    filters = _extract_filters_deterministic(question, spec)
    dims = _extract_requested_dimensions(question, spec)
    plan = AttributionPlan(
        spec_id=spec.id,
        current_start=cur_start,
        current_end=cur_end,
        baseline_start=base_start,
        baseline_end=base_end,
        compare_mode=mode,
        filters=filters,
        requested_dimensions=dims,
        enable_drilldown=True,
    )
    return spec, plan


def validate_structured_slots(
    slots: dict[str, Any],
    specs: list[AttributionSpec],
    *,
    today: date | None = None,
) -> tuple[AttributionSpec, AttributionPlan]:
    """对 LLM 提取的 JSON 槽位做强确定性白名单与日期边界校验，绝不信任原始文本。"""
    today = today or _default_today()
    spec_by_id = {s.id: s for s in specs}
    spec_id = str(slots.get("spec_id") or "")
    spec = spec_by_id.get(spec_id)
    if spec is None:
        metric_hint = str(slots.get("metric") or "")
        spec = match_spec(metric_hint, specs)

    compare_mode = str(slots.get("compare_mode") or "mom").lower()
    if compare_mode not in spec.supports_compare_modes:
        raise ClarificationNeeded(
            f"指标「{spec.metric_name}」暂不支持对比方式 {compare_mode}。",
            options=list(spec.supports_compare_modes),
        )

    try:
        cur_start = _parse_iso_date(str(slots["current_start"]))
        cur_end = _parse_iso_date(str(slots["current_end"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise ClarificationNeeded("无法识别完整的待分析时间范围，请明确具体月份或起止日期。") from exc

    if cur_end <= cur_start:
        raise ClarificationNeeded("结束日期必须晚于开始日期。")
    if cur_end > today + timedelta(days=1):
        raise ClarificationNeeded("待分析周期尚未结束，请选择已结束的时间窗口。")

    if slots.get("baseline_start") and slots.get("baseline_end"):
        try:
            base_start = _parse_iso_date(str(slots["baseline_start"]))
            base_end = _parse_iso_date(str(slots["baseline_end"]))
        except (ValueError, TypeError) as exc:
            raise ClarificationNeeded("基期时间格式无效。") from exc
    elif compare_mode == "yoy":
        base_start = date(cur_start.year - 1, cur_start.month, cur_start.day)
        base_end = base_start + (cur_end - cur_start)
    elif compare_mode == "mom":
        base_start = _month_shift(cur_start, -1)
        base_end = cur_start
    else:
        span = cur_end - cur_start
        base_end = cur_start
        base_start = cur_start - span

    validated_filters: dict[str, str] = {}
    raw_filters = slots.get("filters") or {}
    if isinstance(raw_filters, dict):
        for fname, val in raw_filters.items():
            if val is None or str(val).strip() == "":
                continue
            fspec = spec.filters.get(str(fname))
            if fspec is None:
                raise ClarificationNeeded(f"当前归因模板暂不支持按「{fname}」筛选。")
            sval = str(val).strip()
            if sval in fspec.all_aliases:
                continue
            if fspec.allowed_values and sval not in fspec.allowed_values:
                raise ClarificationNeeded(
                    f"筛选维度「{fspec.label}」不支持取值「{sval}」。",
                    options=list(fspec.allowed_values[:6]),
                )
            validated_filters[fspec.name] = sval

    valid_dim_names = {d.name for d in spec.dimensions}
    raw_dims = slots.get("dimensions") or ()
    requested_dims = tuple(
        str(d) for d in raw_dims if isinstance(d, str) and d in valid_dim_names
    )

    return spec, AttributionPlan(
        spec_id=spec.id,
        current_start=cur_start,
        current_end=cur_end,
        baseline_start=base_start,
        baseline_end=base_end,
        compare_mode=compare_mode,
        filters=validated_filters,
        requested_dimensions=requested_dims,
        enable_drilldown=bool(slots.get("enable_drilldown", True)),
    )


async def plan_attribution(
    question: str,
    specs: list[AttributionSpec],
    *,
    today: date | None = None,
    llm_slot_extractor: Callable[[str, list[AttributionSpec], date], Awaitable[dict[str, Any]]] | None = None,
) -> tuple[AttributionSpec, AttributionPlan]:
    """优先使用可选的 LLM 结构化槽位提取器（经白名单二次校验），不可用或失败时回退确定性解析。"""
    today = today or _default_today()
    if llm_slot_extractor is not None:
        try:
            raw_slots = await llm_slot_extractor(question, specs, today)
            if isinstance(raw_slots, dict) and raw_slots.get("clarification"):
                raise ClarificationNeeded(
                    str(raw_slots["clarification"]),
                    options=[str(o) for o in (raw_slots.get("options") or [])],
                )
            if isinstance(raw_slots, dict):
                return validate_structured_slots(raw_slots, specs, today=today)
        except ClarificationNeeded:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 归因槽位解析失败，退回确定性解析：%r", exc)

    return parse_plan_deterministic(question, specs, today=today)


def build_slot_extraction_prompt(
    question: str,
    specs: list[AttributionSpec],
    today: date,
) -> list[dict[str, str]]:
    """构造供 OpenAI 兼容模型使用的结构化槽位抽取 prompt（输出严格 JSON）。"""
    spec_catalog = [
        {
            "spec_id": s.id,
            "metric": s.metric_name,
            "aliases": list(s.metric_aliases),
            "compare_modes": list(s.supports_compare_modes),
            "filters": {
                k: {"label": v.label, "allowed_values": list(v.allowed_values)}
                for k, v in s.filters.items()
            },
            "dimensions": [d.name for d in s.dimensions],
        }
        for s in specs
    ]
    sys_msg = (
        "你是归因分析参数抽取器，只输出合法 JSON 对象，不输出 Markdown 代码块或任何解释。\n"
        f"当前日期（UTC+8）：{today.isoformat()}。\n"
        f"可用归因模板：{json.dumps(spec_catalog, ensure_ascii=False)}\n"
        "JSON 字段：spec_id, compare_mode(mom|yoy|wow|custom), current_start(YYYY-MM-DD), "
        "current_end(YYYY-MM-DD, 不含结束日), baseline_start(可选), baseline_end(可选), "
        "filters(字典), dimensions(列表), enable_drilldown(布尔)。\n"
        "如果缺少必要时间或指标无法判定，输出 {\"clarification\": \"简短澄清提示\", \"options\": [...]}。"
    )
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": question},
    ]
