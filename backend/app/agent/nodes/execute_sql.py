"""SQL 执行节点：对校验通过的 SQL 做只读执行。

数据库返回的 SQL 错误（列名写错、类型不匹配、超时等）记为可重试错误，交给模型修正；
连接失败等基础设施错误记为终止错误，重试也无济于事。
"""

from __future__ import annotations

import asyncpg

from app.agent.state import AgentState
from app.connectors.base import ConnectorError, QueryCostError, QueryExecutionError
from app.connectors.registry import get_connector_registry
from app.control_plane.repository import get_control_plane_repo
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
    datasource_id = state.get("datasource_id")
    try:
        if datasource_id:
            repo = get_control_plane_repo()
            ds_cfg = await repo.get_datasource(datasource_id)
            if ds_cfg is None or ds_cfg.status != "active":
                raise ConnectorError(f"数据源不可用或不存在：{datasource_id}")
            connector = await get_connector_registry().get(ds_cfg)
            qres = await connector.execute_readonly(sql)
            columns, rows = qres.columns, qres.rows
        else:
            columns, rows = await execute_query(sql)
    except (asyncpg.PostgresError, QueryExecutionError) as exc:
        detail = _describe_pg_error(exc) if isinstance(exc, asyncpg.PostgresError) else str(exc)
        error = f"执行 SQL 时数据库报错：{detail}"
        attempts.append({"sql": sql, "stage": "execute", "error": error})
        return {"sql_error": error, "attempts": attempts}
    except (QueryCostError, ConnectorError) as exc:
        error = str(exc)
        attempts.append({"sql": sql, "stage": "execute", "error": error})
        return {"error": error, "attempts": attempts}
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
