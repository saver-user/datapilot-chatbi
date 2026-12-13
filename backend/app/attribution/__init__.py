"""归因分析包：导出兼容入口与 M2 声明式通用归因引擎。"""

from app.attribution.engine import compile_drilldown_query, compile_spec_queries, run_spec_attribution
from app.attribution.planner import (
    AttributionPlan,
    ClarificationNeeded,
    parse_plan_deterministic,
    plan_attribution,
)
from app.attribution.spec import (
    AttributionSpec,
    ClueSpec,
    CoverageSourceSpec,
    DimensionSpec,
    DrilldownSpec,
    FilterDimensionSpec,
    default_ecommerce_gmv_spec,
)

__all__ = [
    "AttributionPlan",
    "AttributionSpec",
    "ClarificationNeeded",
    "ClueSpec",
    "CoverageSourceSpec",
    "DimensionSpec",
    "DrilldownSpec",
    "FilterDimensionSpec",
    "compile_drilldown_query",
    "compile_spec_queries",
    "default_ecommerce_gmv_spec",
    "parse_plan_deterministic",
    "plan_attribution",
    "run_spec_attribution",
]
