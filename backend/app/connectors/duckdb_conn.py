"""DuckDB 只读分析连接器（用于本地 DuckDB 文件 / Parquet / 高性能文件分析）。"""

from __future__ import annotations

import asyncio
import time

from app.connectors.base import (
    BaseConnector,
    ColumnMeta,
    ConnectorError,
    QueryExecutionError,
    QueryResult,
    TableMeta,
)


def _strip_duckdb_scheme(dsn: str) -> str:
    if dsn.startswith("duckdb:///"):
        return dsn[len("duckdb:///") :]
    if dsn.startswith("duckdb://"):
        return dsn[len("duckdb://") :]
    return dsn


class DuckDBConnector(BaseConnector):
    """基于 DuckDB 的嵌入式只读分析连接器（惰性依赖 duckdb）。"""

    dialect = "duckdb"
    supports_snapshot_isolation = False

    def __init__(
        self,
        dsn: str,
        *,
        statement_timeout_ms: int = 5000,
        max_rows: int = 1000,
        max_explain_cost: float | None = None,
    ) -> None:
        super().__init__(
            dsn,
            statement_timeout_ms=statement_timeout_ms,
            max_rows=max_rows,
            max_explain_cost=max_explain_cost,
        )
        self._path = _strip_duckdb_scheme(dsn) or ":memory:"

    def _import_duckdb(self):
        try:
            import duckdb  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ConnectorError(
                "未安装 DuckDB 驱动，请执行 pip install -e '.[connectors]'"
            ) from exc
        return duckdb

    def _connect_readonly(self):
        duckdb = self._import_duckdb()
        read_only = self._path != ":memory:"
        return duckdb.connect(self._path, read_only=read_only)

    async def test_connection(self) -> dict[str, object]:
        started = time.perf_counter()

        def _probe() -> str:
            conn = self._connect_readonly()
            try:
                row = conn.execute("SELECT version()").fetchone()
                return str(row[0]) if row else ""
            finally:
                conn.close()

        try:
            ver = await asyncio.to_thread(_probe)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"DuckDB 连通性测试失败：{exc}") from exc
        return {
            "ok": True,
            "dialect": self.dialect,
            "server_version": ver,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    async def introspect_schema(self, *, schema: str | None = None) -> list[TableMeta]:
        target_schema = schema or "main"

        def _introspect() -> list[TableMeta]:
            conn = self._connect_readonly()
            try:
                rows = conn.execute(
                    """
                    SELECT table_schema, table_name, column_name, data_type, is_nullable
                    FROM information_schema.columns
                    WHERE table_schema = ?
                    ORDER BY table_name, ordinal_position
                    """,
                    [target_schema],
                ).fetchall()
            finally:
                conn.close()
            grouped: dict[tuple[str, str], TableMeta] = {}
            for r in rows:
                key = (str(r[0]), str(r[1]))
                if key not in grouped:
                    grouped[key] = TableMeta(schema=key[0], name=key[1], columns=[])
                grouped[key].columns.append(
                    ColumnMeta(
                        name=str(r[2]),
                        data_type=str(r[3]),
                        nullable=str(r[4]).upper() == "YES",
                    )
                )
            return list(grouped.values())

        try:
            return await asyncio.to_thread(_introspect)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"内省 DuckDB Schema 失败：{exc}") from exc

    async def execute_readonly(
        self,
        sql: str,
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        eff_timeout = timeout_ms or self._statement_timeout_ms
        eff_max_rows = max_rows or self._max_rows

        def _run() -> tuple[list[str], list[list], bool]:
            conn = self._connect_readonly()
            try:
                cur = conn.execute(sql)
                columns = [desc[0] for desc in (cur.description or [])]
                fetched = cur.fetchmany(eff_max_rows + 1)
                return columns, [list(r) for r in fetched[:eff_max_rows]], len(fetched) > eff_max_rows
            finally:
                conn.close()

        try:
            columns, rows, truncated = await asyncio.wait_for(
                asyncio.to_thread(_run), timeout=eff_timeout / 1000.0
            )
        except TimeoutError as exc:
            raise QueryExecutionError(f"DuckDB 查询超时（>{eff_timeout}ms）") from exc
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise QueryExecutionError(f"{type(exc).__name__}: {exc}") from exc
        return QueryResult(columns=columns, rows=rows, truncated=truncated, dialect=self.dialect)
