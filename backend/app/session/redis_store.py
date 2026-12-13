"""Redis 生产级多轮会话存储：支持多副本无状态水平扩展，与内存 SessionStore 保持同一异步契约。"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Any

from app.session.store import SessionStore, SessionTurn

logger = logging.getLogger(__name__)


class RedisSessionStore:
    """基于 Redis List + TTL 的分布式会话存储。

    每个会话保存在键 `{prefix}:{session_id}` 下，元素为 JSON 序列化的 SessionTurn 摘要；
    每次写入通过 pipeline 原子执行 RPUSH + LTRIM + EXPIRE，防止会话无限增长。
    """

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        key_prefix: str = "datapilot:session",
        max_turns: int = 12,
        ttl_seconds: float = 3600.0,
    ) -> None:
        if max_turns < 1 or ttl_seconds <= 0:
            raise ValueError("会话存储参数必须为正数")
        self._redis_url = redis_url
        self._client = client
        self._owns_client = client is None
        self._key_prefix = key_prefix.rstrip(":")
        self._max_turns = max_turns
        self._ttl = int(ttl_seconds)

    def _key(self, session_id: str) -> str:
        SessionStore.validate_id(session_id)
        return f"{self._key_prefix}:{session_id}"

    @staticmethod
    def validate_id(session_id: str) -> str:
        return SessionStore.validate_id(session_id)

    def _get_client(self):
        if self._client is None:
            if not self._redis_url:
                raise RuntimeError("RedisSessionStore 未配置 redis_url")
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(self._redis_url, decode_responses=True)
        return self._client

    @staticmethod
    def _decode_turn(raw: str | bytes) -> SessionTurn | None:
        try:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            data = json.loads(text)
            return SessionTurn(
                question=str(data.get("question", "")),
                answer=str(data.get("answer", "")),
                sql=data.get("sql"),
                tables=list(data.get("tables") or []),
                intent=str(data.get("intent", "data_query")),
                created_at=float(data.get("created_at", 0.0)),
            )
        except Exception:  # noqa: BLE001
            logger.warning("忽略损坏的 Redis 会话记录", exc_info=True)
            return None

    async def history(self, session_id: str, *, limit: int | None = None) -> list[SessionTurn]:
        key = self._key(session_id)
        client = self._get_client()
        start = -limit if limit and limit > 0 else 0
        raw_items = await client.lrange(key, start, -1)
        if not raw_items:
            return []
        await client.expire(key, self._ttl)
        turns: list[SessionTurn] = []
        for item in raw_items:
            parsed = self._decode_turn(item)
            if parsed is not None:
                turns.append(parsed)
        return turns

    async def append(self, session_id: str, turn: SessionTurn) -> None:
        key = self._key(session_id)
        client = self._get_client()
        payload = json.dumps(asdict(turn), ensure_ascii=False)
        pipe = client.pipeline(transaction=True)
        pipe.rpush(key, payload)
        pipe.ltrim(key, -self._max_turns, -1)
        pipe.expire(key, self._ttl)
        await pipe.execute()

    async def clear(self, session_id: str) -> None:
        key = self._key(session_id)
        client = self._get_client()
        await client.delete(key)

    async def stats(self) -> dict[str, int | str]:
        client = self._get_client()
        pattern = f"{self._key_prefix}:*"
        count = 0
        async for _ in client.scan_iter(match=pattern, count=200):
            count += 1
        return {
            "backend": "redis",
            "active_sessions": count,
            "max_turns": self._max_turns,
            "ttl_seconds": self._ttl,
        }

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
