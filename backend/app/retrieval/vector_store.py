"""pgvector 存取：meta.schema_embeddings 的增量写入与余弦相似度检索。"""

from __future__ import annotations

import asyncpg

from app.config import settings

_pool: asyncpg.Pool | None = None
_SEARCH_TIMEOUT_SECONDS = 5.0


def to_pgvector(vector: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in vector) + "]"


async def _get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=3)
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def search(vector: list[float], *, model: str) -> list[tuple[str, float]]:
    """返回 [(doc_id, 余弦相似度)]，按相似度降序；只看同一向量模型生成的行。"""
    pool = await _get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT doc_id, 1 - (embedding <=> $1::vector) AS similarity "
            "FROM meta.schema_embeddings WHERE model = $2 "
            "ORDER BY embedding <=> $1::vector",
            to_pgvector(vector),
            model,
            timeout=_SEARCH_TIMEOUT_SECONDS,
        )
    return [(r["doc_id"], float(r["similarity"])) for r in rows]


async def fetch_hashes(conn: asyncpg.Connection) -> dict[str, tuple[str, str]]:
    rows = await conn.fetch("SELECT doc_id, content_hash, model FROM meta.schema_embeddings")
    return {r["doc_id"]: (r["content_hash"], r["model"]) for r in rows}


async def upsert(
    conn: asyncpg.Connection,
    rows: list[tuple[str, str, str, str, str, list[float]]],
) -> None:
    """rows: (doc_id, doc_type, content, content_hash, model, embedding)"""
    await conn.executemany(
        "INSERT INTO meta.schema_embeddings (doc_id, doc_type, content, content_hash, model, embedding) "
        "VALUES ($1, $2, $3, $4, $5, $6::vector) "
        "ON CONFLICT (doc_id) DO UPDATE SET doc_type = EXCLUDED.doc_type, content = EXCLUDED.content, "
        "content_hash = EXCLUDED.content_hash, model = EXCLUDED.model, embedding = EXCLUDED.embedding",
        [(d, t, c, h, m, to_pgvector(v)) for d, t, c, h, m, v in rows],
    )


async def delete(conn: asyncpg.Connection, doc_ids: list[str]) -> None:
    await conn.execute("DELETE FROM meta.schema_embeddings WHERE doc_id = ANY($1::varchar[])", doc_ids)
