"""调用 Ollama /api/embed 生成向量；查询向量做进程内缓存，避免同一问题重复推理。"""

from __future__ import annotations

from collections import OrderedDict

import httpx

from app.config import settings

EMBED_TIMEOUT_SECONDS = 30.0
EMBED_DIM = 1024
_CACHE_SIZE = 256
_query_cache: OrderedDict[tuple[str, str], list[float]] = OrderedDict()


class EmbeddingError(RuntimeError):
    pass


async def embed_texts(texts: list[str], *, batch_size: int = 8) -> list[list[float]]:
    url = f"{settings.embedding_base_url.rstrip('/')}/api/embed"
    vectors: list[list[float]] = []
    # Ollama 在本机，不走系统代理；httpx 解析 NO_PROXY 里的 "::1" 会报 InvalidURL
    async with httpx.AsyncClient(timeout=EMBED_TIMEOUT_SECONDS, trust_env=False) as client:
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            try:
                resp = await client.post(url, json={"model": settings.embedding_model, "input": batch})
                resp.raise_for_status()
                embeddings = resp.json().get("embeddings") or []
            except (httpx.HTTPError, ValueError) as exc:
                raise EmbeddingError(f"向量服务调用失败：{exc!r}") from exc
            if len(embeddings) != len(batch) or any(len(v) != EMBED_DIM for v in embeddings):
                raise EmbeddingError(f"向量服务返回的维度或数量不符合预期（期望 {EMBED_DIM} 维）")
            vectors.extend(embeddings)
    return vectors


async def embed_query(text: str) -> list[float]:
    key = (settings.embedding_model, text)
    if key in _query_cache:
        _query_cache.move_to_end(key)
        return _query_cache[key]
    vector = (await embed_texts([text]))[0]
    _query_cache[key] = vector
    if len(_query_cache) > _CACHE_SIZE:
        _query_cache.popitem(last=False)
    return vector


def clear_query_cache() -> None:
    _query_cache.clear()
