"""只读数据库连接池：execute_query 在只读事务里执行一条 SELECT，带语句超时。"""

from __future__ import annotations

import asyncpg

from app.config import settings

_pool: asyncpg.Pool | None = None
_STATEMENT_TIMEOUT_MS = 5_000


async def _get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
    return _pool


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
