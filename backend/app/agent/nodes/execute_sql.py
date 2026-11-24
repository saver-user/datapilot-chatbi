"""SQL 执行节点：对校验通过的 SQL 做只读执行，异常统一转成友好错误。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.db.connection import execute_query


async def execute_sql_node(state: AgentState) -> dict:
    try:
        columns, rows = await execute_query(state["sql"])
    except Exception as exc:  # noqa: BLE001 - 执行阶段异常统一转成友好错误，不让链路中断
        return {"error": f"执行 SQL 时出错：{exc}"}
    return {"columns": columns, "rows": rows}
