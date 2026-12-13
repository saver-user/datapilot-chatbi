"""Bounded GMV attribution: trusted SQL templates and arithmetic, with evidence."""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.config import settings
from app.db.connection import execute_queries
from app.sql_guard.validator import validate_sql

logger = logging.getLogger(__name__)
REGIONS = ("华东", "华南", "华北", "华西")
CATEGORIES = ("数码", "家居", "服饰", "食品")
CHANNELS = ("APP", "小程序", "PC官网", "直播")
TRIGGERS = ("为什么", "为何", "原因", "归因")


@dataclass(frozen=True)
class Plan:
    start: date
    end: date
    baseline: date
    region: str | None = None


def month_shift(value: date, offset: int) -> date:
    index = value.year * 12 + value.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def parse_plan(question: str, *, today: date | None = None) -> Plan:
    """Only accept an unambiguous, complete calendar month and supported scope."""
    question = question.replace("上个月", "上月")
    today = today or datetime.now(timezone(timedelta(hours=8))).date()
    if not any(alias.lower() in question.lower() for alias in ("GMV", "成交额", "销售额", "营收", "营业额", "交易额")):
        raise ValueError("当前归因支持 GMV，请明确指标，例如：2026年10月华东 GMV 为什么下降？")
    if any(word in question for word in ("同比", "净", "退款率", "客单价", "订单量", "订单数", "转化率", "每月", "逐月", "每天", "本月", "这个月", "季度", "今年", "去年")):
        raise ValueError("当前支持单个完整自然月的 GMV 环比归因；请明确一个月份，不混合其他指标或同比。")
    if re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}日?|\d{1,2}日|上周|本周|最近|过去|近\d+", question):
        raise ValueError("当前支持完整自然月，请使用 2026年10月或上月，不指定日、周或滚动窗口。")
    months = re.findall(r"(20\d{2})(?:年|[-/])(0?[1-9]|1[0-2])(?:月)?(?!\d)", question)
    if len(months) > 1 or (months and "上月" in question):
        raise ValueError("请只指定一个待分析月份，基期自动取其前一个自然月。")
    if months:
        start = date(int(months[0][0]), int(months[0][1]), 1)
    elif "上月" in question and "上上月" not in question:
        start = month_shift(today.replace(day=1), -1)
    else:
        raise ValueError("请明确待分析月份，例如：2026年10月华东 GMV 为什么下降？")
    end = month_shift(start, 1)
    if end > today:
        raise ValueError("待分析月份尚未结束，请选择一个已结束的自然月。")
    regions = [r for r in REGIONS if r in question]
    if len(regions) > 1 or (regions and "全国" in question):
        raise ValueError("请一次分析一个地区，或不指定地区以分析全国。")
    if any(v.lower() in question.lower() for v in (*CATEGORIES, *CHANNELS)):
        raise ValueError("当前支持全国或单个地区的整体 GMV 归因，暂不支持限定某一类目或渠道；报告会自动拆分类目和渠道。")
    # Reject unknown or unsupported filters instead of silently broadening the scope.
    residue = question.lower()
    for token in sorted((*REGIONS, "gmv", "成交额", "销售额", "营收", "营业额", "交易额", "为什么", "为何", "原因", "归因", "分析", "下降", "下滑", "降低", "减少", "上涨", "增长", "增加", "变化", "波动", "异常", "上月", "环比", "按", "和", "与", "及", "地区", "类目", "品类", "渠道", "拆开看", "拆分", "拆解", "全国", "的", "了", "是多少", "多少", "帮我", "请", "一下", "自动", "看看"), key=len, reverse=True):
        residue = residue.replace(token.lower(), "")
    residue = re.sub(r"20\d{2}(?:年|[-/])(0?[1-9]|1[0-2])月?(?!\d)", "", residue)
    if re.search(r"[\w\u4e00-\u9fff]", residue):
        raise ValueError("问题包含当前未支持的筛选条件，请简化为：2026年10月华东 GMV 为什么下降？")
    return Plan(start, end, month_shift(start, -1), regions[0] if regions else None)


