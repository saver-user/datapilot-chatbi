"""Schema 召回节点：调用混合检索拿到相关表、指标和拼好的 schema 上下文。"""

from __future__ import annotations

import logging

from app.agent.state import AgentState
from app.retrieval import retrieve

logger = logging.getLogger(__name__)


async def schema_retrieve_node(state: AgentState) -> dict:
    try:
        workspace_id = state.get("workspace_id")
        access_policy = state.get("access_policy")
        kwargs: dict = {}
        if workspace_id:
            kwargs["workspace_id"] = workspace_id
        if access_policy is not None:
            kwargs["access_policy"] = access_policy
        result = await retrieve(state["question"], **kwargs)
    except Exception:  # noqa: BLE001 - 召回失败时继续生成，由 SQL 白名单校验兜底
        logger.warning("Schema 召回失败，使用空上下文继续", exc_info=True)
        return {"schema_context": "", "retrieved_tables": [], "retrieved_metrics": []}
    return {
        "schema_context": result.context,
        "retrieved_tables": list(result.tables),
        "retrieved_metrics": list(result.metrics),
    }
