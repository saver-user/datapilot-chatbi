"""PostgreSQL 只读连接器：基于 asyncpg，支持 REPEATABLE READ 快照、EXPLAIN 成本拦截与表内省。"""

from __future__ import annotations

import asyncio
import json
import time

import asyncpg

from app.connectors.base import (
    BaseConnector,
    ColumnMeta,
    ConnectorError,
    QueryCostError,
    QueryExecutionError,
    QueryResult,
    TableMeta,
)


def _describe_pg_error(exc: asyncpg.PostgresError) -> str:
    parts = [f"{type(exc).__name__}: {exc}"]
    for label, attr in (("detail", "detail"), ("hint", "hint")):
        value = getattr(exc, attr, None)
        if value:
            parts.append(f"{label}: {value}")
    return "；".join(parts)


class PostgresConnector(BaseConnector):
    dialect = "postgres"
    supports_snapshot_isolation = True

    def __init__(
        self,
        dsn: str,
        *,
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
        self._min_pool_size = min_pool_size
        self._max_pool_size = max_pool_size
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def _get_pool(self) -> asyncpg.Pool:
        if self._pool is None:
            async with self._lock:
                if self._pool is None:
                    try:
                        self._pool = await asyncpg.create_pool(
                            self._dsn,
                            min_size=self._min_pool_size,
                            max_size=self._max_pool_size,
                        )
                    except Exception as exc:  # noqa: BLE001
                        raise ConnectorError(f"连接 PostgreSQL 失败：{exc}") from exc
        return self._pool

    async def test_connection(self) -> dict[str, object]:
        started = time.perf_counter()
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    await conn.execute("SET LOCAL statement_timeout = 3000")
                    server_version = await conn.fetchval("SHOW server_version")
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"PostgreSQL 连通性测试失败：{exc}") from exc
        return {
            "ok": True,
            "dialect": self.dialect,
            "server_version": str(server_version),
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    async def introspect_schema(self, *, schema: str | None = None) -> list[TableMeta]:
        target_schema = schema or "public"
        sql = """
        SELECT
            c.table_schema,
            c.table_name,
            c.column_name,
            c.data_type,
            c.is_nullable,
            COALESCE(pgd.description, '') AS col_comment,
            COALESCE(obj_description(cls.oid, 'pg_class'), '') AS tbl_comment
        FROM information_schema.columns c
        LEFT JOIN pg_namespace ns ON ns.nspname = c.table_schema
        LEFT JOIN pg_class cls ON cls.relname = c.table_name AND cls.relnamespace = ns.oid
        LEFT JOIN pg_attribute attr ON attr.attrelid = cls.oid AND attr.attname = c.column_name
        LEFT JOIN pg_description pgd ON pgd.objoid = cls.oid AND pgd.objsubid = attr.attnum
        WHERE c.table_schema = $1
        ORDER BY c.table_name, c.ordinal_position
        """
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    await conn.execute("SET LOCAL statement_timeout = 5000")
                    records = await conn.fetch(sql, target_schema)
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"内省 PostgreSQL Schema 失败：{exc}") from exc

        grouped: dict[tuple[str, str], TableMeta] = {}
        for r in records:
            key = (r["table_schema"], r["table_name"])
            if key not in grouped:
                grouped[key] = TableMeta(
                    schema=r["table_schema"],
                    name=r["table_name"],
                    columns=[],
                    comment=r["tbl_comment"] or "",
                )
            grouped[key].columns.append(
                ColumnMeta(
                    name=r["column_name"],
                    data_type=r["data_type"],
                    nullable=r["is_nullable"] == "YES",
                    comment=r["col_comment"] or "",
                )
            )
        return list(grouped.values())

    @staticmethod
    def _extract_explain_total_cost(raw_plan: object) -> float | None:
        parsed = json.loads(raw_plan) if isinstance(raw_plan, str) else raw_plan
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            plan = parsed[0].get("Plan")
            if isinstance(plan, dict) and "Total Cost" in plan:
                return float(plan["Total Cost"])
        return None

    async def explain_cost(self, sql: str) -> float | None:
        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    await conn.execute("SET LOCAL statement_timeout = 3000")
                    raw_plan = await conn.fetchval(f"EXPLAIN (FORMAT JSON) {sql}")
                    return self._extract_explain_total_cost(raw_plan)
        except asyncpg.PostgresError as exc:
            raise QueryExecutionError(_describe_pg_error(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"EXPLAIN 预检失败：{exc}") from exc

    async def execute_readonly(
        self,
        sql: str,
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        eff_timeout = timeout_ms or self._statement_timeout_ms
        eff_max_rows = max_rows or self._max_rows
        if self._max_explain_cost is not None:
            cost = await self.explain_cost(sql)
            if cost is not None and cost > self._max_explain_cost:
                raise QueryCostError(
                    f"查询预估代价 {cost:.1f} 超过安全上限 {self._max_explain_cost:.1f}，"
                    "请补充时间范围或筛选条件后重试。"
                )

        pool = await self._get_pool()
        try:
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    await conn.execute(f"SET LOCAL statement_timeout = {int(eff_timeout)}")
                    stmt = await conn.prepare(sql)
                    columns = [attr.name for attr in stmt.get_attributes()]
                    records = await stmt.fetch()
        except asyncpg.PostgresError as exc:
            raise QueryExecutionError(_describe_pg_error(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"执行 PostgreSQL 查询失败：{exc}") from exc

        truncated = len(records) > eff_max_rows
        rows = [list(rec.values()) for rec in records[:eff_max_rows]]
        return QueryResult(columns=columns, rows=rows, truncated=truncated, dialect=self.dialect)

    async def execute_batch_snapshot(
        self,
        queries: list[str],
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> list[QueryResult]:
        if not 1 <= len(queries) <= 12:
            raise ValueError("快照批次查询数量必须在 1 到 12 条之间")
        eff_timeout = timeout_ms or self._statement_timeout_ms
        eff_max_rows = max_rows or self._max_rows
        pool = await self._get_pool()
        results: list[QueryResult] = []
        try:
            async with pool.acquire() as conn:
                async with conn.transaction(isolation="repeatable_read", readonly=True):
                    await conn.execute(f"SET LOCAL statement_timeout = {int(eff_timeout)}")
                    for sql in queries:
                        stmt = await conn.prepare(sql)
                        columns = [attr.name for attr in stmt.get_attributes()]
                        records = await stmt.fetch()
                        truncated = len(records) > eff_max_rows
                        rows = [list(rec.values()) for rec in records[:eff_max_rows]]
                        results.append(
                            QueryResult(
                                columns=columns,
                                rows=rows,
                                truncated=truncated,
                                dialect=self.dialect,
                            )
                        )
        except asyncpg.PostgresError as exc:
            raise QueryExecutionError(_describe_pg_error(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"执行 PostgreSQL 快照查询失败：{exc}") from exc
        return results

    async def close(self) -> None:
        if self._pool is not None:
            async with self._lock:
                if self._pool is not None:
                    await self._pool.close()
                    self._pool = None
