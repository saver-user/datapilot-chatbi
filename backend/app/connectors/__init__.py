"""多数据源只读连接器包。"""

from app.connectors.base import (
    BaseConnector,
    ColumnMeta,
    ConnectorError,
    QueryCostError,
    QueryExecutionError,
    QueryResult,
    TableMeta,
    normalize_sqlglot_dialect,
)
from app.connectors.duckdb_conn import DuckDBConnector
from app.connectors.mysql import MySQLConnector
from app.connectors.postgres import PostgresConnector
from app.connectors.registry import (
    ConnectorRegistry,
    build_connector,
    close_all_connectors,
    get_connector_registry,
)

__all__ = [
    "BaseConnector",
    "ColumnMeta",
    "ConnectorError",
    "ConnectorRegistry",
    "DuckDBConnector",
    "MySQLConnector",
    "PostgresConnector",
    "QueryCostError",
    "QueryExecutionError",
    "QueryResult",
    "TableMeta",
    "build_connector",
    "close_all_connectors",
    "get_connector_registry",
    "normalize_sqlglot_dialect",
]
