"""控制面核心领域模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


SUPPORTED_DIALECTS = ("postgres", "mysql", "duckdb", "doris", "starrocks", "clickhouse")


@dataclass(frozen=True)
class Workspace:
    id: str
    name: str
    description: str = ""
    strict_privacy_mode: bool = False
    default_dialect: str = "postgres"
    llm_config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DataSourceConfig:
    id: str
    workspace_id: str
    name: str
    dialect: str
    encrypted_dsn: str
    read_only: bool = True
    statement_timeout_ms: int = 5000
    max_rows: int = 1000
    max_explain_cost: float | None = None
    is_default: bool = False
    status: str = "active"


@dataclass(frozen=True)
class SemanticModel:
    id: str
    workspace_id: str
    table_name: str
    schema_name: str = "public"
    datasource_id: str | None = None
    display_name: str = ""
    description: str = ""
    time_column: str | None = None
    is_fact_table: bool = False
    columns: list[dict[str, Any]] = field(default_factory=list)
    sensitive_columns: tuple[str, ...] = ()
    relationships: list[dict[str, Any]] = field(default_factory=list)
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class MetricDef:
    id: str
    workspace_id: str
    name: str
    sql_expr: str
    aliases: tuple[str, ...] = ()
    description: str = ""
    breakdown_sql: str | None = None
    tables: tuple[str, ...] = ()
    allowed_dimensions: tuple[str, ...] = ()
    version: int = 1


@dataclass(frozen=True)
class AttributionSpecRecord:
    id: str
    workspace_id: str
    name: str
    metric_name: str
    spec: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass(frozen=True)
class AccessPolicyRecord:
    """持久化的数据访问策略记录，用于编译为 sql_guard.DataAccessPolicy。"""

    id: str
    workspace_id: str
    subject_type: str  # tenant | role | user
    subject_id: str
    allowed_tables: tuple[str, ...] = ()
    # 表名(小写) -> 行级过滤 SQL 谓词片段，例如 {"orders": "region_id IN (1, 2)"}
    row_filters: dict[str, str] = field(default_factory=dict)
    # 表名(小写) -> 禁止访问的敏感列列表，例如 {"users": ["phone", "id_card"]}
    blocked_columns: dict[str, tuple[str, ...]] = field(default_factory=dict)
    allow_select_star_with_blocked: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class GoldenSqlEntry:
    id: str
    workspace_id: str
    question: str
    sql_text: str
    tables: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ()
    verified_by: str = ""
    active: bool = True


@dataclass(frozen=True)
class FeedbackRecord:
    """用户问答反馈与分析师校准队列条目（M3 准确率飞轮核心实体）。"""

    id: str
    workspace_id: str
    question: str
    rating: str  # up | down
    sql_text: str | None = None
    answer_excerpt: str = ""
    comment: str = ""
    session_id: str | None = None
    tenant_id: str | None = None
    user_id: str | None = None
    status: str = "pending"  # pending | approved | dismissed
    corrected_sql: str | None = None
    golden_sql_id: str | None = None
    created_at: float = 0.0
