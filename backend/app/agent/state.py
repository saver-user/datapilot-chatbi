"""LangGraph 的状态定义：单轮 Text-to-SQL 链路在各节点间传递的数据。"""

from __future__ import annotations

from typing import TypedDict


class AgentState(TypedDict, total=False):
    question: str
    intent: str
    schema_context: str
    sql: str | None
    sql_valid: bool
    sql_error: str | None
    retries: int
    columns: list[str]
    rows: list[list]
    answer: str
    error: str | None
