"""MySQL / Apache Doris / StarRocks 只读连接器（惰性依赖 aiomysql）。"""

from __future__ import annotations

import asyncio
import time
from urllib.parse import unquote, urlsplit

from app.connectors.base import (
    BaseConnector,
    ColumnMeta,
    ConnectorError,
    QueryExecutionError,
    QueryResult,
    TableMeta,
)


def parse_mysql_dsn(dsn: str) -> dict[str, object]:
    """解析 mysql://user:pass@host:port/db 风格 DSN。"""
    parts = urlsplit(dsn)
    if parts.scheme not in ("mysql", "mysql+aiomysql", "doris", "starrocks"):
        raise ConnectorError(f"不支持的 MySQL 协议头：{parts.scheme}")
    db = parts.path.lstrip("/")
    if not parts.hostname or not db:
        raise ConnectorError("MySQL DSN 必须包含主机名与数据库名")
    return {
        "host": parts.hostname,
        "port": parts.port or 3306,
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "db": db,
        "charset": "utf8mb4",
    }


class MySQLConnector(BaseConnector):
    """兼容 MySQL 8、MariaDB、Apache Doris、StarRocks 的只读连接器。"""

    dialect = "mysql"
    supports_snapshot_isolation = True

    def __init__(
        self,
        dsn: str,
        *,
        dialect: str = "mysql",
        statement_timeout_ms: int = 5000,
        max_rows: int = 1000,
        max_explain_cost: float | None = None,
        min_pool_size: int = 1,
        max_pool_size: int = 5,
    ) -> None:
        super().__init__(
            dsn,
            statement_timeout_ms=statement_timeout_ms,
            max_rows=max_rows,
            max_explain_cost=max_explain_cost,
        )
        self.dialect = dialect
        self._params = parse_mysql_dsn(dsn)
        self._min_pool_size = min_pool_size
        self._max_pool_size = max_pool_size
        self._pool = None
        self._lock = asyncio.Lock()

    async def _get_pool(self):
        if self._pool is None:
            async with self._lock:
                if self._pool is None:
                    try:
                        import aiomysql  # type: ignore[import-not-found]
                    except ImportError as exc:
                        raise ConnectorError(
                            "未安装 MySQL 异步驱动 aiomysql，请执行 pip install -e '.[connectors]'"
                        ) from exc
                    try:
                        self._pool = await aiomysql.create_pool(
                            minsize=self._min_pool_size,
                            maxsize=self._max_pool_size,
                            autocommit=False,
                            **self._params,
                        )
                    except Exception as exc:  # noqa: BLE001
                        raise ConnectorError(f"连接 MySQL 失败：{exc}") from exc
        return self._pool

    async def test_connection(self) -> dict[str, object]:
        started = time.perf_counter()
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("SELECT VERSION()")
                    row = await cur.fetchone()
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"MySQL 连通性测试失败：{exc}") from exc
        return {
            "ok": True,
            "dialect": self.dialect,
            "server_version": str(row[0]) if row else "",
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    async def introspect_schema(self, *, schema: str | None = None) -> list[TableMeta]:
        target_db = schema or str(self._params["db"])
        sql = """
        SELECT
            c.TABLE_SCHEMA,
            c.TABLE_NAME,
            c.COLUMN_NAME,
            c.DATA_TYPE,
            c.IS_NULLABLE,
            COALESCE(c.COLUMN_COMMENT, '') AS col_comment,
            COALESCE(t.TABLE_COMMENT, '') AS tbl_comment
        FROM information_schema.COLUMNS c
        JOIN information_schema.TABLES t
          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
        WHERE c.TABLE_SCHEMA = %s
        ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION
        """
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(sql, (target_db,))
                    records = await cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"内省 MySQL Schema 失败：{exc}") from exc

        grouped: dict[tuple[str, str], TableMeta] = {}
        for rec in records:
            key = (str(rec[0]), str(rec[1]))
            if key not in grouped:
                grouped[key] = TableMeta(
                    schema=key[0], name=key[1], columns=[], comment=str(rec[6] or "")
                )
            grouped[key].columns.append(
                ColumnMeta(
                    name=str(rec[2]),
                    data_type=str(rec[3]),
                    nullable=str(rec[4]).upper() == "YES",
                    comment=str(rec[5] or ""),
                )
            )
        return list(grouped.values())

    async def execute_readonly(
        self,
        sql: str,
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        eff_timeout = timeout_ms or self._statement_timeout_ms
        eff_max_rows = max_rows or self._max_rows
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("SET TRANSACTION READ ONLY")
                    await cur.execute("START TRANSACTION READ ONLY")
                    try:
                        await asyncio.wait_for(cur.execute(sql), timeout=eff_timeout / 1000.0)
                        columns = [desc[0] for desc in (cur.description or [])]
                        fetched = await cur.fetchmany(eff_max_rows + 1)
                    finally:
                        await conn.rollback()
        except TimeoutError as exc:
            raise QueryExecutionError(f"MySQL 查询超时（>{eff_timeout}ms）") from exc
        except Exception as exc:  # noqa: BLE001
            if type(exc).__module__.startswith(("pymysql", "aiomysql")):
                raise QueryExecutionError(f"{type(exc).__name__}: {exc}") from exc
            raise ConnectorError(f"执行 MySQL 查询失败：{exc}") from exc

        truncated = len(fetched) > eff_max_rows
        rows = [list(r) for r in fetched[:eff_max_rows]]
        return QueryResult(columns=columns, rows=rows, truncated=truncated, dialect=self.dialect)

    async def close(self) -> None:
        if self._pool is not None:
            async with self._lock:
                if self._pool is not None:
                    self._pool.close()
                    await self._pool.wait_closed()
                    self._pool = None
