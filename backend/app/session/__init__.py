"""多轮会话：存储（内存 / Redis）、上下文解析与租户策略注入。"""

from app.session.context import build_context_summary, resolve_question
from app.session.redis_store import RedisSessionStore
from app.session.store import (
    SessionStore,
    SessionTurn,
    close_session_store,
    configure_session_store,
    get_session_store,
)

__all__ = [
    "RedisSessionStore",
    "SessionStore",
    "SessionTurn",
    "build_context_summary",
    "close_session_store",
    "configure_session_store",
    "get_session_store",
    "resolve_question",
]
