"""回答节点：把执行结果、校验错误或执行错误转成面向用户的自然语言回答。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.config import settings
from app.llm.client import summarize_answer


def _deterministic_privacy_summary(columns: list[str], rows: list[list]) -> str:
    """严格隐私模式（零数据出境）：本地确定性总结，绝不将真实结果行发给外部大模型。"""
    if not rows:
        return "查询已完成（严格隐私模式：业务数据未发送至外部模型），未匹配到符合条件的记录。"
    header = "、".join(columns) if columns else "结果列"
    if len(rows) == 1 and columns:
        pairs = "，".join(f"{col} = {val}" for col, val in zip(columns, rows[0], strict=False))
        return f"查询完成（严格隐私模式：数据仅在本地展示，未发送至大模型）：{pairs}。"
    return (
        f"查询完成，共返回 {len(rows)} 行数据（字段：{header}）。"
        "当前已开启严格隐私模式，查询明细仅在本地表格展示，未发送至大模型进行改写。"
    )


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

    columns = state.get("columns") or []
    rows = state.get("rows") or []
    strict_privacy = state.get("strict_privacy_mode")
    if strict_privacy is None:
        strict_privacy = settings.strict_privacy_mode
    if strict_privacy:
        return {"answer": _deterministic_privacy_summary(columns, rows)}

    answer = await summarize_answer(
        state["question"],
        columns,
        rows,
        sql=state.get("sql"),
        metrics=state.get("retrieved_metrics") or [],
    )
    return {"answer": answer}
