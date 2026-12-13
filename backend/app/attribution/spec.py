"""声明式通用归因模板（Attribution Spec）：彻底解耦行业/表名/指标硬编码。

设计原则：
- 归因算账绝不交给大模型自由写 SQL，而是由管理员在控制面声明 Spec（主指标、可拆解维度、
  对平规则、相关性线索、受控二跳下钻路径），再由引擎按目标数据源方言确定性编译并经 sql_guard 强权限改写。
- 保留电商 GMV / 净销售额作为内置默认 Spec，新行业（SaaS/制造/零售/财务）只需配置 Spec 即可复用整套引擎。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class FilterDimensionSpec:
    """允许在归因中作为筛选条件的维度（白名单枚举或受控取值）。"""

    name: str  # 逻辑名，如 region
    label: str  # 展示名，如 地区
    join_clause: str  # 如 JOIN regions r ON r.id = o.region_id（空串表示就在主表）
    column_expr: str  # 如 r.name
    allowed_values: tuple[str, ...] = ()  # 非空时只接受白名单取值，防随意拼条件
    all_aliases: tuple[str, ...] = ("全国", "全部", "整体")


@dataclass(frozen=True)
class DrilldownSpec:
    """受控二跳下钻配置：在主维度找出最大跌幅分组后，自动向下钻取 Top-N 明细对象。"""

    name: str  # 如 product
    label: str  # 如 商品
    from_clause: str  # 如 FROM orders o JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id
    parent_group_expr: str  # 如 p.category
    child_group_expr: str  # 如 p.name
    metric_expr: str  # 如 SUM(oi.quantity * oi.unit_price)
    top_n: int = 5


@dataclass(frozen=True)
class DimensionSpec:
    """主指标的可拆解维度定义。"""

    name: str  # 如 category / channel
    label: str  # 如 类目 / 渠道
    from_clause: str  # 完整 FROM + JOIN 片段，主事实表别名与 Spec.base_alias 一致
    group_expr: str  # 分组列，如 p.category
    metric_expr: str  # 该维度下的指标聚合公式（避免 1:N 明细重复累加）
    reconcile: bool = True  # 是否强制要求维度汇总金额与总览金额对平
    drilldown: DrilldownSpec | None = None


@dataclass(frozen=True)
class ClueSpec:
    """相关性线索查询模板（明确只标作相关性证据，不宣称因果）。"""

    name: str  # 阶段名，如 inventory / traffic
    kind: str  # inventory | traffic | generic
    label: str  # 展示标题，如 库存缺货率 / 渠道访客流量
    target_dimension: str  # 对应哪个主维度，如 category / channel
    from_clause: str
    time_column: str  # 如 i.snapshot_date
    group_expr: str  # 如 p.category
    numerator_expr: str  # 如 COUNT(*) FILTER (WHERE i.stock_qty = 0) 或 SUM(t.visitors)
    denominator_expr: str | None = None  # 若提供，则计算比率 numerator / denominator
    trigger_direction: str = "increase"  # increase（指标上升提示异常）| decrease（指标下降提示异常）
    unit_note: str = ""
    filter_join_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CoverageSourceSpec:
    """数据日期覆盖水位检查源。"""

    source: str
    from_clause: str
    time_column: str
    filter_join_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AttributionSpec:
    """一套完整的可配置通用归因模板。"""

    id: str
    name: str
    metric_name: str
    metric_aliases: tuple[str, ...]
    base_from: str  # 如 FROM orders o
    base_where: str  # 如 o.status <> 'cancelled'
    time_column: str  # 如 o.order_date
    metric_expr: str  # 如 SUM(o.total_amount)
    count_expr: str = "COUNT(*)"
    unit: str = "元"
    reconcile_tolerance: Decimal = Decimal("0.01")
    max_rows_per_query: int = 200
    tables: tuple[str, ...] = ()
    supports_compare_modes: tuple[str, ...] = ("mom", "yoy", "wow", "custom")
    filters: dict[str, FilterDimensionSpec] = field(default_factory=dict)
    dimensions: tuple[DimensionSpec, ...] = ()
    clues: tuple[ClueSpec, ...] = ()
    coverage_sources: tuple[CoverageSourceSpec, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "metric_name": self.metric_name,
            "metric_aliases": list(self.metric_aliases),
            "base_from": self.base_from,
            "base_where": self.base_where,
            "time_column": self.time_column,
            "metric_expr": self.metric_expr,
            "count_expr": self.count_expr,
            "unit": self.unit,
            "reconcile_tolerance": str(self.reconcile_tolerance),
            "max_rows_per_query": self.max_rows_per_query,
            "tables": list(self.tables),
            "supports_compare_modes": list(self.supports_compare_modes),
            "filters": {
                k: {
                    "name": v.name,
                    "label": v.label,
                    "join_clause": v.join_clause,
                    "column_expr": v.column_expr,
                    "allowed_values": list(v.allowed_values),
                    "all_aliases": list(v.all_aliases),
                }
                for k, v in self.filters.items()
            },
            "dimensions": [
                {
                    "name": d.name,
                    "label": d.label,
                    "from_clause": d.from_clause,
                    "group_expr": d.group_expr,
                    "metric_expr": d.metric_expr,
                    "reconcile": d.reconcile,
                    "drilldown": (
                        {
                            "name": d.drilldown.name,
                            "label": d.drilldown.label,
                            "from_clause": d.drilldown.from_clause,
                            "parent_group_expr": d.drilldown.parent_group_expr,
                            "child_group_expr": d.drilldown.child_group_expr,
                            "metric_expr": d.drilldown.metric_expr,
                            "top_n": d.drilldown.top_n,
                        }
                        if d.drilldown
                        else None
                    ),
                }
                for d in self.dimensions
            ],
            "clues": [
                {
                    "name": c.name,
                    "kind": c.kind,
                    "label": c.label,
                    "target_dimension": c.target_dimension,
                    "from_clause": c.from_clause,
                    "time_column": c.time_column,
                    "group_expr": c.group_expr,
                    "numerator_expr": c.numerator_expr,
                    "denominator_expr": c.denominator_expr,
                    "trigger_direction": c.trigger_direction,
                    "unit_note": c.unit_note,
                    "filter_join_overrides": dict(c.filter_join_overrides),
                }
                for c in self.clues
            ],
            "coverage_sources": [
                {
                    "source": cs.source,
                    "from_clause": cs.from_clause,
                    "time_column": cs.time_column,
                    "filter_join_overrides": dict(cs.filter_join_overrides),
                }
                for cs in self.coverage_sources
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AttributionSpec:
        filters: dict[str, FilterDimensionSpec] = {}
        for k, raw in (data.get("filters") or {}).items():
            filters[k] = FilterDimensionSpec(
                name=raw.get("name", k),
                label=raw.get("label", k),
                join_clause=raw.get("join_clause", ""),
                column_expr=raw["column_expr"],
                allowed_values=tuple(raw.get("allowed_values") or ()),
                all_aliases=tuple(raw.get("all_aliases") or ("全国", "全部", "整体")),
            )

        dims: list[DimensionSpec] = []
        for raw in data.get("dimensions") or ():
            dd_raw = raw.get("drilldown")
            dd = (
                DrilldownSpec(
                    name=dd_raw["name"],
                    label=dd_raw.get("label", dd_raw["name"]),
                    from_clause=dd_raw["from_clause"],
                    parent_group_expr=dd_raw["parent_group_expr"],
                    child_group_expr=dd_raw["child_group_expr"],
                    metric_expr=dd_raw["metric_expr"],
                    top_n=int(dd_raw.get("top_n", 5)),
                )
                if dd_raw
                else None
            )
            dims.append(
                DimensionSpec(
                    name=raw["name"],
                    label=raw.get("label", raw["name"]),
                    from_clause=raw["from_clause"],
                    group_expr=raw["group_expr"],
                    metric_expr=raw["metric_expr"],
                    reconcile=bool(raw.get("reconcile", True)),
                    drilldown=dd,
                )
            )

        clues = tuple(
            ClueSpec(
                name=raw["name"],
                kind=raw.get("kind", "generic"),
                label=raw.get("label", raw["name"]),
                target_dimension=raw["target_dimension"],
                from_clause=raw["from_clause"],
                time_column=raw["time_column"],
                group_expr=raw["group_expr"],
                numerator_expr=raw["numerator_expr"],
                denominator_expr=raw.get("denominator_expr"),
                trigger_direction=raw.get("trigger_direction", "increase"),
                unit_note=raw.get("unit_note", ""),
                filter_join_overrides=dict(raw.get("filter_join_overrides") or {}),
            )
            for raw in (data.get("clues") or ())
        )

        coverage = tuple(
            CoverageSourceSpec(
                source=raw["source"],
                from_clause=raw["from_clause"],
                time_column=raw["time_column"],
                filter_join_overrides=dict(raw.get("filter_join_overrides") or {}),
            )
            for raw in (data.get("coverage_sources") or ())
        )

        return cls(
            id=str(data["id"]),
            name=str(data.get("name", data["id"])),
            metric_name=str(data["metric_name"]),
            metric_aliases=tuple(data.get("metric_aliases") or (data["metric_name"],)),
            base_from=str(data["base_from"]),
            base_where=str(data.get("base_where", "")),
            time_column=str(data["time_column"]),
            metric_expr=str(data["metric_expr"]),
            count_expr=str(data.get("count_expr", "COUNT(*)")),
            unit=str(data.get("unit", "元")),
            reconcile_tolerance=Decimal(str(data.get("reconcile_tolerance", "0.01"))),
            max_rows_per_query=int(data.get("max_rows_per_query", 200)),
            tables=tuple(data.get("tables") or ()),
            supports_compare_modes=tuple(
                data.get("supports_compare_modes") or ("mom", "yoy", "wow", "custom")
            ),
            filters=filters,
            dimensions=tuple(dims),
            clues=clues,
            coverage_sources=coverage,
        )


def default_ecommerce_gmv_spec() -> AttributionSpec:
    """内置默认电商 GMV 归因 Spec：支持地区筛选、类目/渠道拆解、库存/流量线索与类目→商品受控二跳下钻。"""
    return AttributionSpec(
        id="default:gmv",
        name="电商 GMV 归因分析",
        metric_name="GMV",
        metric_aliases=("GMV", "成交额", "销售额", "营收", "营业额", "交易额"),
        base_from="FROM orders o JOIN regions r ON r.id = o.region_id",
        base_where="o.status <> 'cancelled'",
        time_column="o.order_date",
        metric_expr="SUM(o.total_amount)",
        count_expr="COUNT(*)",
        unit="元",
        tables=("orders", "order_items", "products", "regions", "channels", "inventory", "daily_traffic"),
        filters={
            "region": FilterDimensionSpec(
                name="region",
                label="地区",
                join_clause="",
                column_expr="r.name",
                allowed_values=("华东", "华南", "华北", "华西"),
                all_aliases=("全国",),
            ),
        },
        dimensions=(
            DimensionSpec(
                name="category",
                label="类目",
                from_clause=(
                    "FROM orders o JOIN regions r ON r.id = o.region_id "
                    "JOIN order_items oi ON oi.order_id = o.id "
                    "JOIN products p ON p.id = oi.product_id"
                ),
                group_expr="p.category",
                metric_expr="SUM(oi.quantity * oi.unit_price)",
                reconcile=True,
                drilldown=DrilldownSpec(
                    name="product",
                    label="商品",
                    from_clause=(
                        "FROM orders o JOIN regions r ON r.id = o.region_id "
                        "JOIN order_items oi ON oi.order_id = o.id "
                        "JOIN products p ON p.id = oi.product_id"
                    ),
                    parent_group_expr="p.category",
                    child_group_expr="p.name",
                    metric_expr="SUM(oi.quantity * oi.unit_price)",
                    top_n=5,
                ),
            ),
            DimensionSpec(
                name="channel",
                label="渠道",
                from_clause=(
                    "FROM orders o JOIN regions r ON r.id = o.region_id "
                    "JOIN channels c ON c.id = o.channel_id"
                ),
                group_expr="c.name",
                metric_expr="SUM(o.total_amount)",
                reconcile=True,
            ),
        ),
        clues=(
            ClueSpec(
                name="inventory",
                kind="inventory",
                label="供应侧缺货快照占比",
                target_dimension="category",
                from_clause=(
                    "FROM inventory i JOIN regions r ON r.id = i.region_id "
                    "JOIN products p ON p.id = i.product_id"
                ),
                time_column="i.snapshot_date",
                group_expr="p.category",
                numerator_expr="SUM(CASE WHEN i.stock_qty = 0 THEN 1 ELSE 0 END)",
                denominator_expr="COUNT(*)",
                trigger_direction="increase",
                unit_note="缺货快照单位为商品·地区·日，不等同于自然日。",
            ),
            ClueSpec(
                name="traffic",
                kind="traffic",
                label="流量侧累计 UV",
                target_dimension="channel",
                from_clause=(
                    "FROM daily_traffic t JOIN regions r ON r.id = t.region_id "
                    "JOIN channels c ON c.id = t.channel_id"
                ),
                time_column="t.stat_date",
                group_expr="c.name",
                numerator_expr="SUM(t.visitors)",
                denominator_expr=None,
                trigger_direction="decrease",
                unit_note="UV 为日访客数之和，并非跨日去重人数。",
            ),
        ),
        coverage_sources=(
            CoverageSourceSpec(
                source="orders",
                from_clause="FROM orders o JOIN regions r ON r.id = o.region_id",
                time_column="o.order_date",
            ),
            CoverageSourceSpec(
                source="inventory",
                from_clause="FROM inventory i JOIN regions r ON r.id = i.region_id",
                time_column="i.snapshot_date",
            ),
            CoverageSourceSpec(
                source="traffic",
                from_clause="FROM daily_traffic t JOIN regions r ON r.id = t.region_id",
                time_column="t.stat_date",
            ),
        ),
    )
