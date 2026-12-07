"""Route explicit attribution questions; ordinary queries retain the SQL pipeline."""
from __future__ import annotations

from app.agent.state import AgentState
from app.attribution.service import TRIGGERS


async def intent_node(state: AgentState) -> dict:
    return {"intent": "attribution" if any(word in state["question"] for word in TRIGGERS) else "data_query"}
