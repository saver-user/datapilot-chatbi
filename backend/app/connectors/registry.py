"""数据源连接器注册中心：按 DataSourceConfig 创建并缓存只读连接器，支持优雅释放。"""

from __future__ import annotations

import asyncio

from app.config import settings
from app.connectors.base import BaseConnector, ConnectorError
from app.connectors.duckdb_conn import DuckDBConnector
from app.connectors.mysql import MySQLConnector
from app.connectors.postgres import PostgresConnector
from app.control_plane.crypto import SecretBox
from app.control_plane.models import DataSourceConfig


def build_connector(config: DataSourceConfig, *, secret_box: SecretBox | None = None) -> BaseConnector:
    """按数据源配置解密 DSN 并构造对应方言的只读连接器。"""
    box = secret_box or SecretBox(
        settings.control_plane_master_key or "datapilot-dev-insecure-default-key"
    )
    dsn = box.decrypt(config.encrypted_dsn)
    dialect = config.dialect.lower()
    kwargs = {
        "statement_timeout_ms": config.statement_timeout_ms,
        "max_rows": config.max_rows,
        "max_explain_cost": config.max_explain_cost,
    }
    if dialect in ("postgres", "postgresql", "pg"):
        return PostgresConnector(dsn, **kwargs)
    if dialect in ("mysql", "mariadb", "doris", "starrocks"):
        return MySQLConnector(dsn, dialect=dialect, **kwargs)
    if dialect == "duckdb":
        return DuckDBConnector(dsn, **kwargs)
    raise ConnectorError(f"暂不支持的数据源方言：{config.dialect}")


class ConnectorRegistry:
    """进程内连接器实例池：以 datasource_id 为键复用连接池，配置变更时自动重建。"""

    def __init__(self, *, secret_box: SecretBox | None = None) -> None:
        self._secret_box = secret_box
        self._instances: dict[str, tuple[DataSourceConfig, BaseConnector]] = {}
        self._lock = asyncio.Lock()

    async def get(self, config: DataSourceConfig) -> BaseConnector:
        async with self._lock:
            cached = self._instances.get(config.id)
            if cached is not None:
                prev_cfg, conn = cached
                if prev_cfg == config:
                    return conn
                await conn.close()
            connector = build_connector(config, secret_box=self._secret_box)
            self._instances[config.id] = (config, connector)
            return connector

    async def invalidate(self, datasource_id: str) -> None:
        async with self._lock:
            entry = self._instances.pop(datasource_id, None)
            if entry is not None:
                await entry[1].close()

    async def close_all(self) -> None:
        async with self._lock:
            entries = list(self._instances.values())
            self._instances.clear()
        for _, conn in entries:
            await conn.close()


_registry: ConnectorRegistry | None = None


def get_connector_registry() -> ConnectorRegistry:
    global _registry
    if _registry is None:
        _registry = ConnectorRegistry()
    return _registry


async def close_all_connectors() -> None:
    global _registry
    if _registry is not None:
        await _registry.close_all()
        _registry = None
