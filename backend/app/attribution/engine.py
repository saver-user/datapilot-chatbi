"""通用可信归因执行引擎（M2）：跨方言确定性编译 + AST 强权限注入 + 金额对平熔断 + 受控二跳下钻。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import sqlglot

from app.attribution.planner import AttributionPlan
from app.attribution.spec import AttributionSpec, DimensionSpec
from app.connectors.base import normalize_sqlglot_dialect
from app.sql_guard.policy import DataAccessPolicy
from app.sql_guard.validator import validate_sql

BatchExecutor = Callable[[list[str]], Awaitable[list[tuple[list[str], list[list]]]]]

_COMPARE_MODE_LABELS = {
    "mom": "月环比",
    "yoy": "同比",
    "wow": "周环比",
    "custom": "自定义区间对比",
}


def _quote_sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _date_literal(iso_date: str, dialect: str) -> str:
    if dialect == "sqlite":
        return f"'{iso_date}'"
    return f"DATE '{iso_date}'"


def _period_case(col: str, plan: AttributionPlan, dialect: str) -> str:
    cur_lo = _date_literal(plan.current_start.isoformat(), dialect)
    cur_hi = _date_literal(plan.current_end.isoformat(), dialect)
    return f"CASE WHEN {col} >= {cur_lo} AND {col} < {cur_hi} THEN 'current' ELSE 'baseline' END"


def _window_predicate(col: str, plan: AttributionPlan, dialect: str) -> str:
    """支持连续窗口（环比/周环比）与非连续窗口（同比，基期与当期不相连）。"""
    b_lo = _date_literal(plan.baseline_start.isoformat(), dialect)
    b_hi = _date_literal(plan.baseline_end.isoformat(), dialect)
    c_lo = _date_literal(plan.current_start.isoformat(), dialect)
    c_hi = _date_literal(plan.current_end.isoformat(), dialect)
    if plan.baseline_end == plan.current_start:
        return f"{col} >= {b_lo} AND {col} < {c_hi}"
    return f"(({col} >= {b_lo} AND {col} < {b_hi}) OR ({col} >= {c_lo} AND {col} < {c_hi}))"


def _build_filter_clause(spec: AttributionSpec, plan: AttributionPlan) -> str:
    parts: list[str] = []
    for fname, value in plan.filters.items():
        fspec = spec.filters.get(fname)
        if fspec is None:
            raise ValueError(f"不支持的筛选维度：{fname}")
        if fspec.allowed_values and value not in fspec.allowed_values:
            raise ValueError(f"筛选维度 {fspec.label} 不支持取值：{value}")
        parts.append(f"{fspec.column_expr} = {_quote_sql_str(value)}")
    return " AND ".join(parts)


def _transpile_sql(sql: str, dialect: str) -> str:
    if dialect == "postgres":
        return sql
    # 先解析再输出目标方言（支持 mysql / doris / duckdb / sqlite）
    return sqlglot.transpile(sql, read="postgres", write=dialect)[0]


def _selected_dimensions(spec: AttributionSpec, plan: AttributionPlan) -> list[DimensionSpec]:
    if not plan.requested_dimensions:
        return list(spec.dimensions)
    wanted = set(plan.requested_dimensions)
    picked = [d for d in spec.dimensions if d.name in wanted]
    return picked or list(spec.dimensions)


def compile_spec_queries(
    spec: AttributionSpec,
    plan: AttributionPlan,
    *,
    dialect: str = "postgres",
) -> list[tuple[str, str]]:
    """按 AttributionSpec 与 AttributionPlan 确定性编译第一跳查询列表。"""
    norm_dialect = normalize_sqlglot_dialect(dialect)
    filter_sql = _build_filter_clause(spec, plan)

    def _where(time_col: str, extra_base: str = "") -> str:
        clauses = [_window_predicate(time_col, plan, norm_dialect)]
        if extra_base:
            clauses.append(f"({extra_base})")
        if filter_sql:
            clauses.append(filter_sql)
        return "WHERE " + " AND ".join(clauses)

    queries: list[tuple[str, str]] = []

    # 1. 总览查询
    overview_sql = (
        f"SELECT {_period_case(spec.time_column, plan, norm_dialect)} AS period, "
        f"{spec.metric_expr} AS metric_val, {spec.count_expr} AS row_cnt "
        f"{spec.base_from} {_where(spec.time_column, spec.base_where)} GROUP BY 1"
    )
    queries.append(("overview", _transpile_sql(overview_sql, norm_dialect)))

    # 2. 各主维度拆解查询
    dims = _selected_dimensions(spec, plan)
    for dim in dims:
        dim_sql = (
            f"SELECT {_period_case(spec.time_column, plan, norm_dialect)} AS period, "
            f"{dim.group_expr} AS dimension, {dim.metric_expr} AS metric_val "
            f"{dim.from_clause} {_where(spec.time_column, spec.base_where)} GROUP BY 1, 2"
        )
        queries.append((dim.name, _transpile_sql(dim_sql, norm_dialect)))

    # 3. 相关性线索查询（只编译与已选主维度关联的线索）
    dim_names = {d.name for d in dims}
    for clue in spec.clues:
        if clue.target_dimension not in dim_names:
            continue
        if clue.denominator_expr:
            clue_sql = (
                f"SELECT {_period_case(clue.time_column, plan, norm_dialect)} AS period, "
                f"{clue.group_expr} AS dimension, "
                f"{clue.numerator_expr} AS numerator, "
                f"{clue.denominator_expr} AS denominator "
                f"{clue.from_clause} {_where(clue.time_column)} GROUP BY 1, 2"
            )
        else:
            clue_sql = (
                f"SELECT {_period_case(clue.time_column, plan, norm_dialect)} AS period, "
                f"{clue.group_expr} AS dimension, "
                f"{clue.numerator_expr} AS numerator "
                f"{clue.from_clause} {_where(clue.time_column)} GROUP BY 1, 2"
            )
        queries.append((clue.name, _transpile_sql(clue_sql, norm_dialect)))

    # 4. 数据日期覆盖检查
    if spec.coverage_sources:
        parts = [
            (
                f"SELECT {_quote_sql_str(cs.source)} AS source, "
                f"MIN({cs.time_column}) AS first_date, "
                f"MAX({cs.time_column}) AS last_date, "
                f"COUNT(DISTINCT {cs.time_column}) AS observed_days "
                f"{cs.from_clause} {_where(cs.time_column)}"
            )
            for cs in spec.coverage_sources
        ]
        coverage_sql = " UNION ALL ".join(parts)
        queries.append(("coverage", _transpile_sql(coverage_sql, norm_dialect)))

    return queries


def compile_drilldown_query(
    spec: AttributionSpec,
    plan: AttributionPlan,
    dim: DimensionSpec,
    parent_value: str,
    *,
    dialect: str = "postgres",
) -> str:
    """编译受控二跳下钻查询：严格限定父维度取值，防止维度爆炸。"""
    if dim.drilldown is None:
        raise ValueError(f"维度 {dim.name} 未配置二跳下钻")
    norm_dialect = normalize_sqlglot_dialect(dialect)
    dd = dim.drilldown
    clauses = [_window_predicate(spec.time_column, plan, norm_dialect)]
    if spec.base_where:
        clauses.append(f"({spec.base_where})")
    filter_sql = _build_filter_clause(spec, plan)
    if filter_sql:
        clauses.append(filter_sql)
    clauses.append(f"{dd.parent_group_expr} = {_quote_sql_str(parent_value)}")
    sql = (
        f"SELECT {_period_case(spec.time_column, plan, norm_dialect)} AS period, "
        f"{dd.child_group_expr} AS dimension, {dd.metric_expr} AS metric_val "
        f"{dd.from_clause} WHERE {' AND '.join(clauses)} GROUP BY 1, 2"
    )
    return _transpile_sql(sql, norm_dialect)


def _dec(value: object) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal(0)


def _pct(delta: Decimal, base: Decimal) -> float | None:
    return float(delta / base * 100) if base else None


def _compute_breakdown(rows: list[dict[str, Any]], total_delta: Decimal) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        label = str(row["dimension"])
        group = groups.setdefault(label, {"baseline": Decimal(0), "current": Decimal(0)})
        group[str(row["period"])] = _dec(row["metric_val"])
    items: list[dict[str, Any]] = []
    for label, vals in groups.items():
        base, cur = vals["baseline"], vals["current"]
        delta = cur - base
        items.append(
            {
                "name": label,
                "baseline": float(base),
                "current": float(cur),
                "delta": float(delta),
                "change_pct": _pct(delta, base),
                "contribution_pct": _pct(delta, total_delta),
            }
        )
    return sorted(items, key=lambda x: (-abs(x["delta"]), x["name"]))


def _validate_and_enforce(
    sql: str,
    *,
    dialect: str,
    table_whitelist: set[str] | frozenset[str],
    access_policy: DataAccessPolicy | None,
) -> tuple[str, bool]:
    res = validate_sql(
        sql,
        table_whitelist=table_whitelist,
        dialect=dialect,
        policy=access_policy,
    )
    if not res.valid or not res.sql:
        raise ValueError(f"归因查询未通过安全校验：{res.error}")
    return res.sql, res.policy_applied


def _pick_drilldown_target(items: list[dict[str, Any]], total_delta: Decimal) -> dict[str, Any] | None:
    """选择对整体变化贡献最大的同向分组作为受控二跳下钻目标。"""
    if not items or total_delta == 0:
        return None
    if total_delta < 0:
        same_dir = [it for it in items if it["delta"] < 0]
        return min(same_dir, key=lambda x: (x["delta"], x["name"])) if same_dir else None
    same_dir = [it for it in items if it["delta"] > 0]
    return max(same_dir, key=lambda x: (x["delta"], x["name"])) if same_dir else None


async def run_spec_attribution(
    spec: AttributionSpec,
    plan: AttributionPlan,
    *,
    executor: BatchExecutor,
    dialect: str = "postgres",
    access_policy: DataAccessPolicy | None = None,
    table_whitelist: set[str] | frozenset[str] | None = None,
    question: str = "",
) -> dict[str, Any]:
    """执行一套完整的配置化归因分析：编译 → 强权限校验 → 快照执行 → 对平熔断 → 受控二跳下钻。"""
    norm_dialect = normalize_sqlglot_dialect(dialect)
    whitelist = (
        {t.lower() for t in table_whitelist}
        if table_whitelist is not None
        else {t.lower() for t in spec.tables}
    )
    raw_queries = compile_spec_queries(spec, plan, dialect=norm_dialect)

    validated_sqls: list[str] = []
    any_policy_applied = False
    for _, raw_sql in raw_queries:
        enforced_sql, applied = _validate_and_enforce(
            raw_sql,
            dialect=norm_dialect,
            table_whitelist=whitelist,
            access_policy=access_policy,
        )
        validated_sqls.append(enforced_sql)
        any_policy_applied = any_policy_applied or applied

    batch_results = await executor(validated_sqls)
    evidence: list[dict[str, Any]] = []
    for (stage, _), sql, (columns, rows) in zip(raw_queries, validated_sqls, batch_results, strict=True):
        if len(rows) >= spec.max_rows_per_query:
            raise ValueError(
                f"归因阶段 {stage} 返回行数达到上限 {spec.max_rows_per_query}，已停止输出，避免截断误差。"
            )
        evidence.append({"stage": stage, "sql": sql, "columns": columns, "rows": rows})

    data = {e["stage"]: [dict(zip(e["columns"], row)) for row in e["rows"]] for e in evidence}
    overview_map = {str(r["period"]): r for r in data["overview"]}
    if set(overview_map) != {"baseline", "current"}:
        raise ValueError("基期或当期没有有效业务数据，无法进行可靠的对比归因；请确认时间范围与权限。")

    base_total = _dec(overview_map["baseline"]["metric_val"])
    cur_total = _dec(overview_map["current"]["metric_val"])
    total_delta = cur_total - base_total

    dims = _selected_dimensions(spec, plan)
    dimensions_out: dict[str, list[dict[str, Any]]] = {}
    for dim in dims:
        dim_rows = data[dim.name]
        if dim.reconcile:
            for period_key, expected_total in (("baseline", base_total), ("current", cur_total)):
                actual = sum(
                    (_dec(r["metric_val"]) for r in dim_rows if str(r["period"]) == period_key),
                    Decimal(0),
                )
                if abs(actual - expected_total) > spec.reconcile_tolerance:
                    raise ValueError(
                        f"维度「{dim.label}」明细金额与总览未对平（差额 {abs(actual - expected_total):.4f}），"
                        "已停止归因；请检查明细口径与关联关系。"
                    )
        dimensions_out[dim.name] = _compute_breakdown(dim_rows, total_delta)

    warnings = [
        "维度贡献是同一维度内的净变化拆解；不同维度之间互相重叠，不能跨维度相加。",
        "相关性线索仅反映同向变化，不能据此直接断言因果或分配损失金额。",
    ]

    expected_days = (plan.baseline_end - plan.baseline_start).days + (
        plan.current_end - plan.current_start
    ).days
    for cov_row in data.get("coverage") or ():
        if int(cov_row["observed_days"]) != expected_days:
            warnings.append(
                f"{cov_row['source']} 的观测日期（{cov_row['observed_days']} 天）"
                f"未完整覆盖对比窗口（{expected_days} 天），缺失日期可能影响结论。"
            )

    # 相关性线索评估
    signals: list[dict[str, Any]] = []
    for clue in spec.clues:
        if clue.name not in data or clue.target_dimension not in dimensions_out:
            continue
        clue_index = {
            (str(r["dimension"]), str(r["period"])): r for r in data[clue.name]
        }
        for item in dimensions_out[clue.target_dimension]:
            if item["delta"] >= 0:
                continue
            before = clue_index.get((item["name"], "baseline"))
            after = clue_index.get((item["name"], "current"))
            if not before or not after:
                continue
            if clue.denominator_expr:
                b_den, a_den = _dec(before.get("denominator")), _dec(after.get("denominator"))
                if not b_den or not a_den:
                    continue
                old_rate = _dec(before["numerator"]) / b_den
                new_rate = _dec(after["numerator"]) / a_den
                triggered = (
                    new_rate > old_rate
                    if clue.trigger_direction == "increase"
                    else new_rate < old_rate
                )
                if triggered:
                    signals.append(
                        {
                            "kind": clue.kind,
                            "label": clue.label,
                            "name": item["name"],
                            "baseline_pct": float(old_rate * 100),
                            "current_pct": float(new_rate * 100),
                            "current_numerator": float(_dec(after["numerator"])),
                            "unit_note": clue.unit_note,
                            "evidence_stage": clue.name,
                        }
                    )
            else:
                old_val, new_val = _dec(before["numerator"]), _dec(after["numerator"])
                triggered = (
                    new_val > old_val
                    if clue.trigger_direction == "increase"
                    else (bool(old_val) and new_val < old_val)
                )
                if triggered:
                    signals.append(
                        {
                            "kind": clue.kind,
                            "label": clue.label,
                            "name": item["name"],
                            "baseline": float(old_val),
                            "current": float(new_val),
                            "change_pct": _pct(new_val - old_val, old_val),
                            "unit_note": clue.unit_note,
                            "evidence_stage": clue.name,
                        }
                    )

    # 受控二跳下钻（最多触发 2 个配置了 drilldown 的主维度）
    drilldowns: list[dict[str, Any]] = []
    if plan.enable_drilldown:
        dd_budget = 2
        for dim in dims:
            if dd_budget <= 0 or dim.drilldown is None:
                continue
            focus = _pick_drilldown_target(dimensions_out[dim.name], total_delta)
            if focus is None:
                continue
            dd_spec = dim.drilldown
            dd_raw_sql = compile_drilldown_query(
                spec, plan, dim, focus["name"], dialect=norm_dialect
            )
            dd_sql, dd_applied = _validate_and_enforce(
                dd_raw_sql,
                dialect=norm_dialect,
                table_whitelist=whitelist,
                access_policy=access_policy,
            )
            any_policy_applied = any_policy_applied or dd_applied
            dd_cols, dd_rows = (await executor([dd_sql]))[0]
            if len(dd_rows) >= spec.max_rows_per_query:
                warnings.append(
                    f"二跳下钻「{focus['name']} → {dd_spec.label}」超过行数上限，已跳过明细下钻。"
                )
                continue
            stage_name = f"drilldown:{dim.name}:{dd_spec.name}"
            evidence.append(
                {"stage": stage_name, "sql": dd_sql, "columns": dd_cols, "rows": dd_rows}
            )
            dd_dicts = [dict(zip(dd_cols, row)) for row in dd_rows]
            parent_delta = _dec(focus["delta"])
            children = _compute_breakdown(dd_dicts, parent_delta)[: dd_spec.top_n]
            drilldowns.append(
                {
                    "parent_dimension": dim.name,
                    "parent_label": dim.label,
                    "parent_value": focus["name"],
                    "parent_delta": focus["delta"],
                    "child_dimension": dd_spec.name,
                    "child_label": dd_spec.label,
                    "items": children,
                    "evidence_stage": stage_name,
                }
            )
            dd_budget -= 1

    scope_label = (
        " / ".join(f"{spec.filters[k].label}={v}" for k, v in plan.filters.items())
        if plan.filters
        else "整体"
    )
    region_compat = plan.filters.get("region") or "全国"

    report: dict[str, Any] = {
        "spec_id": spec.id,
        "metric": spec.metric_name,
        "unit": spec.unit,
        "region": region_compat,
        "scope": scope_label,
        "compare_mode": plan.compare_mode,
        "compare_label": _COMPARE_MODE_LABELS.get(plan.compare_mode, plan.compare_mode),
        "filters": dict(plan.filters),
        "policy_applied": any_policy_applied,
        "period": {
            "baseline_start": plan.baseline_start.isoformat(),
            "baseline_end_exclusive": plan.baseline_end.isoformat(),
            "current_start": plan.current_start.isoformat(),
            "current_end_exclusive": plan.current_end.isoformat(),
        },
        "baseline": float(base_total),
        "current": float(cur_total),
        "delta": float(total_delta),
        "change_pct": _pct(total_delta, base_total),
        "dimensions": dimensions_out,
        "dimension_labels": {d.name: d.label for d in dims},
        "signals": signals,
        "drilldowns": drilldowns,
        "warnings": warnings,
        "evidence": evidence,
    }
    report["summary_text"] = render_generic_report(report, question=question)
    return report


def render_generic_report(report: dict[str, Any], *, question: str = "") -> str:
    """将任意通用归因报告渲染为可读、可核查的中文证据总结。"""
    period = report["period"]
    unit = report.get("unit", "")
    change = report["change_pct"]
    rate = f"{change:+.2f}%" if change is not None else "基期为零，变化率不适用"
    scope = report.get("scope") or report.get("region") or "整体"
    cmp_label = report.get("compare_label", "对比")
    lines = [
        f"【{report['metric']} · {scope} · {cmp_label}】"
        f"当期 {period['current_start']} 至 {period['current_end_exclusive']}（不含结束日），"
        f"基期 {period['baseline_start']} 至 {period['baseline_end_exclusive']}。",
        f"基期 {report['baseline']:,.2f} {unit} → 当期 {report['current']:,.2f} {unit}，"
        f"变化 {report['delta']:+,.2f} {unit}（{rate}）。",
    ]
    if report["delta"] >= 0 and any(w in question for w in ("下降", "下滑", "减少", "降低")):
        lines.append(f"当期 {report['metric']} 未下降；问题中的下降前提不成立，以下展示实际变化拆解。")

    dim_labels = report.get("dimension_labels") or {}
    for dname, items in report["dimensions"].items():
        title = dim_labels.get(dname, dname)
        lines.append(f"按{title}拆解（按变化绝对值排序）：")
        for it in items:
            share = it["contribution_pct"]
            suffix = f"，净变化贡献 {share:+.2f}%" if share is not None else "，总变化为零，不计算贡献率"
            lines.append(f"- {it['name']}：{it['delta']:+,.2f} {unit}{suffix}。")

    if report.get("drilldowns"):
        lines.append("重点异常分组二跳下钻：")
        for dd in report["drilldowns"]:
            lines.append(
                f"- 针对「{dd['parent_label']}={dd['parent_value']}」（变化 {dd['parent_delta']:+,.2f} {unit}）"
                f"按{dd['child_label']}下钻 Top {len(dd['items'])}："
            )
            for child in dd["items"]:
                share = child["contribution_pct"]
                share_txt = f"，占该分组变化 {share:+.2f}%" if share is not None else ""
                lines.append(f"  · {child['name']}：{child['delta']:+,.2f} {unit}{share_txt}")

    lines.append("进一步核查的相关性线索：")
    for sig in report["signals"]:
        if "baseline_pct" in sig:
            lines.append(
                f"- {sig['name']}：{sig.get('label', sig['kind'])} 由 "
                f"{sig['baseline_pct']:.2f}% 变为 {sig['current_pct']:.2f}%。"
            )
        else:
            chg = sig.get("change_pct")
            chg_txt = f"（{chg:+.2f}%）" if chg is not None else ""
            lines.append(
                f"- {sig['name']}：{sig.get('label', sig['kind'])} 由 "
                f"{sig['baseline']:,.0f} 变为 {sig['current']:,.0f}{chg_txt}。"
            )
    if not report["signals"]:
        lines.append("- 关联线索表中未发现同向异常证据，建议结合业务事件进一步排查。")

    lines.extend(report["warnings"])
    return "\n".join(lines)
