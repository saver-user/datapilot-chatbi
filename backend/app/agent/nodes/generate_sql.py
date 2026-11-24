"""SQL 生成节点：配置了大模型就调用大模型，否则走规则桩；上一次尝试失败时带上旧 SQL 和报错让模型修正。"""

from __future__ import annotations

import logging

from app.agent.state import AgentState
from app.llm.client import generate_sql

logger = logging.getLogger(__name__)


async def generate_sql_node(state: AgentState) -> dict:
    attempts = state.get("attempts") or []
    last = attempts[-1] if attempts else None
    retries = state.get("retries", 0)
    previous_sql = error = None
    if last and last.get("error"):
        previous_sql, error = last.get("sql"), last["error"]
        retries += 1

    try:
        sql = await generate_sql(
            state["question"],
            state.get("schema_context", ""),
            previous_sql=previous_sql,
            error=error,
        )
    except Exception as exc:  # noqa: BLE001 - 大模型调用失败（超时、鉴权等）转成友好错误
        logger.warning("调用大模型生成 SQL 失败", exc_info=True)
        return {"error": f"调用大模型生成 SQL 失败：{exc}", "retries": retries}

    return {"sql": sql, "sql_valid": False, "sql_error": None, "retries": retries}