def build_queries(plan: Plan) -> list[tuple[str, str]]:
    """Every interpolated value comes from validated dates or a fixed region enum."""
    if plan.region is not None and plan.region not in REGIONS:
        raise ValueError("不支持的地区")
    lo, cut, hi = plan.baseline.isoformat(), plan.start.isoformat(), plan.end.isoformat()
    def period(col: str) -> str:
        return f"CASE WHEN {col} < DATE '{cut}' THEN 'baseline' ELSE 'current' END"
    def window(col: str) -> str:
        return f"{col} >= DATE '{lo}' AND {col} < DATE '{hi}'"
    region = f" AND r.name = '{plan.region}'" if plan.region else ""
    order_from = "FROM orders o JOIN regions r ON r.id = o.region_id"
    order_where = f"WHERE {window('o.order_date')} AND o.status <> 'cancelled'{region}"
    queries = [
        ("overview", f"SELECT {period('o.order_date')} AS period, SUM(o.total_amount) AS gmv, COUNT(*) AS orders {order_from} {order_where} GROUP BY 1"),
        ("category", f"SELECT {period('o.order_date')} AS period, p.category AS dimension, SUM(oi.quantity * oi.unit_price) AS gmv {order_from} JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id {order_where} GROUP BY 1, 2"),
        ("channel", f"SELECT {period('o.order_date')} AS period, c.name AS dimension, SUM(o.total_amount) AS gmv {order_from} JOIN channels c ON c.id = o.channel_id {order_where} GROUP BY 1, 2"),
        ("inventory", f"SELECT {period('i.snapshot_date')} AS period, p.category AS dimension, COUNT(*) FILTER (WHERE i.stock_qty = 0) AS stockout_days, COUNT(*) AS snapshots FROM inventory i JOIN regions r ON r.id = i.region_id JOIN products p ON p.id = i.product_id WHERE {window('i.snapshot_date')}{region} GROUP BY 1, 2"),
        ("traffic", f"SELECT {period('t.stat_date')} AS period, c.name AS dimension, SUM(t.visitors) AS visitors FROM daily_traffic t JOIN regions r ON r.id = t.region_id JOIN channels c ON c.id = t.channel_id WHERE {window('t.stat_date')}{region} GROUP BY 1, 2"),
        ("coverage", " UNION ALL ".join(
            f"SELECT '{source}' AS source, MIN({col}) AS first_date, MAX({col}) AS last_date, COUNT(DISTINCT {col}) AS observed_days FROM {table} x JOIN regions r ON r.id = x.region_id WHERE {window(col)}{region}"
            for source, table, col in (("orders", "orders", "x.order_date"), ("inventory", "inventory", "x.snapshot_date"), ("traffic", "daily_traffic", "x.stat_date"))
        )),
    ]
    return queries


def number(value: object) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal(0)


def pct(delta: Decimal, base: Decimal) -> float | None:
    return float(delta / base * 100) if base else None


def breakdown(rows: list[dict], total_delta: Decimal) -> list[dict]:
    groups: dict[str, dict] = {}
    for row in rows:
        group = groups.setdefault(row["dimension"], {"baseline": Decimal(0), "current": Decimal(0)})
        group[row["period"]] = number(row["gmv"])
    result = []
    for label, values in groups.items():
        base, cur = values["baseline"], values["current"]
        delta = cur - base
        result.append({"name": label, "baseline": float(base), "current": float(cur), "delta": float(delta), "change_pct": pct(delta, base), "contribution_pct": pct(delta, total_delta)})
    return sorted(result, key=lambda x: (-abs(x["delta"]), x["name"]))


