"""进程内会话存储：LRU 淘汰 + TTL 过期 + 异步锁，零外部依赖。

设计取舍：
- 单进程内存实现足以支撑演示与单机部署；多副本部署可替换为 Redis 实现（接口保持一致）。
- 只保存"问题 / 回答 / SQL / 命中表"摘要，不保存原始行数据，避免把业务数据复制到会话层。
- 所有写操作都做容量裁剪，防止恶意长会话导致内存无限增长。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@dataclass
class SessionTurn:
    """一轮问答的摘要。"""

    question: str
    answer: str = ""
    sql: str | None = None
    tables: list[str] = field(default_factory=list)
    intent: str = "data_query"
    created_at: float = field(default_factory=time.time)

    def to_message(self) -> dict[str, str]:
        """压缩成给模型看的对话历史条目。"""
        parts = [f"用户：{self.question}"]
        if self.answer:
            parts.append(f"助手：{self.answer[:600]}")
        if self.sql:
            parts.append(f"SQL：{self.sql[:800]}")
        return "\n".join(parts)


@dataclass
class _Session:
    turns: list[SessionTurn] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)


class SessionStore:
    """带容量与时效约束的会话存储。"""

    def __init__(
        self,
        *,
        max_sessions: int = 500,
        max_turns: int = 12,
        ttl_seconds: float = 3600.0,
    ) -> None:
        if max_sessions < 1 or max_turns < 1 or ttl_seconds <= 0:
            raise ValueError("会话存储参数必须为正数")
        self._max_sessions = max_sessions
        self._max_turns = max_turns
        self._ttl = ttl_seconds
        self._data: OrderedDict[str, _Session] = OrderedDict()
        self._lock = asyncio.Lock()

    @staticmethod
    def validate_id(session_id: str) -> str:
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValueError("session_id 只能包含字母、数字、下划线和连字符（1-128 字符）")
        return session_id

    def _is_expired(self, session: _Session, now: float) -> bool:
        return now - session.updated_at > self._ttl

    async def history(self, session_id: str, *, limit: int | None = None) -> list[SessionTurn]:
        """读取会话历史；过期会话返回空并惰性清理。返回最新在后。"""
        self.validate_id(session_id)
        async with self._lock:
            session = self._data.get(session_id)
            if session is None:
                return []
            if self._is_expired(session, time.time()):
                self._data.pop(session_id, None)
                return []
            self._data.move_to_end(session_id)
            turns = list(session.turns)
        n = min(limit or len(turns), len(turns))
        return turns[-n:]

    async def append(self, session_id: str, turn: SessionTurn) -> None:
        """追加一轮问答，并施加 TTL、轮数与会话数上限。"""
        self.validate_id(session_id)
        now = time.time()
        async with self._lock:
            session = self._data.get(session_id)
            if session is None or self._is_expired(session, now):
                session = _Session()
                self._data[session_id] = session
            session.turns.append(turn)
            session.updated_at = now
            if len(session.turns) > self._max_turns:
                session.turns = session.turns[-self._max_turns :]
            self._data.move_to_end(session_id)
            self._prune_locked(now)

    async def clear(self, session_id: str) -> None:
        self.validate_id(session_id)
        async with self._lock:
            self._data.pop(session_id, None)

    async def stats(self) -> dict[str, int]:
        """供健康检查/运维查看会话层状态，不暴露任何会话内容。"""
        async with self._lock:
            now = time.time()
            expired = [k for k, v in self._data.items() if self._is_expired(v, now)]
            for key in expired:
                self._data.pop(key, None)
            return {
                "active_sessions": len(self._data),
                "max_sessions": self._max_sessions,
                "max_turns": self._max_turns,
                "ttl_seconds": int(self._ttl),
            }

    def _prune_locked(self, now: float) -> None:
        for key, value in list(self._data.items()):
            if self._is_expired(value, now):
                self._data.pop(key, None)
        while len(self._data) > self._max_sessions:
            self._data.popitem(last=False)


_store: SessionStore | object | None = None


def configure_session_store(store: SessionStore | object | None) -> None:
    """生命周期/测试钩子：显式注入或重置会话存储实例。"""
    global _store
    _store = store


def get_session_store():
    """进程内单例：按 SESSION_BACKEND 返回内存或 Redis 会话存储。"""
    global _store
    if _store is None:
        from app.config import settings

        if settings.session_backend.lower() == "redis":
            from app.session.redis_store import RedisSessionStore

            _store = RedisSessionStore(
                redis_url=settings.redis_url,
                max_turns=settings.session_max_turns,
                ttl_seconds=settings.session_ttl_seconds,
            )
        else:
            _store = SessionStore(
                max_sessions=settings.session_max_sessions,
                max_turns=settings.session_max_turns,
                ttl_seconds=settings.session_ttl_seconds,
            )
    return _store


async def close_session_store() -> None:
    global _store
    if _store is not None:
        close_fn = getattr(_store, "close", None)
        if callable(close_fn):
            await close_fn()
        _store = None
