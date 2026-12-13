"""LangGraph 的状态定义：单轮 Text-to-SQL 链路在各节点间传递的数据。"""

from __future__ import annotations

from typing import TypedDict


class Attempt(TypedDict):
    """一次 SQL 生成尝试：stage 为 validate 或 execute，error 为空表示成功。"""

    sql: str | None
    stage: str
    error: str | None


class AgentState(TypedDict, total=False):
    question: str
    intent: str
    schema_context: str
    retrieved_tables: list[str]
    retrieved_metrics: list[str]
    sql: str | None
    sql_valid: bool
    # 可重试的错误（校验失败、数据库执行报错），会带回 generate_sql 让模型修正
    sql_error: str | None
    retries: int
    attempts: list[Attempt]
    columns: list[str]
    rows: list[list]
    answer: str
    # 不可重试的终止错误（未配置大模型、调用大模型失败、数据库不可用等）
    error: str | None
    # Structured report, including every validated SQL query and its result.
    attribution: dict
    # 多轮对话上下文：由 API 层从会话存储解析后注入，单轮请求时为空。
    context_block: str
    policy_context: str
    # 无模型模式下追问可回退的历史问题。
    stub_query: str | None
    # ---- M1/M2 商业化私有版扩展状态（均可选，保持单测与既有契约兼容）----
    workspace_id: str
    dialect: str
    datasource_id: str | None
    access_policy: object | None
    original_sql: str | None
    policy_applied: bool
    enforced_tables: list[str]
    strict_privacy_mode: bool
    use_generic_attribution: bool
    clarification: dict | None
