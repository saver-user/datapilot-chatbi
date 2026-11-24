"""意图识别节点。v1 只支持单轮数据查询，先固定返回 data_query，为后续扩展澄清/归因等意图预留位置。"""

from __future__ import annotations

from app.agent.state import AgentState


async def intent_node(state: AgentState) -> dict:
    return {"intent": "data_query"}
