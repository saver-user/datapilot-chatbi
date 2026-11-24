"""回答节点：把执行结果、校验错误或执行错误转成一句面向用户的自然语言回答。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.llm.client import summarize_answer


async def answer_node(state: AgentState) -> dict:
    error = state.get("error") or state.get("sql_error")
    if error:
        return {"answer": f"无法回答这个问题：{error}"}

    columns = state.get("columns") or []
    rows = state.get("rows") or []
    answer = await summarize_answer(state["question"], columns, rows)
    return {"answer": answer}
