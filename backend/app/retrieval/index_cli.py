"""构建 Schema 向量索引：python -m app.retrieval.index_cli [--force]

按 content_hash（向量模型 + 文档内容）增量更新 meta.schema_embeddings：内容没变的跳过，
变了的重新向量化，元数据里已删除的表/指标对应的行一并删除。
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import asyncpg

from app.config import settings
from app.retrieval import vector_store
from app.retrieval.catalog import get_catalog
from app.retrieval.embedding import EmbeddingError, embed_texts


async def build_index(*, force: bool = False) -> dict[str, int]:
    catalog = get_catalog()
    docs = catalog.documents()
    if not docs:
        raise RuntimeError("没有读取到任何表或指标描述，请检查 data/schema_description.json 与 data/metrics.json")
    model = settings.embedding_model

    conn = await asyncpg.connect(settings.database_url)
    try:
        existing = await vector_store.fetch_hashes(conn)
        pending = [
            d for d in docs
            if force or existing.get(d.doc_id) != (d.content_hash(model), model)
        ]
        stale = sorted(set(existing) - {d.doc_id for d in docs})

        vectors = await embed_texts([d.content for d in pending]) if pending else []
        async with conn.transaction():
            if pending:
                await vector_store.upsert(
                    conn,
                    [
                        (d.doc_id, d.doc_type, d.content, d.content_hash(model), model, v)
                        for d, v in zip(pending, vectors)
                    ],
                )
            if stale:
                await vector_store.delete(conn, stale)
        total = await conn.fetchval("SELECT COUNT(*) FROM meta.schema_embeddings")
    finally:
        await conn.close()

    created = sum(1 for d in pending if d.doc_id not in existing)
    return {
        "documents": len(docs),
        "created": created,
        "updated": len(pending) - created,
        "skipped": len(docs) - len(pending),
        "deleted": len(stale),
        "total_rows": int(total),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 DataPilot Schema 向量索引（meta.schema_embeddings）")
    parser.add_argument("--force", action="store_true", help="忽略 content_hash，全部重新向量化")
    args = parser.parse_args()
    try:
        stats = asyncio.run(build_index(force=args.force))
    except EmbeddingError as exc:
        print(f"向量化失败：{exc}\n请确认 Ollama 已启动（{settings.embedding_base_url}）且已拉取 {settings.embedding_model}")
        return 1
    except (OSError, asyncpg.PostgresError) as exc:
        print(f"数据库操作失败：{exc!r}\n请确认 Postgres 已启动且 meta.schema_embeddings 已建表")
        return 1
    print(
        f"文档 {stats['documents']} 个（模型 {settings.embedding_model}）：新增 {stats['created']}，"
        f"更新 {stats['updated']}，跳过 {stats['skipped']}，删除 {stats['deleted']}；"
        f"meta.schema_embeddings 现有 {stats['total_rows']} 行"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
