"""SQL 生成节点：配置了大模型就调用大模型，否则走规则桩。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.llm.client import generate_sql


async def generate_sql_node(state: AgentState) -> dict:
    sql = await generate_sql(state["question"], state.get("schema_context", ""))
    return {"sql": sql}