def make_report(plan: Plan, evidence: list[dict]) -> dict:
    data = {e["stage"]: [dict(zip(e["columns"], row)) for row in e["rows"]] for e in evidence}
    overview = {r["period"]: r for r in data["overview"]}
    if set(overview) != {"baseline", "current"}:
        raise ValueError("基期或当期没有有效订单，无法进行可靠的环比归因；请确认月份与数据范围。")
    base, cur = number(overview["baseline"]["gmv"]), number(overview["current"]["gmv"])
    delta = cur - base
    dimensions = {name: breakdown(data[name], delta) for name in ("category", "channel")}
    for name in ("category", "channel"):
        # Reconcile at the source precision; never publish truncated or double-counted attribution.
        for period, total in (("baseline", base), ("current", cur)):
            actual = sum((number(r["gmv"]) for r in data[name] if r["period"] == period), Decimal(0))
            if abs(actual - total) > Decimal("0.01"):
                raise ValueError("维度明细金额与订单总额未对平，已停止归因；请检查订单明细数据。")
    warnings = ["维度贡献是同一维度内的金额拆解；类目和渠道互相重叠，不能相加。", "库存、流量是相关性线索，不能证明因果，也不计算其损失金额。"]
    for row in data["coverage"]:
        if row["observed_days"] != (plan.end - plan.baseline).days:
            warnings.append(f"{row['source']} 的观测日期未覆盖两个完整月份，缺失日期可能影响结论；请核对数据水位。")
    signals = []
    inventory = {(r["dimension"], r["period"]): r for r in data["inventory"]}
    traffic = {(r["dimension"], r["period"]): r for r in data["traffic"]}
    for item in dimensions["category"]:
        if item["delta"] >= 0:
            continue
        before = inventory.get((item["name"], "baseline"))
        after = inventory.get((item["name"], "current"))
        if before and after and before["snapshots"] and after["snapshots"]:
            old = number(before["stockout_days"]) / number(before["snapshots"])
            new = number(after["stockout_days"]) / number(after["snapshots"])
            if new > old:
                signals.append({"kind": "inventory", "name": item["name"], "baseline_pct": float(old * 100), "current_pct": float(new * 100), "stockout_product_region_days": int(after["stockout_days"]), "evidence_stage": "inventory"})
    for item in dimensions["channel"]:
        before = traffic.get((item["name"], "baseline"))
        after = traffic.get((item["name"], "current"))
        if item["delta"] < 0 and before and after:
            old, new = number(before["visitors"]), number(after["visitors"])
            if old and new < old:
                signals.append({"kind": "traffic", "name": item["name"], "baseline": float(old), "current": float(new), "change_pct": pct(new - old, old), "evidence_stage": "traffic"})
    return {"metric": "GMV", "region": plan.region or "全国", "period": {"baseline_start": str(plan.baseline), "current_start": str(plan.start), "current_end_exclusive": str(plan.end)}, "baseline": float(base), "current": float(cur), "delta": float(delta), "change_pct": pct(delta, base), "dimensions": dimensions, "signals": signals, "warnings": warnings, "evidence": evidence}


def render_report(report: dict, *, question: str = "") -> str:
    period = report["period"]
    change = report["change_pct"]
    rate = f"{change:+.2f}%" if change is not None else "基期为零，变化率不适用"
    lines = [f"{report['region']} GMV：{period['current_start']} 至 {period['current_end_exclusive']}（不含结束日），对比 {period['baseline_start']} 起的前一个自然月。", f"基期 {report['baseline']:,.2f} 元 → 当期 {report['current']:,.2f} 元，变化 {report['delta']:+,.2f} 元（{rate}）。"]
    if report["delta"] >= 0 and any(word in question for word in ("下降", "下滑", "减少", "降低")):
        lines.append("当期 GMV 未下降；问题中的下降前提不成立，以下展示实际维度变化。")
    for key, title in (("category", "类目"), ("channel", "渠道")):
        lines.append(f"按{title}拆解（按变化金额绝对值排序）：")
        for item in report["dimensions"][key]:
            share = item["contribution_pct"]
            suffix = f"，净变化贡献 {share:+.2f}%" if share is not None else "，总变化为零，不计算贡献率"
            lines.append(f"- {item['name']}：{item['delta']:+,.2f} 元{suffix}。")
    lines.append("进一步核查的线索：")
    for signal in report["signals"]:
        if signal["kind"] == "inventory":
            lines.append(f"- {signal['name']} GMV 下降，同时库存快照缺货率由 {signal['baseline_pct']:.2f}% 升至 {signal['current_pct']:.2f}%（当期 {signal['stockout_product_region_days']} 个商品·地区·日缺货快照）。")
        else:
            lines.append(f"- {signal['name']} GMV 下降，同时月累计 UV 由 {signal['baseline']:,.0f} 降至 {signal['current']:,.0f}（{signal['change_pct']:+.2f}%）；UV 为日访客数之和，非跨日去重人数。")
    if not report["signals"]:
        lines.append("- 库存和流量查询尚未提供与下降方向一致的线索，需要进一步证据。")
    lines.extend(report["warnings"])
    return "\n".join(lines)


