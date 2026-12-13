"""SQL 强数据访问策略定义（表白名单 + AST 强制行级谓词 + 敏感列阻断）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from app.control_plane.models import AccessPolicyRecord


@dataclass(frozen=True)
class DataAccessPolicy:
    """传递给 sql_guard 的结构化强访问策略。"""

    allowed_tables: frozenset[str] | None = None
    # 表名(小写) -> 布尔过滤谓词 SQL 片段，将通过派生表包装强制注入到查询 AST 中
    row_filters: dict[str, str] = field(default_factory=dict)
    # 表名(小写) -> 禁止查询/过滤/排序引用的敏感列集合(小写)
    blocked_columns: dict[str, frozenset[str]] = field(default_factory=dict)
    allow_select_star_with_blocked: bool = False
    max_limit: int | None = None

    def is_empty(self) -> bool:
        return (
            self.allowed_tables is None
            and not self.row_filters
            and not self.blocked_columns
            and self.max_limit is None
        )

    @classmethod
    def from_record(cls, record: AccessPolicyRecord) -> DataAccessPolicy:
        allowed = (
            frozenset(t.lower() for t in record.allowed_tables)
            if record.allowed_tables
            else None
        )
        row_filters = {k.lower(): v for k, v in record.row_filters.items() if v.strip()}
        blocked = {
            k.lower(): frozenset(c.lower() for c in cols)
            for k, cols in record.blocked_columns.items()
            if cols
        }
        return cls(
            allowed_tables=allowed,
            row_filters=row_filters,
            blocked_columns=blocked,
            allow_select_star_with_blocked=record.allow_select_star_with_blocked,
        )


def _sql_quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def compile_tenant_region_policy(
    allowed_regions: Iterable[str],
    *,
    region_id_tables: Iterable[str] = ("orders", "users", "inventory", "daily_traffic"),
    regions_table: str = "regions",
) -> DataAccessPolicy | None:
    """将租户可见地区列表编译为确定性 AST 行级过滤策略。

    - 若包含「全国」或列表为空，返回 None（不施加地区裁剪）。
    - 对含 region_id 外键的事实/维度表注入 `region_id IN (SELECT id FROM regions WHERE name IN (...))`。
    - 对 regions 表自身注入 `name IN (...)`。
    """
    cleaned = [r.strip() for r in allowed_regions if r and r.strip()]
    if not cleaned or "全国" in cleaned:
        return None
    literals = ", ".join(_sql_quote_literal(r) for r in cleaned)
    region_subquery = f"region_id IN (SELECT id FROM {regions_table} WHERE name IN ({literals}))"
    row_filters: dict[str, str] = {regions_table.lower(): f"name IN ({literals})"}
    for table in region_id_tables:
        row_filters[table.lower()] = region_subquery
    return DataAccessPolicy(row_filters=row_filters)
