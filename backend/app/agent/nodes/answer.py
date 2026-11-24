"""回答节点：把执行结果、校验错误或执行错误转成面向用户的自然语言回答。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.llm.client import summarize_answer


async def answer_node(state: AgentState) -> dict:
    error = state.get("error")
    if error:
        return {"answer": f"无法回答这个问题：{error}"}

    sql_error = state.get("sql_error")
    if sql_error:
        retries = state.get("retries", 0)
        if retries:
            detail = f"已自动修正 {retries} 次仍未得到可执行的 SQL，最后一次错误：{sql_error}"
        else:
            detail = sql_error
        return {"answer": f"无法回答这个问题：{detail}"}

    answer = await summarize_answer(
        state["question"],
        state.get("columns") or [],
        state.get("rows") or [],
        sql=state.get("sql"),
        metrics=state.get("retrieved_metrics") or [],
    )
    return {"answer": answer}