async def _run_generic_attribution_node(state: dict) -> dict:
    """M2 通用配置化归因分支：从控制面读取 AttributionSpec，跨方言编译、强权限注入、受控二跳下钻。"""
    from app.attribution.engine import run_spec_attribution
    from app.attribution.planner import ClarificationNeeded, plan_attribution
    from app.attribution.spec import AttributionSpec
    from app.connectors.registry import get_connector_registry
    from app.control_plane.repository import DEFAULT_WORKSPACE_ID, get_control_plane_repo

    workspace_id = state.get("workspace_id") or DEFAULT_WORKSPACE_ID
    repo = get_control_plane_repo()
    records = await repo.list_attribution_specs(workspace_id)
    specs = [AttributionSpec.from_dict(r.spec) for r in records]

    try:
        spec, plan = await plan_attribution(state["question"], specs)
    except ClarificationNeeded as exc:
        return {
            "answer": exc.message,
            "clarification": {"message": exc.message, "options": exc.options},
        }
    except ValueError as exc:
        return {"answer": str(exc)}

    dialect = state.get("dialect") or settings.default_dialect
    datasource_id = state.get("datasource_id")
    access_policy = state.get("access_policy")

    async def _batch_exec(sqls: list[str]) -> list[tuple[list[str], list[list]]]:
        if datasource_id:
            ds_cfg = await repo.get_datasource(datasource_id)
            if ds_cfg is None or ds_cfg.status != "active":
                raise ValueError(f"归因数据源不可用：{datasource_id}")
            connector = await get_connector_registry().get(ds_cfg)
            qresults = await connector.execute_batch_snapshot(sqls)
            return [(qr.columns, qr.rows) for qr in qresults]
        return await execute_queries(sqls)

    try:
        async with asyncio.timeout(35):
            report = await run_spec_attribution(
                spec,
                plan,
                executor=_batch_exec,
                dialect=dialect,
                access_policy=access_policy,
                question=state["question"],
            )
        return {
            "attribution": report,
            "answer": report["summary_text"],
            "policy_applied": bool(report.get("policy_applied")),
            "retrieved_metrics": [spec.metric_name],
            "retrieved_tables": list(spec.tables),
        }
    except ValueError as exc:
        return {"error": str(exc), "answer": str(exc)}
    except Exception:
        logger.exception("Generic attribution queries failed")
        return {"error": "归因数据查询失败或超时，请稍后重试。", "answer": "未生成归因结论：查询失败或超时。"}


async def attribution_node(state: dict) -> dict:
    use_generic = bool(
        state.get("use_generic_attribution")
        or state.get("datasource_id")
        or state.get("access_policy") is not None
        or (state.get("workspace_id") and state.get("workspace_id") != "default")
    )
    if use_generic:
        return await _run_generic_attribution_node(state)

    try:
        plan = parse_plan(state["question"])
    except ValueError as exc:
        return {"answer": str(exc)}
    try:
        queries = build_queries(plan)
        validated = []
        for _, sql in queries:
            result = validate_sql(sql, schema_path=settings.schema_description_path)
            if not result.valid or not result.sql:
                raise ValueError("归因查询未通过安全校验，已停止执行。")
            validated.append(result.sql)
        async with asyncio.timeout(35):
            results = await execute_queries(validated)
        evidence = []
        for (stage, _), sql, (columns, rows) in zip(queries, validated, results, strict=True):
            if len(rows) >= 200:
                raise ValueError("归因维度超过完整性上限，已停止输出，避免使用截断数据计算贡献。")
            evidence.append({"stage": stage, "sql": sql, "columns": columns, "rows": rows})
        report = make_report(plan, evidence)
        return {"attribution": report, "answer": render_report(report, question=state["question"]), "retrieved_metrics": ["GMV"], "retrieved_tables": ["orders", "order_items", "products", "regions", "channels", "inventory", "daily_traffic"]}
    except ValueError as exc:
        return {"error": str(exc), "answer": str(exc)}
    except Exception:
        logger.exception("Attribution queries failed")
        return {"error": "归因数据查询失败或超时，请稍后重试。", "answer": "未生成归因结论：查询失败或超时。"}
