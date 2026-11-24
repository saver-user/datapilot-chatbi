"""SQL 执行节点：对校验通过的 SQL 做只读执行。

数据库返回的 SQL 错误（列名写错、类型不匹配、超时等）记为可重试错误，交给模型修正；
连接失败等基础设施错误记为终止错误，重试也无济于事。
"""

from __future__ import annotations

import asyncpg

from app.agent.state import AgentState
from app.db.connection import execute_query


def _describe_pg_error(exc: asyncpg.PostgresError) -> str:
    parts = [f"{type(exc).__name__}: {exc}"]
    for label, attr in (("detail", "detail"), ("hint", "hint")):
        value = getattr(exc, attr, None)
        if value:
            parts.append(f"{label}: {value}")
    return "；".join(parts)


async def execute_sql_node(state: AgentState) -> dict:
    sql = state["sql"]
    attempts = list(state.get("attempts") or [])
    try:
        columns, rows = await execute_query(sql)
    except asyncpg.PostgresError as exc:
        error = f"执行 SQL 时数据库报错：{_describe_pg_error(exc)}"
        attempts.append({"sql": sql, "stage": "execute", "error": error})
        return {"sql_error": error, "attempts": attempts}
    except Exception as exc:  # noqa: BLE001 - 执行阶段其他异常统一转成友好错误，不让链路中断
        error = f"执行 SQL 时出错：{exc}"
        attempts.append({"sql": sql, "stage": "execute", "error": error})
        return {"error": error, "attempts": attempts}

    attempts.append({"sql": sql, "stage": "execute", "error": None})
    return {
        "columns": columns,
        "rows": rows,
        "sql_error": None,
        "error": None,
        "attempts": attempts,
    }
