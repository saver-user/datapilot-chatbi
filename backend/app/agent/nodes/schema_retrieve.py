"""Schema 召回节点：按问题关键词匹配相关表，拼成供生成 SQL 使用的上下文。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.config import settings
from app.retrieval.schema_retriever import retrieve_schema


async def schema_retrieve_node(state: AgentState) -> dict:
    context = retrieve_schema(state["question"], schema_path=settings.schema_description_path)
    return {"schema_context": context}
