"""多数据源连接器抽象层：统一不同 SQL 方言的只读执行、内省、快照与成本预检契约。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class ConnectorError(RuntimeError):
    """数据源连接失败、驱动缺失或基础设施不可用（不可通过改写 SQL 重试）。"""


class QueryExecutionError(RuntimeError):
    """数据库返回的语法/语义/列名/类型报错（可反馈给模型进行 SQL 自修正）。"""


class QueryCostError(RuntimeError):
    """查询预估代价超过阈值（如大表全表扫描或笛卡尔积），主动熔断保护业务库。"""


@dataclass(frozen=True)
class ColumnMeta:
    name: str
    data_type: str
    nullable: bool = True
    comment: str = ""


@dataclass(frozen=True)
class TableMeta:
    schema: str
    name: str
    columns: list[ColumnMeta] = field(default_factory=list)
    comment: str = ""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool = False
    dialect: str = "postgres"


def normalize_sqlglot_dialect(dialect: str) -> str:
    """将业务数据源方言名称归一化为 sqlglot 方言名。"""
    lowered = (dialect or "postgres").strip().lower()
    if lowered in ("postgresql", "pg", "postgres"):
        return "postgres"
    if lowered in ("mysql", "mariadb", "doris", "starrocks"):
        return "mysql"
    if lowered == "duckdb":
        return "duckdb"
    if lowered == "clickhouse":
        return "clickhouse"
    return lowered


class BaseConnector(ABC):
    """所有只读数据源连接器的统一抽象基类。"""

    dialect: str = "postgres"
    supports_snapshot_isolation: bool = False

    def __init__(
        self,
        dsn: str,
        *,
        statement_timeout_ms: int = 5000,
        max_rows: int = 1000,
        max_explain_cost: float | None = None,
    ) -> None:
        self._dsn = dsn
        self._statement_timeout_ms = statement_timeout_ms
        self._max_rows = max_rows
        self._max_explain_cost = max_explain_cost

    @property
    def sqlglot_dialect(self) -> str:
        return normalize_sqlglot_dialect(self.dialect)

    @abstractmethod
    async def test_connection(self) -> dict[str, object]:
        """校验连通性与只读能力，返回耗时与服务端版本摘要。"""

    @abstractmethod
    async def introspect_schema(self, *, schema: str | None = None) -> list[TableMeta]:
        """拉取目标库的表与列元数据，用于自动导入语义层。"""

    @abstractmethod
    async def execute_readonly(
        self,
        sql: str,
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        """在只读上下文中执行单条 SELECT 查询。"""

    async def execute_batch_snapshot(
        self,
        queries: list[str],
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> list[QueryResult]:
        """按批次执行查询；支持快照隔离的库在单一 REPEATABLE READ 只读事务内执行。"""
        results: list[QueryResult] = []
        for sql in queries:
            results.append(
                await self.execute_readonly(sql, timeout_ms=timeout_ms, max_rows=max_rows)
            )
        return results

    async def explain_cost(self, sql: str) -> float | None:
        """可选：返回查询计划预估总代价，不支持的库返回 None。"""
        return None

    async def close(self) -> None:
        """释放连接池资源。"""
        return None
