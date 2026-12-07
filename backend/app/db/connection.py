"""只读数据库连接池：execute_query 在只读事务里执行一条 SELECT，带语句超时。"""

from __future__ import annotations

import asyncio

import asyncpg

from app.config import settings

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()
_STATEMENT_TIMEOUT_MS = 5_000


async def _get_pool() -> asyncpg.Pool:
    """双重检查 + 异步锁，避免并发首请求重复创建连接池。"""
    global _pool
    if _pool is None:
        async with _pool_lock:
            if _pool is None:
                _pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
    return _pool


async def close_pool() -> None:
    """应用退出时释放连接池。"""
    global _pool
    async with _pool_lock:
        if _pool is not None:
            await _pool.close()
            _pool = None


async def execute_query(sql: str) -> tuple[list[str], list[list]]:
    """只读执行一条 SQL，返回 (列名列表, 行数据列表)。"""
    pool = await _get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            await conn.execute(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}")
            stmt = await conn.prepare(sql)
            columns = [attr.name for attr in stmt.get_attributes()]
            records = await stmt.fetch()
    rows = [list(record.values()) for record in records]
    return columns, rows


async def execute_queries(queries: list[str]) -> list[tuple[list[str], list[list]]]:
    """Execute a bounded analysis in one consistent, read-only database snapshot.

    Callers must validate each query with sql_guard before invoking this function.
    """
    if not 1 <= len(queries) <= 6:
        raise ValueError("一次归因只允许 1 到 6 条查询")
    pool = await _get_pool()
    results = []
    async with pool.acquire() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            await conn.execute(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}")
            for sql in queries:
                stmt = await conn.prepare(sql)
                columns = [attr.name for attr in stmt.get_attributes()]
                records = await stmt.fetch()
                results.append((columns, [list(record.values()) for record in records]))
    return results
