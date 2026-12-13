"""审计留痕：把每次问答的关键事实追加到 JSONL，失败不影响主链路。

记录内容刻意不包含原始表行数据与客户密钥，只包含可复核的元数据与 SQL 摘要。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.config import BASE_DIR, settings

logger = logging.getLogger(__name__)


@dataclass
class AuditRecord:
    question: str
    session_id: str | None = None
    tenant_id: str | None = None
    user_id: str | None = None
    workspace_id: str = "default"
    datasource_id: str | None = None
    intent: str | None = None
    sql: str | None = None
    original_sql: str | None = None
    policy_applied: bool = False
    privacy_mode: bool = False
    tables: list[str] = field(default_factory=list)
    row_count: int = 0
    duration_ms: float = 0.0
    status: str = "ok"
    error: str | None = None
    ts: float = field(default_factory=time.time)


class AuditLogger:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or BASE_DIR / "logs" / "audit.jsonl"

    async def log(self, record: AuditRecord) -> None:
        """异步落盘，审计失败不应让已经完成的查询失败。"""
        try:
            await asyncio.to_thread(self._append, record)
        except Exception:  # noqa: BLE001 - 审计是尽力而为的旁路
            logger.warning("写入审计日志失败", exc_info=True)

    def _append(self, record: AuditRecord) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(asdict(record), ensure_ascii=False, default=str) + "\n"
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line)


_logger: AuditLogger | None = None


def get_audit_logger() -> AuditLogger:
    global _logger
    if _logger is None:
        _logger = AuditLogger(Path(settings.audit_log_path) if settings.audit_log_path else None)
    return _logger
